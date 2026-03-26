"""
Agent Skill: social_media_publisher
-------------------------------------
Gold Tier skill. Generates social media post drafts for Facebook and Instagram,
saves them to /Pending_Approval for human review, and records a summary in
/Reports/social_summary.md.

NEVER auto-posts. Human approval is mandatory before any content is published.

Generation modes (auto-selected):
  1. Claude API  -- if ANTHROPIC_API_KEY is present in .env
  2. Template    -- built-in template engine (no API key required)

Actual posting (Facebook/Instagram Graph API) is triggered ONLY after the draft
is moved to /Approved and processed by approval_workflow or manually executed.

Usage (interactive):
  python skills/social_media_publisher.py

Usage (CLI flags):
  python skills/social_media_publisher.py \\
      --platform  "facebook,instagram" \\
      --topic     "product launch" \\
      --message   "Exciting news! Our new product is live." \\
      --hashtags  "#launch #innovation"

Programmatic:
  from skills.social_media_publisher import run
  summary = run(platform="facebook,instagram", topic=..., message=..., hashtags=...)

Environment variables (.env):
  ANTHROPIC_API_KEY       -- enables Claude API generation
  ANTHROPIC_MODEL         -- defaults to claude-sonnet-4-6
  FB_PAGE_ACCESS_TOKEN    -- Facebook Page access token (for posting)
  FB_PAGE_ID              -- Facebook Page ID
  IG_USER_ID              -- Instagram Business Account ID (for posting)
"""

import argparse
import json
import os
import re
import textwrap
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv()

ANTHROPIC_API_KEY  = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL    = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
FB_PAGE_TOKEN      = os.getenv("FB_PAGE_ACCESS_TOKEN", "")
FB_PAGE_ID         = os.getenv("FB_PAGE_ID", "")
IG_USER_ID         = os.getenv("IG_USER_ID", "")
FB_GRAPH_VERSION   = "v19.0"
FB_GRAPH_BASE      = f"https://graph.facebook.com/{FB_GRAPH_VERSION}"

SUPPORTED_PLATFORMS = {"facebook", "instagram"}

# Common misspellings / aliases -> canonical name
_PLATFORM_ALIASES: dict[str, str] = {
    "instgram":   "instagram",
    "instragram": "instagram",
    "instagarm":  "instagram",
    "instgaram":  "instagram",
    "insta":      "instagram",
    "ig":         "instagram",
    "fb":         "facebook",
    "face":       "facebook",
}

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR    = Path(__file__).resolve().parent.parent
PENDING_DIR  = _BASE_DIR / "Pending_Approval"
REPORTS_DIR  = _BASE_DIR / "Reports"
LOGS_DIR     = _BASE_DIR / "Logs"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log(log_path: Path, message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] {message}\n")


# ---------------------------------------------------------------------------
# Slug helper
# ---------------------------------------------------------------------------

def _slugify(text: str) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug[:40]


# ---------------------------------------------------------------------------
# Platform normaliser
# ---------------------------------------------------------------------------

def _parse_platforms(raw: str) -> list[str]:
    """Return sorted, deduplicated list of valid platform names."""
    parts = [p.strip().lower() for p in re.split(r"[,\s]+", raw) if p.strip()]
    # Resolve aliases / typos before validation
    parts = [_PLATFORM_ALIASES.get(p, p) for p in parts]
    valid = [p for p in parts if p in SUPPORTED_PLATFORMS]
    if not valid:
        raise ValueError(
            f"No supported platforms found in '{raw}'. "
            f"Supported: {', '.join(sorted(SUPPORTED_PLATFORMS))}"
        )
    return sorted(set(valid))


# ---------------------------------------------------------------------------
# Interactive prompt collector
# ---------------------------------------------------------------------------

def _collect_inputs() -> dict:
    print("\n" + "=" * 60)
    print("  Social Media Publisher  --  Gold Tier")
    print("=" * 60)
    print("Answer the questions below. Press Enter for defaults.\n")

    platform = input("1) Platform(s) [facebook,instagram]: ").strip()
    if not platform:
        platform = "facebook,instagram"

    topic = input("2) Topic / Campaign theme  [business update]: ").strip()
    if not topic:
        topic = "business update"

    message = input("3) Core message / announcement: ").strip()
    if not message:
        message = "We have exciting news to share with our community."

    hashtags = input("4) Hashtags  [#business #growth]: ").strip()
    if not hashtags:
        hashtags = "#business #growth"

    print()
    return {
        "platform": platform,
        "topic":    topic,
        "message":  message,
        "hashtags": hashtags,
    }


# ---------------------------------------------------------------------------
# Template-based generator
# ---------------------------------------------------------------------------

_OPENERS = [
    "Big news from our team.",
    "We have something exciting to share.",
    "Here's what's happening on our end.",
    "A quick update from us to you.",
    "Something we've been working on is finally here.",
]

_BRIDGES = [
    "We believe this will make a real difference for you.",
    "This is part of our commitment to delivering more value.",
    "Every step we take is driven by our community.",
    "Your support makes moments like this possible.",
]

_CTAS = [
    "Follow us to stay updated.",
    "Share this post if it resonates with you.",
    "Drop a comment and let us know your thoughts.",
    "Tag someone who needs to see this.",
]


def _template_post(topic: str, message: str, hashtags: str, platform: str) -> str:
    idx    = len(topic) % len(_OPENERS)
    opener = _OPENERS[idx]
    bridge = _BRIDGES[idx % len(_BRIDGES)]
    cta    = _CTAS[idx % len(_CTAS)]

    # Instagram posts are shorter; Facebook can be longer
    if platform == "instagram":
        body = textwrap.fill(message, width=80)
        post = f"{opener}\n\n{body}\n\n{bridge}\n\n{cta}\n\n{hashtags}"
    else:
        body = textwrap.fill(message, width=80)
        post = (
            f"{opener}\n\n"
            f"{body}\n\n"
            f"{bridge}\n\n"
            f"{cta}\n\n"
            f"---\n"
            f"{hashtags}"
        )
    return post.strip()


# ---------------------------------------------------------------------------
# Claude API generator
# ---------------------------------------------------------------------------

def _claude_post(topic: str, message: str, hashtags: str, platform: str) -> str:
    import anthropic  # noqa: PLC0415

    char_limit = "150-200 words" if platform == "instagram" else "100-250 words"
    prompt = (
        f"You are a social media copywriter specialising in {platform} content.\n\n"
        f"Write a single {platform} post with the following brief:\n"
        f"Topic: {topic}\n"
        f"Core message: {message}\n"
        f"Hashtags to include: {hashtags}\n\n"
        "Requirements:\n"
        "- Tone: warm, professional, engaging — never spammy\n"
        "- Open with a strong hook (not 'We are excited to announce')\n"
        f"- Length: {char_limit}\n"
        "- End with the provided hashtags on the last line\n"
        "- Return ONLY the post text, no commentary"
    )

    client   = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    response = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=512,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip()


# ---------------------------------------------------------------------------
# Post generators (per platform)
# ---------------------------------------------------------------------------

def _generate_post(topic: str, message: str, hashtags: str, platform: str) -> tuple[str, str]:
    """Return (post_text, generation_mode)."""
    if ANTHROPIC_API_KEY:
        try:
            text = _claude_post(topic, message, hashtags, platform)
            return text, f"claude-api ({ANTHROPIC_MODEL})"
        except ImportError:
            pass
        except Exception:  # noqa: BLE001
            pass
    return _template_post(topic, message, hashtags, platform), "template"


# ---------------------------------------------------------------------------
# Draft builder
# ---------------------------------------------------------------------------

def _build_draft(
    posts:           dict[str, str],
    topic:           str,
    message:         str,
    hashtags:        str,
    platforms:       list[str],
    created_at:      str,
    generation_mode: str,
) -> str:
    platform_str = ",".join(platforms)
    sections = [
        "---",
        f"created: {created_at}",
        f"status: pending",
        f"skill: social_media_publisher",
        f"action_type: social",
        f"platforms: {platform_str}",
        f"risk_level: MEDIUM",
        f"requires_approval: true",
        f"generation_mode: {generation_mode}",
        f"topic: {topic}",
        "---",
        "",
        "## Social Media Post Draft",
        "",
    ]

    for platform, post_text in posts.items():
        sections += [
            f"### {platform.capitalize()} Post",
            "",
            post_text,
            "",
        ]

    sections += [
        "---",
        "",
        "## Campaign Brief",
        "",
        f"**Platforms:** {platform_str}",
        f"**Topic:** {topic}",
        f"**Core message:** {message}",
        f"**Hashtags:** {hashtags}",
        f"**Generated by:** {generation_mode}",
        "",
        "## Approval Instructions",
        "",
        "1. Review each platform draft above for accuracy and tone.",
        "2. Edit this file directly if changes are needed.",
        "3. Move this file to `/Approved` to authorise publishing.",
        "4. `approval_workflow` will handle execution after approval.",
        "",
        "> **Posts will NOT be published automatically.**",
        "> Human approval is mandatory before any action is taken.",
    ]

    return "\n".join(sections)


# ---------------------------------------------------------------------------
# Reports summary updater
# ---------------------------------------------------------------------------

def _update_social_summary(
    draft_name:      str,
    platforms:       list[str],
    topic:           str,
    created_at:      str,
    generation_mode: str,
    log_path:        Path,
) -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    summary_path = REPORTS_DIR / "social_summary.md"

    row = (
        f"| {created_at} "
        f"| {', '.join(p.capitalize() for p in platforms)} "
        f"| {topic[:50]} "
        f"| pending "
        f"| {draft_name} "
        f"| {generation_mode} |"
    )

    if not summary_path.exists():
        header = (
            "# Social Media Publisher -- Post Summary\n\n"
            "| Created (UTC) | Platforms | Topic | Status | Draft File | Mode |\n"
            "|---|---|---|---|---|---|\n"
        )
        summary_path.write_text(header + row + "\n", encoding="utf-8")
    else:
        with summary_path.open("a", encoding="utf-8") as fh:
            fh.write(row + "\n")

    _log(log_path, f"Summary updated: Reports/social_summary.md")


# ---------------------------------------------------------------------------
# Facebook/Instagram posting (called ONLY after human approval)
# ---------------------------------------------------------------------------

def _graph_post(endpoint: str, payload: dict) -> dict:
    """POST to Facebook Graph API. Raises on HTTP or network error."""
    data = json.dumps(payload).encode("utf-8")
    req  = urllib.request.Request(
        endpoint,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_to_facebook(post_text: str) -> tuple[bool, str]:
    """
    Publish post_text to the configured Facebook Page.
    Requires FB_PAGE_ACCESS_TOKEN and FB_PAGE_ID in .env.
    Returns (success, detail).
    """
    if not FB_PAGE_TOKEN or not FB_PAGE_ID:
        return False, "FB_PAGE_ACCESS_TOKEN or FB_PAGE_ID not configured."
    try:
        url     = f"{FB_GRAPH_BASE}/{FB_PAGE_ID}/feed"
        payload = {"message": post_text, "access_token": FB_PAGE_TOKEN}
        result  = _graph_post(url, payload)
        post_id = result.get("id", "unknown")
        return True, f"Facebook post published: id={post_id}"
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return False, f"Facebook API HTTP {exc.code}: {body}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Facebook post failed: {exc}"


def post_to_instagram(post_text: str) -> tuple[bool, str]:
    """
    Publish post_text to the configured Instagram Business Account.
    Requires FB_PAGE_ACCESS_TOKEN and IG_USER_ID in .env.
    Uses Instagram Graph API (text-only container).
    Returns (success, detail).
    """
    if not FB_PAGE_TOKEN or not IG_USER_ID:
        return False, "FB_PAGE_ACCESS_TOKEN or IG_USER_ID not configured."
    try:
        # Step 1: Create media container
        container_url     = f"{FB_GRAPH_BASE}/{IG_USER_ID}/media"
        container_payload = {
            "caption":      post_text,
            "media_type":   "REELS",          # text-only posts use REELS container
            "access_token": FB_PAGE_TOKEN,
        }
        container_result = _graph_post(container_url, container_payload)
        container_id     = container_result.get("id")
        if not container_id:
            return False, f"IG container creation failed: {container_result}"

        # Step 2: Publish container
        publish_url     = f"{FB_GRAPH_BASE}/{IG_USER_ID}/media_publish"
        publish_payload = {
            "creation_id":  container_id,
            "access_token": FB_PAGE_TOKEN,
        }
        publish_result = _graph_post(publish_url, publish_payload)
        post_id        = publish_result.get("id", "unknown")
        return True, f"Instagram post published: id={post_id}"

    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return False, f"Instagram API HTTP {exc.code}: {body}"
    except Exception as exc:  # noqa: BLE001
        return False, f"Instagram post failed: {exc}"


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run(
    platform: str = "facebook,instagram",
    topic:    str = "business update",
    message:  str = "We have exciting news to share with our community.",
    hashtags: str = "#business #growth",
) -> str:
    """
    Generate social media post drafts and save to /Pending_Approval.
    Also appends a row to /Reports/social_summary.md.
    Returns a summary string.
    NEVER auto-posts — human approval is required.
    """
    for d in (PENDING_DIR, REPORTS_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    log_path   = LOGS_DIR / "social_media_publisher.log"
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    _log(log_path, f"started | platform='{platform}' | topic='{topic}'")

    # Validate platforms
    try:
        platforms = _parse_platforms(platform)
    except ValueError as exc:
        msg = f"[ERROR] {exc}"
        _log(log_path, msg)
        return msg

    # Generate one post per platform
    posts:           dict[str, str] = {}
    generation_mode: str            = "template"

    for plat in platforms:
        post_text, mode = _generate_post(topic, message, hashtags, plat)
        posts[plat]     = post_text
        generation_mode = mode  # last mode wins (consistent across platforms)
        _log(log_path, f"Post generated for {plat} | mode={mode}")

    # Build draft document
    draft_content = _build_draft(
        posts           = posts,
        topic           = topic,
        message         = message,
        hashtags        = hashtags,
        platforms       = platforms,
        created_at      = created_at,
        generation_mode = generation_mode,
    )

    # Save draft to /Pending_Approval
    slug       = _slugify(topic)
    draft_name = f"SOCIAL_DRAFT_{slug}.md"
    draft_path = PENDING_DIR / draft_name

    counter = 1
    while draft_path.exists():
        draft_name = f"SOCIAL_DRAFT_{slug}_{counter}.md"
        draft_path = PENDING_DIR / draft_name
        counter   += 1

    draft_path.write_text(draft_content, encoding="utf-8")
    _log(log_path, f"Draft saved: Pending_Approval/{draft_name}")

    # Update /Reports/social_summary.md
    _update_social_summary(
        draft_name      = draft_name,
        platforms       = platforms,
        topic           = topic,
        created_at      = created_at,
        generation_mode = generation_mode,
        log_path        = log_path,
    )

    summary_lines = [
        "[OK] Social media draft created successfully",
        f"     File      : Pending_Approval/{draft_name}",
        f"     Platforms : {', '.join(p.capitalize() for p in platforms)}",
        f"     Topic     : {topic}",
        f"     Mode      : {generation_mode}",
        f"     Summary   : Reports/social_summary.md (updated)",
    ]

    summary = "\n".join(summary_lines)
    _log(log_path, f"completed: {draft_name}")
    return summary


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Generate social media post drafts for Facebook/Instagram (Gold Tier).",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument("--platform", default=None,
                        help="Comma-separated platforms: facebook,instagram")
    parser.add_argument("--topic",    default=None, help="Topic / Campaign theme")
    parser.add_argument("--message",  default=None, help="Core message or announcement")
    parser.add_argument("--hashtags", default=None, help="Hashtags to include")
    args = parser.parse_args()

    if any(v is None for v in [args.platform, args.topic, args.message, args.hashtags]):
        inputs   = _collect_inputs()
        platform = args.platform or inputs["platform"]
        topic    = args.topic    or inputs["topic"]
        message  = args.message  or inputs["message"]
        hashtags = args.hashtags or inputs["hashtags"]
    else:
        platform = args.platform
        topic    = args.topic
        message  = args.message
        hashtags = args.hashtags

    result = run(
        platform = platform,
        topic    = topic,
        message  = message,
        hashtags = hashtags,
    )

    print("\n" + result)
    print("\nPosts will NOT be published automatically.")
    print("Move the draft from Pending_Approval/ to Approved/ to trigger execution.\n")
    print("SOCIAL_SKILL_READY")
