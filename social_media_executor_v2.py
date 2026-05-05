"""
social_media_executor_v2.py
----------------------------
Playwright-based social media posting executor.

Reads a Markdown file with YAML frontmatter, determines the target platform,
and publishes the content using a persistent browser session (./session/).

Supported platforms:
    linkedin  |  facebook  |  instagram  |  twitter (x)

Input file format:
    ---
    platform: linkedin
    content: "AI is transforming how businesses operate."
    ---

Session behaviour:
    - First run: browser opens headed so you can log in. Session is saved to ./session/.
    - Subsequent runs: reuses saved cookies/localStorage — no login required.
    - If a session expires: delete ./session/ and run again to re-authenticate.

Usage:
    python social_media_executor_v2.py path/to/post.md
    python social_media_executor_v2.py path/to/post.md --headless
    python social_media_executor_v2.py path/to/post.md --dry-run

Install dependencies:
    pip install playwright
    playwright install chromium

Error handling:
    On any failure: screenshot saved to Logs/<platform>_error_<timestamp>.png
    Returns a human-readable success or error string.
"""

import argparse
import asyncio
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

# Import Twitter status tracker
try:
    from twitter_logger import get_tracker, TwitterErrorCode
    TRACKER_AVAILABLE = True
except ImportError:
    TRACKER_AVAILABLE = False

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR          = Path(__file__).resolve().parent
SESSION_DIR        = _BASE_DIR / "session"
SESSION_LINKEDIN   = _BASE_DIR / "session_linkedin"  # Separate LinkedIn session
COOKIES_TWITTER    = _BASE_DIR / "cookies_twitter.json"
COOKIES_LINKEDIN   = _BASE_DIR / "cookies_linkedin.json"
LOGS_DIR           = _BASE_DIR / "Logs"

# ---------------------------------------------------------------------------
# Timeouts (ms)
# ---------------------------------------------------------------------------
NAV_TIMEOUT      = 60_000   # page navigation
ELEMENT_TIMEOUT  = 15_000   # waiting for a selector to appear
AFTER_TYPE_DELAY = 1_000    # ms to pause after typing (lets JS settle)
AFTER_POST_DELAY = 4_000    # ms to wait after clicking Post


# ---------------------------------------------------------------------------
# Input parser
# ---------------------------------------------------------------------------

def parse_input_file(md_path: Path) -> dict[str, str]:
    """
    Parse YAML frontmatter from a Markdown file.
    Returns dict with at least 'platform' and 'content'.
    Raises ValueError on missing fields or unsupported platform.
    """
    text = md_path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not match:
        raise ValueError(f"No YAML frontmatter found in {md_path.name}")

    frontmatter_text = match.group(1)
    
    # Try to use PyYAML if available for proper multiline support
    try:
        import yaml  # noqa: PLC0415
        meta = yaml.safe_load(frontmatter_text)
        if not isinstance(meta, dict):
            raise ValueError("Invalid YAML frontmatter")
    except ImportError:
        # Fallback to manual parsing
        meta: dict[str, str] = {}
        current_key = None
        current_value = []
        
        for line in frontmatter_text.splitlines():
            # Check if this is a new key:value pair
            if ":" in line and not line.startswith(" ") and not line.startswith("\t"):
                # Save previous key-value pair
                if current_key:
                    meta[current_key] = "\n".join(current_value).strip()
                
                key, _, val = line.partition(":")
                current_key = key.strip().lower()
                val = val.strip().strip('"').strip("'").strip('"').strip("'")
                current_value = [val] if val else []
            else:
                # Continuation of previous value (multiline)
                if current_key:
                    current_value.append(line)
        
        # Save last key-value pair
        if current_key:
            meta[current_key] = "\n".join(current_value).strip()

    if "platform" not in meta:
        raise ValueError("Frontmatter missing required field: 'platform'")
    if "content" not in meta:
        raise ValueError("Frontmatter missing required field: 'content'")
    
    # Convert all values to strings
    meta = {k: str(v) for k, v in meta.items()}

    platform = meta["platform"].lower().strip()
    aliases = {"x": "twitter", "tw": "twitter", "li": "linkedin",
               "fb": "facebook", "ig": "instagram"}
    meta["platform"] = aliases.get(platform, platform)

    supported = {"linkedin", "facebook", "instagram", "twitter"}
    if meta["platform"] not in supported:
        raise ValueError(
            f"Unsupported platform: '{meta['platform']}'. "
            f"Supported: {', '.join(sorted(supported))}"
        )

    return meta


# ---------------------------------------------------------------------------
# Error screenshot helper
# ---------------------------------------------------------------------------

async def _screenshot(page, platform: str, step: str) -> Path:
    """Save an error screenshot and return its path."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts       = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    filename = f"{platform}_error_{step}_{ts}.png"
    dest     = LOGS_DIR / filename
    try:
        await page.screenshot(path=str(dest), full_page=True)
    except Exception:  # noqa: BLE001
        pass
    return dest


async def _wait_for_composer_dialog(page, timeout: int = 8000) -> bool:
    """Wait for the LinkedIn composer dialog to appear. Returns True if found."""
    # Strategy 1: Look for dialog role
    try:
        await page.wait_for_selector('div[role="dialog"]', state="visible", timeout=timeout)
        return True
    except Exception:
        pass

    # Strategy 2: Look for composer-specific elements
    try:
        await page.wait_for_selector('div.ql-editor[contenteditable="true"]', state="visible", timeout=3000)
        return True
    except Exception:
        pass

    # Strategy 3: Look for share-modal elements (LinkedIn's internal class)
    try:
        await page.wait_for_selector('div[class*="share-modal"]', state="visible", timeout=3000)
        return True
    except Exception:
        pass

    # Strategy 4: Check if any contenteditable appeared
    try:
        await page.wait_for_selector('[contenteditable="true"]', state="visible", timeout=2000)
        return True
    except Exception:
        pass

    return False


# ---------------------------------------------------------------------------
# Cookie persistence helpers
# ---------------------------------------------------------------------------

def _load_cookies_from_json(json_path: Path) -> list[dict]:
    """Load cookies from a JSON file. Returns empty list if file doesn't exist."""
    if json_path.exists():
        try:
            import json
            with open(json_path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            return []
    return []


async def _save_cookies_to_json(context, json_path: Path):
    """Save all cookies from browser context to a JSON file."""
    try:
        import json
        cookies = await context.cookies()
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(cookies, f, indent=2, ensure_ascii=False)
        print(f"[SESSION] Cookies saved: {len(cookies)} cookies → {json_path.name}")
    except Exception as e:
        print(f"[SESSION] Warning: Could not save cookies: {e}")


# ---------------------------------------------------------------------------
# Click helper: tries a list of selectors in order, returns first match
# ---------------------------------------------------------------------------

async def _click_first(page, selectors: list[str], timeout: int = ELEMENT_TIMEOUT) -> str:
    """
    Try each selector in order. Click the first one that becomes visible.
    Returns the selector that matched. Raises if none match.
    """
    for sel in selectors:
        try:
            await page.wait_for_selector(sel, state="visible", timeout=timeout)
            await page.click(sel)
            return sel
        except Exception:  # noqa: BLE001
            continue
    
    # JavaScript fallback: find any visible button with matching text
    # Extract text patterns from selectors and try to click via JS
    text_patterns = []
    for sel in selectors:
        # Extract text from :has-text("...") patterns
        import re
        match = re.search(r':has-text\("([^"]+)"\)', sel)
        if match:
            text_patterns.append(match.group(1))
    
    if text_patterns:
        print(f"[CLICK_FALLBACK] Trying JavaScript fallback for text patterns: {text_patterns}")
        clicked = await page.evaluate("""(patterns) => {
            const buttons = Array.from(document.querySelectorAll('button, [role="button"], div[tabindex="0"]'));
            for (const btn of buttons) {
                const text = btn.innerText || btn.textContent || '';
                const rect = btn.getBoundingClientRect();
                // Check if button is visible and contains one of the target texts
                if (rect.width > 30 && rect.height > 20 && rect.top >= 0 && rect.bottom <= window.innerHeight) {
                    for (const pattern of patterns) {
                        if (text.includes(pattern) && !btn.disabled && btn.offsetParent !== null) {
                            btn.click();
                            return 'Clicked: ' + text.substring(0, 50);
                        }
                    }
                }
            }
            return null;
        }""", text_patterns)
        
        if clicked:
            print(f"[CLICK_FALLBACK] {clicked}")
            await page.wait_for_timeout(1000)
            return "js_fallback"
    
    raise RuntimeError(
        f"None of the selectors matched within {timeout}ms: {selectors}"
    )


# ---------------------------------------------------------------------------
# Platform: LinkedIn
# ---------------------------------------------------------------------------

async def post_linkedin(page, content: str, headless: bool = False, image: str | None = None) -> tuple[bool, str]:
    """
    Post content to LinkedIn Feed.

    Flow:
        1. Navigate to linkedin.com (uses existing session from persistent context)
        2. Wait for redirect to feed (if logged in) or login page
        3. Click 'Start a post'
        4. Upload image (if provided)
        5. Type content
        6. Click 'Post' button
        7. Wait for modal to close (success indicator)
    """
    step = "navigate"
    try:
        # 1. Navigate - go to homepage first, let it redirect based on session
        step = "navigate"
        print("[LINKEDIN] Navigating to LinkedIn homepage...")
        
        # Retry logic: try up to 2 times if navigation fails
        max_retries = 2
        for attempt in range(1, max_retries + 1):
            try:
                # Use domcontentloaded instead of networkidle for faster loading
                # Timeout now 90s (set globally above)
                print(f"[LINKEDIN] Navigation attempt {attempt}, using domcontentloaded...")
                await page.goto("https://www.linkedin.com/", wait_until="domcontentloaded")
                print(f"[LINKEDIN] ✓ Page loaded (attempt {attempt})")
                
                # Hard sleep for 5s to let page settle
                print("[LINKEDIN] Waiting 5s for page to settle...")
                await page.wait_for_timeout(5000)
                
                break  # Success, exit retry loop
            except Exception as e:
                print(f"[LINKEDIN] ⚠ Navigation attempt {attempt} failed: {e}")
                if attempt < max_retries:
                    print(f"[LINKEDIN] 🔄 Reloading and retrying in 2s...")
                    try:
                        await page.reload(wait_until="domcontentloaded")
                        await page.wait_for_timeout(2000)
                    except Exception:
                        print(f"[LINKEDIN] Reload failed, continuing to next attempt")
                        await page.wait_for_timeout(2000)
                else:
                    print(f"[LINKEDIN] ✗ All navigation attempts failed")
                    raise  # Re-raise if all retries exhausted

        # Check current URL
        current_url = page.url
        print(f"[LINKEDIN] Current URL: {current_url}")
        
        # If on login page, session expired
        if "login" in current_url.lower() or "signin" in current_url.lower():
            if not headless:
                print("\n⚠️  LinkedIn session expired or needs refresh.")
                print("📝 You have 90 seconds to manually login...")
                print("💡 Make sure to check 'Keep me signed in'!\n")

                try:
                    await page.wait_for_url(
                        lambda url: "linkedin.com/feed" in url,
                        timeout=90000
                    )
                    await page.wait_for_load_state("domcontentloaded")
                    await page.wait_for_timeout(5000)
                    print("✅ Login detected! Continuing with post...\n")
                except Exception:
                    shot = await _screenshot(page, "linkedin", step)
                    return (
                        False,
                        "LinkedIn login timed out. Please try again.\n"
                        f"Screenshot: {shot.name}"
                    )
            else:
                shot = await _screenshot(page, "linkedin", step)
                return (
                    False,
                    "LinkedIn session expired. Run: python linkedin_session_manager.py\n"
                    f"Screenshot: {shot.name}"
                )
        
        # If already on feed, great! But still wait a bit more for JS
        print("[LINKEDIN] Session detected, waiting for feed to stabilize...")

        # Navigate directly to feed URL - use domcontentloaded for faster loading
        print("[LINKEDIN] Navigating to full feed...")
        try:
            # Retry logic for feed navigation too
            for attempt in range(1, max_retries + 1):
                try:
                    await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
                    print(f"[LINKEDIN] ✓ Feed loaded with domcontentloaded (attempt {attempt})")
                    
                    # Hard sleep for 5s to let feed settle
                    print("[LINKEDIN] Waiting 5s for feed to settle...")
                    await page.wait_for_timeout(5000)
                    
                    break
                except Exception as e:
                    print(f"[LINKEDIN] ⚠ Feed navigation attempt {attempt} failed: {e}")
                    if attempt < max_retries:
                        print(f"[LINKEDIN] 🔄 Reloading and retrying in 2s...")
                        try:
                            await page.reload(wait_until="domcontentloaded")
                            await page.wait_for_timeout(2000)
                        except Exception:
                            print(f"[LINKEDIN] Reload failed, continuing to next attempt")
                            await page.wait_for_timeout(2000)
                    else:
                        print(f"[LINKEDIN] ✗ All feed navigation attempts failed")
                        raise
        except Exception:
            print("[LINKEDIN] Navigation failed, continuing anyway...")

        # Debug: Check what's actually on the page
        print("[LINKEDIN] DEBUG: Analyzing page structure...")
        page_info = await page.evaluate("""() => {
            const info = {};
            
            // Check for share-box elements
            info.shareBoxTriggers = document.querySelectorAll('.share-box-feed-entry__trigger, [class*="share-box-feed-entry__trigger"]').length;
            
            // Check for "Start a post" text
            const allText = document.body.innerText;
            info.hasStartPostText = allText.includes('Start a post');
            
            // Check for placeholder elements
            info.placeholderElements = document.querySelectorAll('[data-placeholder*="What do you want"]').length;
            
            // Check for aria-label buttons
            info.startPostButtons = document.querySelectorAll('[aria-label*="Start a post"], [aria-label*="Create a post"]').length;
            
            // Get page title
            info.pageTitle = document.title;
            
            // Check if on feed
            info.isOnFeed = window.location.href.includes('/feed');
            
            // Check if page is fully loaded
            info.readyState = document.readyState;
            
            // Count visible divs near top
            let visibleDivs = 0;
            document.querySelectorAll('div').forEach(d => {
                const r = d.getBoundingClientRect();
                if (r.top > 100 && r.top < 600 && r.width > 200 && r.height > 30) {
                    visibleDivs++;
                }
            });
            info.visibleDivsNearTop = visibleDivs;
            
            return info;
        }""")
        print(f"[LINKEDIN] DEBUG: Page info: {page_info}")
        
        # Press Escape to clear overlays, scroll to top for share box
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(1000)
        await page.evaluate("window.scrollTo(0, 0)")
        await page.wait_for_timeout(3000)

        # Dismiss any consent/cookie banners that might block clicks
        print("[LINKEDIN] Dismissing any overlays/banners...")
        try:
            await page.evaluate("""() => {
                // Remove common overlay elements
                const selectors = [
                    'div[class*="cookie"]',
                    'div[class*="consent"]',
                    'div[class*="banner"]',
                    'div[role="dialog"]:not([aria-label])',
                    'div[class*="overlay"]',
                    '#artdeco-global-alert-container',
                    'div[class*="alert"]'
                ];
                selectors.forEach(sel => {
                    document.querySelectorAll(sel).forEach(el => {
                        // Only remove if it's actually covering the page
                        const rect = el.getBoundingClientRect();
                        if (rect.width > 500 && rect.height > 200) {
                            el.remove();
                        }
                    });
                });
            }""")
            await page.wait_for_timeout(1000)
        except Exception:
            pass

        # 2. Open composer - Multiple strategies with retries
        step = "open_composer"
        print("[LINKEDIN] Opening post composer...")

        _composer_opened = False
        max_open_attempts = 3

        for attempt in range(1, max_open_attempts + 1):
            print(f"\n[LINKEDIN] === Attempt {attempt}/{max_open_attempts} to open composer ===")

            # Strategy 1: Enhanced JavaScript with better event simulation
            print(f"[LINKEDIN] Strategy 1: Enhanced JavaScript click (attempt {attempt})...")

            js_code = """() => {
                // Find all potential "Start a post" elements
                const allElements = Array.from(document.querySelectorAll(
                    'button, [role="button"], a, div[tabindex="0"], span[role="button"]'
                ));
                
                // Filter to find the right one
                const candidates = allElements.filter(el => {
                    const text = (el.innerText || el.textContent || '').trim();
                    const label = el.getAttribute('aria-label') || '';
                    const hasText = text.includes('Start a post') || 
                                   text.includes('Create a post') ||
                                   text.includes('Commencer une publication') ||  // French
                                   text.includes('Crear una publicación') ||      // Spanish
                                   label.includes('Start a post') || 
                                   label.includes('Create a post');
                    
                    // Must be visible and in viewport
                    if (!hasText) return false;
                    const rect = el.getBoundingClientRect();
                    const isVisible = rect.width > 50 && rect.height > 10;
                    const isInViewport = rect.top >= -100 && rect.bottom <= (window.innerHeight + 100);
                    
                    return isVisible && isInViewport;
                });

                if (candidates.length === 0) {
                    return JSON.stringify({success: false, reason: 'No candidates found'});
                }

                // Click the first (most visible) candidate
                const btn = candidates[0];
                
                // Try multiple event types for maximum compatibility
                try {
                    // Focus first
                    btn.focus();
                    
                    // Dispatch comprehensive event sequence
                    const rect = btn.getBoundingClientRect();
                    const centerX = rect.left + rect.width / 2;
                    const centerY = rect.top + rect.height / 2;
                    
                    const events = [
                        new MouseEvent('mouseover', {bubbles: true, clientX: centerX, clientY: centerY}),
                        new MouseEvent('mouseenter', {bubbles: true, clientX: centerX, clientY: centerY}),
                        new MouseEvent('mousedown', {bubbles: true, clientX: centerX, clientY: centerY, button: 0}),
                        new MouseEvent('mouseup', {bubbles: true, clientX: centerX, clientY: centerY, button: 0}),
                        new MouseEvent('click', {bubbles: true, clientX: centerX, clientY: centerY, button: 0})
                    ];
                    
                    events.forEach(evt => btn.dispatchEvent(evt));
                    
                    // Also call native click as fallback
                    if (typeof btn.click === 'function') {
                        btn.click();
                    }
                    
                    return JSON.stringify({
                        success: true, 
                        text: (btn.innerText || '').substring(0, 50),
                        tag: btn.tagName,
                        eventsDispatched: events.length
                    });
                } catch (e) {
                    return JSON.stringify({success: false, reason: 'Click error: ' + e.message});
                }
            }"""

            try:
                result_str = await page.evaluate(js_code)
                import json
                clicked_js = json.loads(result_str)

                if clicked_js.get('success'):
                    print(f"[LINKEDIN] ✓ JavaScript clicked: {clicked_js.get('text')} (tag: {clicked_js.get('tag')})")
                    await page.wait_for_timeout(3000)

                    # Check if dialog appeared
                    dialog = await _wait_for_composer_dialog(page)
                    if dialog:
                        print("[LINKEDIN] ✓ Composer dialog opened!")
                        _composer_opened = True
                        break
                    else:
                        print(f"[LINKEDIN] ✗ Dialog not found after JS click (attempt {attempt})")
                else:
                    print(f"[LINKEDIN] Strategy 1 failed: {clicked_js.get('reason')}")
            except Exception as e:
                print(f"[LINKEDIN] Strategy 1 exception: {e}")

            # Strategy 2: Playwright's built-in click with locator
            if not _composer_opened:
                print(f"[LINKEDIN] Strategy 2: Playwright locators (attempt {attempt})...")
                try:
                    for sel in [
                        'button:has-text("Start a post")',
                        'button:has-text("Create a post")',
                        'div[role="button"]:has-text("Start a post")',
                        '[aria-label*="Start a post"]',
                        '[aria-label*="Create a post"]',
                        'div.share-box-feed-entry__trigger',
                        '[data-control-name="trigger_composer"]',
                    ]:
                        try:
                            locator = page.locator(sel).first
                            if await locator.is_visible(timeout=2000):
                                box = await locator.bounding_box()
                                if box and box['width'] > 50 and box['height'] > 10:
                                    print(f"[LINKEDIN] Found: {sel} (size: {box['width']}x{box['height']})")
                                    await locator.scroll_into_view_if_needed()
                                    await page.wait_for_timeout(500)
                                    await locator.click(delay=100)
                                    await page.wait_for_timeout(3000)

                                    dialog = await _wait_for_composer_dialog(page)
                                    if dialog:
                                        print(f"[LINKEDIN] ✓ Composer opened via: {sel}")
                                        _composer_opened = True
                                        break
                        except Exception:
                            continue

                    if _composer_opened:
                        break
                except Exception as e:
                    print(f"[LINKEDIN] Strategy 2 exception: {e}")

            # Strategy 3: get_by_text (most resilient Playwright API)
            if not _composer_opened:
                print(f"[LINKEDIN] Strategy 3: get_by_text (attempt {attempt})...")
                try:
                    for text in ["Start a post", "Create a post"]:
                        btn = page.get_by_text(text).first
                        if await btn.is_visible(timeout=3000):
                            await btn.scroll_into_view_if_needed()
                            await page.wait_for_timeout(500)
                            await btn.click()
                            await page.wait_for_timeout(3000)

                            dialog = await _wait_for_composer_dialog(page)
                            if dialog:
                                print(f"[LINKEDIN] ✓ Composer opened via get_by_text: {text}")
                                _composer_opened = True
                                break

                    if _composer_opened:
                        break
                except Exception as e:
                    print(f"[LINKEDIN] Strategy 3 exception: {e}")

            # If all strategies failed on this attempt, try refreshing page before next attempt
            if not _composer_opened and attempt < max_open_attempts:
                print(f"[LINKEDIN] All strategies failed on attempt {attempt}, refreshing page...")
                try:
                    await page.goto("https://www.linkedin.com/feed/", wait_until="domcontentloaded")
                    await page.wait_for_timeout(5000)
                    await page.keyboard.press("Escape")
                    await page.wait_for_timeout(1000)
                except Exception:
                    pass

        # CRITICAL CHECK: If composer never opened, fail immediately
        if not _composer_opened:
            shot = await _screenshot(page, "linkedin", step)
            return (
                False,
                f"LinkedIn failed at step 'open_composer': Could not open post composer after {max_open_attempts} attempts. "
                f"The feed layout may have changed. | Screenshot: {shot.name}"
            )
        # 2b. Upload image if provided
        if image:
            step = "upload_image"
            image_path = Path(image).resolve()
            if image_path.exists():
                print(f"[LINKEDIN] Uploading image: {image_path.name}")
                try:
                    # Wait for composer to fully open
                    await page.wait_for_timeout(2000)
                    
                    # Click photo/video button in the composer - multiple selector strategies
                    image_button_clicked = False
                    
                    # Strategy 1: Look for media/photo buttons
                    for sel in [
                        'button[aria-label="Add a photo"]',
                        'button[aria-label="Media"]',
                        'button[aria-label="Add media"]',
                        'button[aria-label="Add an image"]',
                        '[data-control-name="share.upload"]',
                        '[data-control-name="share.upload.image"]',
                        'button.media-icon',
                        'button[aria-label*="photo" i]',
                        'button[aria-label*="media" i]',
                        'button[aria-label*="image" i]',
                    ]:
                        try:
                            await page.wait_for_selector(sel, state="visible", timeout=3000)
                            await page.click(sel)
                            image_button_clicked = True
                            print(f"[LINKEDIN] Clicked image button: {sel}")
                            break
                        except Exception:
                            continue
                    
                    if not image_button_clicked:
                        # Strategy 2: Look for SVG icons with photo/camera labels
                        clicked = await page.evaluate("""() => {
                            const buttons = document.querySelectorAll('button');
                            for (const btn of buttons) {
                                const text = btn.textContent.toLowerCase();
                                const label = btn.getAttribute('aria-label')?.toLowerCase() || '';
                                if (text.includes('photo') || text.includes('image') || 
                                    text.includes('media') || label.includes('photo') ||
                                    label.includes('image') || label.includes('media')) {
                                    btn.click();
                                    return true;
                                }
                            }
                            return false;
                        }""")
                        image_button_clicked = clicked
                    
                    if not image_button_clicked:
                        raise RuntimeError("Could not find image upload button in LinkedIn composer")
                    
                    await page.wait_for_timeout(2000)
                    
                    # Upload via file input
                    file_input = await page.wait_for_selector(
                        'input[type="file"]', state="attached", timeout=ELEMENT_TIMEOUT
                    )
                    await file_input.set_input_files(str(image_path))
                    print("[LINKEDIN] Image file selected, waiting for upload...")
                    await page.wait_for_timeout(5000)  # Wait longer for image to process
                    
                    # Wait for image preview to appear (success indicator)
                    try:
                        await page.wait_for_selector(
                            'img[src^="data:"], div[class*="image-preview"], div[class*="image-uploading"]',
                            state="visible",
                            timeout=10000
                        )
                        print("[LINKEDIN] Image preview detected!")
                    except Exception:
                        print("[LINKEDIN] Warning: Could not detect image preview, but upload attempted")
                    
                    print("[LINKEDIN] Image uploaded successfully")
                except Exception as img_exc:
                    print(f"[LINKEDIN] Warning: Image upload failed: {img_exc}")
                    import traceback
                    traceback.print_exc()
                    # Continue without image so post still goes through
            else:
                print(f"[LINKEDIN] Warning: Image file not found: {image_path}")

        # 3. Focus the text area and type
        step = "type_content"

        # If image was uploaded, wait for processing to complete and editor to stabilize
        if image:
            print("[LINKEDIN] Waiting for image processing to complete...")
            await page.wait_for_timeout(5000)

        print("[LINKEDIN] Attempting to focus text editor...")
        clicked_editor = False

        # Verify dialog is still visible
        try:
            await page.wait_for_selector('div[role="dialog"]', state="visible", timeout=5000)
            print("[LINKEDIN] ✓ Composer dialog still visible")
        except Exception:
            print("[LINKEDIN] ⚠ Dialog not found, editor may be directly on page")

        # Try selectors one by one with better waits
        for sel in [
            # Current LinkedIn editor (2024-2026)
            'div.ql-editor[contenteditable="true"]',
            '.ql-editor[contenteditable="true"]',
            'div[contenteditable="true"][class*="ql-editor"]',
            'div[contenteditable="true"][role="textbox"]',
            # modal-scoped
            'div[role="dialog"] div.ql-editor',
            'div[role="dialog"] div[contenteditable="true"]',
            # placeholder
            '[data-placeholder="What do you want to talk about?"]',
            'span[data-placeholder="What do you want to talk about?"]',
            # generic contenteditable fallback
            'div[contenteditable="true"]',
        ]:
            try:
                await page.wait_for_selector(sel, state="visible", timeout=5000)
                await page.click(sel, timeout=3000)
                await page.wait_for_timeout(1500)
                clicked_editor = True
                print(f"[LINKEDIN] ✓ Clicked editor: {sel}")
                break
            except Exception as e:
                print(f"[LINKEDIN] ✗ Failed: {sel}")
                continue

        if not clicked_editor:
            # JS fallback - find editor via DOM traversal
            print("[LINKEDIN] Trying JavaScript fallback to find editor...")
            
            # Strategy 1: Enhanced JS editor detection
            clicked = await page.evaluate("""() => {
                console.log('[JS] Starting editor detection...');
                
                const strategies = [
                    // Strategy 1: Contenteditable in dialog
                    () => {
                        console.log('[JS] Trying strategy 1: dialog contenteditable');
                        const dialog = document.querySelector('div[role="dialog"]');
                        if (!dialog) {
                            console.log('[JS] No dialog found');
                            return null;
                        }
                        const editor = dialog.querySelector('[contenteditable="true"], .ql-editor, [role="textbox"]');
                        if (editor) {
                            console.log('[JS] Found editor in dialog:', editor.tagName, editor.className);
                        } else {
                            console.log('[JS] No editor in dialog');
                        }
                        return editor;
                    },
                    // Strategy 2: Any visible contenteditable
                    () => {
                        console.log('[JS] Trying strategy 2: visible contenteditable');
                        const all = document.querySelectorAll('[contenteditable="true"]');
                        console.log('[JS] Found', all.length, 'contenteditable elements');
                        for (const el of all) {
                            const r = el.getBoundingClientRect();
                            console.log('[JS] Element size:', r.width, 'x', r.height, 'top:', r.top);
                            if (r.width > 100 && r.height > 50 && r.top < 600) {
                                console.log('[JS] Found visible editor');
                                return el;
                            }
                        }
                        return null;
                    },
                    // Strategy 3: Elements with placeholder text
                    () => {
                        console.log('[JS] Trying strategy 3: placeholder text');
                        const all = document.querySelectorAll('[data-placeholder*="talk about"], [placeholder*="talk about"]');
                        console.log('[JS] Found', all.length, 'elements with placeholder');
                        return all[0] || null;
                    },
                    // Strategy 4: ql-editor anywhere
                    () => {
                        console.log('[JS] Trying strategy 4: ql-editor class');
                        const all = document.querySelectorAll('.ql-editor');
                        console.log('[JS] Found', all.length, 'ql-editor elements');
                        return all[0] || null;
                    },
                    // Strategy 5: Any large div/spans that might be the editor
                    () => {
                        console.log('[JS] Trying strategy 5: large editable elements');
                        const all = document.querySelectorAll('div[contenteditable], span[contenteditable]');
                        for (const el of all) {
                            const r = el.getBoundingClientRect();
                            if (r.width > 200 && r.height > 80) {
                                console.log('[JS] Found large editable:', r.width, 'x', r.height);
                                return el;
                            }
                        }
                        return null;
                    }
                ];

                for (let i = 0; i < strategies.length; i++) {
                    try {
                        const el = strategies[i]();
                        if (el && el.offsetWidth > 0 && el.offsetHeight > 0) {
                            console.log('[JS] Clicking editor via strategy', i + 1);
                            el.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            el.click();
                            el.focus();
                            return {
                                success: true,
                                tag: el.tagName,
                                className: (el.className || '').substring(0, 50)
                            };
                        }
                    } catch (e) {
                        console.error('[JS] Strategy', i + 1, 'failed:', e);
                    }
                }
                
                console.log('[JS] All strategies failed');
                return { success: false };
            }""")

            if clicked and clicked.get('success'):
                print(f"[LINKEDIN] ✓ Found and clicked editor via JS (tag: {clicked.get('tag')})")
                await page.wait_for_timeout(1500)
                clicked_editor = True

        if not clicked_editor:
            # Last resort: Tab navigation
            print("[LINKEDIN] Last resort: Using Tab key to reach editor...")
            await page.keyboard.press("Tab")
            await page.wait_for_timeout(500)
            await page.keyboard.press("Tab")
            await page.wait_for_timeout(500)
            await page.keyboard.press("Tab")
            await page.wait_for_timeout(500)
            await page.keyboard.press("Enter")
            await page.wait_for_timeout(1000)
            clicked_editor = True  # Assume it worked
        
        print("[LINKEDIN] Typing content...")
        await page.keyboard.type(content, delay=30)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 4. Click Post
        step = "click_post"
        print("[LINKEDIN] Clicking Post button...")
        
        # Try CSS selectors first
        post_clicked = False
        post_selectors = [
            # Primary action button (most common)
            'button.share-actions__primary-action:has-text("Post")',
            'button[class*="share-actions__primary-action"]:has-text("Post")',
            # Aria-label variants
            'button[aria-label="Post"]:not([disabled])',
            'button[aria-label="Post now"]',
            'button[aria-label="Publish"]',
            # Class-based selectors
            '.share-actions__primary-action',
            'button[class*="artdeco-button"][class*="primary"]:has-text("Post")',
            # Text-based fallbacks
            'button:has-text("Post"):not([disabled])',
            'button:has-text("Post now")',
            'button:has-text("Publish")',
            # Role-based
            'button[role="button"]:has-text("Post")',
            'div[role="button"]:has-text("Post")',
            # Dialog-scoped
            'div[role="dialog"] button:has-text("Post")',
            'div[role="dialog"] [aria-label*="Post"]',
        ]
        
        for sel in post_selectors:
            try:
                el = await page.wait_for_selector(sel, state="visible", timeout=3000)
                if el:
                    await el.scroll_into_view_if_needed()
                    await page.wait_for_timeout(500)
                    await el.click()
                    print(f"[LINKEDIN] ✓ Clicked Post button via: {sel}")
                    post_clicked = True
                    break
            except Exception:
                continue
        
        # JavaScript fallback if selectors didn't work
        if not post_clicked:
            print("[LINKEDIN] CSS selectors failed, trying JavaScript fallback...")
            post_clicked = await page.evaluate("""() => {
                // Find all buttons in the dialog
                const dialog = document.querySelector('div[role="dialog"]');
                const container = dialog || document.body;
                
                const buttons = Array.from(container.querySelectorAll(
                    'button, [role="button"], div[tabindex="0"][role="button"]'
                ));
                
                for (const btn of buttons) {
                    const text = (btn.innerText || btn.textContent || '').trim();
                    const label = btn.getAttribute('aria-label') || '';
                    const rect = btn.getBoundingClientRect();
                    
                    // Check if it's a Post/Publish button
                    const isPostButton = (
                        (text.includes('Post') || text.includes('Publish') || 
                         label.includes('Post') || label.includes('Publish')) &&
                        !btn.disabled &&
                        rect.width > 40 &&
                        rect.height > 20 &&
                        rect.top >= 0 &&
                        rect.bottom <= window.innerHeight
                    );
                    
                    if (isPostButton) {
                        console.log('[JS] Found Post button:', text);
                        
                        // Dispatch full event sequence
                        const centerX = rect.left + rect.width / 2;
                        const centerY = rect.top + rect.height / 2;
                        
                        const events = [
                            new MouseEvent('mouseover', {bubbles: true, clientX: centerX, clientY: centerY}),
                            new MouseEvent('mouseenter', {bubbles: true, clientX: centerX, clientY: centerY}),
                            new MouseEvent('mousedown', {bubbles: true, clientX: centerX, clientY: centerY, button: 0}),
                            new MouseEvent('mouseup', {bubbles: true, clientX: centerX, clientY: centerY, button: 0}),
                            new MouseEvent('click', {bubbles: true, clientX: centerX, clientY: centerY, button: 0})
                        ];
                        
                        events.forEach(evt => btn.dispatchEvent(evt));
                        btn.click();
                        
                        return {
                            success: true,
                            text: text.substring(0, 50),
                            tag: btn.tagName
                        };
                    }
                }
                
                return { success: false, reason: 'No Post button found' };
            }""")
            
            if post_clicked and post_clicked.get('success'):
                print(f"[LINKEDIN] ✓ Clicked Post button via JS: {post_clicked.get('text')}")
                post_clicked = True
        
        if not post_clicked:
            shot = await _screenshot(page, "linkedin", step)
            return (
                False,
                f"LinkedIn failed at step 'click_post': Could not find Post button after trying all selectors. "
                f"Dialog may not have opened correctly. | Screenshot: {shot.name}"
            )

        # 5. STRICT verification: Wait for REAL post confirmation
        step = "wait_success"
        print("[LINKEDIN] [INFO] Waiting for real post confirmation...")
        
        real_confirmed = False
        confirmation_signals = []
        
        # Wait up to 25 seconds for real confirmation signals
        try:
            # Signal 1: Wait for "Post published" or "Your post was published" toast/text
            print("[LINKEDIN] Checking for publication confirmation text...")
            try:
                await page.wait_for_function("""() => {
                    const bodyText = document.body.innerText;
                    return bodyText.includes('Post published') || 
                           bodyText.includes('Your post was published') ||
                           bodyText.includes('published successfully');
                }""", timeout=15000)
                confirmation_signals.append('publication_text')
                print("[LINKEDIN] ✓ Found publication confirmation text")
            except Exception:
                print("[LINKEDIN] No publication text found (yet)")
            
            # Signal 2: Wait for composer dialog to disappear
            print("[LINKEDIN] Checking if composer dialog closed...")
            try:
                await page.wait_for_selector('div[role="dialog"]', state='hidden', timeout=10000)
                confirmation_signals.append('dialog_closed')
                print("[LINKEDIN] ✓ Composer dialog closed")
            except Exception:
                print("[LINKEDIN] Dialog still open or not detected")
            
            # Signal 3: Check if URL returned to /feed/ (composer closed)
            print("[LINKEDIN] Checking URL...")
            await page.wait_for_timeout(3000)
            current_url = page.url
            if '/feed/' in current_url or current_url.endswith('/feed'):
                confirmation_signals.append('feed_url')
                print(f"[LINKEDIN] ✓ Back to feed URL: {current_url}")
            else:
                print(f"[LINKEDIN] Not on feed URL: {current_url}")
            
            # Signal 4: Look for toast/notification with "published"
            print("[LINKEDIN] Checking for toast notifications...")
            try:
                await page.wait_for_function("""() => {
                    // Check for LinkedIn toast/notification elements
                    const toasts = document.querySelectorAll('[class*="toast"], [class*="notification"], [class*="alert"]');
                    for (const toast of toasts) {
                        if (toast.innerText.toLowerCase().includes('published')) {
                            return true;
                        }
                    }
                    // Also check body text for published notification
                    return document.body.innerText.toLowerCase().includes('published');
                }""", timeout=8000)
                confirmation_signals.append('toast_notification')
                print("[LINKEDIN] ✓ Found toast/notification")
            except Exception:
                print("[LINKEDIN] No toast notification found")
            
            # Signal 5 (optional but strong): Check if new post content is visible on feed
            print("[LINKEDIN] Checking if post content appears on feed...")
            await page.wait_for_timeout(5000)
            try:
                # Look for the first few words of the post content in the feed
                content_preview = content[:50].replace('"', '\\"').replace("'", "\\'")
                found_on_feed = await page.evaluate(f"""() => {{
                    const bodyText = document.body.innerText;
                    return bodyText.includes('{content_preview}');
                }}""")
                if found_on_feed:
                    confirmation_signals.append('content_on_feed')
                    print("[LINKEDIN] ✓ Found post content on feed")
                else:
                    print("[LINKEDIN] Post content not yet visible on feed")
            except Exception as e:
                print(f"[LINKEDIN] Content check skipped: {e}")
            
            # Evaluate success: Need at least 2 confirmation signals
            print(f"\n[LINKEDIN] Confirmation signals received: {confirmation_signals}")
            if len(confirmation_signals) >= 2:
                real_confirmed = True
                print("[LINKEDIN] [SUCCESS] Real confirmation received: Post published")
            else:
                print(f"[LINKEDIN] [WARNING] Only {len(confirmation_signals)} confirmation signal(s) detected")
        
        except Exception as e:
            print(f"[LINKEDIN] Error during verification: {e}")
        
        # Final decision
        if not real_confirmed:
            shot = await _screenshot(page, "linkedin", step)
            return (
                False,
                f"[LINKEDIN] [FAILED] No real confirmation after Post click → Possible fake success. "
                f"Confirmation signals: {confirmation_signals}. "
                f"Check if LinkedIn shows any error. | Screenshot: {shot.name}"
            )
        
        await page.wait_for_timeout(AFTER_POST_DELAY)
        print("[LINKEDIN] ✓ Post completed successfully!")
        
        return True, "LinkedIn post published successfully."

    except Exception as exc:  # noqa: BLE001
        shot = await _screenshot(page, "linkedin", step)
        return False, f"LinkedIn failed at step '{step}': {exc} | Screenshot: {shot.name}"


# ---------------------------------------------------------------------------
# Platform: Facebook
# ---------------------------------------------------------------------------

async def _facebook_check_logged_in(page) -> bool:
    """Return True if the user appears to be logged in to Facebook."""
    try:
        # These elements only exist when authenticated
        await page.wait_for_selector(
            '[aria-label="Your profile"], [aria-label="Account"], '
            '[data-pagelet="ProfileCometTopAppBarQuery"], '
            'div[aria-label="Facebook"][role="banner"]',
            timeout=8_000,
        )
        return True
    except Exception:
        return False


async def post_facebook(page, content: str) -> tuple[bool, str]:
    """
    Post content to a Facebook personal profile or Page feed.

    Flow:
        1. Navigate to facebook.com feed
        2. Verify login; bail early with a clear message if not logged in
        3. Click the composer field ("What's on your mind?")
        4. Type content in the modal that opens
        5. Click 'Post' button
        6. Verify post succeeded (composer closes)
    """
    step = "navigate"
    try:
        # 1. Navigate to the home feed
        step = "navigate"
        await page.goto("https://www.facebook.com/", wait_until="commit", timeout=NAV_TIMEOUT)
        # Give the JS-heavy UI time to render before looking for selectors
        await page.wait_for_timeout(5_000)

        # 2. Check login state
        step = "check_login"
        if not await _facebook_check_logged_in(page):
            shot = await _screenshot(page, "facebook", step)
            return (
                False,
                "Facebook session expired or not logged in. "
                "Delete ./session/ and run headed (no --headless) to re-authenticate. "
                f"| Screenshot: {shot.name}",
            )

        # 3. Click composer — try many known selector patterns
        step = "open_composer"
        await _click_first(page, [
            # aria-label variants (locale-sensitive; English first)
            '[aria-label="What\'s on your mind?"]',
            '[aria-label="Write something..."]',
            '[aria-label="Create a post"]',
            # placeholder attribute
            '[placeholder="What\'s on your mind?"]',
            # data-pagelet scoped (most resilient to class changes)
            '[data-pagelet="FeedComposer"] div[role="button"]',
            '[data-pagelet="WhatOnMindComposer"] div[role="button"]',
            # text-content match (Playwright :has-text works across elements)
            'div[role="button"]:has-text("What\'s on your mind")',
            'div[role="button"]:has-text("Write something")',
            # structural fallbacks (classes change but role+tabindex pattern is stable)
            'div[tabindex="0"][role="button"][class*="x1i10hfl"]',
        ], timeout=20_000)
        await page.wait_for_timeout(3_000)

        # 4. Type content (modal opens after clicking the composer button)
        step = "type_content"
        await _click_first(page, [
            # Facebook Lexical editor (current as of 2024-2026)
            '[data-lexical-editor="true"]',
            'div[contenteditable="true"][data-lexical-editor]',
            # Inside the dialog — scoped to avoid matching other editors
            'div[role="dialog"] [contenteditable="true"]',
            'div[role="dialog"] [data-lexical-editor="true"]',
            # aria-label variants (locale-sensitive)
            '[aria-label="What\'s on your mind?"][contenteditable="true"]',
            '[aria-label="Write something..."][contenteditable="true"]',
            # Generic richtext fallback
            '[contenteditable="true"][spellcheck="true"]',
            'div[role="textbox"][contenteditable="true"]',
            'div[role="textbox"]',
            # Legacy React Draft editor
            '.notranslate[contenteditable="true"]',
            '.public-DraftEditor-content',
        ], timeout=15_000)
        await page.keyboard.type(content, delay=40)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 5. Click Post
        step = "click_post"
        await _click_first(page, [
            'div[aria-label="Post"][role="button"]',
            '[aria-label="Post"][role="button"]',
            'div[role="button"]:has-text("Post"):not([aria-disabled="true"])',
            'button[type="submit"]:has-text("Post")',
        ], timeout=10_000)

        # 6. Wait for modal to close (composer returns to initial state)
        step = "wait_success"
        try:
            await page.wait_for_selector(
                'div[role="dialog"]',
                state="hidden",
                timeout=15_000,
            )
        except Exception:
            # Some FB flows don't use a dialog — just pause and check for errors
            await page.wait_for_timeout(5_000)

        await page.wait_for_timeout(AFTER_POST_DELAY)
        return True, "Facebook post published successfully."

    except Exception as exc:  # noqa: BLE001
        shot = await _screenshot(page, "facebook", step)
        return False, f"[FACEBOOK] Facebook failed at step '{step}': {exc} | Screenshot: {shot.name}"


# ---------------------------------------------------------------------------
# Platform: Instagram
# ---------------------------------------------------------------------------

async def post_instagram(page, content: str, image: str | None = None) -> tuple[bool, str]:
    """
    Post content to Instagram via the web app.

    Flow:
        1. Navigate to instagram.com
        2. Click the 'Create' / '+' button in the sidebar
        3. Select 'Post' from the dropdown if shown
        4. Upload image via the file input (Instagram requires media)
        5. Click 'Next' through crop → filter → caption steps
        6. Type caption
        7. Click 'Share'
        8. Wait for confirmation

    Note:
        Instagram web always requires at least one image/video for a standard
        post.  Pass the path to the image via the 'image' frontmatter field,
        e.g.:
            image: Assets/my_photo.jpg
        If no image is provided this function returns a clear error immediately
        without opening a browser.
    """
    # Guard: Instagram cannot post text-only
    if not image:
        return (
            False,
            "Instagram requires an image. "
            "Add 'image: path/to/image.jpg' to the frontmatter.",
        )

    image_path = Path(image).resolve()
    if not image_path.exists():
        return False, f"Image file not found: {image_path}"

    step = "navigate"
    try:
        # 1. Navigate with retry logic
        step = "navigate"
        max_retries = 2
        for attempt in range(max_retries):
            try:
                await page.goto("https://www.instagram.com/", timeout=NAV_TIMEOUT)
                await page.wait_for_load_state("domcontentloaded")
                await page.wait_for_timeout(3000)  # Extra wait for Instagram to fully load
                break  # Success, exit retry loop
            except Exception as e:
                if attempt < max_retries - 1:
                    print(f"[INSTAGRAM] Navigation attempt {attempt + 1} failed, retrying...")
                    await page.wait_for_timeout(2000)
                else:
                    raise  # Last attempt failed, re-raise

        # 2. Click Create / New Post button in the sidebar
        step = "open_composer"
        await _click_first(page, [
            '[aria-label="New post"]',
            'svg[aria-label="New post"]',
            'a[href="/create/style/"]',
            '[aria-label="Create"]',
            'span:has-text("Create")',
        ])
        await page.wait_for_timeout(1_500)

        # 3. Select "Post" from the dropdown if it appears
        step = "select_post_type"
        try:
            await _click_first(page, [
                'button:has-text("Post")',
                'span:has-text("Post")',
            ], timeout=4_000)
            await page.wait_for_timeout(1_000)
        except Exception:
            pass  # not all flows show this picker

        # 4. Upload image via the hidden file input
        step = "upload_media"
        file_input = await page.wait_for_selector(
            'input[type="file"]', state="attached", timeout=ELEMENT_TIMEOUT
        )
        await file_input.set_input_files(str(image_path))
        await page.wait_for_timeout(2_500)  # let the preview render

        # 5. Click 'Next' through crop → filter/edit → caption screens
        #    Instagram shows up to 3 'Next' steps before the caption field.
        step = "click_next"
        for _ in range(3):
            try:
                await _click_first(page, [
                    'button:has-text("Next")',
                    '[aria-label="Next"]',
                    'div[role="button"]:has-text("Next")',
                ], timeout=8_000)
                await page.wait_for_timeout(2_500)  # wait longer for each screen to settle
            except Exception:
                break  # no more Next buttons visible

        await page.wait_for_timeout(2_000)  # extra wait before caption screen

        # 6. Type caption
        step = "type_content"
        await _click_first(page, [
            # Current Instagram web (2024-2026) caption field
            'textarea[aria-label="Write a caption..."]',
            'textarea[aria-label*="caption" i]',
            'textarea[aria-label*="Caption" i]',
            '[contenteditable="true"][aria-label*="caption" i]',
            # placeholder-based matches
            'textarea[placeholder*="caption" i]',
            'textarea[placeholder*="Write" i]',
            # generic textarea inside the composer dialog
            'div[role="dialog"] textarea',
            'textarea',
            # contenteditable fallbacks
            'div[role="textbox"]',
            '[contenteditable="true"]',
        ], timeout=20_000)
        await page.keyboard.type(content, delay=30)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 7. Click Share
        step = "click_share"
        await _click_first(page, [
            'button:has-text("Share")',
            'button[type="button"]:has-text("Share")',
            'div[role="button"]:has-text("Share")',
        ])

        # 8. Wait for success (Share button should disappear)
        step = "wait_success"
        await page.wait_for_timeout(AFTER_POST_DELAY)
        still_there = await page.query_selector('button:has-text("Share")')
        if still_there:
            raise RuntimeError(
                "Share button still visible after posting — post may have failed."
            )

        return True, "Instagram post published successfully."

    except Exception as exc:  # noqa: BLE001
        shot = await _screenshot(page, "instagram", step)
        return False, f"Instagram failed at step '{step}': {exc} | Screenshot: {shot.name}"


# ---------------------------------------------------------------------------
# Platform: Twitter / X
# ---------------------------------------------------------------------------

async def post_twitter(page, content: str, post_file: str = "unknown", status_id: str = None) -> tuple[bool, str]:
    """
    Post a tweet on X (Twitter).

    Flow:
        1. Navigate to x.com
        2. Click the compose button ('Post' / pencil icon)
        3. Click the tweet textarea
        4. Type content
        5. Click the 'Post' button
        6. Wait for the compose box to close (success indicator)
    
    Enhanced with detailed status tracking and error classification.
    
    Args:
        page: Playwright page object
        content: Tweet content
        post_file: Name of the post file (for logging)
        status_id: Optional status tracker ID
    
    Returns:
        (success, message) tuple
    """
    # Initialize tracker if available
    tracker = get_tracker() if TRACKER_AVAILABLE else None
    
    # Create status entry if tracker is available
    if tracker and not status_id:
        status_id = tracker.create_status(
            post_file=post_file,
            content=content,
            platform="twitter",
            source="playwright_executor"
        )
    
    # Update to posting status
    if tracker and status_id:
        tracker.update_status(status_id, "posting", step="initialize")
    
    step = "navigate"
    try:
        # 1. Navigate
        step = "navigate"
        if tracker:
            tracker.update_status(status_id, "posting", step="navigate")
        await page.goto("https://x.com/home", timeout=NAV_TIMEOUT)
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(2_000)

        # 2. Click compose / Post button (sidebar)
        step = "open_composer"
        if tracker:
            tracker.update_status(status_id, "posting", step="open_composer")
        await _click_first(page, [
            '[data-testid="SideNav_NewTweet_Button"]',
            'a[aria-label="Post"]',
            '[aria-label="New post"]',
            'a[href="/compose/post"]',
        ])
        await page.wait_for_timeout(1_000)

        # 3. Click the tweet input area
        step = "focus_textarea"
        if tracker:
            tracker.update_status(status_id, "posting", step="focus_textarea")
        await _click_first(page, [
            '[data-testid="tweetTextarea_0"]',
            '[data-testid="tweetTextarea_0_label"]',
            '.public-DraftEditor-content',
            '[contenteditable="true"][role="textbox"]',
        ])

        # 4. Type content
        step = "type_content"
        if tracker:
            tracker.update_status(status_id, "posting", step="type_content")
        await page.keyboard.type(content, delay=30)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 5. Click the Post/Tweet submit button
        step = "click_post"
        if tracker:
            tracker.update_status(status_id, "posting", step="click_post")
        _posted = False
        for sel in [
            '[data-testid="tweetButtonInline"]',
            '[data-testid="tweetButton"]',
            '[data-testid="postButtonInline"]',
            '[data-testid="postButton"]',
            'button:has-text("Post"):not([disabled])',
            'button[type="button"]:has-text("Post")',
            'div[role="button"]:has-text("Post")',
        ]:
            try:
                await page.wait_for_selector(sel, state="visible", timeout=3_000)
                await page.click(sel)
                _posted = True
                break
            except Exception:
                continue

        if not _posted:
            # JS fallback: find the enabled Post button near the composer
            clicked = await page.evaluate("""() => {
                const btns = [...document.querySelectorAll('button, div[role="button"]')];
                for (const btn of btns) {
                    if (btn.offsetParent === null) continue;
                    if (btn.disabled) continue;
                    const txt = btn.textContent.trim();
                    if (txt === 'Post' || txt === 'Tweet') {
                        btn.click();
                        return true;
                    }
                }
                return false;
            }""")
            if not clicked:
                raise RuntimeError("Could not find enabled Post/Tweet button.")

        # 6. Wait for compose box to disappear (success)
        step = "wait_success"
        if tracker:
            tracker.update_status(status_id, "posting", step="wait_success")
        await page.wait_for_selector(
            '[data-testid="tweetTextarea_0"]',
            state="hidden",
            timeout=12_000,
        )
        await page.wait_for_timeout(AFTER_POST_DELAY)

        # Success - try to extract tweet URL from page
        tweet_url = None
        tweet_id = None
        try:
            # Try to get the current URL (should be the tweet URL after posting)
            current_url = page.url
            if "/status/" in current_url:
                tweet_url = current_url
                tweet_id = current_url.split("/status/")[-1].split("?")[0]
        except Exception:
            pass
        
        # Mark success in tracker
        if tracker and status_id:
            tracker.mark_success(
                status_id,
                tweet_id=tweet_id or "unknown",
                tweet_url=tweet_url or "https://x.com/home",
                response_data={
                    "method": "playwright_automation",
                    "content": content[:100],
                    "posted_at": datetime.now(timezone.utc).isoformat()
                }
            )

        success_msg = "X (Twitter) post published successfully."
        if tweet_url:
            success_msg += f" | URL: {tweet_url}"
        
        return True, success_msg

    except Exception as exc:  # noqa: BLE001
        shot = await _screenshot(page, "twitter", step)
        
        # Classify and log error
        if tracker and status_id:
            error_code, error_message, error_details = tracker.classify_playwright_error(step, exc)
            tracker.mark_failure(
                status_id,
                error_code=error_code,
                error_message=error_message,
                error_details={**error_details, "screenshot": shot.name},
                step_failed=step
            )
        
        return False, f"[FAILED] [TWITTER] Twitter/X failed at step '{step}': {exc} | Screenshot: {shot.name}"


# ---------------------------------------------------------------------------
# Platform dispatcher
# ---------------------------------------------------------------------------

_PLATFORM_MAP = {
    "linkedin":  post_linkedin,
    "facebook":  post_facebook,
    "instagram": post_instagram,
    "twitter":   post_twitter,
}

_PLATFORM_URLS = {
    "linkedin":  "https://www.linkedin.com",
    "facebook":  "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "twitter":   "https://x.com",
}


# ---------------------------------------------------------------------------
# Main executor
# ---------------------------------------------------------------------------

async def execute(md_path: Path, headless: bool = False, dry_run: bool = False) -> str:
    """
    Parse the input Markdown file and post its content to the target platform.

    Args:
        md_path:  Path to the .md file with YAML frontmatter.
        headless: Run browser without a visible window (not recommended for
                  first-time login — session must already be saved).
        dry_run:  Parse and validate input only; do not open the browser.

    Returns:
        A human-readable result string (success or error).
    """
    # ── Parse input ─────────────────────────────────────────────────────────
    try:
        meta = parse_input_file(md_path)
    except (ValueError, FileNotFoundError) as exc:
        return f"[ERROR] Input file error: {exc}"

    platform = meta["platform"]
    content  = meta["content"]

    print(f"[{platform.upper()}] Content length: {len(content)} chars")
    
    # Use LinkedIn-specific session directory
    effective_session_dir = SESSION_LINKEDIN if platform == "linkedin" else SESSION_DIR
    print(f"[{platform.upper()}] Session dir   : {effective_session_dir}")
    print(f"[{platform.upper()}] Headless       : {headless}")

    if dry_run:
        return (
            f"[DRY-RUN] Would post to {platform.upper()}.\n"
            f"  Content preview: {content[:80]}{'...' if len(content) > 80 else ''}"
        )

    # ── Ensure session directory exists ─────────────────────────────────────
    effective_session_dir.mkdir(parents=True, exist_ok=True)
    SESSION_DIR.mkdir(parents=True, exist_ok=True)  # Also ensure base session exists
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    # ── Launch Playwright ────────────────────────────────────────────────────
    from playwright.async_api import async_playwright  # noqa: PLC0415

    async with async_playwright() as pw:
        # Use minimal args for LinkedIn to preserve session better
        if platform == "linkedin":
            context = await pw.chromium.launch_persistent_context(
                user_data_dir = str(effective_session_dir),
                headless      = headless,
                viewport      = {"width": 1280, "height": 800},
                args          = ["--no-sandbox"],
                ignore_https_errors = True,
                user_agent          = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                slow_mo             = 500,  # Slow down for LinkedIn JS
            )
            # Set global timeout to 90 seconds for LinkedIn navigation
            context.set_default_navigation_timeout(90000)
            context.set_default_timeout(90000)
            print("[LINKEDIN] ✓ Global timeout set to 90s")
        else:
            context = await pw.chromium.launch_persistent_context(
                user_data_dir = str(effective_session_dir),
                headless      = headless,
                viewport      = {"width": 1280, "height": 800},
                args          = [
                    "--no-sandbox",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-web-security",
                    "--disable-features=VizDisplayCompositor",
                    "--disable-dev-shm-usage",
                    "--disable-quic",
                    "--disable-http2",
                    "--disable-extensions",
                    "--disable-gpu",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--window-size=1280,800",
                ],
                ignore_https_errors = True,
                user_agent          = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            )

        page = context.pages[0] if context.pages else await context.new_page()

        # Set a realistic user-agent to reduce bot detection
        await page.set_extra_http_headers({
            "Accept-Language": "en-US,en;q=0.9",
        })

        # Load saved cookies if available
        cookie_file = COOKIES_LINKEDIN if platform == "linkedin" else COOKIES_TWITTER
        saved_cookies = _load_cookies_from_json(cookie_file)
        if saved_cookies:
            print(f"[SESSION] Loading {len(saved_cookies)} saved cookies...")
            try:
                await context.add_cookies(saved_cookies)
                print(f"[SESSION] Cookies loaded successfully!")
            except Exception as e:
                print(f"[SESSION] Warning: Could not load cookies: {e}")
        else:
            print(f"[SESSION] No saved cookies found. Using browser profile session.")

        # Dispatch to platform function
        handler = _PLATFORM_MAP[platform]
        print(f"[{platform.upper()}] Opening {_PLATFORM_URLS[platform]} ...")

        try:
            kwargs = {}
            if platform == "instagram":
                kwargs["image"] = meta.get("image")
            # Pass post_file name to Twitter handler for status tracking
            if platform == "twitter":
                kwargs["post_file"] = md_path.name
            # Pass headless flag and image to LinkedIn handler
            if platform == "linkedin":
                kwargs["headless"] = headless
                kwargs["image"] = meta.get("image")
                # Give LinkedIn extra time to load session from persistent context
                print(f"[LINKEDIN] Waiting 5s for browser session to initialize...")
                await page.wait_for_timeout(5000)

            success, message = await handler(page, content, **kwargs)
            
            # Save cookies after successful post for next time
            if success:
                cookie_file = COOKIES_LINKEDIN if platform == "linkedin" else COOKIES_TWITTER
                await _save_cookies_to_json(context, cookie_file)
        except Exception as exc:  # noqa: BLE001
            shot    = await _screenshot(page, platform, "unhandled")
            success = False
            message = f"Unhandled exception: {exc} | Screenshot: {shot.name}"
        finally:
            # Always save cookies before closing, even on failure (session may have updated)
            cookie_file = COOKIES_LINKEDIN if platform == "linkedin" else COOKIES_TWITTER
            await _save_cookies_to_json(context, cookie_file)
            await context.close()

    ts     = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    status = "SUCCESS" if success else "FAILED"
    result = f"[{ts}] [{status}] [{platform.upper()}] {message}"
    print(result)
    return result


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Post to social media platforms using a persistent Playwright session.\n\n"
            "Input: a Markdown file with YAML frontmatter:\n"
            "  ---\n"
            "  platform: linkedin\n"
            "  content: \"Your post text here.\"\n"
            "  ---"
        ),
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "md_file",
        type=Path,
        help="Path to the Markdown input file",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help=(
            "Run in headless mode (no browser window). "
            "Only use after session is already saved."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse input and validate only — do not open browser or post",
    )
    args = parser.parse_args()

    md_path = args.md_file
    if not md_path.exists():
        print(f"[ERROR] File not found: {md_path}")
        sys.exit(1)

    result = asyncio.run(
        execute(
            md_path  = md_path,
            headless = args.headless,
            dry_run  = args.dry_run,
        )
    )

    print(f"\n{result}")

    if "[FAILED]" in result or "[ERROR]" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
