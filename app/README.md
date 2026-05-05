# Social Media Auto-Poster Dashboard

Complete production-ready dashboard for auto-posting to LinkedIn, Twitter/X, Instagram, and Facebook.

## Folder Structure

```
app/
├── __init__.py
├── main.py                 # FastAPI app + all routes
├── database.py             # SQLAlchemy async SQLite setup
├── models.py               # ORM models (Post, PlatformLog)
├── schemas.py              # Pydantic v2 request/response schemas
├── session_manager.py      # Persistent browser session management
├── background.py           # Async background posting queue
├── requirements.txt        # Python dependencies
├── posters/
│   ├── __init__.py
│   ├── base.py             # BasePoster class (shared utilities)
│   ├── linkedin.py         # LinkedIn poster (robust, 4 strategies)
│   ├── twitter.py          # Twitter/X poster (data-testid selectors)
│   ├── instagram.py        # Instagram poster (media required)
│   └── facebook.py         # Facebook poster (scoped dialog clicks)
├── templates/
│   └── dashboard.html      # Single-page dashboard (no JS framework)
├── sessions/               # Auto-created: browser session dirs
│   ├── linkedin/
│   ├── twitter/
│   ├── instagram/
│   └── facebook/
├── uploads/                # Auto-created: uploaded media files
└── posts.db                # Auto-created: SQLite database
```

## Quick Start

```bash
# 1. Install dependencies
cd app
pip install -r requirements.txt
playwright install chromium

# 2. Login to each platform (FIRST TIME ONLY)
# Run headed to save sessions:
python -c "
import asyncio
from playwright.async_api import async_playwright

async def login():
    pw = await async_playwright().start()
    # LinkedIn
    ctx = await pw.chromium.launch_persistent_context(
        user_data_dir='sessions/linkedin', headless=False,
        viewport={'width': 1280, 'height': 800})
    page = ctx.pages[0]
    await page.goto('https://www.linkedin.com/')
    print('Login to LinkedIn in the browser window...')
    input('Press Enter when logged in...')
    await ctx.close()
    # Repeat for twitter, instagram, facebook
    await pw.stop()

asyncio.run(login())
"

# 3. Start the server
python -m app.main
# Or:
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 4. Open dashboard
# http://localhost:8000
```

## How It Works

### Flow
```
1. User creates post via dashboard (text + optional image)
   → POST /api/posts
   → Saved as "Pending" in SQLite

2. Admin clicks "Approve & Post"
   → POST /api/posts/{id}/approve
   → Status → "Approved"
   → Post ID enqueued in background asyncio.Queue

3. Background worker picks up the post
   → Opens browser for each platform (sequentially)
   → Uses saved session (no re-login)
   → Types content, uploads media, clicks Post
   → Verifies success (dialog closes / URL changes)
   → Saves result to PlatformLog

4. Dashboard auto-refreshes every 10s
   → Shows success/fail status + post URLs
```

### Session Persistence

Each platform has its own `sessions/<platform>/` directory (Playwright persistent context).
On first run, open headed browser, login manually. Playwright saves:
- Cookies
- localStorage
- IndexedDB
- Service Workers

Sessions typically last 30-90 days. No need to re-login every time.

## API Reference

### Create Post
```bash
curl -X POST http://localhost:8000/api/posts \
  -F "content=Hello world from my dashboard! #AI" \
  -F 'platforms=["linkedin","twitter"]' \
  -F "image=@photo.jpg"
```

### Approve Post (triggers auto-posting)
```bash
curl -X POST http://localhost:8000/api/posts/1/approve
```

### List All Posts
```bash
curl http://localhost:8000/api/posts
```

### Get Dashboard Stats
```bash
curl http://localhost:8000/api/stats
```

### Check Session Status
```bash
curl http://localhost:8000/api/sessions
# Response: {"linkedin":"saved","twitter":"saved","instagram":"not_configured","facebook":"not_configured"}
```

### All Platform Logs
```bash
curl http://localhost:8000/api/logs
```

## How Bugs Are Fixed

| Bug | Root Cause | Fix |
|---|---|---|
| **Half text** | `keyboard.type()` interrupted by auto-complete or wrong element focused | `type_and_verify()` — checks DOM after typing, retries if mismatch |
| **Missing image** | Upload fires but doesn't wait for completion | `upload_media()` uses `expect_file_chooser`, waits for preview element |
| **Fake success** | Clicked Post but didn't verify it went live | Each poster verifies: dialog closes, URL changes, or button disappears |
| **Wrong element** | Clicked random "Post" button elsewhere on page | `click_in_context()` scopes selectors to `div[role="dialog"]` only |

## Selector Strategy (No fragile CSS classes)

Each poster uses selectors in this priority order:
1. `page.get_by_text("...")` — Playwright's highest-level API
2. `page.locator().filter(has_text=...)` — Regex text matching
3. `data-testid="..."` — Twitter's stable identifiers
4. `aria-label="..."` — Accessibility labels (cross-platform stable)
5. `role="button"` + text — Semantic role
6. JS click with mouse events — Final fallback with `mousedown`/`mouseup` simulation

## Alternative: Official APIs

### LinkedIn API
```python
# LinkedIn doesn't have a public posting API for personal posts.
# Must use browser automation (Playwright).
```

### Meta Graph API (Instagram + Facebook)
```python
# Facebook Page post:
import requests

# 1. Get Page Access Token via Facebook Developer Console
PAGE_TOKEN = "your_page_access_token"
PAGE_ID = "your_page_id"

requests.post(
    f"https://graph.facebook.com/v20.0/{PAGE_ID}/feed",
    data={
        "message": "Hello from API!",
        "access_token": PAGE_TOKEN,
        # "url": "https://example.com/image.jpg"  # optional image
    }
)

# Instagram Business post (requires Facebook Page):
# 1. Create media container
res = requests.post(
    f"https://graph.facebook.com/v20.0/{IG_ACCOUNT_ID}/media",
    data={
        "image_url": "https://example.com/photo.jpg",
        "caption": "Hello from API!",
        "access_token": PAGE_TOKEN,
    }
)
container_id = res.json()["id"]

# 2. Publish
requests.post(
    f"https://graph.facebook.com/v20.0/{IG_ACCOUNT_ID}/media_publish",
    data={"creation_id": container_id, "access_token": PAGE_TOKEN}
)
```

### X (Twitter) API v2
```python
# Requires X Developer Account (paid tiers only)
import requests

bearer_token = "your_bearer_token"
headers = {"Authorization": f"Bearer {bearer_token}"}

# Create tweet
res = requests.post(
    "https://api.twitter.com/2/tweets",
    headers=headers,
    json={"text": "Hello from API! #AI"}
)
tweet_id = res.json()["data"]["id"]
tweet_url = f"https://x.com/user/status/{tweet_id}"
```

### When to use API vs Playwright

| Use API when... | Use Playwright when... |
|---|---|
| You have developer accounts approved | You don't have API access |
| You need high reliability & rate limits | You need personal account posting |
| You're posting for a Business Page | You're posting from personal profile |
| You want to avoid browser overhead | API doesn't support the action |

## Production Checklist

- [ ] Set up HTTPS (use reverse proxy like nginx)
- [ ] Add authentication to dashboard (login required)
- [ ] Use PostgreSQL instead of SQLite for production
- [ ] Set up monitoring for background task failures
- [ ] Add rate limiting per platform
- [ ] Implement retry with exponential backoff
- [ ] Add email/Slack alerts on posting failures
- [ ] Store sessions in encrypted volume
- [ ] Rotate cookies before expiry (monitor session status)
