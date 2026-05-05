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
_BASE_DIR       = Path(__file__).resolve().parent
LOGS_DIR        = _BASE_DIR / "Logs"
WHATSAPP_LOG    = LOGS_DIR / "whatsapp_log.md"
SESSION_DIR     = _BASE_DIR / "whatsapp_session"   # persistent Chromium profile
SCREENSHOT_DIR  = _BASE_DIR / "Failed" / "screenshots"

# ---------------------------------------------------------------------------
# Config — tweak timeouts here if on a slow connection
# ---------------------------------------------------------------------------
WHATSAPP_URL           = "https://web.whatsapp.com"
PAGE_LOAD_TIMEOUT_MS   = 300_000   # wait for WA Web to fully load (5 min)
QR_WAIT_TIMEOUT_MS     = 300_000  # wait for QR scan (5 min)
SEARCH_TIMEOUT_MS      = 30_000   # INCREASED: wait for search box
CONTACT_TIMEOUT_MS     = 30_000   # INCREASED: wait for first search result
MESSAGE_BOX_TIMEOUT_MS = 30_000   # INCREASED: wait for chat input box
SEND_DELAY_MS          = 1500      # INCREASED: pause between type() and Enter
TRANSMISSION_DELAY_SEC = 5         # NEW: Hard wait after send

# Modern User Agent to bypass "Update Chrome" block
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"

# ---------------------------------------------------------------------------
# Selectors — WhatsApp Web periodically changes these.
# Each entry is a CSS selector tried in order; first match wins.
# ---------------------------------------------------------------------------

# Shown on initial load: either QR canvas or the side-panel search
_SELECTORS_READY = [
    'input[aria-label="Search or start a new chat"]',
    'canvas[aria-label="Scan this QR code to link a device"]',
    '[data-testid="qrcode"]',
    'div[data-ref]',                           # QR wrapper (older WA)
    '[data-testid="chat-list-search"]',
    'div[title="Search input textbox"]',
    'div[contenteditable="true"][data-tab="3"]',   # search box (newer WA)
    '#side',                                   # Sidebar container
    '#pane-side',                              # Pane for chat list
    '[data-testid="sidebar"]',                 # Modern sidebar
    'header[data-testid="chatlist-header"]',   # Chat list header
]

# Loading screen selectors
_SELECTORS_LOADING = [
    '[data-testid="loading-screen"]',
    '[data-testid="startup-progress"]',
    'text="Loading your chats"',
    'text="Syncing"',
    'progress',
]

# Search / new-chat input box
_SELECTORS_SEARCH = [
    'input[aria-label="Search or start a new chat"]',
    'div[contenteditable="true"][data-tab="3"]',
    'div[contenteditable="true"][aria-label="Search"]',
    'div[contenteditable="true"][aria-label="Search input textbox"]',
    '[data-testid="chat-list-search"]',
    'div[title="Search input textbox"]',
    'div[role="textbox"]',
    'div.selectable-text.copyable-text',
]

# Individual chat rows in the search results panel
_SELECTORS_CONTACT = [
    '[data-testid="cell-frame-container"]',
    '[data-testid="list-item-title"]',
    'div[role="listitem"]',
    '._ak7p',  # Newer internal class for chat items
]

# Message compose box inside an open chat
_SELECTORS_MSGBOX = [
    '[data-testid="conversation-compose-box-input"]',
    'div[title="Type a message"]',
    'div[contenteditable="true"][data-tab="10"]',
    'footer div[contenteditable="true"]',
    '#main footer div[role="textbox"]',
]

# Send button that appears after typing
_SELECTORS_SEND_BUTTON = [
    '[data-testid="send"]',
    'span[data-icon="send"]',
    'span[data-icon="send-light"]',
    'button:has(span[data-icon="send"])',
    'button[aria-label="Send"]',
    'div[aria-label="Send"]',
    '[data-testid="compose-btn-send"]',
    'footer button span[data-icon="send"]',
]

# Sent message bubbles to verify delivery in DOM
_SELECTORS_SENT_MSG = [
    '[data-testid="msg-container"]',
    '.message-out',
    'div.message-out',
    'div[data-testid*="msg-"]',
]

# Status indicators (Clock = pending, Check = sent, Dblcheck = delivered)
_SELECTORS_STATUS_SENT = [
    '[data-icon="msg-check"]',
    '[data-icon="msg-dblcheck"]',
    '[data-testid="msg-check"]',
    '[data-testid="msg-dblcheck"]',
]

_SELECTORS_STATUS_PENDING = [
    '[data-icon="msg-time"]',
    '[data-testid="msg-time"]',
]


# ---------------------------------------------------------------------------
# Selector helpers
# ---------------------------------------------------------------------------

def _screenshot(page, name: str):
    """Save a debug screenshot to Failed/screenshots/."""
    try:
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = SCREENSHOT_DIR / f"whatsapp_{name}_{ts}.png"
        page.screenshot(path=str(path))
        _console(f"Debug screenshot saved to: {path}")
    except Exception as e:
        _console(f"Warning: Could not save screenshot: {e}")

def _wait_for_any(page, selectors: list[str], timeout_ms: int, step_name: str = "element"):
    """
    Wait for the first matching selector from the list.
    Returns the element handle of the matched selector.
    Raises RuntimeError if none match within timeout_ms.
    """
    combined = ", ".join(selectors)
    try:
        # State 'attached' for initial finding, then visible check if possible
        return page.wait_for_selector(combined, timeout=timeout_ms, state="visible")
    except Exception:
        _screenshot(page, f"timeout_{step_name}")
        raise RuntimeError(
            f"None of the expected elements appeared within "
            f"{timeout_ms // 1000}s.\nTried: {combined}"
        )

def _wait_for_ready_robust(page, timeout_ms: int):
    """
    Robustly wait for WA Web to be ready, handling slow loading or 'stuck' states.
    """
    import time
    start_time = time.time()
    reload_attempted = False
    
    while (time.time() - start_time) * 1000 < timeout_ms:
        # 1. Check if ANY ready selector is visible
        for sel in _SELECTORS_READY:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    _console(f"Ready! Found: {sel}")
                    return el
            except:
                continue
        
        # 2. Check if we are on the loading screen
        is_loading = False
        for sel in _SELECTORS_LOADING:
            try:
                el = page.query_selector(sel)
                if el and el.is_visible():
                    is_loading = True
                    break
            except:
                continue
        
        # Check for logout button (authenticated but slow)
        has_logout = False
        try:
            el = page.query_selector('text="Log out"')
            if el and el.is_visible():
                has_logout = True
        except:
            pass

        current_wait = int(time.time() - start_time)
        if current_wait > 0 and current_wait % 15 == 0:
            status = "Loading chats..." if is_loading else ("Authenticated, UI pending..." if has_logout else "Waiting for UI...")
            _console(f"[{current_wait}s] {status}")

        # 3. If stuck for > 90s on loading/logout, try one refresh
        if not reload_attempted and current_wait > 90 and (is_loading or has_logout):
            _console("Stuck on loading for 90s. Attempting page reload...")
            try:
                page.reload(wait_until="domcontentloaded", timeout=60000)
                reload_attempted = True
                _console("Reload complete. Resuming wait...")
                # We don't reset start_time to ensure we don't loop forever
            except Exception as e:
                _console(f"Reload failed: {e}")

        page.wait_for_timeout(2000)

    # If we exit the loop, we timed out
    _screenshot(page, "timeout_initialise")
    raise RuntimeError(
        f"WhatsApp Web failed to initialise within {timeout_ms // 1000}s. "
        "It might be stuck on a loading screen or required a manual refresh."
    )


def _find_first(page, selectors: list[str]):
    """Return the first element that exists right now, or None."""
    for sel in selectors:
        try:
            el = page.query_selector(sel)
            if el and el.is_visible():
                return el
        except:
            continue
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
            # Fixed viewport for consistent UI in headless mode
            browser = pw.chromium.launch_persistent_context(
                user_data_dir=str(SESSION_DIR),
                headless=headless,
                user_agent=USER_AGENT,
                viewport={"width": 1920, "height": 1080},
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )

            page = browser.pages[0] if browser.pages else browser.new_page()

            # ------------------------------------------------------------
            # 1. Load WhatsApp Web
            # ------------------------------------------------------------
            _console("Loading web.whatsapp.com …")
            page.goto(WHATSAPP_URL, wait_until="networkidle", timeout=PAGE_LOAD_TIMEOUT_MS)

            _console("Waiting for WhatsApp Web to initialise …")
            _wait_for_ready_robust(page, PAGE_LOAD_TIMEOUT_MS)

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
            page.wait_for_timeout(500)
            page.keyboard.press("Control+a")
            page.keyboard.press("Backspace")
            page.keyboard.type(contact, delay=70)
            page.wait_for_timeout(2_000)   # let results populate

            # ------------------------------------------------------------
            # 4. Click the first search result
            # ------------------------------------------------------------
            try:
                # Find all results and try to find the one that actually contains the contact name
                results = page.query_selector_all(", ".join(_SELECTORS_CONTACT))
                target_result = None
                for res in results:
                    text = res.inner_text()
                    if contact.lower() in text.lower():
                        target_result = res
                        break
                
                if not target_result and results:
                    target_result = results[0]
                
                if not target_result:
                    raise RuntimeError(f"No contact found matching {contact!r}")
                
                target_result.click()
                page.wait_for_timeout(1_000)
            except Exception as e:
                _console(f"Contact selection error: {e}")
                # Fallback to the old method if the loop fails
                _wait_for_any(page, _SELECTORS_CONTACT, CONTACT_TIMEOUT_MS).click()

            _console(f"Opened chat with: {contact!r}")

            # ------------------------------------------------------------
            # 5. Type and Send with Strict Verification
            # ------------------------------------------------------------
            max_send_attempts = 2
            for attempt in range(max_send_attempts):
                _console(f"Send attempt {attempt + 1} of {max_send_attempts}...")
                
                # Get current message count
                msg_selectors = ", ".join(_SELECTORS_SENT_MSG)
                msg_count_before = page.locator(msg_selectors).count()
                _console(f"Current message count: {msg_count_before}")

                # Focus and Type
                msg_box = _wait_for_any(page, _SELECTORS_MSGBOX, MESSAGE_BOX_TIMEOUT_MS)
                msg_box.click()
                msg_box.focus()
                page.wait_for_timeout(500)
                
                # Clear and Type
                page.keyboard.press("Control+a")
                page.keyboard.press("Backspace")
                page.keyboard.type(message, delay=40)
                page.wait_for_timeout(1_000)
                
                # 6. Perform Send action
                send_btn = _find_first(page, _SELECTORS_SEND_BUTTON)
                if send_btn:
                    _console("Found Send button. Clicking...")
                    send_btn.click()
                else:
                    _console("Send button not found. Using Enter strategy...")
                    page.keyboard.press("Enter")
                
                # 7. Verification Loop (Bubble Count & Status)
                _console("Waiting for bubble count to increment and status to change...")
                confirmed = False
                for wait_sec in range(60):
                    page.wait_for_timeout(1_000)
                    
                    # Target top-level message bubbles precisely
                    msg_bubbles = page.locator(msg_selectors)
                    msg_count_now = msg_bubbles.count()
                    
                    if msg_count_now > msg_count_before:
                        # Focus on the newest message for status verification
                        last_msg = msg_bubbles.last
                        
                        # Check for 'Sent' or 'Delivered' status icons INSIDE the newest bubble
                        has_sent = False
                        for sel in _SELECTORS_STATUS_SENT:
                            if last_msg.locator(sel).count() > 0:
                                has_sent = True
                                break
                                
                        # Check for 'Pending' (clock) icon
                        has_pending = False
                        for sel in _SELECTORS_STATUS_PENDING:
                            if last_msg.locator(sel).count() > 0:
                                has_pending = True
                                break
                        
                        if has_sent:
                            _console(f"SUCCESS: Bubble count {msg_count_now} and 'Sent' status confirmed in newest message!")
                            confirmed = True
                            break
                        elif has_pending:
                            if wait_sec % 5 == 0:
                                _console(f"[{wait_sec}s] Bubble appeared but status is still 'Pending' (Clock icon). Waiting...")
                        else:
                            # If bubble is there but no icon yet, it's often a transition state
                            if wait_sec % 5 == 0:
                                _console(f"[{wait_sec}s] Bubble appeared. Checking for status icon inside newest message...")
                    
                    # If text still in box after 5s, try alternative keys to force send
                    if wait_sec == 5:
                        try:
                            text_still = msg_box.inner_text().strip()
                            if text_still:
                                _console("Text still in box. Trying Enter and Shift+Enter to force send...")
                                msg_box.focus()
                                page.keyboard.press("Enter")
                                page.wait_for_timeout(1000)
                                if msg_box.inner_text().strip():
                                    page.keyboard.press("Shift+Enter")
                        except:
                            pass

                if confirmed:
                    # CRITICAL: Hard delay to ensure network transmission finishes
                    _console("Message verified in UI. Waiting 5s for network buffer flush...")
                    import time
                    time.sleep(5)
                    break
                else:
                    _console(f"Attempt {attempt + 1} failed: Message status never changed to 'Sent' within 60s.")
                    if attempt == max_send_attempts - 1:
                        _screenshot(page, "strict_send_failure")
                        raise RuntimeError("STRICT FAILURE: Message status never confirmed as 'Sent' in chat within 60s.")

            _console("Message process complete.")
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
