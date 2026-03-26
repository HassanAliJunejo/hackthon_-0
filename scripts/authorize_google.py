"""
scripts/authorize_google.py
----------------------------
One-time OAuth2 authorisation for Gmail (readonly).

Run this ONCE before starting gmail_watcher.py:
  python scripts/authorize_google.py

What it does:
  1. Reads credentials.json from the project root
  2. Opens a browser for Google sign-in and consent
  3. Saves the resulting token to token.json in the project root

token.json is reused by gmail_watcher.py on every subsequent run.
Refresh tokens are handled automatically — you should not need to re-run this
unless you revoke access in your Google account settings.

Required package:
  pip install google-auth-oauthlib
"""

from pathlib import Path
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES           = ["https://www.googleapis.com/auth/gmail.readonly"]
_BASE_DIR        = Path(__file__).resolve().parent.parent
CREDENTIALS_PATH = _BASE_DIR / "credentials.json"
TOKEN_PATH       = _BASE_DIR / "token.json"


def main() -> None:
    if not CREDENTIALS_PATH.exists():
        raise FileNotFoundError(
            f"credentials.json not found at {CREDENTIALS_PATH}\n"
            "Download it from Google Cloud Console -> APIs & Services -> Credentials."
        )

    flow  = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), SCOPES)
    creds = flow.run_local_server(port=0)

    TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
    print(f"[OK] token.json saved to {TOKEN_PATH}")
    print("You can now run: python gmail_watcher.py")


if __name__ == "__main__":
    main()
