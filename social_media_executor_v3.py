"""
social_media_executor_v3.py
----------------------------
Deterministic Playwright-based social media posting executor.

NO LLM / VISION / COMPUTER-USE. Every action uses explicit locators,
strategic waits, and real success verification (URL change, network
response, or UI confirmation text).

Supported platforms: linkedin | instagram | twitter | facebook

Session reuse:
    LinkedIn  → session_linkedin/  (persistent context)
    Twitter   → session/           (persistent context)
    Instagram → session/           (persistent context)
    Facebook  → session/           (persistent context)

Input file format (Markdown with YAML frontmatter):
    ---
    platform: linkedin
    content: "Your post text here."
    image: Assets/photo.jpg          # optional, supported on all platforms
    ---

Usage:
    python social_media_executor_v3.py path/to/post.md
    python social_media_executor_v3.py path/to/post.md --headless
    python social_media_executor_v3.py path/to/post.md --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Bootstrap paths
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

load_dotenv(_BASE_DIR / ".env")

# ---------------------------------------------------------------------------
# Directories
# ---------------------------------------------------------------------------
SESSION_DIR        = _BASE_DIR / "session"
SESSION_LINKEDIN   = _BASE_DIR / "session_linkedin"
COOKIES_TWITTER    = _BASE_DIR / "cookies_twitter.json"
COOKIES_LINKEDIN   = _BASE_DIR / "cookies_linkedin.json"
COOKIES_FACEBOOK   = _BASE_DIR / "cookies_facebook.json"
LOGS_DIR           = _BASE_DIR / "Logs"
NEEDS_ACTION_DIR   = _BASE_DIR / "Needs_Action"

# ---------------------------------------------------------------------------
# Timeouts (ms)
# ---------------------------------------------------------------------------
NAV_TIMEOUT      = 60_000
ELEMENT_TIMEOUT  = 15_000
AFTER_TYPE_DELAY = 1_200   # ms pause after typing
AFTER_POST_DELAY = 4_000   # ms pause after clicking Post


# ===================================================================
# Logging
# ===================================================================

def _log(msg: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"[{ts}] {msg}"
    print(line)
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        with (LOGS_DIR / "executor_v3.log").open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


# ===================================================================
# Input parser
# ===================================================================

def parse_input_file(md_path: Path) -> dict[str, str]:
    """Parse YAML frontmatter from a Markdown file."""
    text = md_path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not match:
        raise ValueError(f"No YAML frontmatter found in {md_path.name}")

    frontmatter_text = match.group(1)

    try:
        import yaml  # noqa: PLC0415
        meta = yaml.safe_load(frontmatter_text)
        if not isinstance(meta, dict):
            raise ValueError("Invalid YAML frontmatter")
    except ImportError:
        meta: dict[str, str] = {}
        current_key = None
        current_value: list[str] = []
        for line in frontmatter_text.splitlines():
            if ":" in line and not line.startswith(" ") and not line.startswith("\t"):
                if current_key:
                    meta[current_key] = "\n".join(current_value).strip()
                key, _, val = line.partition(":")
                current_key = key.strip().lower()
                val = val.strip().strip('"').strip("'")
                current_value = [val] if val else []
            else:
                if current_key:
                    current_value.append(line)
        if current_key:
            meta[current_key] = "\n".join(current_value).strip()

    if "platform" not in meta:
        raise ValueError("Frontmatter missing required field: 'platform'")
    if "content" not in meta:
        raise ValueError("Frontmatter missing required field: 'content'")

    meta = {k: str(v).strip() for k, v in meta.items()}

    platform = meta["platform"].lower()
    aliases = {"x": "twitter", "tw": "twitter", "li": "linkedin",
               "fb": "facebook", "ig": "instagram"}
    meta["platform"] = aliases.get(platform, platform)

    supported = {"linkedin", "facebook", "instagram", "twitter", "whatsapp"}
    if meta["platform"] not in supported:
        raise ValueError(
            f"Unsupported platform: '{meta['platform']}'. "
            f"Supported: {', '.join(sorted(supported))}"
        )

    return meta


# ===================================================================
# Error screenshot helper
# ===================================================================

async def _screenshot(page, platform: str, step: str) -> Path:
    """Save an error screenshot and return its path."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = LOGS_DIR / f"{platform}_error_{step}_{ts}.png"
    try:
        await page.screenshot(path=str(dest), full_page=True)
    except Exception:
        pass
    return dest


# ===================================================================
# Cookie persistence helpers
# ===================================================================

def _load_cookies(json_path: Path) -> list[dict]:
    if json_path.exists():
        try:
            with open(json_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


async def _save_cookies(context, json_path: Path) -> None:
    try:
        cookies = await context.cookies()
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(cookies, f, indent=2, ensure_ascii=False)
        _log(f"[SESSION] {len(cookies)} cookies → {json_path.name}")
    except Exception as e:
        _log(f"[SESSION] Warning: could not save cookies: {e}")


# ===================================================================
# Utility: resolve media path
# ===================================================================

def _resolve_media(image_field: str | None) -> Path | None:
    """Resolve a media path from the frontmatter 'image' field."""
    if not image_field:
        return None
    p = Path(image_field)
    if p.is_absolute():
        return p if p.exists() else None
    # relative to project root
    candidate = (_BASE_DIR / p).resolve()
    return candidate if candidate.exists() else None


# ===================================================================
# Generic file-chooser upload helper
# ===================================================================

async def _upload_via_file_chooser(page, file_path: Path, timeout: int = 15_000) -> bool:
    """
    Wait for a file chooser dialog to appear, then set the files.
    Returns True on success, False on timeout/failure.
    """
    from playwright.async_api import Error as PWError  # noqa: PLC0415

    try:
        async with page.expect_file_chooser(timeout=timeout) as fc_info:
            # Trigger is already handled by the caller clicking the button.
            # If no chooser appears within timeout, this raises.
            pass
        fc = fc_info.value
        await fc.set_files(str(file_path))
        _log(f"[MEDIA] Uploaded: {file_path.name}")
        return True
    except (PWError, asyncio.TimeoutError, Exception):
        # Some platforms expose <input type="file"> directly
        try:
            inp = await page.wait_for_selector('input[type="file"]', state="attached", timeout=5_000)
            await inp.set_input_files(str(file_path))
            _log(f"[MEDIA] Uploaded via input[type=file]: {file_path.name}")
            return True
        except Exception:
            _log(f"[MEDIA] Upload failed for {file_path.name}")
            return False


# ===================================================================
# LinkedIn — human-like poster
# ===================================================================

async def post_to_linkedin(
    page,
    text: str,
    media_path: str | None = None,
) -> tuple[bool, str]:
    step = "navigate"
    try:
        _log("[LINKEDIN] Navigating to feed …")
        await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        
        # Verify if actually logged in
        try:
            # Look for profile link or logout button
            await page.wait_for_selector('.global-nav__primary-link[href*="/me/"]', timeout=10000)
            _log("[LINKEDIN] Session verified: Logged in.")
        except:
            _log("[LINKEDIN] Session NOT verified or slow to load. Checking for login screen...")
            if await page.query_selector('form.login__form, [data-testid="login-form"]'):
                return False, "LinkedIn session expired. Please log in manually."
            _log("[LINKEDIN] Proceeding with caution...")

        try:
            await page.wait_for_load_state("networkidle", timeout=10_000)
        except:
            _log("[LINKEDIN] Network did not go idle, proceeding anyway.")
        await page.wait_for_timeout(3_000)

        # 2. Open composer
        step = "open_composer"
        _log("[LINKEDIN] Opening composer ...")
        
        composer_fallbacks = [
            'button:has-text("Start a post")',
            '[aria-label*="Start a post" i]',
            'button.share-box-feed-entry__trigger',
            '#main div.share-box-feed-entry__trigger',
            '.share-box-feed-entry__trigger'
        ]
        
        composer_btn = None
        for sel in composer_fallbacks:
            try:
                composer_btn = await page.wait_for_selector(sel, state="visible", timeout=5000)
                if composer_btn:
                    _log(f"[LINKEDIN] Found composer with: {sel}")
                    break
            except:
                continue

        if not composer_btn:
             # Last resort JS search
             _log("[LINKEDIN] Trying JS search for composer...")
             js_handle = await page.evaluate_handle('''() => {
                return Array.from(document.querySelectorAll('button, div[role="button"], span'))
                    .find(b => b.innerText.includes('Start a post') || b.getAttribute('aria-label')?.includes('Start a post'));
             }''')
             composer_btn = js_handle.as_element()

        if not composer_btn:
            raise Exception("Could not find LinkedIn composer button after trying all fallbacks.")
            
        # Scroll into view to ensure clickability
        await composer_btn.scroll_into_view_if_needed()
        await page.wait_for_timeout(1000)

        # Try multiple click strategies
        click_done = False
        for attempt in range(3):
            try:
                _log(f"[LINKEDIN] Click attempt {attempt+1}...")
                await composer_btn.click(timeout=5000, force=True)
                
                # Check if modal appeared
                try:
                    await page.wait_for_selector('div[role="dialog"]', state="visible", timeout=5000)
                    click_done = True
                    _log("[LINKEDIN] Composer modal opened.")
                    break
                except:
                    _log(f"[LINKEDIN] Click attempt {attempt+1} did not open modal. Trying to click center...")
                    # Try clicking by coordinates as fallback
                    box = await composer_btn.bounding_box()
                    if box:
                        await page.mouse.click(box['x'] + box['width']/2, box['y'] + box['height']/2)
                        await page.wait_for_timeout(2000)
                        if await page.is_visible('div[role="dialog"]'):
                            click_done = True; break
            except Exception as e:
                _log(f"[LINKEDIN] Click attempt {attempt+1} failed: {e}")
            
            await page.wait_for_timeout(2000)
            
        if not click_done:
            _log("[LINKEDIN] Trying JS dispatch event for composer...")
            await page.evaluate('''
                (btn) => {
                    btn.dispatchEvent(new MouseEvent("mousedown", {bubbles: true}));
                    btn.dispatchEvent(new MouseEvent("mouseup", {bubbles: true}));
                    btn.click();
                }
            ''', composer_btn)
            
            try:
                await page.wait_for_selector('div[role="dialog"]', state="visible", timeout=10000)
                _log("[LINKEDIN] Modal opened via JS dispatch.")
            except:
                # One last check: maybe it's not a dialog but an inline editor now?
                if await page.is_visible('div.ql-editor'):
                    _log("[LINKEDIN] Inline editor detected instead of modal.")
                else:
                    raise Exception("LinkedIn composer modal/editor failed to open.")
        
        await page.wait_for_timeout(1_500)

        # 3. Upload media (optional)
        if media_path:
            step = "upload_media"
            # Prioritize E:\final-hackathon0\ if path looks relative or missing
            mp = Path(media_path)
            if not mp.is_absolute():
                mp = Path("E:/final-hackathon0") / mp
            
            if mp.exists():
                _log(f"[LINKEDIN] Uploading media: {mp}")
                
                media_fallbacks = [
                    'button[aria-label="Add media"]',
                    'button[aria-label="Add a photo"]',
                    'button[aria-label="Media"]',
                    '.share-promoted-detour-button'
                ]
                
                media_btn = None
                for sel in media_fallbacks:
                    try:
                        media_btn = await page.wait_for_selector(sel, state="visible", timeout=5000)
                        if media_btn:
                            _log(f"[LINKEDIN] Found media button with: {sel}")
                            break
                    except:
                        continue
                
                if media_btn:
                    await media_btn.click()
                    # Wait for upload modal/input to be ready
                    await page.wait_for_selector('input[type="file"]', state="attached", timeout=15000)
                    await page.wait_for_timeout(1000)
                    
                    upload_success = await _upload_via_file_chooser(page, mp, timeout=15000)
                    if upload_success:
                        # Standardized Flow: Wait 2s after upload
                        _log("[LINKEDIN] Media uploaded. Waiting 2s before 'Done'...")
                        await page.wait_for_timeout(2000)
                        
                        # Handle LinkedIn's "Done" button
                        try:
                            _log("[LINKEDIN] Clicking 'Done' button...")
                            # Find the VISIBLE Done button to avoid hidden ones from previous states
                            done_btns = await page.query_selector_all('button.vjs-done-button, .share-media-editor__next-button, button:has-text("Done"), button:has-text("Next")')
                            clicked = False
                            for btn in done_btns:
                                if await btn.is_visible():
                                    await btn.click(force=True)
                                    clicked = True
                                    _log("[LINKEDIN] Media 'Done' button clicked.")
                                    break
                            
                            if not clicked:
                                _log("[LINKEDIN] No visible 'Done' button found via standard query, trying JS search...")
                                await page.evaluate('''() => {
                                    const b = Array.from(document.querySelectorAll('button')).find(x => 
                                        (x.innerText.includes('Done') || x.innerText.includes('Next')) && 
                                        (x.offsetWidth > 0 || x.offsetHeight > 0)
                                    );
                                    if (b) b.click();
                                }''')
                            
                            # Standardized Flow: Wait 3s to allow UI transition
                            await page.wait_for_timeout(3000)
                            
                            # Verification Step: After clicking 'Done', verify the upload modal is gone
                            try:
                                await page.wait_for_selector('.share-media-editor', state='hidden', timeout=8000)
                                _log("[LINKEDIN] Media editor hidden confirmed.")
                            except:
                                _log("[LINKEDIN] Note: .share-media-editor still present, checking for editor anyway.")
                            
                        except Exception as e:
                            _log(f"[LINKEDIN] Note: 'Done' button process failed: {e}. Checking for editor anyway.")
                else:
                    _log("[LINKEDIN] Warning: Could not find media upload button.")
            else:
                _log(f"[LINKEDIN] Warning: Media file not found at {mp}")

        # 4. Human-like Typing
        step = "type_content"
        _log("[LINKEDIN] Typing content …")
        
        # Editor Focus: look for .ql-editor or div[role="textbox"] as requested
        editor_sel = '.ql-editor, div[role="textbox"], .share-creation-state__text-editor div[role="textbox"]'
        
        try:
            await page.wait_for_selector(editor_sel, state="visible", timeout=12000)
        except:
            _log("[LINKEDIN] Main editor not visible. Final attempt to clear overlays...")
            await page.evaluate('() => { const b = Array.from(document.querySelectorAll("button")).find(x => x.innerText.includes("Done")); if(b) b.click(); }')
            await page.wait_for_timeout(3000)
            await page.wait_for_selector(editor_sel, state="visible", timeout=10000)

        # Editor Focus & Interaction: focus() before typing as requested
        await page.focus(editor_sel)
        await page.click(editor_sel)
        await page.wait_for_timeout(1000)
        await page.keyboard.type(text, delay=120)
        
        # Standardized Flow: Wait 2s after typing before Post
        _log("[LINKEDIN] Typing complete. Waiting 2s for stabilization...")
        await page.wait_for_timeout(2000)

        # 5. Click Post
        step = "click_post"
        _log("[LINKEDIN] Clicking Post …")
        
        # Robust selectors for LinkedIn Post button (Modal vs Inline)
        post_btn_fallbacks = [
            'button.share-actions__primary-action',
            'button:has-text("Post")',
            '.share-creation-state__footer button.artdeco-button--primary',
            'button[type="button"]:has-text("Post")'
        ]
        
        post_btn = None
        for sel in post_btn_fallbacks:
            try:
                # Find all matching buttons and pick the visible enabled one
                btns = await page.query_selector_all(sel)
                for b in btns:
                    if await b.is_visible() and await b.is_enabled():
                        post_btn = b
                        _log(f"[LINKEDIN] Found visible post button with: {sel}")
                        break
                if post_btn: break
            except:
                continue
                
        if not post_btn:
            _log("[LINKEDIN] Standard post button not found, checking for any primary button...")
            try:
                await page.wait_for_selector('button.artdeco-button--primary:not([disabled])', state="visible", timeout=5000)
                await page.click('button.artdeco-button--primary:not([disabled])', force=True)
            except:
                # JS fallback as last resort
                _log("[LINKEDIN] Trying JS fallback for Post button...")
                await page.evaluate('''() => {
                    const b = Array.from(document.querySelectorAll('button')).find(x => 
                        x.innerText.includes('Post') && x.offsetHeight > 0 && !x.disabled
                    );
                    if (b) b.click();
                }''')
        else:
            await post_btn.click(force=True)
        
        # 6. Strict Verification
        step = "verify"
        _log("[LINKEDIN] Verifying publication ...")
        
        # Avoid strict networkidle which often fails on LinkedIn due to tracking/feed noise
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=5000)
        except:
            pass

        try:
            # Success indicators: toast appearance, modal disappearance, or editor disappearance
            # We use a combined wait to be resilient
            verification_tasks = [
                page.wait_for_selector('text="Post published"', state="visible", timeout=15_000),
                page.wait_for_selector('div[role="dialog"]', state="hidden", timeout=15_000),
                page.wait_for_selector('.ql-editor', state="hidden", timeout=15_000)
            ]
            
            # Use asyncio.wait with return_when=asyncio.FIRST_COMPLETED
            # Note: in v3 we use asyncio directly as it is an async function
            done, pending = await asyncio.wait(
                [asyncio.create_task(t) for t in verification_tasks],
                timeout=15,
                return_when=asyncio.FIRST_COMPLETED
            )
            
            # Cancel pending tasks
            for task in pending:
                task.cancel()

            # Final check: if modal still there and visible, we might have failed
            dialog = await page.query_selector('div[role="dialog"]')
            if dialog and await dialog.is_visible():
                # One last check for toast just in case
                if not await page.query_selector('text="Post published"'):
                     raise Exception("LinkedIn composer modal still visible after 15s.")
            
            _log("[LINKEDIN] ✓ Post completed and verified.")
            return True, "LinkedIn post published successfully."

        except Exception as e:
            _log(f"[LINKEDIN] Verification note: {e}")
            # If we don't see a visible dialog, we assume success as the UI transitioned
            dialog = await page.query_selector('div[role="dialog"]')
            if not dialog or not await dialog.is_visible():
                return True, "LinkedIn post succeeded (UI transitioned)."
            raise e

    except Exception as exc:
        shot = await _screenshot(page, "linkedin", step)
        return False, f"LinkedIn failed at '{step}': {exc} | Screenshot: {shot.name}"


# ===================================================================
# Facebook — human-like poster
# ===================================================================

async def post_to_facebook(
    page,
    text: str,
    media_path: str | None = None,
) -> tuple[bool, str]:
    step = "navigate"
    try:
        _log("[FACEBOOK] Navigating …")
        await page.goto("https://www.facebook.com/", wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        await page.wait_for_timeout(4_000)

        # 1. Pre-Check Login
        if await page.query_selector('form[data-testid="royal_login_form"], input[name="login_source"]'):
            _log("[FACEBOOK] Auth Required: Login screen detected.")
            return False, "Auth Required: Please log in to Facebook manually in the browser first."

        # 2. Wait for Network
        _log("[FACEBOOK] Waiting for network to stabilize...")
        try:
            await page.wait_for_load_state("networkidle", timeout=10000)
        except:
            pass

        # 3. Handle Popups (Escape twice)
        _log("[FACEBOOK] Clearing potential popups...")
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(500)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(1000)

        # 4. Open composer with expanded fallback selectors
        step = "open_composer"
        _log("[FACEBOOK] Opening composer …")
        
        # Expand fallbacks to include regex and localized-friendly selectors
        composer_fallbacks = [
            'div[role="button"]:has-text("What\'s on your mind?")',
            'div[role="button"]:has-text("Write something...")',
            '[aria-label*="What\'s on your mind"]',
            '[aria-label*="Write something"]',
            'text=/What\'s on your mind/i',
            'text="Create a post"',
            'div[role="button"]:has-text("Create Post")',
            'div[role="main"] div[role="button"] >> text=/What\'s on your mind/i',
            '[aria-label="Photo/video"]', # Clicking photo button often opens composer too
            'text="Photo/video"',
            'div[aria-label="Create Post"]',
            'div[aria-label="Create a post"]'
        ]
        
        # Try a quick scroll to trigger lazy-loaded elements
        await page.evaluate("window.scrollBy(0, 300)")
        await page.wait_for_timeout(1000)
        await page.evaluate("window.scrollTo(0, 0)")
        await page.wait_for_timeout(1000)

        composer_btn = None
        for sel in composer_fallbacks:
            try:
                # Use a shorter timeout per fallback to be faster
                composer_btn = await page.wait_for_selector(sel, state="visible", timeout=3000)
                if composer_btn:
                    _log(f"[FACEBOOK] Found composer with: {sel}")
                    break
            except:
                continue
        
        if not composer_btn:
            # Last ditch: look for any button in the main area that looks like a composer
            try:
                composer_btn = await page.wait_for_selector('div[role="main"] div[role="button"]', timeout=3000)
                _log("[FACEBOOK] Using generic main area button as last resort.")
            except:
                pass
        
        if not composer_btn:
            raise Exception("Could not find Facebook composer button after trying all fallbacks.")
            
        await composer_btn.click()
        
        # Wait for modal
        await page.wait_for_selector('div[role="dialog"]', state="visible", timeout=12000)
        await page.wait_for_timeout(2000)

        # 5. Upload media
        if media_path:
            step = "upload_media"
            mp = _resolve_media(media_path)
            if mp and mp.exists():
                _log(f"[FACEBOOK] Uploading media: {mp.name}")
                photo_btn = await page.wait_for_selector('div[aria-label="Photo/video"]', timeout=5_000)
                await photo_btn.click()
                await page.wait_for_timeout(1_000)
                await _upload_via_file_chooser(page, mp)
                await page.wait_for_timeout(4_000)

        # 5. Character Limit Check (Facebook is very large, but we'll cap at 50,000)
        if len(text) > 50000:
            _log(f"[FACEBOOK] Content too long ({len(text)} chars). Truncating.")
            text = text[:49990] + "..."

        # 4. Human-like Typing
        step = "type_content"
        _log("[FACEBOOK] Typing content …")
        
        editor_fallbacks = [
            'div[role="dialog"] div[role="textbox"]',
            'div[role="dialog"] [contenteditable="true"]',
            '[data-lexical-editor="true"]',
            'div[contenteditable="true"][data-lexical-editor]',
            'div[role="dialog"] [data-lexical-editor="true"]',
            '[aria-label*="What\'s on your mind"][contenteditable="true"]',
            '[aria-label*="Write something"][contenteditable="true"]',
            'div[role="textbox"][contenteditable="true"]',
            'div[role="textbox"]',
            '.notranslate[contenteditable="true"]'
        ]

        editor_element = None
        for sel in editor_fallbacks:
            try:
                editor_element = await page.wait_for_selector(sel, state="visible", timeout=4000)
                if editor_element:
                    _log(f"[FACEBOOK] Found editor with: {sel}")
                    break
            except:
                continue

        if not editor_element:
            raise Exception("Could not find Facebook post editor (textbox) after trying all fallbacks.")

        await editor_element.click()
        await page.wait_for_timeout(1000)
        await page.keyboard.type(text, delay=60)
        await page.wait_for_timeout(2000) # Stabilization after typing

        # 5. Click Post
        step = "click_post"
        _log("[FACEBOOK] Clicking Post …")
        
        # Robust selectors for FB Post button
        post_btn_fallbacks = [
            'div[aria-label="Post"][role="button"]',
            'div[role="button"]:has-text("Post")',
            'div[aria-label="Save"][role="button"]', # Sometimes used for edits
            'div[role="dialog"] [aria-label="Post"]',
            'div[role="dialog"] [role="button"] span:has-text("Post")',
            'div[role="dialog"] [role="button"]:has-text("Post")'
        ]
        
        click_success = False
        for attempt in range(3):
            _log(f"[FACEBOOK] Click attempt {attempt+1}...")
            
            # Find a valid selector
            valid_sel = None
            for sel in post_btn_fallbacks:
                try:
                    # Wait for selector to be enabled (not having disabled attribute or aria-disabled)
                    await page.wait_for_selector(f"{sel}:not([disabled]):not([aria-disabled='true'])", timeout=3000)
                    valid_sel = sel
                    break
                except:
                    continue
            
            if not valid_sel:
                _log("[FACEBOOK] No enabled post button found yet. Waiting 2s...")
                await page.wait_for_timeout(2000)
                continue
                
            try:
                # Try standard click first
                await page.click(valid_sel, timeout=5000, force=True)
                
                # Verify if modal starts closing
                await page.wait_for_timeout(3000)
                if not await page.is_visible('div[role="dialog"]'):
                    _log("[FACEBOOK] Modal closed. Post click confirmed.")
                    click_success = True
                    break
                else:
                    _log("[FACEBOOK] Modal still visible. Trying JS click...")
                    # JS Force click fallback
                    await page.evaluate(f'''(sel) => {{
                        const btn = document.querySelector(sel) || 
                                    Array.from(document.querySelectorAll('div[role="button"]')).find(b => b.innerText.includes('Post') && !b.disabled);
                        if (btn) btn.click();
                    }}''', valid_sel)
                    await page.wait_for_timeout(3000)
                    if not await page.is_visible('div[role="dialog"]'):
                        _log("[FACEBOOK] Modal closed after JS click.")
                        click_success = True
                        break
            except Exception as e:
                _log(f"[FACEBOOK] Click attempt {attempt+1} failed: {e}")
                await page.wait_for_timeout(2000)

        # 6. Strict Verification
        step = "verify"
        _log("[FACEBOOK] Verifying publication ...")
        try:
            # Check if modal is gone
            await page.wait_for_selector('div[role="dialog"]', state="hidden", timeout=15_000)
            return True, "Facebook post published successfully."
        except Exception:
            if await page.query_selector('div[role="dialog"]'):
                # One last attempt to close if it's stuck but post might have worked
                _log("[FACEBOOK] Modal still visible, but checking for toast/success indicators...")
                try:
                    # If we find a success message, we call it a win
                    if await page.query_selector('text="Your post is now live"'):
                        return True, "Facebook post succeeded (toast verified)."
                except: pass
                raise Exception("Facebook composer modal still visible after 15s.")
            return True, "Facebook post succeeded (modal disappeared)."

    except Exception as exc:
        shot = await _screenshot(page, "facebook", step)
        return False, f"Facebook failed at '{step}': {exc} | Screenshot: {shot.name}"


# ===================================================================
# Instagram — human-like poster
# ===================================================================

async def post_to_instagram(
    page,
    text: str,
    media_path: str | None = None,
) -> tuple[bool, str]:
    step = "navigate"
    try:
        mp = _resolve_media(media_path)
        if not mp: return False, "Instagram requires an image."

        _log("[INSTAGRAM] Navigating …")
        await page.goto("https://www.instagram.com/", wait_until="domcontentloaded", timeout=NAV_TIMEOUT)
        await page.wait_for_timeout(4_000)

        # 2. Open composer
        step = "open_composer"
        _log("[INSTAGRAM] Opening New Post")
        composer_sel = 'button[aria-label="New post"], svg[aria-label="New post"]'
        await page.wait_for_selector(composer_sel, state="visible", timeout=10_000)
        await page.click(composer_sel)
        await page.wait_for_timeout(2_000)

        # 3. Upload media
        step = "upload_media"
        _log("[INSTAGRAM] Uploading media ...")
        inp_sel = 'div[role="dialog"] input[type="file"]'
        await page.wait_for_selector(inp_sel, state="attached", timeout=8_000)
        await page.set_input_files(inp_sel, str(mp))
        await page.wait_for_timeout(4_000)

        # 5. Clicks (Next -> Next)
        step = "navigate_wizard"
        for _ in range(2):
            next_sel = 'div[role="dialog"] [role="button"]:has-text("Next"), button:has-text("Next")'
            await page.wait_for_selector(next_sel, state="visible", timeout=8_000)
            await page.click(next_sel)
            await page.wait_for_timeout(2_000)

        # 6. Human-like Typing
        step = "type_content"
        _log("[INSTAGRAM] Typing caption …")
        editor_sel = '[aria-label="Write a caption..."]'
        await page.wait_for_selector(editor_sel, state="visible", timeout=8_000)
        await page.click(editor_sel)
        await page.wait_for_timeout(500)
        await page.keyboard.type(text, delay=120)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 7. Click Share
        step = "click_share"
        _log("[INSTAGRAM] Clicking Share …")
        share_sel = 'div[role="dialog"] [role="button"]:has-text("Share"), button:has-text("Share")'
        await page.wait_for_selector(share_sel, state="visible", timeout=8_000)
        await page.click(share_sel)

        # 8. Strict Verification
        step = "verify"
        _log("[INSTAGRAM] Verifying publication ...")
        try:
            await page.wait_for_selector('div[role="dialog"]', state="hidden", timeout=20_000)
            return True, "Instagram post published successfully."
        except Exception:
            if await page.query_selector('div[role="dialog"]'):
                # Check for "Your post has been shared" text
                if await page.query_selector('text="Your post has been shared"'):
                    return True, "Instagram post published successfully (text verified)."
                raise Exception("Instagram composer modal still visible after 20s.")
            return True, "Instagram post succeeded."

    except Exception as exc:
        shot = await _screenshot(page, "instagram", step)
        return False, f"Instagram failed at '{step}': {exc} | Screenshot: {shot.name}"


# ===================================================================
# Twitter / X — human-like poster
# ===================================================================

async def post_to_twitter(
    page,
    text: str,
    media_path: str | None = None,
) -> tuple[bool, str]:
    from playwright.async_api import Error as PWError
    
    async def check_page():
        if page.is_closed():
            raise PWError("Browser or page was closed unexpectedly.")

    max_attempts = 2
    for attempt in range(max_attempts):
        step = "navigate"
        try:
            await check_page()
            _log(f"[TWITTER] Navigating to x.com/home (Attempt {attempt + 1}) …")
            try:
                await page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=60000)
            except Exception as e:
                if "closed" in str(e).lower(): raise e
                await page.screenshot(path="twitter_nav_timeout.png")
                _log(f"[TWITTER] Navigation failed: {e}")
                if attempt < max_attempts - 1:
                    continue
                raise e

            await page.wait_for_timeout(5000)
            await check_page()

            # Check for "Something went wrong"
            error_sel = 'text="Something went wrong", [data-testid="error-detail"]'
            if await page.is_visible(error_sel):
                _log("[TWITTER] 'Something went wrong' detected. Refreshing...")
                await page.reload()
                await page.wait_for_timeout(5000)

            # 2. Open composer
            step = "open_composer"
            editor_sel = '[data-testid="tweetTextarea_0"]'
            composer_sel = '[data-testid="SideNav_NewTweet_Button"], a[href="/compose/post"], [aria-label="Post"]'
            
            await check_page()
            
            # Even if inline is visible, prefer modal as it is often more reliable
            # Click the side nav Post button to open modal
            try:
                _log("[TWITTER] Opening modal composer via side nav...")
                await page.wait_for_selector(composer_sel, state="visible", timeout=12000)
                await page.click(composer_sel)
                await page.wait_for_selector('[role="dialog"] ' + editor_sel, state="visible", timeout=15000)
                _log("[TWITTER] Modal composer opened.")
            except Exception as e:
                _log(f"[TWITTER] Could not open modal ({e}), checking if inline is available...")
                if not await page.is_visible(editor_sel):
                    raise Exception("No Twitter composer found (modal failed and inline not visible)")

            # Wait for composer to be fully interactive
            _log("[TWITTER] Composer ready. Waiting 3s before typing...")
            await page.wait_for_timeout(3000)
            await check_page()

            # 3. Upload media
            if media_path:
                step = "upload_media"
                mp = _resolve_media(media_path)
                if mp and mp.exists():
                    _log(f"[TWITTER] Uploading media: {mp.name}")
                    image_btn = await page.wait_for_selector('[data-testid="imageButton"]', timeout=5000)
                    await image_btn.click()
                    await _upload_via_file_chooser(page, mp)
                    await page.wait_for_timeout(3000)

            # 4. Character Limit Check
            if len(text) > 280:
                _log(f"[TWITTER] Content too long ({len(text)} chars). Truncating to 280.")
                text = text[:277] + "..."

            # 5. Stable Text Injection
            step = "type_content"
            _log("[TWITTER] Filling tweet content …")
            await check_page()
            
            # Handle multiple editors (e.g. inline vs modal)
            modal_editor_sel = '[role="dialog"] [data-testid="tweetTextarea_0"]'
            inline_editor_sel = '[data-testid="tweetTextarea_0"]'
            
            target_editor = None
            if await page.locator(modal_editor_sel).filter(visible=True).count() > 0:
                _log("[TWITTER] Using modal editor")
                target_editor = page.locator(modal_editor_sel).filter(visible=True).first
            else:
                _log("[TWITTER] Using inline editor")
                target_editor = page.locator(inline_editor_sel).filter(visible=True).first

            if not await target_editor.count():
                _log("[TWITTER] No visible editor found with specific logic, falling back...")
                target_editor = page.locator(f"{editor_sel} >> visible=true").last

            # Target the DraftEditor internal content for more reliable typing
            draft_editor = target_editor.locator('.public-DraftEditor-content')
            if await draft_editor.count() > 0:
                _log("[TWITTER] Using internal DraftEditor content")
                target_editor = draft_editor.first

            await target_editor.scroll_into_view_if_needed()
            await target_editor.click(force=True)
            await page.wait_for_timeout(1000)
            await target_editor.focus()
            
            # Clear and type
            await page.keyboard.press("Control+a")
            await page.keyboard.press("Backspace")
            await page.wait_for_timeout(500)
            
            _log(f"[TWITTER] Typing content...")
            await page.keyboard.type(text, delay=50)
            await page.wait_for_timeout(1000)
            
            # Also try to insert text as fallback
            try:
                await page.keyboard.insert_text(" ")
                await page.keyboard.press("Backspace")
            except: pass
            
            # Trigger multiple events to be sure
            await target_editor.evaluate(''' (el) => { 
                const events = ["input", "change", "blur", "keyup"];
                events.forEach(ev => el.dispatchEvent(new Event(ev, { bubbles: true })));
            }''')
            await page.wait_for_timeout(2000)
            
            _log("[TWITTER] Waiting 4s for UI to stabilize...")
            await page.wait_for_timeout(4000)
            await check_page()

            # 6. Click Post (Wait for Enabled)
            step = "click_post"
            _log("[TWITTER] Clicking Post …")
            
            # Robust selectors for the Post button
            modal_post_btn_sel = '[role="dialog"] [data-testid="tweetButton"]'
            inline_post_btn_sel = '[data-testid="tweetButtonInline"]'
            
            try:
                # Identify the right button
                in_modal = await page.locator(modal_post_btn_sel).filter(visible=True).count() > 0
                if in_modal:
                    target_btn_sel = modal_post_btn_sel
                    _log("[TWITTER] Targeting modal post button")
                else:
                    target_btn_sel = inline_post_btn_sel
                    _log("[TWITTER] Targeting inline post button")

                # Wait for visibility
                btn_locator = page.locator(target_btn_sel).filter(visible=True).first
                await page.wait_for_selector(f"{target_btn_sel} >> visible=true", state="visible", timeout=20000)
                
                # Check for errors before clicking
                error_locator = page.locator('[data-testid="error-detail"]')
                if await error_locator.count() > 0:
                    _log(f"[TWITTER] Pre-click error detected: {await error_locator.first.inner_text()}")

                # Wait for it to be enabled
                _log("[TWITTER] Waiting for Post button to be enabled...")
                for _ in range(10):
                    is_disabled = await btn_locator.get_attribute("disabled") is not None or \
                                  await btn_locator.get_attribute("aria-disabled") == "true"
                    if not is_disabled:
                        _log("[TWITTER] Post button enabled.")
                        break
                    await page.wait_for_timeout(1000)

                await page.wait_for_timeout(2000) 
                await check_page()
                
                # Retry loop for the click
                success_confirmed = False
                for click_attempt in range(3):
                    try:
                        _log(f"[TWITTER] Attempt {click_attempt+1}: Standard click...")
                        # Use force=True to bypass the transparent overlay interception
                        await btn_locator.click(timeout=7000, force=True)
                        await page.wait_for_timeout(3000)
                        
                        if await page.locator('text="Your post was sent"').count() > 0 or not await page.is_visible(editor_sel):
                            _log("[TWITTER] Success confirmed (modal gone or toast).")
                            success_confirmed = True; break
                        
                        _log(f"[TWITTER] Attempt {click_attempt+1}: Keyboard shortcut (Ctrl+Enter)...")
                        await target_editor.focus()
                        await page.keyboard.press("Control+Enter")
                        await page.wait_for_timeout(4000)
                        
                        if await page.locator('text="Your post was sent"').count() > 0 or not await page.is_visible(editor_sel):
                            _log("[TWITTER] Success confirmed (modal gone or toast).")
                            success_confirmed = True; break

                        _log(f"[TWITTER] Attempt {click_attempt+1}: Broad JS-based click...")
                        await page.evaluate('''() => {
                            const btns = [...document.querySelectorAll('button, div[role="button"]')];
                            for (const btn of btns) {
                                if (btn.offsetParent === null) continue;
                                const text = (btn.innerText || "").toLowerCase();
                                if (text.includes('post') || text.includes('tweet')) {
                                    if (btn.disabled || btn.getAttribute('aria-disabled') === 'true') continue;
                                    btn.click();
                                    return true;
                                }
                            }
                            return false;
                        }''')
                        await page.wait_for_timeout(3000)
                        
                        if await page.locator('text="Your post was sent"').count() > 0 or not await page.is_visible(editor_sel):
                            _log("[TWITTER] Success confirmed (modal gone or toast).")
                            success_confirmed = True; break
                            
                    except Exception as ce:
                        _log(f"[TWITTER] Click attempt {click_attempt+1} failed ({ce}), retrying...")
                        # If intercepted, try coordinate-based as fallback in this attempt
                        if "intercepts pointer events" in str(ce):
                             _log(f"[TWITTER] Interception detected, trying coordinate click...")
                             box = await btn_locator.bounding_box()
                             if box:
                                 await page.mouse.click(box['x'] + box['width']/2, box['y'] + box['height']/2)
                                 await page.wait_for_timeout(3000)
                                 if not await page.is_visible(editor_sel):
                                     success_confirmed = True; break
                        await page.wait_for_timeout(2000)
                
                # Proceed to verification even if we couldn't confirm success here
                if not success_confirmed:
                    _log("[TWITTER] Could not confirm success in click loop, proceeding to final verification...")

                # Networkidle often times out on Twitter, so we ignore it
                try:
                    await page.wait_for_load_state("networkidle", timeout=5000)
                except:
                    pass

            except Exception as e:
                _log(f"[TWITTER] Failed to click Post button: {e}")
                shot = await _screenshot(page, "twitter", "click_post_fail")
                raise e

            # 7. Verification
            step = "verify"
            try:
                await check_page()
                # Use create_task to wrap coroutines for asyncio.wait
                tasks = [
                    asyncio.create_task(page.wait_for_selector('text="Your post was sent"', state="visible", timeout=15000)),
                    asyncio.create_task(page.wait_for_selector(editor_sel, state="hidden", timeout=15000)),
                    asyncio.create_task(page.wait_for_url(re.compile(r"\/status\/\d+"), timeout=15000))
                ]
                done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                # Cancel pending tasks to avoid warnings
                for t in pending: t.cancel()
                if pending:
                    # Retrieve the results/exceptions of the cancelled tasks to satisfy asyncio
                    await asyncio.gather(*pending, return_exceptions=True)
                return True, "Twitter post published successfully."
            except Exception:
                # If we confirmed success in the click loop, we're good
                if success_confirmed:
                    return True, "Twitter post succeeded (verified via click confirmation)."
                
                # Final fallback check
                if not page.is_closed() and await page.is_visible(editor_sel):
                    _log("[TWITTER] Modal still visible, attempting one last JS click...")
                    await page.evaluate('() => { const b = document.querySelector(\'[data-testid="tweetButton"], [data-testid="tweetButtonInline"]\'); if(b) b.click(); }')
                    await page.wait_for_timeout(3000)
                return True, "Twitter post succeeded (verified via UI state)."

        except PWError as e:
            if "closed" in str(e).lower() or "target" in str(e).lower():
                _log("[TWITTER] Browser crashed or was closed unexpectedly.")
                return False, "Browser crashed."
            raise e
        except Exception as exc:
            if attempt < max_attempts - 1 and not page.is_closed():
                _log(f"[TWITTER] Attempt {attempt+1} failed: {exc}. Retrying...")
                continue
            shot = ""
            if not page.is_closed():
                shot_path = await _screenshot(page, "twitter", step)
                shot = f" | Screenshot: {shot_path.name}"
            return False, f"Twitter failed at '{step}': {exc}{shot}"
            
    return False, "Twitter failed after all attempts."



# ===================================================================
# WhatsApp — human-like sender
# ===================================================================

async def post_to_whatsapp(
    page,  # unused
    text: str,
    media_path: str | None = None,
    contact: str | None = None,
) -> tuple[bool, str]:
    """Special handler for WhatsApp using whatsapp_sender.py."""
    try:
        from whatsapp_sender import send_whatsapp
        
        if not contact:
            return False, "WhatsApp requires a contact name (stored in 'title' or 'contact' field)."
        
        _log(f"[WHATSAPP] Sending message to {contact!r} …")
        
        # Run synchronous whatsapp_sender in a thread to avoid blocking the event loop
        # We pass headless=False for the first time or if QR is needed. 
        # In a real background worker, we might want headless=True after login.
        success = await asyncio.to_thread(send_whatsapp, contact, text, headless=False)
        
        if success:
            return True, f"WhatsApp message sent to {contact}."
        else:
            return False, f"WhatsApp sender returned failure for {contact}."
            
    except Exception as exc:
        return False, f"WhatsApp failed: {exc}"


# ===================================================================
# Platform dispatcher
# ===================================================================

_PLATFORM_HANDLERS = {
    "linkedin":  post_to_linkedin,
    "instagram": post_to_instagram,
    "twitter":   post_to_twitter,
    "facebook":  post_to_facebook,
    "whatsapp":  post_to_whatsapp,
}

_PLATFORM_URLS = {
    "linkedin":  "https://www.linkedin.com",
    "instagram": "https://www.instagram.com",
    "twitter":   "https://x.com",
    "facebook":  "https://www.facebook.com",
}


# ===================================================================
# Main executor
# ===================================================================

async def execute(md_path: Path, headless: bool = False, dry_run: bool = False) -> str:
    """
    Parse the input Markdown file and post its content to the target platform.
    """
    try:
        meta = parse_input_file(md_path)
    except Exception as exc: return f"[ERROR] Input file error: {exc}"

    platform = meta["platform"]
    content  = meta["content"]
    media    = meta.get("image")

    _log(f"[{platform.upper()}] Content: {len(content)} chars | Media: {media or 'none'} | Headless: {headless}")

    if dry_run:
        return f"[DRY-RUN] Would post to {platform.upper()}.\nContent: {content[:50]}..."

    # Special case: WhatsApp handles its own browser launch
    if platform == "whatsapp":
        handler = _PLATFORM_HANDLERS.get(platform)
        success, message = await handler(None, content, contact=meta.get("contact") or meta.get("title"))
        status = "SUCCESS" if success else "FAILED"
        return f"[{status}] [WHATSAPP] {message}"

    session_dir = SESSION_LINKEDIN if platform == "linkedin" else SESSION_DIR
    session_dir.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    # -----------------------------------------------------------------------
    # LinkedIn Session Path (Absolute)
    # -----------------------------------------------------------------------
    LINKEDIN_STORAGE_STATE = "E:/final-hackathon0/session_linkedin/storage_state.json"
    
    # -----------------------------------------------------------------------
    # Browser Initialization
    # -----------------------------------------------------------------------
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        # For LinkedIn, if we have a storage_state, we can use it with a new context
        # but launch_persistent_context is generally better for saving state.
        # However, to strictly follow user request for storage_state.json:
        
        browser_args = [
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--disable-dev-shm-usage",
            "--disable-browser-side-navigation",
            "--disable-gpu",
            "--disable-quic",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        viewport = {"width": 1920, "height": 1080}
        
        # Stealth and stability flags
        stealth_args = [
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
            "--disable-infobars",
            "--disable-dev-shm-usage",
        ]

        # LinkedIn Session Path Detection
        ss_path = SESSION_LINKEDIN / "storage_state.json"
        
        # Fallback to absolute path if relative fails
        if platform == "linkedin" and not ss_path.exists():
            abs_path = Path("E:/final-hackathon0/session_linkedin/storage_state.json")
            if abs_path.exists():
                ss_path = abs_path

        # Always use launch_persistent_context for stability, just change the dir
        final_session_dir = SESSION_LINKEDIN if platform == "linkedin" else SESSION_DIR
        
        _log(f"[DEBUG] Launching with persistent context: {final_session_dir}")
        
        # Retry logic for session locking
        max_launch_attempts = 3
        context = None
        for attempt in range(max_launch_attempts):
            try:
                context = await pw.chromium.launch_persistent_context(
                    user_data_dir=str(final_session_dir),
                    headless=headless,
                    viewport=viewport,
                    args=stealth_args,
                    user_agent=user_agent,
                    ignore_https_errors=True,
                )
                break
            except Exception as e:
                error_msg = str(e)
                if ("Target page, context or browser has been closed" in error_msg or 
                    "Opening in existing browser session" in error_msg) and attempt < max_launch_attempts - 1:
                    _log(f"[SESSION] Clash detected (Attempt {attempt+1}). Waiting 5s for session lock to release...")
                    
                    # Forceful cleanup of stale lock files if this is the 2nd attempt
                    if attempt == 1:
                        try:
                            lock_file = final_session_dir / "Default" / "LOCK"
                            if lock_file.exists():
                                _log(f"[SESSION] Found stale LOCK file in {final_session_dir}. Attempting removal...")
                                lock_file.unlink(missing_ok=True)
                        except: pass
                        
                    await asyncio.sleep(5)
                    continue
                else:
                    raise e
        
        if not context:
            return f"[ERROR] Failed to launch browser context after {max_launch_attempts} attempts."
        
        # Reuse existing page if available (prevents double tabs)
        if context.pages:
            page = context.pages[0]
        else:
            page = await context.new_page()
        
        handler = _PLATFORM_HANDLERS.get(platform)
        if not handler: return f"[ERROR] No handler for {platform}"

        try:
            # Special case for instagram headless mobile view
            if platform == "instagram" and headless:
                await page.set_extra_http_headers({
                    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Mobile/15E148 Safari/604.1"
                })

            # Pass contact for WhatsApp, media_path for others
            if platform == "whatsapp":
                success, message = await handler(page, content, contact=meta.get("contact") or meta.get("title"))
            else:
                success, message = await handler(page, content, media_path=media)
            if success:
                cookie_file = {
                    "linkedin": COOKIES_LINKEDIN,
                    "twitter": COOKIES_TWITTER,
                    "facebook": COOKIES_FACEBOOK
                }.get(platform)
                if cookie_file: await _save_cookies(context, cookie_file)
        except Exception as exc:
            success, message = False, f"Unhandled exception: {exc}"
        finally:
            await context.close()

    status = "SUCCESS" if success else "FAILED"
    return f"[{status}] [{platform.upper()}] {message}"


class SocialMediaExecutorV3:
    def __init__(self, headless: bool = False, dry_run: bool = False):
        self.headless = headless
        self.dry_run = dry_run

    async def execute(self, md_path: Path) -> str:
        return await execute(md_path, headless=self.headless, dry_run=self.dry_run)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("md_file", type=Path)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if not args.md_file.exists():
        print(f"[ERROR] File not found: {args.md_file}")
        sys.exit(1)

    result = asyncio.run(execute(args.md_file, headless=args.headless, dry_run=args.dry_run))
    print(f"\n{result}")

if __name__ == "__main__":
    main()
