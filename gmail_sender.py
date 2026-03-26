"""
gmail_sender.py
----------------
Send emails via Gmail API using OAuth2.

Public API:
    send_email(subject, body, recipient) -> bool

Logs every send attempt (success or failure) to /Logs/email_log.md as an
append-only markdown table row.

Authentication:
    Uses token_sender.json (separate from gmail_watcher's readonly token).
    Scope: https://www.googleapis.com/auth/gmail.send

    First run: browser opens for one-time consent -> token_sender.json saved.
    Subsequent runs: token loaded and silently refreshed if expired.

    If token_sender.json is missing or invalid, a new OAuth flow is triggered
    automatically (requires credentials.json in the project root).

Setup:
    pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client
    Place credentials.json (OAuth 2.0 Desktop client) in the project root.
    Run once to authorise: python gmail_sender.py --auth

CLI:
    python gmail_sender.py --to recipient@example.com --subject "Hello" --body "Message body"
"""

import argparse
import base64
import pickle
import sys
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR        = Path(__file__).resolve().parent
LOGS_DIR         = _BASE_DIR / "Logs"
EMAIL_LOG        = LOGS_DIR / "email_log.md"
TOKEN_PATH       = _BASE_DIR / "token_sender.json"   # separate from readonly token
CREDENTIALS_PATH = _BASE_DIR / "credentials.json"

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.send"


# ---------------------------------------------------------------------------
# Logging  (append-only markdown table in /Logs/email_log.md)
# ---------------------------------------------------------------------------

def _ensure_log() -> None:
    """Create the log file with a header row if it does not exist yet."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if not EMAIL_LOG.exists():
        EMAIL_LOG.write_text(
            "# Email Send Log\n\n"
            "| Timestamp (UTC) | Recipient | Subject | Status | Detail |\n"
            "|-----------------|-----------|---------|--------|--------|\n",
            encoding="utf-8",
        )


def _log_send(recipient: str, subject: str, status: str, detail: str = "") -> None:
    """Append one row to /Logs/email_log.md."""
    _ensure_log()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    # Sanitise pipe characters so they don't break the markdown table
    safe = lambda s: str(s).replace("|", "\\|").replace("\n", " ").strip()
    row = (
        f"| {safe(ts)} | {safe(recipient)} | {safe(subject)} "
        f"| {safe(status)} | {safe(detail)} |\n"
    )
    with EMAIL_LOG.open("a", encoding="utf-8") as fh:
        fh.write(row)


def _console(message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{ts}] {message}")


# ---------------------------------------------------------------------------
# OAuth2
# ---------------------------------------------------------------------------

def _save_token(creds: Credentials) -> None:
    TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")


def _get_credentials() -> Credentials:
    """
    Return valid send-scoped OAuth2 credentials.

    Resolution order:
      1. Load token_sender.json if present.
      2. Silently refresh if expired.
      3. Run browser flow if missing or invalid (requires credentials.json).
    """
    creds: Credentials | None = None

    # Step 1 — load persisted token
    if TOKEN_PATH.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), [GMAIL_SCOPE])
        except Exception:
            creds = None

    # Step 2 — silent refresh
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            _save_token(creds)
            _console("OAuth token refreshed and saved.")
        except Exception as exc:
            _console(f"WARNING: Token refresh failed: {exc}. Re-authorising.")
            creds = None

    # Step 3 — first-time / invalid -> OAuth flow
    if not creds or not creds.valid:
        if not CREDENTIALS_PATH.exists():
            raise FileNotFoundError(
                f"credentials.json not found at {CREDENTIALS_PATH}\n"
                "Download it from Google Cloud Console (OAuth 2.0 Desktop client) "
                "and place it in the project root."
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            str(CREDENTIALS_PATH), [GMAIL_SCOPE]
        )
        # Try browser-based flow first; fall back to console (copy-paste) flow
        # if the localhost redirect is blocked (common on Windows).
        try:
            creds = flow.run_local_server(port=0, open_browser=True, timeout_seconds=60)
        except Exception as exc:
            _console(f"Browser flow failed ({exc}). Falling back to console flow.")
            creds = flow.run_console()
        _save_token(creds)
        _console("OAuth consent complete. token_sender.json saved.")

    return creds


def _build_service(creds: Credentials):
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------------------
# Email builder
# ---------------------------------------------------------------------------

def _build_raw_message(subject: str, body: str, recipient: str) -> str:
    """Return a base64url-encoded RFC 2822 message string."""
    msg = MIMEMultipart("alternative")
    msg["To"]      = recipient
    msg["Subject"] = subject
    # Plain text part
    msg.attach(MIMEText(body, "plain", "utf-8"))
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")
    return raw


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def send_email(subject: str, body: str, recipient: str) -> bool:
    """
    Send an email via Gmail API.

    Parameters
    ----------
    subject   : Email subject line.
    body      : Plain-text email body.
    recipient : Recipient email address (e.g. "user@example.com").

    Returns
    -------
    True on success, False on failure.
    Logs every attempt to /Logs/email_log.md.
    """
    _console(f"Sending email to {recipient!r} — subject: {subject!r}")

    try:
        creds   = _get_credentials()
        service = _build_service(creds)
    except FileNotFoundError as exc:
        _console(f"AUTH ERROR: {exc}")
        _log_send(recipient, subject, "FAILED", f"Auth error: {exc}")
        return False
    except Exception as exc:
        _console(f"AUTH ERROR: {exc}")
        _log_send(recipient, subject, "FAILED", f"Auth error: {exc}")
        return False

    raw = _build_raw_message(subject, body, recipient)

    try:
        result = (
            service.users()
            .messages()
            .send(userId="me", body={"raw": raw})
            .execute()
        )
        msg_id = result.get("id", "unknown")
        _console(f"Email sent successfully. Message ID: {msg_id}")
        _log_send(recipient, subject, "SUCCESS", f"message_id={msg_id}")
        return True

    except HttpError as exc:
        status  = exc.resp.status if hasattr(exc, "resp") else "?"
        detail  = str(exc)
        _console(f"Gmail API error HTTP {status}: {detail}")
        _log_send(recipient, subject, "FAILED", f"HTTP {status}: {detail[:120]}")
        return False

    except Exception as exc:
        _console(f"Unexpected error: {exc}")
        _log_send(recipient, subject, "FAILED", str(exc)[:120])
        return False


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send an email via Gmail API.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python gmail_sender.py --auth\n"
            "  python gmail_sender.py --to user@example.com "
            '--subject "Hello" --body "Hi there"\n'
        ),
    )
    parser.add_argument(
        "--auth",
        action="store_true",
        help="Run OAuth2 flow only (no email sent). Use for first-time setup.",
    )
    parser.add_argument("--to",      metavar="EMAIL",   help="Recipient email address.")
    parser.add_argument("--subject", metavar="SUBJECT", help="Email subject.")
    parser.add_argument("--body",    metavar="BODY",    help="Email body (plain text).")
    return parser.parse_args()


def main() -> None:
    args = _parse_args()

    if args.auth:
        print("Running OAuth2 authorisation flow...")
        _get_credentials()
        print("Done. token_sender.json saved.")
        return

    if not args.to or not args.subject or not args.body:
        print("ERROR: --to, --subject, and --body are all required to send an email.")
        print("       Use --auth for first-time setup.")
        sys.exit(1)

    success = send_email(
        subject   = args.subject,
        body      = args.body,
        recipient = args.to,
    )
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
