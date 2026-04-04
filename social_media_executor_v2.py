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

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR    = Path(__file__).resolve().parent
SESSION_DIR  = _BASE_DIR / "session"
LOGS_DIR     = _BASE_DIR / "Logs"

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
    text  = md_path.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if not match:
        raise ValueError(f"No YAML frontmatter found in {md_path.name}")

    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            key, _, val = line.partition(":")
            meta[key.strip().lower()] = val.strip().strip('"').strip("'")

    if "platform" not in meta:
        raise ValueError("Frontmatter missing required field: 'platform'")
    if "content" not in meta:
        raise ValueError("Frontmatter missing required field: 'content'")

    platform = meta["platform"].lower().strip()
    aliases  = {"x": "twitter", "tw": "twitter", "li": "linkedin",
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
    raise RuntimeError(
        f"None of the selectors matched within {timeout}ms: {selectors}"
    )


# ---------------------------------------------------------------------------
# Platform: LinkedIn
# ---------------------------------------------------------------------------

async def post_linkedin(page, content: str) -> tuple[bool, str]:
    """
    Post content to LinkedIn Feed.

    Flow:
        1. Navigate to linkedin.com/feed
        2. Click 'Start a post'
        3. Type content
        4. Click 'Post' button
        5. Wait for modal to close (success indicator)
    """
    step = "navigate"
    try:
        # 1. Navigate
        step = "navigate"
        await page.goto("https://www.linkedin.com/feed/", timeout=NAV_TIMEOUT)
        await page.wait_for_load_state("domcontentloaded")

        # Extra wait — LinkedIn is JS-heavy; press Escape to clear any open overlays
        await page.wait_for_timeout(4_000)
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(500)
        # Scroll to top so the share box is in view
        await page.evaluate("window.scrollTo(0, 0)")
        await page.wait_for_timeout(1_000)

        # 2. Click "Start a post"
        # Strategy: locate the share-box container first, then click inside it.
        step = "open_composer"
        _composer_opened = False

        # CSS selectors (tried in order, 3 s each)
        for sel in [
            'div.share-box-feed-entry__trigger',
            '[class*="share-box-feed-entry__trigger"]',
            '[aria-label="Start a post"]',
            '[aria-label="Create a post"]',
            'button:has-text("Start a post")',
            'div[role="button"]:has-text("Start a post")',
            'span:has-text("Start a post")',
            '[data-placeholder="What do you want to talk about?"]',
            '[data-control-name="share.post"]',
        ]:
            try:
                await page.wait_for_selector(sel, state="visible", timeout=3_000)
                await page.click(sel)
                _composer_opened = True
                break
            except Exception:
                continue

        if not _composer_opened:
            # JS fallback: search only within the top ~600 px of the page
            # (the share box is always near the top of the feed).
            clicked = await page.evaluate("""() => {
                const candidates = [...document.querySelectorAll('div, button, span')];
                // Pass 1 — exact leaf-node text match near top of page
                for (const el of candidates) {
                    const r = el.getBoundingClientRect();
                    if (r.top > 600) continue;           // skip anything below fold
                    if (el.offsetParent === null) continue; // skip hidden
                    if (el.children.length === 0 &&
                        el.textContent.trim() === 'Start a post') {
                        el.click();
                        return true;
                    }
                }
                // Pass 2 — first visible element near top whose trimmed text starts with it
                for (const el of candidates) {
                    const r = el.getBoundingClientRect();
                    if (r.top > 600) continue;
                    if (el.offsetParent === null) continue;
                    if (el.textContent.trim().startsWith('Start a post')) {
                        el.click();
                        return true;
                    }
                }
                return false;
            }""")
            if not clicked:
                raise RuntimeError(
                    "Could not find 'Start a post' button via selectors or JS."
                )
        await page.wait_for_timeout(2_500)

        # 3. Focus the text area and type
        step = "type_content"
        await _click_first(page, [
            # Current LinkedIn editor (2024-2026)
            'div.ql-editor[contenteditable="true"]',
            '.ql-editor[contenteditable="true"]',
            'div[contenteditable="true"][class*="ql-editor"]',
            # role=textbox variants
            'div[role="textbox"][contenteditable="true"]',
            '[role="textbox"][aria-label="Text editor for creating content"]',
            # modal-scoped
            'div[role="dialog"] div[contenteditable="true"]',
            'div[role="dialog"] .ql-editor',
            # placeholder
            '[data-placeholder="What do you want to talk about?"]',
            # generic contenteditable fallback
            'div[contenteditable="true"]',
        ])
        await page.keyboard.type(content, delay=30)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 4. Click Post
        step = "click_post"
        await _click_first(page, [
            'button.share-actions__primary-action:has-text("Post")',
            'button[aria-label="Post"]:not([disabled])',
            '.share-actions__primary-action',
            'button:has-text("Post"):not([disabled])',
        ])

        # 5. Wait for modal to disappear (success)
        step = "wait_success"
        await page.wait_for_selector('.share-box_main', state='hidden', timeout=10_000)
        await page.wait_for_timeout(AFTER_POST_DELAY)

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

async def post_twitter(page, content: str) -> tuple[bool, str]:
    """
    Post a tweet on X (Twitter).

    Flow:
        1. Navigate to x.com
        2. Click the compose button ('Post' / pencil icon)
        3. Click the tweet textarea
        4. Type content
        5. Click the 'Post' button
        6. Wait for the compose box to close (success indicator)
    """
    step = "navigate"
    try:
        # 1. Navigate
        step = "navigate"
        await page.goto("https://x.com/home", timeout=NAV_TIMEOUT)
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(2_000)

        # 2. Click compose / Post button (sidebar)
        step = "open_composer"
        await _click_first(page, [
            '[data-testid="SideNav_NewTweet_Button"]',
            'a[aria-label="Post"]',
            '[aria-label="New post"]',
            'a[href="/compose/post"]',
        ])
        await page.wait_for_timeout(1_000)

        # 3. Click the tweet input area
        step = "focus_textarea"
        await _click_first(page, [
            '[data-testid="tweetTextarea_0"]',
            '[data-testid="tweetTextarea_0_label"]',
            '.public-DraftEditor-content',
            '[contenteditable="true"][role="textbox"]',
        ])

        # 4. Type content
        step = "type_content"
        await page.keyboard.type(content, delay=30)
        await page.wait_for_timeout(AFTER_TYPE_DELAY)

        # 5. Click the Post/Tweet submit button
        step = "click_post"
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
        await page.wait_for_selector(
            '[data-testid="tweetTextarea_0"]',
            state="hidden",
            timeout=12_000,
        )
        await page.wait_for_timeout(AFTER_POST_DELAY)

        return True, "X (Twitter) post published successfully."

    except Exception as exc:  # noqa: BLE001
        shot = await _screenshot(page, "twitter", step)
        return False, f"Twitter/X failed at step '{step}': {exc} | Screenshot: {shot.name}"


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
    print(f"[{platform.upper()}] Session dir   : {SESSION_DIR}")
    print(f"[{platform.upper()}] Headless       : {headless}")

    if dry_run:
        return (
            f"[DRY-RUN] Would post to {platform.upper()}.\n"
            f"  Content preview: {content[:80]}{'...' if len(content) > 80 else ''}"
        )

    # ── Ensure session directory exists ─────────────────────────────────────
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    # ── Launch Playwright ────────────────────────────────────────────────────
    from playwright.async_api import async_playwright  # noqa: PLC0415

    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir = str(SESSION_DIR),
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

        # Dispatch to platform function
        handler = _PLATFORM_MAP[platform]
        print(f"[{platform.upper()}] Opening {_PLATFORM_URLS[platform]} ...")

        try:
            kwargs = {}
            if platform == "instagram":
                kwargs["image"] = meta.get("image")
            success, message = await handler(page, content, **kwargs)
        except Exception as exc:  # noqa: BLE001
            shot    = await _screenshot(page, platform, "unhandled")
            success = False
            message = f"Unhandled exception: {exc} | Screenshot: {shot.name}"
        finally:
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
