"""
gmail_watcher.py
-----------------
Monitors Gmail inbox for unread emails every N seconds.

For each new unread email found:
  - Creates a structured .md file in /Needs_Action
  - Includes: sender, subject, snippet, timestamp

Does NOT reply, mark as read, delete, or modify Gmail in any way.
Does NOT process the same email twice (state tracked in Logs/gmail_seen.json).

Authentication:
  OAuth2 via token.pickle (persisted) + credentials.json (first-time only)
  First run: browser opens for one-time consent -> token.pickle saved.
  Subsequent runs: token.pickle loaded; silently refreshed if expired.
  Scope required: https://www.googleapis.com/auth/gmail.readonly

Run:
  pip install google-auth google-auth-oauthlib google-auth-httplib2 google-api-python-client
  python gmail_watcher.py
"""

import json
import pickle
import re
import sys
import time
from datetime import datetime, timezone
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
NEEDS_ACTION     = _BASE_DIR / "Needs_Action"
LOGS_DIR         = _BASE_DIR / "Logs"
TOKEN_PATH       = _BASE_DIR / "token.pickle"          # persistent OAuth token
CREDENTIALS_PATH = _BASE_DIR / "credentials.json"      # downloaded from GCP
SEEN_STATE_PATH  = LOGS_DIR  / "gmail_seen.json"
LOG_PATH         = LOGS_DIR  / "gmail_watcher.log"

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
POLL_INTERVAL_SECONDS = 120           # change to any value; 120 = 2 minutes
GMAIL_SCOPE           = "https://www.googleapis.com/auth/gmail.readonly"
MAX_RESULTS           = 20            # emails fetched per poll cycle


# ---------------------------------------------------------------------------
# Logging  (append-only, timestamped)
# ---------------------------------------------------------------------------

def _log(message: str) -> None:
    ts   = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{ts}] {message}"
    print(line)
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


# ---------------------------------------------------------------------------
# Seen-state helpers  (persistent dedup across restarts)
# ---------------------------------------------------------------------------

def _load_seen() -> set[str]:
    if not SEEN_STATE_PATH.exists():
        return set()
    try:
        data = json.loads(SEEN_STATE_PATH.read_text(encoding="utf-8"))
        return set(data.get("seen_ids", []))
    except (json.JSONDecodeError, KeyError):
        return set()


def _save_seen(seen: set[str]) -> None:
    SEEN_STATE_PATH.write_text(
        json.dumps({"seen_ids": sorted(seen)}, indent=2),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# OAuth2 — authenticate ONCE, persist in token.pickle
# ---------------------------------------------------------------------------

def _save_token(creds: Credentials) -> None:
    """Persist credentials to token.pickle."""
    with TOKEN_PATH.open("wb") as fh:
        pickle.dump(creds, fh)


def _get_credentials() -> Credentials:
    """
    Return valid OAuth2 credentials.

    Resolution order (called ONCE at startup):
      1. Load token.pickle if it exists.
      2. If expired + refresh_token present  -> silently refresh, re-save.
      3. If missing / invalid               -> run InstalledAppFlow (browser),
                                              save fresh token.pickle.

    Never called inside the polling loop.
    """
    creds: Credentials | None = None

    # Step 1 — load persisted token
    if TOKEN_PATH.exists():
        try:
            with TOKEN_PATH.open("rb") as fh:
                creds = pickle.load(fh)
        except Exception:                          # corrupt pickle -> re-auth
            creds = None

    # Step 2 — refresh silently if expired
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _save_token(creds)
        # NOTE: single "refreshed at startup" log — never repeated in loop
        _log("OAuth token refreshed at startup and saved to token.pickle.")

    # Step 3 — first-time / invalid -> browser OAuth flow
    if not creds or not creds.valid:
        if not CREDENTIALS_PATH.exists():
            raise FileNotFoundError(
                f"credentials.json not found at {CREDENTIALS_PATH}\n"
                "Download it from Google Cloud Console (OAuth 2.0 client) "
                "and place it in the project root."
            )
        flow  = InstalledAppFlow.from_client_secrets_file(
            str(CREDENTIALS_PATH), [GMAIL_SCOPE]
        )
        creds = flow.run_local_server(port=0)
        _save_token(creds)
        _log("First-time OAuth consent complete. token.pickle saved.")

    return creds


def _build_service(creds: Credentials):
    """Build and return a Gmail API service from the given credentials."""
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


# ---------------------------------------------------------------------------
# Proactive token refresh  (called before each poll — SILENT on no-op)
# ---------------------------------------------------------------------------

def _refresh_if_needed(creds: Credentials):
    """
    If the access token is expired, refresh silently and rebuild the service.
    Returns the (possibly updated) credentials.
    No log output when token is still valid (avoids console noise).
    """
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
        _save_token(creds)
    return creds


# ---------------------------------------------------------------------------
# Email parsers
# ---------------------------------------------------------------------------

def _get_header(headers: list[dict], name: str) -> str:
    name_lower = name.lower()
    for h in headers:
        if h.get("name", "").lower() == name_lower:
            return h.get("value", "").strip()
    return ""


def _parse_timestamp(date_header: str) -> tuple[str, str]:
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(date_header).astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    except Exception:
        now = datetime.now(timezone.utc)
        return now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.strftime("%Y-%m-%d %H:%M:%S UTC")


def _slugify(text: str, max_len: int = 40) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug[:max_len]


# ---------------------------------------------------------------------------
# Needs_Action writer
# ---------------------------------------------------------------------------

def _write_needs_action(msg_id: str, sender: str, subject: str,
                         snippet: str, iso_ts: str, human_ts: str) -> Path:
    slug      = _slugify(subject or "no_subject")
    short_id  = msg_id[:8]
    filename  = f"email_{short_id}_{slug}.md"
    dest_path = NEEDS_ACTION / filename

    counter = 1
    while dest_path.exists():
        filename  = f"email_{short_id}_{slug}_{counter}.md"
        dest_path = NEEDS_ACTION / filename
        counter  += 1

    clean_snippet = re.sub(r"\s+", " ", snippet).strip()

    content = (
        f"---\n"
        f"source: gmail\n"
        f"message_id: {msg_id}\n"
        f"received: {iso_ts}\n"
        f"requires_approval: false\n"
        f"---\n"
        f"\n"
        f"# New Email — {subject or '(no subject)'}\n"
        f"\n"
        f"| Field        | Value |\n"
        f"|--------------|-------|\n"
        f"| **From**     | {sender} |\n"
        f"| **Subject**  | {subject or '(no subject)'} |\n"
        f"| **Received** | {human_ts} |\n"
        f"\n"
        f"## Snippet\n"
        f"\n"
        f"{clean_snippet}\n"
        f"\n"
        f"## Actions\n"
        f"\n"
        f"- [ ] Read full email\n"
        f"- [ ] Decide response or action\n"
        f"- [ ] Draft reply via skills/reasoning_loop.py if needed\n"
        f"- [ ] Mark complete\n"
    )

    dest_path.write_text(content, encoding="utf-8")
    return dest_path


# ---------------------------------------------------------------------------
# Poll cycle  — NO authentication logic here
# ---------------------------------------------------------------------------

def _poll(service, seen: set[str]) -> tuple[int, set[str]]:
    """
    Fetch unread inbox messages; write new ones to /Needs_Action.
    Returns (count_of_new_emails, updated_seen_set).

    On 401 the caller is responsible for rebuilding the service and retrying.
    """
    new_count = 0

    try:
        response = (
            service.users()
            .messages()
            .list(userId="me", q="is:unread in:inbox", maxResults=MAX_RESULTS)
            .execute()
        )
    except HttpError as exc:
        raise  # propagate so main loop can handle 401 vs other errors

    messages = response.get("messages", [])
    if not messages:
        _log("Poll: no new unread messages.")
        return 0, seen

    for msg_ref in messages:
        msg_id = msg_ref["id"]

        if msg_id in seen:
            continue

        try:
            msg = (
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=msg_id,
                    format="metadata",
                    metadataHeaders=["From", "Subject", "Date"],
                )
                .execute()
            )
        except HttpError as exc:
            _log(f"ERROR: Could not fetch message {msg_id}: {exc}")
            continue

        headers            = msg.get("payload", {}).get("headers", [])
        sender             = _get_header(headers, "From")
        subject            = _get_header(headers, "Subject")
        date_hdr           = _get_header(headers, "Date")
        snippet            = msg.get("snippet", "")
        iso_ts, human_ts   = _parse_timestamp(date_hdr)

        try:
            dest = _write_needs_action(
                msg_id=msg_id,
                sender=sender,
                subject=subject,
                snippet=snippet,
                iso_ts=iso_ts,
                human_ts=human_ts,
            )
            _log(f"NEW EMAIL: '{subject}' from {sender} -> Needs_Action/{dest.name}")
            seen.add(msg_id)
            new_count += 1
        except Exception as exc:
            _log(f"ERROR: Failed to write Needs_Action file for {msg_id}: {exc}")

    return new_count, seen


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main() -> None:
    for d in (NEEDS_ACTION, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    print("=" * 58)
    print("  Gmail Watcher  —  Personal AI Employee (Silver Tier)")
    print("=" * 58)
    print(f"  Output   : {NEEDS_ACTION}")
    print(f"  Interval : every {POLL_INTERVAL_SECONDS} s ({POLL_INTERVAL_SECONDS // 60} min)")
    print(f"  Token    : {TOKEN_PATH}")
    print(f"  State    : {SEEN_STATE_PATH}")
    print("  Press Ctrl+C to stop.\n")

    # ------------------------------------------------------------------ #
    # Authenticate ONCE at startup — never again inside the polling loop  #
    # ------------------------------------------------------------------ #
    try:
        creds   = _get_credentials()
        service = _build_service(creds)
        _log("Gmail API authenticated successfully.")
    except FileNotFoundError as exc:
        print(f"\n[AUTH ERROR] {exc}")
        sys.exit(1)
    except Exception as exc:
        print(f"\n[AUTH ERROR] Unexpected error during authentication: {exc}")
        sys.exit(1)

    seen = _load_seen()
    _log(f"Loaded {len(seen)} previously seen message ID(s).")

    cycle = 0
    while True:
        cycle += 1
        _log(f"--- Poll cycle #{cycle} ---")

        # Proactively refresh token before polling (silent if still valid)
        try:
            creds = _refresh_if_needed(creds)
        except Exception as exc:
            _log(f"WARNING: Token refresh failed ({exc}); continuing with existing token.")

        try:
            new_count, seen = _poll(service, seen)
            _save_seen(seen)
            _log(f"Cycle #{cycle} done: {new_count} new email(s) written.")

        except HttpError as exc:
            status = exc.resp.status if hasattr(exc, "resp") else 0

            if status == 401:
                # Access token expired mid-session — refresh and rebuild once
                _log("WARNING: 401 Unauthorised from Gmail API — refreshing token.")
                try:
                    creds.refresh(Request())
                    _save_token(creds)
                    service = _build_service(creds)
                    _log("Token refreshed mid-session. Retrying poll...")
                    new_count, seen = _poll(service, seen)
                    _save_seen(seen)
                    _log(f"Cycle #{cycle} done (after refresh): {new_count} new email(s).")
                except Exception as refresh_exc:
                    _log(f"ERROR: Could not recover from 401: {refresh_exc}")

            else:
                _log(f"ERROR in poll cycle #{cycle}: HTTP {status} — {exc}")

        except Exception as exc:
            _log(f"ERROR in poll cycle #{cycle}: {exc}")

        try:
            time.sleep(POLL_INTERVAL_SECONDS)
        except KeyboardInterrupt:
            break

    _log("Gmail watcher stopped by user.")
    print("\n[EXIT] Watcher stopped cleanly.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[EXIT] Interrupted.")
