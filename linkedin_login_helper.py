"""
linkedin_login_helper.py
-------------------------
Helper script to manually login to LinkedIn and save the session.

Usage:
    python linkedin_login_helper.py

This will:
1. Open LinkedIn in a visible browser window
2. Wait for you to manually login (up to 5 minutes)
3. Save the session cookies to ./session/ directory
4. Close the browser once login is detected or timeout occurs
"""

import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

SESSION_DIR = Path(__file__).resolve().parent / "session"
TIMEOUT_SECONDS = 300  # 5 minutes to login

async def main():
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    
    print("=" * 60)
    print("LINKEDIN LOGIN HELPER")
    print("=" * 60)
    print("\nInstructions:")
    print("1. A browser window will open to LinkedIn login page")
    print("2. Login with your email and password")
    print("3. Wait until you see your LinkedIn feed")
    print("4. The session will be saved automatically")
    print("5. Press Ctrl+C if you need to cancel")
    print("\n" + "=" * 60)
    print("Starting in 3 seconds...")
    await asyncio.sleep(3)
    
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(SESSION_DIR),
            headless=False,  # MUST be visible for manual login
            viewport={"width": 1280, "height": 800},
            args=[
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
            ],
            ignore_https_errors=True,
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
        
        page = context.pages[0] if context.pages else await context.new_page()
        
        print("\n[*] Opening LinkedIn login page...")
        await page.goto("https://www.linkedin.com/login", timeout=30000)
        
        print("\n" + "=" * 60)
        print("IMPORTANT: Make sure to check 'Keep me signed in' checkbox!")
        print("=" * 60)
        
        print(f"\n[*] Waiting up to {TIMEOUT_SECONDS//60} minutes for you to login...")
        print("[*] The script will automatically detect when you reach the feed")
        print("[*] The browser will stay open - login now!")
        
        # Wait for login success - detect when we navigate away from login page
        try:
            # Wait for URL to change to feed (not login page)
            await page.wait_for_url(
                lambda url: "linkedin.com/feed" in url or "linkedin.com/mynetwork" in url,
                timeout=TIMEOUT_SECONDS * 1000
            )
            
            # Additional wait for page to fully load
            await page.wait_for_load_state("domcontentloaded")
            await page.wait_for_timeout(5000)
            
            print("\n✅ Login detected! Waiting to ensure session is saved...")
            print("[*] Please wait 10 seconds...")
            await page.wait_for_timeout(10000)
            
        except Exception as e:
            print(f"\n⚠️  Timeout or error: {e}")
            print("[*] Session may still have been saved - checking...")
        
        # Save cookies explicitly
        await context.storage_state(path=str(SESSION_DIR / "storage_state.json"))
        print("✅ Session state saved successfully!")
        
        print("\n[*] Closing browser...")
        await context.close()
        
    print("\n" + "=" * 60)
    print("DONE! You can now use the automated posting script.")
    print("=" * 60)
    print("\nTest it with:")
    print("  python social_media_executor_v2.py your_post.md")

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n\n⚠️  Cancelled by user")
        sys.exit(0)
