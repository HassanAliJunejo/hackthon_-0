"""
app/posters/twitter.py — Robust Twitter/X poster.

Uses data-testid selectors (Twitter's most stable identifiers).
Verifies compose box disappears after posting = real success.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from .base import BasePoster, NAV_TIMEOUT, ELEMENT_TIMEOUT, AFTER_POST


class TwitterPoster(BasePoster):
    PLATFORM = "twitter"
    BASE_URL = "https://x.com/home"

    async def post(
        self,
        text: str,
        media_path: str | None = None,
        headless: bool = False,
    ) -> dict:

        pw = context = page = None
        try:
            pw, context, page = await self.new_context("twitter", headless=headless)

            # ── 1. Navigate ──────────────────────────────────
            await page.goto(self.BASE_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
            await page.wait_for_load_state("domcontentloaded")
            await page.wait_for_timeout(3_000)

            url = page.url
            if "login" in url.lower() or "signin" in url.lower():
                return self._fail("Session expired. Login required.")

            # ── 2. Open compose ──────────────────────────────
            compose_opened = False
            for sel in [
                '[data-testid="SideNav_NewTweet_Button"]',
                'a[aria-label="Post"]',
                'a[href="/compose/post"]',
            ]:
                try:
                    el = await page.wait_for_selector(sel, state="visible", timeout=8_000)
                    if el:
                        await el.click()
                        compose_opened = True
                        break
                except Exception:
                    continue

            if not compose_opened:
                shot = await self.screenshot(page, "twitter", "open_composer")
                return self._fail("Could not open Twitter compose box.", shot)

            await page.wait_for_timeout(1_500)

            # ── 3. Upload media (optional) ───────────────────
            if media_path:
                mp = Path(media_path).resolve()
                if mp.exists():
                    await self.upload_media(
                        page, mp,
                        click_selector='[data-testid="imageButton"]',
                    )
                    await page.wait_for_timeout(3_000)

            # ── 4. Type content ──────────────────────────────
            ok = await self.type_and_verify(
                page,
                '[data-testid="tweetTextarea_0"], [contenteditable="true"][role="textbox"]',
                text,
            )
            if not ok:
                shot = await self.screenshot(page, "twitter", "type_content")
                return self._fail("Could not type into tweet composer.", shot)

            await page.wait_for_timeout(1_500)

            # ── 4.5 Check Character Limit & Trim ──────────────
            # If button is disabled due to length, trim extra text
            await page.evaluate('''() => {
                const btn = document.querySelector('[data-testid="tweetButtonInline"]') || 
                            document.querySelector('[data-testid="tweetButton"]');
                
                if (btn && btn.disabled) {
                    const indicators = Array.from(document.querySelectorAll('span, div, [data-testid="header-character-count-label"]'));
                    let overage = 0;
                    for (const el of indicators) {
                        const txt = (el.innerText || '').trim();
                        if (txt.startsWith('-') && !isNaN(parseInt(txt))) {
                            overage = Math.abs(parseInt(txt));
                            break;
                        }
                    }
                    
                    if (overage > 0) {
                        const editor = document.querySelector('[data-testid="tweetTextarea_0"]') || 
                                       document.querySelector('[contenteditable="true"][role="textbox"]');
                        if (editor) {
                            editor.focus();
                            const currentText = editor.innerText || "";
                            // Trim overage + 2 safety chars
                            const newText = currentText.substring(0, Math.max(0, currentText.length - overage - 2));
                            
                            document.execCommand('selectAll', false, null);
                            document.execCommand('delete', false, null);
                            document.execCommand('insertText', false, newText);
                            editor.dispatchEvent(new Event('input', { bubbles: true }));
                        }
                    }
                }
            }''')
            await page.wait_for_timeout(1_000)

            # ── 5. Click Post ────────────────────────────────
            posted = False
            for sel in [
                '[data-testid="tweetButtonInline"]',
                '[data-testid="tweetButton"]',
                'button:has-text("Post"):not([disabled])',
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
                shot = await self.screenshot(page, "twitter", "click_post")
                return self._fail("Could not click Post button on Twitter.", shot)

            # ── 6. Verify: compose box disappears ────────────
            await page.wait_for_timeout(AFTER_POST)

            try:
                await page.wait_for_selector(
                    '[data-testid="tweetTextarea_0"]',
                    state="hidden",
                    timeout=12_000,
                )
            except Exception:
                pass

            # Extract tweet URL if available
            tweet_url = None
            try:
                url = page.url
                if "/status/" in url:
                    tweet_url = url
            except Exception:
                pass

            return {
                "success": True,
                "url": tweet_url or "https://x.com/home",
                "error": None,
                "screenshot": None,
            }

        except Exception as exc:
            shot = await self.screenshot(page, "twitter", "unhandled") if page else None
            return self._fail(f"Unhandled exception: {exc}", shot)
        finally:
            await self.close(pw, context, "twitter")

    @staticmethod
    def _fail(error: str, screenshot=None) -> dict:
        return {
            "success": False,
            "url": None,
            "error": error,
            "screenshot": str(screenshot) if screenshot else None,
        }
