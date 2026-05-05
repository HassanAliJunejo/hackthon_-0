"""
app/session_manager.py — Persistent browser session manager.

Each platform has its own user-data-dir so Playwright reuses cookies,
localStorage, and IndexedDB between runs.  No need to re-login unless
the session expires (rare — usually 30-90 days).

Directories created automatically under app/sessions/.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

_SESSIONS_DIR = Path(__file__).resolve().parent / "sessions"

PLATFORM_SESSION_DIRS: dict[str, Path] = {
    "linkedin":  _SESSIONS_DIR / "linkedin",
    "twitter":   _SESSIONS_DIR / "twitter",
    "instagram": _SESSIONS_DIR / "instagram",
    "facebook":  _SESSIONS_DIR / "facebook",
}

COOKIE_FILES: dict[str, Path] = {
    "linkedin":  _SESSIONS_DIR / "cookies_linkedin.json",
    "twitter":   _SESSIONS_DIR / "cookies_twitter.json",
    "instagram": _SESSIONS_DIR / "cookies_instagram.json",
    "facebook":  _SESSIONS_DIR / "cookies_facebook.json",
}


def ensure_session_dirs() -> None:
    """Create all platform session directories."""
    for d in PLATFORM_SESSION_DIRS.values():
        d.mkdir(parents=True, exist_ok=True)
    _SESSIONS_DIR.mkdir(parents=True, exist_ok=True)


def get_session_dir(platform: str) -> Path:
    return PLATFORM_SESSION_DIRS.get(platform, _SESSIONS_DIR / platform)


def get_cookie_file(platform: str) -> Path:
    return COOKIE_FILES.get(platform, _SESSIONS_DIR / f"cookies_{platform}.json")


async def save_cookies(context, platform: str) -> None:
    """Persist cookies from a Playwright context to JSON."""
    cookie_file = get_cookie_file(platform)
    try:
        cookies = await context.cookies()
        with open(cookie_file, "w", encoding="utf-8") as f:
            json.dump(cookies, f, indent=2)
    except Exception:
        pass


async def load_cookies(platform: str) -> list[dict]:
    """Load saved cookies for a platform."""
    cookie_file = get_cookie_file(platform)
    if cookie_file.exists():
        try:
            with open(cookie_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def session_status(platform: str) -> str:
    """
    Quick check: does a session dir have meaningful data?
    Returns 'saved' if dir exists and has >0 files, else 'not_configured'.
    """
    d = get_session_dir(platform)
    if d.exists() and len(list(d.iterdir())) > 0:
        return "saved"
    return "not_configured"
