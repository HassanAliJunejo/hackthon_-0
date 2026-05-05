"""
linkedin_session_manager.py - LinkedIn Session Manager
=======================================================
This script handles manual LinkedIn login and saves cookies properly.
Run this ONCE to login, then the bot will use the saved session.

Usage:
    python linkedin_session_manager.py

Steps:
    1. Browser opens → Login to LinkedIn manually
    2. Wait for your feed to load
    3. Script auto-saves cookies to session_linkedin folder
    4. Close browser - you're done!

The saved session will be reused by the automated posting system.
"""

import asyncio
import sys
import json
from pathlib import Path
from playwright.async_api import async_playwright

# Separate folder for LinkedIn session
SESSION_LINKEDIN_DIR = Path(__file__).resolve().parent / "session_linkedin"

async def main():
    # Create session directory
    SESSION_LINKEDIN_DIR.mkdir(parents=True, exist_ok=True)

    print("=" * 70)
    print("  LINKEDIN SESSION MANAGER")
    print("=" * 70)
    print()
    print("This will open LinkedIn in a browser window.")
    print("Please login manually, then wait for session save.")
    print()
    print("Steps:")
    print("  1. Browser opens → Go to LinkedIn")
    print("  2. Login with email + password")
    print("  3. ✓ IMPORTANT: Check 'Keep me signed in'")
    print("  4. Wait for your feed to load")
    print("  5. Script auto-saves after detecting login")
    print()
    input("Press ENTER to start...")
    print()

    async with async_playwright() as pw:
        # Launch with minimal args to preserve session
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(SESSION_LINKEDIN_DIR),
            headless=False,  # MUST be visible for manual login
            viewport={"width": 1280, "height": 800},
            args=["--no-sandbox"],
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
        print("Waiting 120 seconds for you to login...")
        print("Timer starts now →")
        print()

        # Wait 120 seconds for user to login
        logged_in = False
        for i in range(120, 0, -5):
            await asyncio.sleep(5)
            try:
                current_url = page.url
                # Check if we're on the feed (logged in)
                if "linkedin.com/feed" in current_url or \
                   ("linkedin.com" in current_url and "login" not in current_url and "signin" not in current_url):
                    print(f"\n[✓] Detected you're logged in! URL: {current_url}")
                    print("[*] Waiting 10 more seconds to ensure session is stable...")
                    await asyncio.sleep(10)
                    logged_in = True
                    break
                else:
                    print(f"  [{120-i}s/120s] Still waiting... Current page: {current_url}")
            except:
                print(f"  [{120-i}s/120s] Still waiting...")

        if not logged_in:
            print()
            print("[!] Timeout - You didn't login in time.")
            print("[*] But saving session anyway in case partial login worked...")

        print()
        print("[*] Saving session state...")

        # Save session storage state (cookies + localStorage)
        try:
            storage_state = await context.storage_state()
            
            # Save to JSON file
            state_file = SESSION_LINKEDIN_DIR / "storage_state.json"
            with open(state_file, 'w', encoding='utf-8') as f:
                json.dump(storage_state, f, indent=2, ensure_ascii=False)
            
            print("[✓] Session saved successfully!")
            print(f"    Location: {state_file}")
            
            # Count cookies for verification
            cookie_count = len(storage_state.get('cookies', []))
            print(f"    Cookies saved: {cookie_count}")
            
        except Exception as e:
            print(f"[!] Error saving session: {e}")
            print("[*] Session data is still saved in the user_data_dir")

        print()
        print("=" * 70)
        print("  SESSION SAVE COMPLETE")
        print("=" * 70)
        print()
        print("Your LinkedIn session is now saved!")
        print("The automated posting system will use this session.")
        print("You won't need to login again unless the session expires.")
        print()
        print("To test automated posting:")
        print("  python social_media_executor_v2.py your_post.md")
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
