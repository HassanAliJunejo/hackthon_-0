"""
instagram_poster.py - Reliable Instagram Poster
-------------------------------------------------
Instagram automation with manual login fallback.

This script:
1. Opens Instagram in browser
2. Waits for you to login (if needed)
3. Automatically posts once you're logged in
4. Saves session for future use

Usage:
    python instagram_poster.py                          # Interactive mode
    python instagram_poster.py --file <path>            # Specific file
    python instagram_poster.py --auto                   # Auto mode (if session exists)
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_BASE_DIR))

SESSION_DIR = _BASE_DIR / "session"
LOGS_DIR = _BASE_DIR / "Logs"

# Colors
try:
    import colorama
    colorama.init()
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    RED = '\033[91m'
    CYAN = '\033[96m'
    BOLD = '\033[1m'
    RESET = '\033[0m'
except:
    GREEN = YELLOW = RED = CYAN = BOLD = RESET = ''

def print_step(num, text):
    print(f"\n{CYAN}[Step {num}]{RESET} {text}")

def print_success(text):
    print(f"{GREEN}[✓] {text}{RESET}")

def print_warn(text):
    print(f"{YELLOW}[!] {text}{RESET}")

def print_error(text):
    print(f"{RED}[✗] {text}{RESET}")

def print_info(text):
    print(f"  {text}")

def print_action(text):
    print(f"\n{BOLD}{YELLOW}>>> {text}{RESET}\n")

# ---------------------------------------------------------------------------
# Instagram Poster
# ---------------------------------------------------------------------------

async def post_to_instagram(md_path: Path, auto_mode: bool = False):
    """Post to Instagram with manual login fallback."""
    
    from playwright.async_api import async_playwright
    from social_media_executor_v2 import parse_input_file
    
    # Parse the file
    print_step(1, "Parsing post file...")
    try:
        meta = parse_input_file(md_path)
        print_success(f"File parsed: {md_path.name}")
    except Exception as e:
        print_error(f"Failed to parse file: {e}")
        return False
    
    content = meta.get("content", "")
    image = meta.get("image")
    
    print_info(f"Platform: Instagram")
    print_info(f"Content: {content[:60]}...")
    print_info(f"Image: {image or 'NOT SET'}")
    
    # Validate image
    if not image:
        print_error("Instagram requires an image!")
        print_info("Add 'image: path/to/image.jpg' to the frontmatter")
        return False
    
    image_path = _BASE_DIR / image
    if not image_path.exists():
        print_error(f"Image not found: {image_path}")
        return False
    
    print_success(f"Image found: {image}")
    
    # Launch browser
    print_step(2, "Launching browser...")
    
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(
            user_data_dir=str(SESSION_DIR),
            headless=False,  # Always show browser for Instagram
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
        
        # Navigate to Instagram
        print_step(3, "Opening Instagram...")
        try:
            print_info("Navigating to instagram.com...")
            await page.goto("https://www.instagram.com/", timeout=60000)
            await page.wait_for_load_state("domcontentloaded")
            await page.wait_for_timeout(5000)
            print_success("Instagram loaded")
        except Exception as e:
            print_error(f"Failed to load Instagram: {e}")
            print_info("Trying alternative URL...")
            try:
                await page.goto("https://www.instagram.com/accounts/login/", timeout=60000)
                await page.wait_for_load_state("domcontentloaded")
                await page.wait_for_timeout(5000)
                print_success("Instagram login page loaded")
            except Exception as e2:
                print_error(f"Failed again: {e2}")
                await context.close()
                return False
        
        # Check if logged in
        print_step(4, "Checking login status...")
        current_url = page.url
        
        if "login" in current_url.lower():
            print_warn("Not logged in to Instagram")
            print_action("PLEASE LOGIN MANUALLY IN THE BROWSER WINDOW")
            print_info("1. Enter your username and password")
            print_info("2. Complete any 2FA if required")
            print_info("3. Wait until you see your Instagram feed")
            print_info("4. Session will be saved automatically")
            print()
            
            if not auto_mode:
                input(f"{BOLD}Press ENTER when you're logged in and can see your feed...{RESET}")
            else:
                print_info("Auto mode: Waiting 60 seconds for login...")
                await page.wait_for_timeout(60000)
            
            # Verify login
            current_url = page.url
            if "login" in current_url.lower():
                print_error("Still on login page. Login failed or cancelled.")
                await context.close()
                return False
            
            print_success("Login confirmed!")
            print_info("Session saved to: session/")
            print_info("Next time you won't need to login again!")
        else:
            print_success("Already logged in! (session reused)")
        
        # Now post
        print_step(5, "Creating Instagram post...")
        
        try:
            # Click Create button
            print_info("Looking for 'Create' button...")
            create_clicked = False
            
            selectors = [
                '[aria-label="New post"]',
                'svg[aria-label="New post"]',
                'a[href="/create/style/"]',
                '[aria-label="Create"]',
                'span:has-text("Create")',
            ]
            
            for sel in selectors:
                try:
                    await page.wait_for_selector(sel, state="visible", timeout=5000)
                    await page.click(sel)
                    print_success(f"Clicked create button: {sel}")
                    create_clicked = True
                    break
                except:
                    continue
            
            if not create_clicked:
                print_error("Could not find Create button")
                print_info("You may need to do this part manually")
                print_action("MANUAL STEPS:")
                print_info("1. Click the '+' or 'Create' button in Instagram")
                print_info("2. Select the image file")
                print_info("3. Click 'Next' until you see caption field")
                print()
                input("Press ENTER when you see the caption field...")
            
            # Upload image
            if create_clicked:
                print_info("Uploading image...")
                await page.wait_for_timeout(2000)
                
                try:
                    file_input = await page.wait_for_selector(
                        'input[type="file"]', state="attached", timeout=10000
                    )
                    await file_input.set_input_files(str(image_path))
                    print_success("Image uploaded")
                    await page.wait_for_timeout(3000)
                    
                    # Click Next through crop/filter screens
                    print_info("Clicking through Next buttons...")
                    for i in range(3):
                        try:
                            await page.click('button:has-text("Next")', timeout=5000)
                            print_info(f"Clicked Next ({i+1})")
                            await page.wait_for_timeout(2000)
                        except:
                            break
                    
                    # Type caption
                    print_info("Adding caption...")
                    caption_selectors = [
                        'textarea[aria-label="Write a caption..."]',
                        'textarea[aria-label*="caption" i]',
                        'textarea',
                        'div[role="dialog"] textarea',
                    ]
                    
                    for sel in caption_selectors:
                        try:
                            await page.wait_for_selector(sel, state="visible", timeout=5000)
                            await page.click(sel)
                            await page.keyboard.type(content, delay=30)
                            print_success("Caption added")
                            break
                        except:
                            continue
                    
                    # Click Share
                    print_info("Publishing post...")
                    await page.wait_for_timeout(1000)
                    
                    try:
                        await page.click('button:has-text("Share")', timeout=10000)
                        print_info("Share button clicked")
                        await page.wait_for_timeout(5000)
                        
                        # Check if Share button is gone (success indicator)
                        share_still_there = await page.query_selector('button:has-text("Share")')
                        if not share_still_there:
                            print_success("POST PUBLISHED SUCCESSFULLY! 🎉")
                            print_info("Your Instagram post is now live!")
                            
                            # Move file to Done
                            done_dir = _BASE_DIR / "Done"
                            done_dir.mkdir(exist_ok=True)
                            import shutil
                            dest = done_dir / md_path.name
                            shutil.move(str(md_path), str(dest))
                            print_success(f"File moved to Done/{dest.name}")
                            
                            await context.close()
                            return True
                        else:
                            print_warn("Share button still visible")
                            print_info("Post may not have completed")
                    except:
                        print_warn("Could not click Share button")
                        print_info("You may need to click Share manually")
                        
                except Exception as e:
                    print_error(f"Upload failed: {e}")
                    print_info("You may need to upload the image manually")
        
        except Exception as e:
            print_error(f"Posting failed: {e}")
            import traceback
            traceback.print_exc()
        
        # Final wait
        print_info("Waiting 10 seconds before closing...")
        await page.wait_for_timeout(10000)
        
        await context.close()
        return False

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Instagram Autoposter")
    parser.add_argument("--file", type=str, help="Path to post file")
    parser.add_argument("--auto", action="store_true", help="Auto mode (no prompts)")
    args = parser.parse_args()
    
    print(f"\n{CYAN}{'='*60}{RESET}")
    print(f"{CYAN}{BOLD}  INSTAGRAM AUTOPOSTER{RESET}")
    print(f"{CYAN}{'='*60}{RESET}\n")
    
    # Find post file
    if args.file:
        md_path = Path(args.file)
    else:
        # Look for Instagram post files in Approved/
        approved_dir = _BASE_DIR / "Approved"
        ig_files = list(approved_dir.glob("*instagram*.md"))
        
        if not ig_files:
            print_error("No Instagram post files found in Approved/")
            print_info("Create a file with 'platform: instagram' in frontmatter")
            return
        
        md_path = ig_files[0]
        print_info(f"Found: {md_path.name}")
    
    if not md_path.exists():
        print_error(f"File not found: {md_path}")
        return
    
    # Run
    success = asyncio.run(post_to_instagram(md_path, auto_mode=args.auto))
    
    if success:
        print(f"\n{GREEN}{'='*60}{RESET}")
        print(f"{GREEN}{BOLD}  INSTAGRAM POST SUCCESSFUL! 🎉{RESET}")
        print(f"{GREEN}{'='*60}{RESET}\n")
    else:
        print(f"\n{YELLOW}{'='*60}{RESET}")
        print(f"{YELLOW}{BOLD}  POST COMPLETED (check browser for status){RESET}")
        print(f"{YELLOW}{'='*60}{RESET}\n")

if __name__ == "__main__":
    main()
