"""
session_manager.py - Social Media Session Manager
===================================================
Manages login sessions for LinkedIn, Twitter, and other platforms.
Run this ONCE per platform to save cookies, then automated posting will work.

Usage:
    python session_manager.py linkedin    # Login to LinkedIn and save cookies
    python session_manager.py twitter     # Login to Twitter and save cookies
    python session_manager.py all         # Login to all platforms

Cookies are saved to:
    - cookies_linkedin.json
    - cookies_twitter.json
"""

import asyncio
import sys
import json
from pathlib import Path
from playwright.async_api import async_playwright

# Paths
BASE_DIR = Path(__file__).resolve().parent
SESSION_DIR = BASE_DIR / "session"
SESSION_LINKEDIN = BASE_DIR / "session_linkedin"
COOKIES_TWITTER = BASE_DIR / "cookies_twitter.json"
COOKIES_LINKEDIN = BASE_DIR / "cookies_linkedin.json"

# Platform URLs
PLATFORM_URLS = {
    "linkedin": "https://www.linkedin.com/",
    "twitter": "https://x.com/",
}

# Session directories
SESSION_DIRS = {
    "linkedin": SESSION_LINKEDIN,
    "twitter": SESSION_DIR,
}

# Cookie files
COOKIE_FILES = {
    "linkedin": COOKIES_LINKEDIN,
    "twitter": COOKIES_TWITTER,
}

async def save_platform_session(platform: str):
    """Open browser for a platform, let user login, then save cookies."""
    
    url = PLATFORM_URLS[platform]
    session_dir = SESSION_DIRS[platform]
    cookie_file = COOKIE_FILES[platform]
    
    session_dir.mkdir(parents=True, exist_ok=True)
    
    print("=" * 70)
    print(f"  {platform.upper()} SESSION MANAGER")
    print("=" * 70)
    print()
    print(f"This will open {platform} in a browser window.")
    print("Please login manually, then wait for session save.")
    print()
    print("Steps:")
    print(f"  1. Browser opens → Go to {platform}")
    print("  2. Login with your credentials")
    print("  3. ✓ IMPORTANT: Check 'Keep me signed in' / 'Remember me'")
    print("  4. Wait for your feed/homepage to load")
    print("  5. Script auto-saves cookies after detecting login")
    print()
    input(f"Press ENTER to start {platform} login...")
    print()

    async with async_playwright() as pw:
        # Launch browser
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(session_dir),
            headless=False,  # MUST be visible for manual login
            viewport={"width": 1280, "height": 800},
            args=["--no-sandbox"],
            ignore_https_errors=True,
        )

        page = context.pages[0] if context.pages else await context.new_page()

        print(f"[*] Opening {url}...")
        try:
            await page.goto(url, timeout=60000)
            print("[✓] Page loaded")
        except Exception as e:
            print(f"[!] Error loading page: {e}")
            print("[*] Continuing anyway - you can navigate manually...")

        print()
        print("=" * 70)
        print(f"  NOW LOGIN IN THE BROWSER WINDOW")
        print("=" * 70)
        print()
        print("Waiting 120 seconds for you to login...")
        print("Timer starts now →")
        print()

        # Wait 120 seconds for user to login
        logged_in = False
        
        # Detect login based on URL patterns
        if platform == "linkedin":
            # LinkedIn: feed URL indicates logged in
            for i in range(120, 0, -5):
                await asyncio.sleep(5)
                try:
                    current_url = page.url
                    if "linkedin.com/feed" in current_url or \
                       ("linkedin.com" in current_url and "login" not in current_url and "signin" not in current_url):
                        print(f"\n[✓] Detected you're logged in! URL: {current_url}")
                        print("[*] Waiting 10 more seconds to ensure session is stable...")
                        await asyncio.sleep(10)
                        logged_in = True
                        break
                    else:
                        print(f"  [{120-i}s/120s] Still waiting... Current: {current_url}")
                except:
                    print(f"  [{120-i}s/120s] Still waiting...")
        
        elif platform == "twitter":
            # Twitter: home or feed URL indicates logged in
            for i in range(120, 0, -5):
                await asyncio.sleep(5)
                try:
                    current_url = page.url
                    if "x.com/home" in current_url or \
                       "twitter.com/home" in current_url or \
                       "x.com/" == current_url or \
                       "twitter.com/" == current_url:
                        print(f"\n[✓] Detected you're logged in! URL: {current_url}")
                        print("[*] Waiting 10 more seconds to ensure session is stable...")
                        await asyncio.sleep(10)
                        logged_in = True
                        break
                    else:
                        print(f"  [{120-i}s/120s] Still waiting... Current: {current_url}")
                except:
                    print(f"  [{120-i}s/120s] Still waiting...")

        if not logged_in:
            print()
            print("[!] Timeout - Login not detected in time.")
            print("[*] But saving session anyway in case partial login worked...")

        print()
        print("[*] Saving session cookies...")

        # Save cookies to JSON file
        try:
            cookies = await context.cookies()
            with open(cookie_file, 'w', encoding='utf-8') as f:
                json.dump(cookies, f, indent=2, ensure_ascii=False)
            
            print("[✓] Session saved successfully!")
            print(f"    Location: {cookie_file}")
            print(f"    Cookies saved: {len(cookies)}")
            
        except Exception as e:
            print(f"[!] Error saving session: {e}")
            print("[*] Session data is still saved in the browser profile")

        print()
        print("=" * 70)
        print("  SESSION SAVE COMPLETE")
        print("=" * 70)
        print()
        print(f"Your {platform} session is now saved!")
        print("The automated posting system will use this session.")
        print("You won't need to login again unless the session expires.")
        print()

        await context.close()


async def main():
    if len(sys.argv) < 2:
        print("Usage:")
        print("  python session_manager.py linkedin    # Login to LinkedIn")
        print("  python session_manager.py twitter     # Login to Twitter")
        print("  python session_manager.py all         # Login to all platforms")
        print()
        print("Example:")
        print("  python session_manager.py linkedin")
        sys.exit(1)
    
    action = sys.argv[1].lower()
    
    if action == "all":
        platforms = ["linkedin", "twitter"]
    elif action in PLATFORM_URLS:
        platforms = [action]
    else:
        print(f"Unknown platform: {action}")
        print(f"Supported: {', '.join(PLATFORM_URLS.keys())}")
        sys.exit(1)
    
    for platform in platforms:
        await save_platform_session(platform)
        print()
        if len(platforms) > 1:
            print("=" * 70)
            print("  Moving to next platform...")
            print("=" * 70)
            print()
            await asyncio.sleep(2)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n[!] Cancelled by user")
        sys.exit(0)
    except Exception as e:
        print(f"\n[!] Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
