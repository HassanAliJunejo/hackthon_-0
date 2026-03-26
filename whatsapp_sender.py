"""
whatsapp_sender.py
------------------
Send WhatsApp messages via web.whatsapp.com using Playwright.

Public API:
    send_whatsapp(contact: str, message: str) -> bool

How it works:
    1. Launches Chromium with a persistent session directory (whatsapp_session/).
       On first run, WhatsApp Web shows a QR code — scan it once with your phone.
       The session is saved and reused automatically on every subsequent run.
    2. Searches for the contact by name using the search box.
    3. Clicks the first matching chat result.
    4. Types the message with keyboard.type() and presses Enter.
    5. Logs every attempt to /Logs/whatsapp_log.md.

Setup:
    pip install playwright
    playwright install chromium

    First run (scan QR once):
        python whatsapp_sender.py --contact "John Doe" --message "Hello"
        # A browser window opens -> scan QR with WhatsApp on your phone.
        # Session saved to whatsapp_session/ for all future runs.

CLI:
    python whatsapp_sender.py --contact "John Doe" --message "Hello there"
    python whatsapp_sender.py --contact "Mom" --message "On my way"
    python whatsapp_sender.py --headless --contact "Boss" --message "Done"
"""

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR    = Path(__file__).resolve().parent
LOGS_DIR     = _BASE_DIR / "Logs"
WHATSAPP_LOG = LOGS_DIR / "whatsapp_log.md"
SESSION_DIR  = _BASE_DIR / "whatsapp_session"   # persistent Chromium profile

# ---------------------------------------------------------------------------
# Config — tweak timeouts here if on a slow connection
# ---------------------------------------------------------------------------
WHATSAPP_URL           = "https://web.whatsapp.com"
PAGE_LOAD_TIMEOUT_MS   = 90_000   # wait for WA Web to fully load
QR_WAIT_TIMEOUT_MS     = 120_000  # wait for QR scan (2 min)
SEARCH_TIMEOUT_MS      = 20_000   # wait for search box
CONTACT_TIMEOUT_MS     = 15_000   # wait for first search result
MESSAGE_BOX_TIMEOUT_MS = 15_000   # wait for chat input box
SEND_DELAY_MS          = 800      # pause between type() and Enter

# ---------------------------------------------------------------------------
# Selectors — WhatsApp Web periodically changes these.
# Each entry is a CSS selector tried in order; first match wins.
# ---------------------------------------------------------------------------

# Shown on initial load: either QR canvas or the side-panel search
_SELECTORS_READY = [
    'canvas[aria-label="Scan this QR code to link a device"]',
    '[data-testid="qrcode"]',
    'div[data-ref]',                           # QR wrapper (older WA)
    '[data-testid="chat-list-search"]',
    'div[title="Search input textbox"]',
    'div[contenteditable="true"][data-tab="3"]',   # search box (newer WA)
]

# Search / new-chat input box
_SELECTORS_SEARCH = [
    '[data-testid="chat-list-search"]',
    'div[title="Search input textbox"]',
    'div[contenteditable="true"][data-tab="3"]',
]

# Individual chat rows in the search results panel
_SELECTORS_CONTACT = [
    '[data-testid="cell-frame-container"]',
    '[data-testid="list-item-title"]',
    'div[role="listitem"]',
]

# Message compose box inside an open chat
_SELECTORS_MSGBOX = [
    '[data-testid="conversation-compose-box-input"]',
    'div[title="Type a message"]',
    'div[contenteditable="true"][data-tab="10"]',
    'footer div[contenteditable="true"]',
]


# ---------------------------------------------------------------------------
# Selector helpers
# ---------------------------------------------------------------------------

def _wait_for_any(page, selectors: list[str], timeout_ms: int):
    """
    Wait for the first matching selector from the list.
    Returns the element handle of the matched selector.
    Raises RuntimeError if none match within timeout_ms.
    """
    combined = ", ".join(selectors)
    try:
        return page.wait_for_selector(combined, timeout=timeout_ms)
    except Exception:
        raise RuntimeError(
            f"None of the expected elements appeared within "
            f"{timeout_ms // 1000}s.\nTried: {combined}"
        )


def _find_first(page, selectors: list[str]):
    """Return the first element that exists right now, or None."""
    for sel in selectors:
        el = page.query_selector(sel)
        if el:
            return el
    return None


# ---------------------------------------------------------------------------
# Logging  (append-only markdown table in /Logs/whatsapp_log.md)
# ---------------------------------------------------------------------------

def _ensure_log() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if not WHATSAPP_LOG.exists():
        WHATSAPP_LOG.write_text(
            "# WhatsApp Send Log\n\n"
            "| Timestamp (UTC) | Contact | Message Preview | Status | Detail |\n"
            "|-----------------|---------|-----------------|--------|--------|\n",
            encoding="utf-8",
        )


def _log_send(contact: str, message: str, status: str, detail: str = "") -> None:
    _ensure_log()
    ts      = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    preview = message[:60] + ("…" if len(message) > 60 else "")
    safe    = lambda s: str(s).replace("|", "\\|").replace("\n", " ").strip()
    row = (
        f"| {safe(ts)} | {safe(contact)} | {safe(preview)} "
        f"| {safe(status)} | {safe(detail)} |\n"
    )
    with WHATSAPP_LOG.open("a", encoding="utf-8") as fh:
        fh.write(row)


def _console(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{ts}] {msg}")


# ---------------------------------------------------------------------------
# Core sender
# ---------------------------------------------------------------------------

def send_whatsapp(contact: str, message: str, headless: bool = False) -> bool:
    """
    Send a WhatsApp message to `contact` via web.whatsapp.com.

    Parameters
    ----------
    contact  : Display name of the contact or group (partial match is fine).
    message  : Text to send.
    headless : Run browser without a visible window (default False).
               Set True only after the session is already authenticated.

    Returns
    -------
    True on success, False on failure.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _console("ERROR: Playwright not installed.")
        _console("Run: pip install playwright && playwright install chromium")
        _log_send(contact, message, "FAILED", "playwright not installed")
        return False

    _console(f"Starting WhatsApp sender — contact={contact!r}")
    SESSION_DIR.mkdir(parents=True, exist_ok=True)

    browser = None
    try:
        with sync_playwright() as pw:
            # Persistent context keeps the login session across runs
            browser = pw.chromium.launch_persistent_context(
                user_data_dir=str(SESSION_DIR),
                headless=headless,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )

            page = browser.pages[0] if browser.pages else browser.new_page()

            # ------------------------------------------------------------
            # 1. Load WhatsApp Web
            # ------------------------------------------------------------
            _console("Loading web.whatsapp.com …")
            page.goto(WHATSAPP_URL, wait_until="domcontentloaded", timeout=PAGE_LOAD_TIMEOUT_MS)

            _console("Waiting for WhatsApp Web to initialise …")
            _wait_for_any(page, _SELECTORS_READY, PAGE_LOAD_TIMEOUT_MS)

            # ------------------------------------------------------------
            # 2. Handle QR login if needed
            # ------------------------------------------------------------
            qr_selectors = [
                'canvas[aria-label="Scan this QR code to link a device"]',
                '[data-testid="qrcode"]',
                'div[data-ref]',
            ]
            qr = _find_first(page, qr_selectors)
            if qr:
                _console("QR code detected — open WhatsApp on your phone:")
                _console("  Phone -> Linked Devices -> Link a Device -> scan the QR")
                _console(f"Waiting up to {QR_WAIT_TIMEOUT_MS // 1000}s for QR scan …")
                try:
                    _wait_for_any(page, _SELECTORS_SEARCH, QR_WAIT_TIMEOUT_MS)
                    _console("Login successful. Session saved to whatsapp_session/.")
                except RuntimeError:
                    raise RuntimeError(
                        f"QR code was not scanned within {QR_WAIT_TIMEOUT_MS // 1000}s. "
                        "Re-run the script to try again."
                    )
            else:
                _console("Session already authenticated.")

            # ------------------------------------------------------------
            # 3. Search for the contact
            # ------------------------------------------------------------
            _console(f"Searching for contact: {contact!r}")
            search_box = _wait_for_any(page, _SELECTORS_SEARCH, SEARCH_TIMEOUT_MS)
            search_box.click()
            page.wait_for_timeout(300)
            page.keyboard.type(contact, delay=60)
            page.wait_for_timeout(1_000)   # let results populate

            # ------------------------------------------------------------
            # 4. Click the first search result
            # ------------------------------------------------------------
            try:
                first_result = _wait_for_any(page, _SELECTORS_CONTACT, CONTACT_TIMEOUT_MS)
            except RuntimeError:
                raise RuntimeError(
                    f"No contact found matching {contact!r}. "
                    "Check the spelling and try again."
                )
            first_result.click()
            _console(f"Opened chat with: {contact!r}")

            # ------------------------------------------------------------
            # 5. Type the message
            # ------------------------------------------------------------
            msg_box = _wait_for_any(page, _SELECTORS_MSGBOX, MESSAGE_BOX_TIMEOUT_MS)
            msg_box.click()
            page.wait_for_timeout(300)
            page.keyboard.type(message, delay=40)
            _console("Message typed.")

            # ------------------------------------------------------------
            # 6. Press Enter to send
            # ------------------------------------------------------------
            page.wait_for_timeout(SEND_DELAY_MS)
            page.keyboard.press("Enter")
            page.wait_for_timeout(1_500)   # brief pause to confirm delivery
            _console("Message sent.")

            _log_send(contact, message, "SUCCESS")

            try:
                browser.close()
            except Exception:
                pass

            return True

    except KeyboardInterrupt:
        _console("Interrupted by user (Ctrl+C).")
        _log_send(contact, message, "ABORTED", "interrupted by user")
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        return False

    except RuntimeError as exc:
        _console(f"ERROR: {exc}")
        _log_send(contact, message, "FAILED", str(exc)[:120])
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        return False

    except Exception as exc:
        _console(f"UNEXPECTED ERROR: {exc}")
        _log_send(contact, message, "FAILED", str(exc)[:120])
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        return False


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send a WhatsApp message via web.whatsapp.com (Playwright).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            '  python whatsapp_sender.py --contact "John Doe" --message "Hello!"\n'
            '  python whatsapp_sender.py --headless --contact "Mom" --message "On my way"\n'
        ),
    )
    parser.add_argument("--contact",  required=True, help="Contact or group name to search.")
    parser.add_argument("--message",  required=True, help="Text message to send.")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser headlessly (only after first QR scan).",
    )
    return parser.parse_args()


def main() -> None:
    try:
        args    = _parse_args()
        success = send_whatsapp(
            contact  = args.contact,
            message  = args.message,
            headless = args.headless,
        )
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        print("\n[ABORTED] Stopped by user.")
        sys.exit(1)


if __name__ == "__main__":
    main()
