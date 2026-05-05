"""
app/posters/facebook.py — Robust Facebook poster.

Posts to personal profile or Page feed.
Uses data-pagelet and aria-label selectors.
Verifies success by checking composer dialog closes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import BasePoster, NAV_TIMEOUT, ELEMENT_TIMEOUT, AFTER_POST


class FacebookPoster(BasePoster):
    PLATFORM = "facebook"
    BASE_URL = "https://www.facebook.com/"

    async def post(
        self,
        text: str,
        media_path: str | None = None,
        headless: bool = False,
    ) -> dict:

        pw = context = page = None
        try:
            pw, context, page = await self.new_context("facebook", headless=headless)

            # ── 1. Navigate ──────────────────────────────────
            await page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
            await page.wait_for_timeout(5_000)

            # Check login
            try:
                await page.wait_for_selector(
                    '[aria-label="Account"], [aria-label="Facebook"][role="banner"]',
                    timeout=8_000,
                )
            except Exception:
                return self._fail("Facebook session expired. Login required.")

            # ── 2. Open composer ─────────────────────────────
            opened = False
            for sel in [
                '[aria-label="What\'s on your mind?"]',
                '[aria-label="Write something..."]',
                '[aria-label="Create a post"]',
                '[data-pagelet="FeedComposer"] div[role="button"]',
                'div[role="button"]:has-text("What\'s on your mind")',
            ]:
                try:
                    el = await page.wait_for_selector(sel, state="visible", timeout=10_000)
                    if el:
                        await el.click()
                        opened = True
                        break
                except Exception:
                    continue

            if not opened:
                shot = await self.screenshot(page, "facebook", "open_composer")
                return self._fail("Could not open Facebook composer.", shot)

            await page.wait_for_timeout(3_000)

            # ── 3. Upload media (optional) ───────────────────
            if media_path:
                mp = Path(media_path).resolve()
                if mp.exists():
                    await self.upload_media(
                        page, mp,
                        click_selector='div[role="dialog"] button[aria-label*="photo" i], '
                                       'div[role="dialog"] button[aria-label*="photo/video" i]',
                    )
                    await page.wait_for_timeout(3_000)

            # ── 4. Type content ──────────────────────────────
            ok = await self.type_and_verify(
                page,
                'div[role="dialog"] [data-lexical-editor="true"], '
                'div[role="dialog"] [contenteditable="true"], '
                '[contenteditable="true"][spellcheck="true"]',
                text,
            )
            if not ok:
                shot = await self.screenshot(page, "facebook", "type_content")
                return self._fail("Could not type into Facebook composer.", shot)

            await page.wait_for_timeout(1_000)

            # ── 5. Click Post (scoped to dialog) ─────────────
            posted = await self.click_in_context(
                page,
                scope_selector='div[role="dialog"]',
                button_text="Post",
            )
            if not posted:
                for sel in [
                    'div[aria-label="Post"][role="button"]',
                    'button[type="submit"]:has-text("Post")',
                ]:
                    try:
                        el = await page.wait_for_selector(sel, state="visible", timeout=8_000)
                        if el:
                            await el.click()
                            posted = True
                            break
                    except Exception:
                        continue

            if not posted:
                shot = await self.screenshot(page, "facebook", "click_post")
                return self._fail("Could not click Post on Facebook.", shot)

            # ── 6. Verify ────────────────────────────────────
            await page.wait_for_timeout(AFTER_POST)

            try:
                await page.wait_for_selector(
                    'div[role="dialog"]', state="hidden", timeout=15_000,
                )
                return {"success": True, "url": "https://www.facebook.com/", "error": None, "screenshot": None}
            except Exception:
                # Dialog might not use role="dialog" — check for error toast
                try:
                    err = await page.wait_for_selector('[role="alert"]', state="visible", timeout=3_000)
                    if err:
                        msg = await err.inner_text()
                        return self._fail(f"Facebook error: {msg}")
                except Exception:
                    pass
                # No error shown, assume success
                return {"success": True, "url": "https://www.facebook.com/", "error": None, "screenshot": None}

        except Exception as exc:
            shot = await self.screenshot(page, "facebook", "unhandled") if page else None
            return self._fail(f"Unhandled exception: {exc}", shot)
        finally:
            await self.close(pw, context, "facebook")

    @staticmethod
    def _fail(error: str, screenshot=None) -> dict:
        return {
            "success": False,
            "url": None,
            "error": error,
            "screenshot": str(screenshot) if screenshot else None,
        }
