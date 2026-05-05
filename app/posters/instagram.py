"""
app/posters/instagram.py — Robust Instagram poster.

Instagram web ALWAYS requires media (image/video) for a standard post.
This poster:
  1. Opens instagram.com
  2. Checks login
  3. Clicks "New post"
  4. Uploads media via file chooser
  5. Clicks through Next screens (crop → filter → caption)
  6. Types caption
  7. Clicks Share
  8. Verifies: Share button disappears = real success
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import BasePoster, NAV_TIMEOUT, ELEMENT_TIMEOUT, AFTER_POST


class InstagramPoster(BasePoster):
    PLATFORM = "instagram"
    BASE_URL = "https://www.instagram.com/"

    async def post(
        self,
        text: str,
        media_path: str | None = None,
        headless: bool = False,
    ) -> dict:

        pw = context = page = None
        try:
            pw, context, page = await self.new_context("instagram", headless=headless)

            # ── 0. Guard: Instagram requires media ───────────
            mp = Path(media_path).resolve() if media_path else None
            if not mp or not mp.exists():
                return self._fail(
                    "Instagram requires an image or video. "
                    "Add 'image: path/to/file.jpg' to the frontmatter."
                )

            # ── 1. Navigate ──────────────────────────────────
            await page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
            await page.wait_for_load_state("domcontentloaded")
            await page.wait_for_timeout(4_000)

            url = page.url
            if "login" in url.lower() or "signin" in url.lower():
                return self._fail("Session expired. Run headed first to login.")

            # ── 2. Open composer ─────────────────────────────
            opened = False
            for sel in [
                '[aria-label="New post"]',
                'a[href="/create/style/"]',
                'a[aria-label="Create"]',
            ]:
                try:
                    el = await page.wait_for_selector(sel, state="visible", timeout=8_000)
                    if el:
                        await el.click()
                        opened = True
                        break
                except Exception:
                    continue

            if not opened:
                shot = await self.screenshot(page, "instagram", "open_composer")
                return self._fail("Could not open Instagram composer.", shot)

            await page.wait_for_timeout(2_000)

            # ── 3. Upload media ──────────────────────────────
            # Try robust upload sequence: direct input first, then click known upload triggers
            uploaded = False

            # 3a. Direct input if available
            try:
                inp = await page.query_selector('div[role="dialog"] input[type="file"], form input[type="file"], input[type="file"]')
                if inp:
                    await inp.set_input_files(str(mp))
                    uploaded = True
                    _ = await page.wait_for_timeout(500)
            except Exception:
                uploaded = False

            # 3b. Try known upload triggers via upload_media(click_selector=...)
            if not uploaded:
                upload_triggers = [
                    'button:has-text("Select from computer")',
                    'button:has-text("Add from computer")',
                    'button[aria-label*="Upload" i]',
                    'button:has-text("Photo/Video")',
                    'button:has-text("Gallery")',
                    'div[role="button"] svg[aria-label="Photo/Video"]',
                    'div[role="dialog"] button:has-text("Add")',
                ]
                for trig in upload_triggers:
                    try:
                        uploaded = await self.upload_media(page, mp, click_selector=trig, timeout=20_000)
                        if uploaded:
                            _log(f"[INSTAGRAM] Uploaded via trigger: {trig}")
                            break
                    except Exception:
                        continue

            # 3c. Final fallback: try upload_media without selector (will wait for chooser)
            if not uploaded:
                try:
                    uploaded = await self.upload_media(page, mp, timeout=20_000)
                except Exception:
                    uploaded = False

            if not uploaded:
                shot = await self.screenshot(page, "instagram", "upload_media")
                return self._fail(f"Failed to upload media: {mp.name}", shot)

            await page.wait_for_timeout(3_000)

            # ── 4. Click Next through screens ────────────────
            for i in range(3):
                try:
                    el = await page.wait_for_selector(
                        'button:has-text("Next")', state="visible", timeout=8_000
                    )
                    if el:
                        await el.click()
                        await page.wait_for_timeout(2_500)
                except Exception:
                    break

            await page.wait_for_timeout(1_500)

            # ── 5. Type caption ──────────────────────────────
            caption_done = False
            for sel in [
                'textarea[aria-label="Write a caption..."]',
                'textarea[aria-label*="caption" i]',
                'div[role="dialog"] textarea',
                'textarea',
            ]:
                try:
                    el = await page.wait_for_selector(sel, state="visible", timeout=5_000)
                    if el:
                        await el.click()
                        await page.keyboard.type(text, delay=30)
                        caption_done = True
                        break
                except Exception:
                    continue

            await page.wait_for_timeout(1_000)

            # ── 6. Click Share ───────────────────────────────
            shared = False
            for sel in [
                'button:has-text("Share")',
                'div[role="button"]:has-text("Share")',
            ]:
                try:
                    el = await page.wait_for_selector(sel, state="visible", timeout=10_000)
                    if el:
                        await el.click()
                        shared = True
                        break
                except Exception:
                    continue

            if not shared:
                shot = await self.screenshot(page, "instagram", "click_share")
                return self._fail("Could not click Share button.", shot)

            # ── 7. Verify: Share button gone ─────────────────
            await page.wait_for_timeout(AFTER_POST)

            share_still = await page.query_selector('button:has-text("Share")')
            if share_still:
                # Check for success toast
                try:
                    await page.wait_for_selector(
                        'div[role="status"], div:has-text("shared")',
                        state="visible", timeout=5_000,
                    )
                    return {"success": True, "url": "https://www.instagram.com/", "error": None, "screenshot": None}
                except Exception:
                    shot = await self.screenshot(page, "instagram", "verify")
                    return self._fail("Share button still visible — post may not have completed.", shot)

            return {"success": True, "url": "https://www.instagram.com/", "error": None, "screenshot": None}

        except Exception as exc:
            shot = await self.screenshot(page, "instagram", "unhandled") if page else None
            return self._fail(f"Unhandled exception: {exc}", shot)
        finally:
            await self.close(pw, context, "instagram")

    @staticmethod
    def _fail(error: str, screenshot=None) -> dict:
        return {
            "success": False,
            "url": None,
            "error": error,
            "screenshot": str(screenshot) if screenshot else None,
        }
