"""
test_instagram.py - Instagram Autoposting Test Script
------------------------------------------------------
Tests Instagram automation with proper error handling and guidance.

Usage:
    python test_instagram.py
"""

import sys
import asyncio
from pathlib import Path
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_BASE_DIR))

# Colors
try:
    import colorama
    colorama.init()
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    CYAN = '\033[96m'
    RESET = '\033[0m'
except:
    GREEN = YELLOW = RED = CYAN = RESET = ''

def print_header(text):
    print(f"\n{CYAN}{'='*60}{RESET}")
    print(f"{CYAN}  {text}{RESET}")
    print(f"{CYAN}{'='*60}{RESET}\n")

def print_success(text):
    print(f"{GREEN}[✓] {text}{RESET}")

def print_warn(text):
    print(f"{YELLOW}[!] {text}{RESET}")

def print_error(text):
    print(f"{RED}[✗] {text}{RESET}")

def print_info(text):
    print(f"  {text}")

# ---------------------------------------------------------------------------
# Test 1: Check Dependencies
# ---------------------------------------------------------------------------
def test_dependencies():
    print_header("TEST 1: Checking Dependencies")
    
    # Check Playwright
    try:
        from playwright.async_api import async_playwright
        print_success("Playwright installed")
    except ImportError:
        print_error("Playwright not installed")
        print_info("Run: pip install playwright")
        print_info("Run: playwright install chromium")
        return False
    
    # Check social_media_executor_v2
    try:
        from social_media_executor_v2 import parse_input_file
        print_success("Social media executor available")
    except ImportError as e:
        print_error(f"Social media executor not available: {e}")
        return False
    
    return True

# ---------------------------------------------------------------------------
# Test 2: Check Test File
# ---------------------------------------------------------------------------
def test_file():
    print_header("TEST 2: Checking Instagram Post File")
    
    test_file = _BASE_DIR / "Approved" / "POST_instagram_test_002.md"
    
    if not test_file.exists():
        print_error(f"Test file not found: {test_file}")
        return None
    
    print_success(f"Test file found: {test_file.name}")
    
    # Parse it
    from social_media_executor_v2 import parse_input_file
    try:
        meta = parse_input_file(test_file)
        print_success(f"File parsed successfully")
        print_info(f"  Platform: {meta['platform']}")
        print_info(f"  Content length: {len(meta['content'])} chars")
        print_info(f"  Image: {meta.get('image', 'NOT SPECIFIED')}")
        
        # Check image
        if 'image' in meta:
            image_path = _BASE_DIR / meta['image']
            if image_path.exists():
                print_success(f"Image file exists: {meta['image']}")
            else:
                print_error(f"Image file not found: {meta['image']}")
                return None
        
        return test_file
        
    except Exception as e:
        print_error(f"Failed to parse file: {e}")
        return None

# ---------------------------------------------------------------------------
# Test 3: Browser Launch Test
# ---------------------------------------------------------------------------
async def test_browser():
    print_header("TEST 3: Testing Browser Launch")
    
    from playwright.async_api import async_playwright
    
    print_info("Launching Chromium browser...")
    
    try:
        async with async_playwright() as pw:
            context = await pw.chromium.launch_persistent_context(
                user_data_dir=str(_BASE_DIR / "session"),
                headless=False,
                viewport={"width": 1280, "height": 800},
                args=[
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
                ignore_https_errors=True,
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            )
            
            page = context.pages[0] if context.pages else await context.new_page()
            
            print_success("Browser launched successfully")
            print_info("Now navigating to Instagram...")
            print_info("⚠️  If login is required, please login manually")
            print_info("⚠️  Session will be saved for future use")
            
            # Navigate to Instagram
            try:
                await page.goto("https://www.instagram.com/", timeout=60000)
                await page.wait_for_load_state("domcontentloaded")
                await page.wait_for_timeout(5000)
                
                print_success("Instagram loaded successfully")
                print_info("Waiting 30 seconds for you to verify/login...")
                print_info("⏳ Watch the browser window...")
                
                # Wait for user to verify
                await page.wait_for_timeout(30000)
                
                # Check if we're still on Instagram
                current_url = page.url
                if "instagram.com" in current_url:
                    print_success("Session appears to be working")
                    print_success("Session saved to: session/")
                    await context.close()
                    return True
                else:
                    print_warn(f"Redirected to: {current_url}")
                    await context.close()
                    return False
                    
            except Exception as e:
                print_error(f"Navigation failed: {e}")
                await context.close()
                return False
                
    except Exception as e:
        print_error(f"Browser launch failed: {e}")
        return False

# ---------------------------------------------------------------------------
# Test 4: Full Instagram Post Test
# ---------------------------------------------------------------------------
async def test_full_post():
    print_header("TEST 4: Full Instagram Post Test")
    
    from social_media_executor_v2 import execute
    
    test_file = _BASE_DIR / "Approved" / "POST_instagram_test_002.md"
    
    if not test_file:
        print_error("No test file available")
        return False
    
    print_info("Attempting to post to Instagram...")
    print_info("This will:")
    print_info("  1. Open browser")
    print_info("  2. Navigate to Instagram")
    print_info("  3. Login (if needed)")
    print_info("  4. Create post")
    print_info("  5. Upload image")
    print_info("  6. Add caption")
    print_info("  7. Publish")
    print()
    
    user_input = input("Continue? (y/n): ").strip().lower()
    if user_input != 'y':
        print_info("Test cancelled by user")
        return False
    
    try:
        result = await execute(md_path=test_file, headless=False, dry_run=False)
        
        if "[SUCCESS]" in result:
            print_success("Instagram post published successfully!")
            return True
        else:
            print_warn(f"Post failed: {result}")
            print_info("Check Logs/ folder for error screenshots")
            return False
            
    except Exception as e:
        print_error(f"Test failed with exception: {e}")
        import traceback
        traceback.print_exc()
        return False

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print_header("INSTAGRAM AUTOPOSTING - TEST SUITE")
    print_info("This will test Instagram automation step by step\n")
    
    # Test 1: Dependencies
    if not test_dependencies():
        print_error("\nDependencies check failed. Please install required packages.")
        return
    
    # Test 2: File
    test_file_path = test_file()
    if not test_file_path:
        print_error("\nTest file check failed.")
        return
    
    # Test 3: Browser
    print_info("\nNext: Browser test (will open browser window)")
    user_input = input("Continue? (y/n): ").strip().lower()
    if user_input != 'y':
        print_info("Test stopped by user")
        return
    
    browser_ok = asyncio.run(test_browser())
    
    if not browser_ok:
        print_warn("\nBrowser test had issues, but you can still try the full post")
    
    # Test 4: Full Post
    print_info("\n" + "="*60)
    print_info("Ready for full Instagram post test")
    print_info("="*60)
    
    user_input = input("\nRun full post test? (y/n): ").strip().lower()
    if user_input != 'y':
        print_info("Test stopped. You can run full test later.")
        print_info("\nNext steps:")
        print_info("  1. Manually test: python social_media_executor_v2.py Approved/POST_instagram_test_002.md")
        print_info("  2. Check Logs/ for any error screenshots")
        return
    
    post_ok = asyncio.run(test_full_post())
    
    # Summary
    print_header("TEST SUMMARY")
    
    if post_ok:
        print_success("Instagram autoposting is WORKING! 🎉")
        print_info("\nYou can now:")
        print_info("  1. Create more Instagram post files")
        print_info("  2. Put them in Approved/ folder")
        print_info("  3. Run orchestrator for auto-posting")
        print_info("\nCommands:")
        print_info("  python orchestrator.py --interval 30")
        print_info("  python social_media_executor_v2.py Approved/POST_*.md")
    else:
        print_warn("Instagram autoposting needs more work")
        print_info("\nTroubleshooting:")
        print_info("  1. Check Logs/ folder for error screenshots")
        print_info("  2. Try manual posting on Instagram web")
        print_info("  3. Check if session is saved in session/")
        print_info("  4. Re-login if session expired")
    
    print()

if __name__ == "__main__":
    main()
