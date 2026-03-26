"""
triggers/trigger_posts.py
--------------------------
Generate social media post drafts from a topic prompt.

Asks the user for a topic, generates a LinkedIn post (via Claude API or
built-in template), and saves the draft to /Pending_Approval.

File naming: POST_linkedin_YYYY_MM_DD[_N].md  (unique, auto-incremented)
Status:      pending  (human approval required before posting)

Usage:
    python triggers/trigger_posts.py
    python triggers/trigger_posts.py --topic "AI automation for business"
    python triggers/trigger_posts.py --topic "AI automation" --platform twitter
    python triggers/trigger_posts.py --dry-run

Supported platforms: linkedin, twitter, facebook, instagram
"""

import argparse
import os
import sys
import textwrap
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL   = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")

_BASE_DIR    = Path(__file__).resolve().parent.parent
PENDING_DIR  = _BASE_DIR / "Pending_Approval"
LOGS_DIR     = _BASE_DIR / "Logs"
LOG_FILE     = LOGS_DIR / "trigger_posts.log"

SUPPORTED_PLATFORMS = ("linkedin", "twitter", "facebook", "instagram")

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log(message: str) -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with LOG_FILE.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] {message}\n")


# ---------------------------------------------------------------------------
# Unique filename helper
# ---------------------------------------------------------------------------

def _unique_path(directory: Path, stem: str, suffix: str = ".md") -> Path:
    """
    Return a Path that does not yet exist.
    If stem.md is taken, tries stem_2.md, stem_3.md, …
    """
    candidate = directory / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        candidate = directory / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


# ---------------------------------------------------------------------------
# Content generation — Claude API
# ---------------------------------------------------------------------------

def _generate_via_api(topic: str, platform: str) -> str:
    """Call Claude API to generate post content. Returns body text only."""
    import anthropic  # noqa: PLC0415

    platform_guides = {
        "linkedin": (
            "Write a professional LinkedIn post. Use 3–5 short paragraphs. "
            "Include 3–5 relevant hashtags at the end. "
            "Tone: confident, insightful, business-focused. No emojis."
        ),
        "twitter": (
            "Write a punchy tweet under 280 characters. "
            "Include 2–3 relevant hashtags inline or at the end. "
            "Tone: direct, engaging."
        ),
        "facebook": (
            "Write a friendly Facebook post. 2–4 short paragraphs. "
            "Include 3–4 relevant hashtags at the end. "
            "Tone: conversational, approachable."
        ),
        "instagram": (
            "Write an Instagram caption. 1–3 short paragraphs. "
            "Include 5–8 relevant hashtags at the end. "
            "Tone: inspirational, visual."
        ),
    }

    guide = platform_guides.get(platform, platform_guides["linkedin"])

    client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    response = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=512,
        messages=[
            {
                "role": "user",
                "content": (
                    f"Topic: {topic}\n\n"
                    f"Platform: {platform.upper()}\n\n"
                    f"{guide}\n\n"
                    "Output ONLY the post body — no preamble, no labels."
                ),
            }
        ],
    )
    return response.content[0].text.strip()


# ---------------------------------------------------------------------------
# Content generation — built-in template
# ---------------------------------------------------------------------------

_HASHTAG_MAP = {
    "ai":           ["#AI", "#ArtificialIntelligence", "#MachineLearning"],
    "automation":   ["#Automation", "#WorkflowAutomation", "#Efficiency"],
    "business":     ["#Business", "#BusinessGrowth", "#Entrepreneurship"],
    "marketing":    ["#Marketing", "#DigitalMarketing", "#GrowthHacking"],
    "productivity": ["#Productivity", "#WorkSmart", "#TimeManagement"],
    "sales":        ["#Sales", "#Revenue", "#B2B"],
    "tech":         ["#Tech", "#Technology", "#Innovation"],
    "startup":      ["#Startup", "#Founder", "#Entrepreneurship"],
    "data":         ["#Data", "#Analytics", "#DataDriven"],
    "cloud":        ["#Cloud", "#CloudComputing", "#SaaS"],
}

_PLATFORM_TEMPLATES = {
    "linkedin": textwrap.dedent("""\
        {topic_title} is reshaping how forward-thinking businesses operate.

        Companies that act early gain an undeniable edge:
        - Reduced manual workloads
        - Faster decision-making backed by real data
        - Scalable systems that grow without proportional headcount

        The question isn't whether to adopt {topic} — it's how quickly you can
        make it work for your organisation.

        What's your biggest challenge with {topic} right now? Drop it in the comments.

        {hashtags}"""),

    "twitter": (
        "{topic_title}: the competitive edge you can't afford to ignore. "
        "Early adopters are already pulling ahead. Are you? {hashtags}"
    ),

    "facebook": textwrap.dedent("""\
        Have you thought about how {topic} could change your business?

        More and more companies are discovering that {topic_title} isn't just a
        buzzword — it's a practical tool that saves time, cuts costs, and opens
        new opportunities.

        If you're curious about where to start, let's talk!

        {hashtags}"""),

    "instagram": textwrap.dedent("""\
        The future belongs to those who embrace change.

        {topic_title} is not a distant concept — it's happening right now,
        and businesses that lean in are seeing remarkable results.

        Your next big leap could start today.

        {hashtags}"""),
}


def _pick_hashtags(topic: str, platform: str) -> str:
    words   = topic.lower().split()
    tags: list[str] = []
    seen: set[str] = set()

    for word in words:
        for key, candidates in _HASHTAG_MAP.items():
            if key in word or word in key:
                for tag in candidates:
                    if tag not in seen:
                        tags.append(tag)
                        seen.add(tag)

    # Fallback generic tags
    fallbacks = ["#Business", "#Innovation", "#Growth", "#Strategy", "#Success"]
    for tag in fallbacks:
        if tag not in seen:
            tags.append(tag)
            seen.add(tag)

    limits = {"linkedin": 5, "twitter": 3, "facebook": 4, "instagram": 8}
    return " ".join(tags[: limits.get(platform, 5)])


def _generate_via_template(topic: str, platform: str) -> str:
    topic_title = topic.title()
    hashtags    = _pick_hashtags(topic, platform)
    template    = _PLATFORM_TEMPLATES.get(platform, _PLATFORM_TEMPLATES["linkedin"])
    return template.format(
        topic=topic,
        topic_title=topic_title,
        hashtags=hashtags,
    )


# ---------------------------------------------------------------------------
# Core: generate content
# ---------------------------------------------------------------------------

def _generate_content(topic: str, platform: str) -> tuple[str, str]:
    """
    Returns (body_text, mode) where mode is 'api' or 'template'.
    """
    if ANTHROPIC_API_KEY:
        try:
            body = _generate_via_api(topic, platform)
            return body, "api"
        except Exception as exc:  # noqa: BLE001
            _log(f"WARN  Claude API failed ({exc}), falling back to template")

    return _generate_via_template(topic, platform), "template"


# ---------------------------------------------------------------------------
# Core: save draft
# ---------------------------------------------------------------------------

def _save_draft(topic: str, platform: str, body: str, dry_run: bool = False) -> Path:
    """Build the Markdown file and save it. Returns the destination path."""
    today     = date.today().strftime("%Y_%m_%d")
    stem      = f"POST_{platform}_{today}"
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    dest      = _unique_path(PENDING_DIR, stem)
    created   = date.today().isoformat()

    frontmatter = (
        f"---\n"
        f"platform: {platform}\n"
        f"status: pending\n"
        f"created: {created}\n"
        f"topic: \"{topic}\"\n"
        f"requires_approval: true\n"
        f"---\n\n"
    )
    content = frontmatter + body + "\n"

    if not dry_run:
        dest.write_text(content, encoding="utf-8")

    return dest


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def run(
    topic:    str,
    platform: str = "linkedin",
    dry_run:  bool = False,
) -> str:
    """
    Generate a social media post draft and save it to /Pending_Approval.

    Args:
        topic:    The subject of the post (e.g. "AI automation for business").
        platform: Target platform — linkedin | twitter | facebook | instagram.
        dry_run:  If True, generate content but do not write the file.

    Returns:
        A human-readable summary string.
    """
    platform = platform.lower().strip()
    if platform not in SUPPORTED_PLATFORMS:
        return (
            f"[ERROR] Unsupported platform '{platform}'. "
            f"Choose from: {', '.join(SUPPORTED_PLATFORMS)}"
        )

    _log(f"ATTEMPT  topic='{topic}' platform={platform} dry_run={dry_run}")

    body, mode = _generate_content(topic, platform)
    dest       = _save_draft(topic, platform, body, dry_run=dry_run)

    label  = "[DRY-RUN] Would save" if dry_run else "Saved"
    result = f"[OK] {label} -> {dest.name}  (mode={mode})"
    _log(f"SUCCESS  {result}")
    print(result)
    return result


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a social media post draft and save it to /Pending_Approval.",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--topic",
        default="",
        help="Post topic (prompted interactively if omitted)",
    )
    parser.add_argument(
        "--platform",
        default="linkedin",
        choices=SUPPORTED_PLATFORMS,
        help="Target platform (default: linkedin)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Generate content but do not write any file",
    )
    args = parser.parse_args()

    topic = args.topic.strip()
    if not topic:
        try:
            topic = input("Enter post topic: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nAborted.")
            sys.exit(0)

    if not topic:
        print("[ERROR] Topic cannot be empty.")
        sys.exit(1)

    result = run(topic=topic, platform=args.platform, dry_run=args.dry_run)

    if "[ERROR]" in result:
        sys.exit(1)


if __name__ == "__main__":
    main()
