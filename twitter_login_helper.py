import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
SESSION_DIR = BASE_DIR / "session"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

async def run_login_helper():
    """
    Launches a 'stealthy' browser window to allow manual Twitter login.
    Saves the session to the 'session' directory for use by the main executor.
    """
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    
    print("\n" + "="*60)
    print("TWITTER LOGIN HELPER")
    print("="*60)
    print(f"Session directory: {SESSION_DIR}")
    print("\nINSTRUCTIONS:")
    print("1. A browser window will open at x.com/i/flow/login")
    print("2. Enter your credentials MANUALLY.")
    print("3. If the password 'isn't picking up', try typing it slowly.")
    print("4. Once you see your Home Feed (x.com/home), come back here.")
    print("5. Press ENTER in this console to save the session and close.")
    print("="*60 + "\n")

    async with async_playwright() as p:
        # Launch with stealth-like arguments to bypass bot detection
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(SESSION_DIR),
            headless=False,
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 800},
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-infobars",
            ],
            ignore_https_errors=True
        )

        page = context.pages[0] if context.pages else await context.new_page()
        
        # Remove the 'webdriver' flag which Twitter checks
        await page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        
        try:
            print("Opening Twitter Login...")
            await page.goto("https://x.com/i/flow/login", wait_until="domcontentloaded")
            
            # Wait for user to finish
            input(">>> LOG IN MANUALLY in the browser. Once you are at the Home Feed, press ENTER here to save...")
            
            print("\nSaving session state...")
            # Persistent context automatically saves to user_data_dir on close
            await context.close()
            print("✅ Session saved successfully!")
            print("You can now run your main social media executor.")
            
        except Exception as e:
            print(f"\n❌ Error: {e}")
        finally:
            # Ensure it's closed
            try: await context.close()
            except: pass

if __name__ == "__main__":
    asyncio.run(run_login_helper())
