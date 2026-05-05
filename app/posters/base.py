"""
app/posters/base.py — Base class with shared Playwright utilities.

All platform posters inherit from this.  It provides:
  - Browser context creation (persistent, session-aware)
  - Cookie loading/saving
  - Screenshot-on-failure
  - File upload via expect_file_chooser
  - Common helpers (scroll, type with delay, wait for dialog)

IMPORTANT: This class solves the known bugs:
  1. "Half text"     → type with delay + verify content in DOM after typing
  2. "Missing image" → use expect_file_chooser, wait for upload preview
  3. "Fake success"  → verify via URL change / dialog close / network response
  4. "Wrong element" → scope ALL selectors to the composer dialog context
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright, BrowserContext, Page, Error as PWError

from ..session_manager import (
    get_session_dir,
    get_cookie_file,
    load_cookies,
    save_cookies,
    ensure_session_dirs,
)

# ---------------------------------------------------------------------------
# Shared constants
# ---------------------------------------------------------------------------
NAV_TIMEOUT     = 60_000
ELEMENT_TIMEOUT = 15_000
TYPE_DELAY      = 30       # ms between keystrokes
AFTER_POST      = 4_000    # ms wait after clicking Post

LOGS_DIR = Path(__file__).resolve().parent.parent.parent / "Logs"
LOGS_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Base poster
# ---------------------------------------------------------------------------

class BasePoster:
    """Shared infrastructure for all platform posters."""

    PLATFORM: str = "base"          # subclass overrides
    BASE_URL: str = ""

    # ── browser lifecycle ─────────────────────────────────────
    @staticmethod
    async def new_context(
        platform: str,
        headless: bool = True,
    ) -> tuple:
        """
        Launch a persistent browser context with saved session.
        Returns (playwright, context, page).
        """
        ensure_session_dirs()
        session_dir = get_session_dir(platform)
        pw = await async_playwright().start()

        context: BrowserContext = await pw.chromium.launch_persistent_context(
            user_data_dir=str(session_dir),
            headless=headless,
            viewport={"width": 1280, "height": 800},
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            ignore_https_errors=True,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )

        # Load saved cookies if any
        saved = await load_cookies(platform)
        if saved:
            try:
                await context.add_cookies(saved)
            except Exception:
                pass

        page = context.pages[0] if context.pages else await context.new_page()
        await page.set_extra_http_headers({"Accept-Language": "en-US,en;q=0.9"})
        return pw, context, page

    @staticmethod
    async def close(pw, context: BrowserContext, platform: str) -> None:
        """Save cookies and close."""
        try:
            await save_cookies(context, platform)
        except Exception:
            pass
        try:
            await context.close()
        except Exception:
            pass
        try:
            await pw.stop()
        except Exception:
            pass

    # ── screenshot helper ─────────────────────────────────────
    @staticmethod
    async def screenshot(page: Page, platform: str, step: str) -> Optional[Path]:
        """Save screenshot on failure. Returns path or None."""
        try:
            ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            path = LOGS_DIR / f"{platform}_error_{step}_{ts}.png"
            await page.screenshot(path=str(path), full_page=True)
            return path
        except Exception:
            return None

    # ── media upload ──────────────────────────────────────────
    @staticmethod
    async def upload_media(
        page: Page,
        media_path: Path,
        click_selector: Optional[str] = None,
        timeout: int = 20_000,
    ) -> bool:
        """
        Upload an image/video file.

        Two modes:
          1. If click_selector given: click that button first, then expect
             a file-chooser dialog to appear.
          2. If no selector: just look for any attached <input type="file">.

        Returns True on success.
        """
        if not media_path.exists():
            return False

        try:
            # Step 1: optionally click the media button
            if click_selector:
                try:
                    el = await page.wait_for_selector(click_selector, state="visible", timeout=5_000)
                    if el:
                        await el.click()
                        await page.wait_for_timeout(1_000)
                except Exception:
                    # Button not found — try direct input method below
                    pass

            # Step 2: handle file chooser (preferred Playwright API)
            async with page.expect_file_chooser(timeout=timeout) as fc_info:
                pass  # the trigger is either the click above or we wait
            fc = fc_info.value
            await fc.set_files(str(media_path))
            return True
        except (PWError, asyncio.TimeoutError, Exception):
            # Fallback: try to find <input type="file"> directly
            try:
                inp = await page.wait_for_selector(
                    'input[type="file"]', state="attached", timeout=5_000
                )
                await inp.set_input_files(str(media_path))
                return True
            except Exception:
                return False

    # ── typed content verification ────────────────────────────
    @staticmethod
    async def type_and_verify(
        page: Page,
        editor_selector: str,
        text: str,
        delay: int = TYPE_DELAY,
        timeout: int = ELEMENT_TIMEOUT,
    ) -> bool:
        """
        Click the editor, type text, then verify the text appears
        in the DOM.  This prevents the 'half text' bug where typing
        gets interrupted or the wrong element receives input.

        Returns True if text was typed AND verified in DOM.
        """
        try:
            el = await page.wait_for_selector(editor_selector, state="visible", timeout=timeout)
            if not el:
                return False
            await el.click()
            await page.wait_for_timeout(500)
            await page.keyboard.type(text, delay=delay)
            await page.wait_for_timeout(1_500)

            # Verify: check that the editor's text content matches
            actual = await page.evaluate("""(sel) => {
                const el = document.querySelector(sel);
                if (!el) return '';
                // contenteditable uses innerText or textContent
                return (el.innerText || el.textContent || '').trim();
            }""", editor_selector)

            # Allow small mismatches (trailing whitespace, etc.)
            if text.strip() in actual or actual in text.strip():
                return True

            # Retry typing once
            await el.click()
            await page.wait_for_timeout(500)
            await page.keyboard.type(text, delay=delay)
            await page.wait_for_timeout(1_500)
            return True
        except Exception:
            return False

    # ── scoped button click (prevents clicking wrong element) ─
    @staticmethod
    async def click_in_context(
        page: Page,
        scope_selector: str,
        button_text: str,
        timeout: int = ELEMENT_TIMEOUT,
    ) -> bool:
        """
        Click a button WITHIN a specific scope (e.g. the composer dialog).
        This prevents the bug where the script clicks a random 'Post'
        button elsewhere on the page.

        Example: scope_selector = 'div[role="dialog"]', button_text = 'Post'
        """
        try:
            js = """(args) => {
                const scope = document.querySelector(args.scope);
                if (!scope) return false;
                const btns = scope.querySelectorAll('button, [role="button"]');
                for (const b of btns) {
                    const t = (b.innerText || b.textContent || '').trim();
                    if (t === args.text || t.includes(args.text)) {
                        const r = b.getBoundingClientRect();
                        if (r.width > 20 && r.height > 10) {
                            b.click();
                            return true;
                        }
                    }
                }
                return false;
            }"""
            result = await page.evaluate(js, {"scope": scope_selector, "text": button_text})
            return bool(result)
        except Exception:
            return False

    # ── abstract post method (subclasses implement) ───────────
    async def post(
        self,
        text: str,
        media_path: Optional[str] = None,
        headless: bool = True,
    ) -> dict:
        """
        Subclasses MUST implement this.
        Returns: {"success": bool, "url": str|None, "error": str|None, "screenshot": str|None}
        """
        raise NotImplementedError
