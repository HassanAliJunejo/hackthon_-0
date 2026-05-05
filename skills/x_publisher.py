"""
Agent Skill: x_publisher
-------------------------
Gold Tier skill. Generates a business tweet, saves it to /Pending_Approval
for human review, and (after approval) posts via Tweepy.

NEVER auto-posts. Human approval is mandatory before any tweet is published.

Generation modes (auto-selected):
  1. Claude API  -- if ANTHROPIC_API_KEY is present in .env
  2. Template    -- built-in template engine (no API key required)

Weekly analytics summary is written to /Reports/x_analytics_<YYYY-WNN>.md
and appended to /Logs/social_log.md.

Usage (interactive):
  python skills/x_publisher.py

Usage (CLI flags):
  python skills/x_publisher.py \\
      --topic   "product launch" \\
      --message "Our new AI tool cuts admin time by 60%." \\
      --hashtags "#AI #Productivity"

Programmatic:
  from skills.x_publisher import run
  summary = run(topic=..., message=..., hashtags=...)

  # Weekly analytics (called by Ralph or manually):
  from skills.x_publisher import run_weekly_analytics
  run_weekly_analytics()

Environment variables (.env):
  ANTHROPIC_API_KEY       -- enables Claude API generation
  ANTHROPIC_MODEL         -- defaults to claude-sonnet-4-6
  X_API_KEY               -- Twitter/X API key
  X_API_SECRET            -- Twitter/X API secret
  X_ACCESS_TOKEN          -- Twitter/X access token
  X_ACCESS_TOKEN_SECRET   -- Twitter/X access token secret
  X_BEARER_TOKEN          -- Twitter/X bearer token (read-only, optional)
"""

import argparse
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from twitter_logger import get_tracker, TwitterErrorCode

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv()

ANTHROPIC_API_KEY      = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL        = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
X_API_KEY              = os.getenv("X_API_KEY", "")
X_API_SECRET           = os.getenv("X_API_SECRET", "")
X_ACCESS_TOKEN         = os.getenv("X_ACCESS_TOKEN", "")
X_ACCESS_TOKEN_SECRET  = os.getenv("X_ACCESS_TOKEN_SECRET", "")
X_BEARER_TOKEN         = os.getenv("X_BEARER_TOKEN", "")

TWEET_MAX_CHARS = 280

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR    = Path(__file__).resolve().parent.parent
PENDING_DIR  = _BASE_DIR / "Pending_Approval"
APPROVED_DIR = _BASE_DIR / "Approved"
REPORTS_DIR  = _BASE_DIR / "Reports"
LOGS_DIR     = _BASE_DIR / "Logs"
SOCIAL_LOG   = LOGS_DIR / "social_log.md"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log(message: str) -> None:
    """Append a timestamped line to /Logs/social_log.md."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not SOCIAL_LOG.exists():
        SOCIAL_LOG.write_text(
            "# Social Log\n\n"
            "Append-only activity log for x_publisher skill.\n\n"
            "| Timestamp (UTC) | Level | Message |\n"
            "|---|---|---|\n",
            encoding="utf-8",
        )
    with SOCIAL_LOG.open("a", encoding="utf-8") as fh:
        fh.write(f"| {ts} | INFO | {message} |\n")


# ---------------------------------------------------------------------------
# Slug helper
# ---------------------------------------------------------------------------

def _slugify(text: str) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug[:40]


# ---------------------------------------------------------------------------
# Interactive prompt collector
# ---------------------------------------------------------------------------

def _collect_inputs() -> dict:
    print("\n" + "=" * 60)
    print("  X Publisher  --  Gold Tier")
    print("=" * 60)
    print("Answer the questions below. Press Enter for defaults.\n")

    topic = input("1) Topic / Campaign theme  [business growth]: ").strip()
    if not topic:
        topic = "business growth"

    message = input("2) Core message (keep it punchy): ").strip()
    if not message:
        message = "We help businesses grow faster with smarter tools."

    hashtags = input("3) Hashtags  [#Business #Growth]: ").strip()
    if not hashtags:
        hashtags = "#Business #Growth"

    print()
    return {"topic": topic, "message": message, "hashtags": hashtags}


# ---------------------------------------------------------------------------
# Template-based generator
# ---------------------------------------------------------------------------

_HOOKS = [
    "Most businesses are playing catch-up.",
    "The gap between top performers and everyone else is widening.",
    "Smart teams don't work harder — they work differently.",
    "One decision separates growing businesses from stagnant ones.",
    "Your competitors are moving. Are you?",
]

_BRIDGES = [
    "Here's what we've learned working with hundreds of clients:",
    "The fix is simpler than you think:",
    "We built something to change that:",
    "After years in the trenches, the answer is clear:",
    "The data doesn't lie:",
]


def _template_tweet(topic: str, message: str, hashtags: str) -> str:
    idx    = len(topic) % len(_HOOKS)
    hook   = _HOOKS[idx]
    bridge = _BRIDGES[idx % len(_BRIDGES)]

    # Build tweet within 280 chars
    body = f"{hook} {bridge} {message} {hashtags}"
    if len(body) <= TWEET_MAX_CHARS:
        return body.strip()

    # Trim message if needed
    overhead  = len(f"{hook} {bridge}  {hashtags}") + 2
    available = TWEET_MAX_CHARS - overhead
    trimmed   = message[:max(available - 3, 20)].rstrip() + "..."
    return f"{hook} {bridge} {trimmed} {hashtags}".strip()


# ---------------------------------------------------------------------------
# Claude API generator
# ---------------------------------------------------------------------------

def _claude_tweet(topic: str, message: str, hashtags: str) -> str:
    import anthropic  # noqa: PLC0415

    prompt = (
        "You are a B2B social media copywriter specialising in Twitter/X.\n\n"
        "Write a single business tweet with this brief:\n"
        f"Topic: {topic}\n"
        f"Core message: {message}\n"
        f"Hashtags to include: {hashtags}\n\n"
        "Requirements:\n"
        "- Tone: confident, direct, professional — never salesy or cliche\n"
        "- Open with a bold hook — no 'Excited to share'\n"
        "- STRICT limit: 280 characters total including hashtags\n"
        "- End with the provided hashtags\n"
        "- Return ONLY the tweet text, nothing else"
    )

    client   = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    response = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=128,
        messages=[{"role": "user", "content": prompt}],
    )
    tweet = response.content[0].text.strip()
    # Hard-truncate if model exceeds limit (safety net)
    if len(tweet) > TWEET_MAX_CHARS:
        tweet = tweet[: TWEET_MAX_CHARS - 1] + "…"
    return tweet


# ---------------------------------------------------------------------------
# Generate tweet (auto-selects mode)
# ---------------------------------------------------------------------------

def _generate_tweet(topic: str, message: str, hashtags: str) -> tuple[str, str]:
    """Return (tweet_text, generation_mode)."""
    if ANTHROPIC_API_KEY:
        try:
            text = _claude_tweet(topic, message, hashtags)
            return text, f"claude-api ({ANTHROPIC_MODEL})"
        except ImportError:
            pass
        except Exception:  # noqa: BLE001
            pass
    return _template_tweet(topic, message, hashtags), "template"


# ---------------------------------------------------------------------------
# Draft builder
# ---------------------------------------------------------------------------

def _build_draft(
    tweet_text:      str,
    topic:           str,
    message:         str,
    hashtags:        str,
    created_at:      str,
    generation_mode: str,
) -> str:
    char_count = len(tweet_text)
    return "\n".join([
        "---",
        f"created: {created_at}",
        "status: pending",
        "skill: x_publisher",
        "action_type: twitter",
        "platform: x",
        "risk_level: MEDIUM",
        "requires_approval: true",
        f"generation_mode: {generation_mode}",
        f"topic: {topic}",
        f"char_count: {char_count}",
        "---",
        "",
        "## Tweet Draft",
        "",
        tweet_text,
        "",
        f"> {char_count}/{TWEET_MAX_CHARS} characters",
        "",
        "---",
        "",
        "## Campaign Brief",
        "",
        f"**Topic:** {topic}",
        f"**Core message:** {message}",
        f"**Hashtags:** {hashtags}",
        f"**Generated by:** {generation_mode}",
        "",
        "## Approval Instructions",
        "",
        "1. Review the tweet above for accuracy and tone.",
        "2. Edit the tweet text directly in this file if changes are needed.",
        "3. Move this file to `/Approved` to authorise posting.",
        "4. `approval_workflow` will handle execution after approval.",
        "",
        "> **This tweet will NOT be posted automatically.**",
        "> Human approval is mandatory before any action is taken.",
    ])


# ---------------------------------------------------------------------------
# Tweepy posting (called ONLY after human approval)
# ---------------------------------------------------------------------------

def post_tweet(tweet_text: str, post_file: str = "unknown", status_id: str = None) -> tuple[bool, str]:
    """
    Post tweet_text to X (Twitter) via Tweepy.
    Requires X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET in .env.
    
    Enhanced with detailed response capture and error classification.
    
    Args:
        tweet_text: The tweet content
        post_file: Name of the post file (for logging)
        status_id: Optional status tracker ID (if None, creates new one)
    
    Returns:
        (success, detail) tuple with detailed status information
    """
    tracker = get_tracker()
    
    # Create status entry if not provided
    if not status_id:
        status_id = tracker.create_status(
            post_file=post_file,
            content=tweet_text,
            platform="twitter",
            source="x_publisher"
        )
    
    # Update to posting status
    tracker.update_status(status_id, "posting")
    
    # Validate credentials
    if not all([X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET]):
        error_code = TwitterErrorCode.INVALID_CREDENTIALS.value
        error_msg = "X API credentials not fully configured in .env."
        tracker.mark_failure(
            status_id,
            error_code=error_code,
            error_message=error_msg,
            step_failed="credential_validation"
        )
        return False, f"[ERROR] {error_code}: {error_msg}"
    
    try:
        import tweepy
        
        # Authenticate with Tweepy
        client = tweepy.Client(
            consumer_key=X_API_KEY,
            consumer_secret=X_API_SECRET,
            access_token=X_ACCESS_TOKEN,
            access_token_secret=X_ACCESS_TOKEN_SECRET,
        )
        
        # Post the tweet
        response = client.create_tweet(text=tweet_text)
        
        # Extract response data
        if response.data and "id" in response.data:
            tweet_id = response.data["id"]
            tweet_url = f"https://x.com/i/status/{tweet_id}"
            
            # Log success
            tracker.mark_success(
                status_id,
                tweet_id=tweet_id,
                tweet_url=tweet_url,
                response_data={
                    "id": tweet_id,
                    "text": tweet_text,
                    "posted_at": datetime.now(timezone.utc).isoformat()
                }
            )
            
            _log(f"Tweet posted successfully: id={tweet_id} url={tweet_url}")
            return True, f"[SUCCESS] Tweet posted: id={tweet_id} | url={tweet_url}"
        else:
            # Unexpected response
            error_code = TwitterErrorCode.API_ERROR.value
            error_msg = f"Unexpected API response: {response.data}"
            tracker.mark_failure(
                status_id,
                error_code=error_code,
                error_message=error_msg,
                step_failed="tweet_creation",
                error_details={"response_data": str(response.data)}
            )
            _log(f"ERROR: {error_code}: {error_msg}")
            return False, f"[ERROR] {error_code}: {error_msg}"
            
    except ImportError:
        error_code = TwitterErrorCode.API_ERROR.value
        error_msg = "tweepy not installed. Run: pip install tweepy"
        tracker.mark_failure(
            status_id,
            error_code=error_code,
            error_message=error_msg,
            step_failed="import_tweepy"
        )
        return False, f"[ERROR] {error_code}: {error_msg}"
        
    except Exception as exc:
        # Classify the error
        error_code, error_message, error_details = tracker.classify_tweepy_error(exc)
        
        # Log failure
        tracker.mark_failure(
            status_id,
            error_code=error_code,
            error_message=error_message,
            error_details=error_details,
            step_failed="tweet_creation"
        )
        
        _log(f"ERROR: Tweet failed | code={error_code} | msg={error_message}")
        return False, f"[ERROR] {error_code}: {error_message}"


# ---------------------------------------------------------------------------
# Weekly analytics summary
# ---------------------------------------------------------------------------

def run_weekly_analytics() -> str:
    """
    Scan /Logs/social_log.md for X publisher activity this week,
    write summary to /Reports/x_analytics_<YYYY-WNN>.md,
    and append a summary row to social_log.md.
    Returns a summary string.
    """
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    now       = datetime.now(timezone.utc)
    week_tag  = now.strftime("%Y-W%W")
    report_path = REPORTS_DIR / f"x_analytics_{week_tag}.md"

    # Count activity from social_log this week
    posts_drafted  = 0
    posts_posted   = 0
    errors         = 0

    if SOCIAL_LOG.exists():
        week_prefix = now.strftime("%Y-%m-")  # rough weekly filter by month+week
        for line in SOCIAL_LOG.read_text(encoding="utf-8").splitlines():
            if week_prefix not in line:
                continue
            low = line.lower()
            if "draft saved" in low:
                posts_drafted += 1
            if "tweet posted" in low:
                posts_posted += 1
            if "error" in low or "failed" in low:
                errors += 1

    report_content = "\n".join([
        f"# X Publisher -- Weekly Analytics",
        f"",
        f"**Week:** {week_tag}",
        f"**Generated:** {now.strftime('%Y-%m-%dT%H:%M:%SZ')}",
        f"",
        f"## Summary",
        f"",
        f"| Metric | Count |",
        f"|---|---|",
        f"| Drafts created (pending approval) | {posts_drafted} |",
        f"| Tweets posted (after approval) | {posts_posted} |",
        f"| Errors / failures | {errors} |",
        f"",
        f"## Notes",
        f"",
        f"- All counts sourced from `/Logs/social_log.md`",
        f"- Only approved drafts become live tweets",
        f"- Review `/Pending_Approval` for drafts awaiting sign-off",
    ])

    report_path.write_text(report_content, encoding="utf-8")
    _log(f"Weekly analytics saved: Reports/x_analytics_{week_tag}.md | drafted={posts_drafted} posted={posts_posted} errors={errors}")

    return (
        f"[OK] Weekly analytics saved: Reports/x_analytics_{week_tag}.md\n"
        f"     Drafts created : {posts_drafted}\n"
        f"     Tweets posted  : {posts_posted}\n"
        f"     Errors         : {errors}"
    )


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run(
    topic:    str = "business growth",
    message:  str = "We help businesses grow faster with smarter tools.",
    hashtags: str = "#Business #Growth",
) -> str:
    """
    Generate a tweet draft and save it to /Pending_Approval.
    Logs activity to /Logs/social_log.md.
    NEVER auto-posts -- human approval required.
    Returns a summary string.
    """
    for d in (PENDING_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _log(f"started | topic='{topic}' | message='{message[:60]}'")

    # Generate tweet
    tweet_text, generation_mode = _generate_tweet(topic, message, hashtags)
    _log(f"Tweet generated | mode={generation_mode} | chars={len(tweet_text)}")

    # Build and save draft
    draft_content = _build_draft(
        tweet_text      = tweet_text,
        topic           = topic,
        message         = message,
        hashtags        = hashtags,
        created_at      = created_at,
        generation_mode = generation_mode,
    )

    slug       = _slugify(topic)
    draft_name = f"X_DRAFT_{slug}.md"
    draft_path = PENDING_DIR / draft_name

    counter = 1
    while draft_path.exists():
        draft_name = f"X_DRAFT_{slug}_{counter}.md"
        draft_path = PENDING_DIR / draft_name
        counter   += 1

    draft_path.write_text(draft_content, encoding="utf-8")
    _log(f"Draft saved: Pending_Approval/{draft_name}")

    summary = "\n".join([
        "[OK] Tweet draft created successfully",
        f"     File    : Pending_Approval/{draft_name}",
        f"     Topic   : {topic}",
        f"     Chars   : {len(tweet_text)}/{TWEET_MAX_CHARS}",
        f"     Mode    : {generation_mode}",
        f"     Log     : Logs/social_log.md",
    ])

    _log(f"completed: {draft_name}")
    return summary


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Generate and (after approval) post a business tweet via Tweepy.",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument("--topic",    default=None, help="Topic / Campaign theme")
    parser.add_argument("--message",  default=None, help="Core message (punchy, tweet-friendly)")
    parser.add_argument("--hashtags", default=None, help="Hashtags to include")
    parser.add_argument(
        "--weekly-analytics",
        action="store_true",
        help="Run weekly analytics summary instead of generating a draft",
    )
    args = parser.parse_args()

    if args.weekly_analytics:
        result = run_weekly_analytics()
        print("\n" + result)
    else:
        if any(v is None for v in [args.topic, args.message, args.hashtags]):
            inputs   = _collect_inputs()
            topic    = args.topic    or inputs["topic"]
            message  = args.message  or inputs["message"]
            hashtags = args.hashtags or inputs["hashtags"]
        else:
            topic    = args.topic
            message  = args.message
            hashtags = args.hashtags

        result = run(topic=topic, message=message, hashtags=hashtags)
        print("\n" + result)
        print("\nThis tweet will NOT be posted automatically.")
        print("Move the draft from Pending_Approval/ to Approved/ to trigger posting.\n")

    print("X_SKILL_READY")
