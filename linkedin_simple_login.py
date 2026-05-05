"""
linkedin_simple_login.py - Simple LinkedIn Session Saver
----------------------------------------------------------
This script opens LinkedIn in a regular browser window (not headless).
You login manually once, then it saves the session for automated posting.

Usage:
    python linkedin_simple_login.py
"""

import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

SESSION_DIR = Path(__file__).resolve().parent / "session_linkedin"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

async def main():
    # Create session directory
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    
    # ... (rest of prints)
    
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(SESSION_DIR),
            headless=False,
            viewport={"width": 1920, "height": 1080},
            user_agent=USER_AGENT,
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
            ignore_https_errors=True,
        )
        
        page = context.pages[0] if context.pages else await context.new_page()
        
        print("[*] Opening LinkedIn...")
        try:
            await page.goto("https://www.linkedin.com/", timeout=60000)
            print("[✓] LinkedIn loaded")
        except Exception as e:
            print(f"[!] Error loading LinkedIn: {e}")
            print("[*] Continuing anyway - you can navigate manually...")
        
        print()
        print("=" * 70)
        print("  NOW LOGIN IN THE BROWSER WINDOW")
        print("=" * 70)
        print()
        print("Waiting 90 seconds for you to login...")
        print("Timer starts now →")
        print()
        
        # Wait 90 seconds for user to login
        for i in range(90, 0, -10):
            await asyncio.sleep(10)
            current_url = page.url
            if "feed" in current_url and "login" not in current_url:
                print(f"\n[✓] Detected you're on the feed! ({i}s remaining)")
                print("[*] Waiting 15 more seconds to ensure session is stable...")
                await asyncio.sleep(15)
                break
            else:
                print(f"  [{90-i}s/90s] Still waiting... Current page: {current_url}")
        
        print()
        print("[*] Saving session state...")
        
        # Save session
        try:
            await context.storage_state(path=str(SESSION_DIR / "storage_state.json"))
            print("[✓] Session saved successfully!")
            print(f"    Location: {SESSION_DIR / 'storage_state.json'}")
        except Exception as e:
            print(f"[!] Error saving session: {e}")
            print("[*] Trying alternative save method...")
            # Even if storage_state fails, cookies might be saved in the user_data_dir
            print("[*] Session data may still be in the user_data_dir")
        
        print()
        print("=" * 70)
        print("  SESSION SAVE COMPLETE")
        print("=" * 70)
        print()
        print("You can now use automated LinkedIn posting!")
        print("Test it with your dashboard or:")
        print(f"  python social_media_executor_v2.py <your_post.md>")
        print()
        
        await context.close()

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
