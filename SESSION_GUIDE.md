# Session Management Guide

## Problem
Sessions were not persisting properly, causing repeated login prompts for LinkedIn and Twitter.

## Solution
A cookie-based session management system that:
1. Saves login cookies to JSON files after you login once
2. Loads cookies before each automated post
3. Updates cookies after each post (to refresh session)

## Files Created

- `session_manager.py` - Unified session manager for all platforms
- `cookies_linkedin.json` - LinkedIn cookies (auto-created)
- `cookies_twitter.json` - Twitter cookies (auto-created)
- `linkedin_session_manager.py` - Old LinkedIn-only manager (deprecated)

## How to Use

### Step 1: Save LinkedIn Session
```bash
python session_manager.py linkedin
```

This will:
1. Open LinkedIn in browser
2. You login manually
3. Check "Keep me signed in" ✓
4. Wait for feed to load
5. Auto-saves cookies to `cookies_linkedin.json`

### Step 2: Save Twitter Session (if needed)
```bash
python session_manager.py twitter
```

### Step 3: Post from Dashboard
Now when you approve and post from dashboard:
1. Cookies are loaded before posting
2. If session expired, you get 90 seconds to re-login (headed mode)
3. After post, cookies are saved again (session refresh)

## How It Works

### Before Each Post:
```
1. Load cookies from JSON file (if exists)
2. Add cookies to browser context
3. Navigate to platform
4. If redirected to login → 90 second manual login window
```

### After Each Post:
```
1. Save current cookies to JSON
2. Close browser
3. Next post will use updated cookies
```

## Session Expiry

- **LinkedIn**: Sessions last 2-4 weeks typically
- **Twitter**: Sessions last 1-2 weeks typically
- **Signs of expired session**: Redirected to login page

### When Session Expires:
```bash
python session_manager.py linkedin  # or twitter
```

## Troubleshooting

### Still asking for login?
1. Check if cookie file exists: `cookies_linkedin.json` or `cookies_twitter.json`
2. Re-run session manager: `python session_manager.py linkedin`
3. Make sure you checked "Keep me signed in" during login

### Cookies not saving?
- Check file permissions on the directory
- Look for `[SESSION]` messages in console output

### Error: "LinkedIn login timed out"
- Session expired, run session manager again
- Or wait 90 seconds when prompted and login manually (if headed mode)

## Quick Commands

```bash
# Save LinkedIn session
python session_manager.py linkedin

# Save Twitter session
python session_manager.py twitter

# Save all sessions
python session_manager.py all

# Test a post (will use saved cookies)
python dashboard_server.py
# Then approve from web UI: http://localhost:5000
```
