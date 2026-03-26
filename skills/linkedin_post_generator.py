"""
Agent Skill: linkedin_post_generator
--------------------------------------
Silver Tier skill. Interactively collects campaign inputs, generates a
confident professional LinkedIn business sales post, and saves the draft
to /Pending_Approval.

NEVER auto-posts. Human approval is mandatory.

Generation modes (auto-selected):
  1. Claude API  -- if ANTHROPIC_API_KEY is present in .env
  2. Template    -- rich built-in template engine (no API key required)

Usage (interactive):
  python skills/linkedin_post_generator.py

Usage (CLI flags):
  python skills/linkedin_post_generator.py \
      --topic    "Q2 product launch" \
      --audience "SME founders and ops managers" \
      --benefit  "Cut operational costs by 40% in 90 days" \
      --cta_type "Book a free demo"

Programmatic:
  from skills.linkedin_post_generator import run
  summary = run(topic=..., audience=..., benefit=..., cta_type=...)
"""

import argparse
import os
import re
import textwrap
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL   = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR   = Path(__file__).resolve().parent.parent
PENDING_DIR = _BASE_DIR / "Pending_Approval"
LOGS_DIR    = _BASE_DIR / "Logs"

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
# Interactive prompt collector
# ---------------------------------------------------------------------------

def _collect_inputs() -> dict:
    """Prompt the user for the four campaign inputs interactively."""
    print("\n" + "=" * 60)
    print("  LinkedIn Post Generator  --  Silver Tier")
    print("=" * 60)
    print("Answer the four questions below. Press Enter to use the")
    print("default value shown in [brackets].\n")

    topic = input("1) Topic / Campaign theme  [business growth]: ").strip()
    if not topic:
        topic = "business growth"

    audience = input("2) Target Audience         [business owners and decision-makers]: ").strip()
    if not audience:
        audience = "business owners and decision-makers"

    benefit = input("3) Key Benefit             [save time and increase revenue]: ").strip()
    if not benefit:
        benefit = "save time and increase revenue"

    cta_type = input("4) CTA type                [Book a free demo]: ").strip()
    if not cta_type:
        cta_type = "Book a free demo"

    print()
    return {
        "topic":    topic,
        "audience": audience,
        "benefit":  benefit,
        "cta_type": cta_type,
    }


# ---------------------------------------------------------------------------
# Template-based generator (no API key required)
# ---------------------------------------------------------------------------

_HOOKS = [
    "Most businesses are leaving money on the table.",
    "The market is shifting. Are you ready?",
    "What separates top-performing teams from the rest?",
    "Growth doesn't happen by accident.",
    "Here's what high-growth companies do differently.",
]

_TRANSITIONS = [
    "Here's what we've seen work:",
    "The solution is simpler than you think:",
    "We built something to change that:",
    "That's exactly why we created this:",
    "After working with hundreds of clients, the answer is clear:",
]

_SOCIAL_PROOF = [
    "Our clients have seen measurable results within the first 90 days.",
    "Businesses that act now gain a compounding advantage over competitors who wait.",
    "The results speak for themselves — efficiency up, overhead down.",
    "Teams using this approach consistently outperform industry benchmarks.",
]

_CLOSERS = [
    "The window is open. It won't stay that way.",
    "Your competitors are already moving. Don't let them move without you.",
    "This is the kind of decision you'll wish you made sooner.",
    "The best time to act was yesterday. The second best time is today.",
]

_HASHTAG_SETS = [
    "#B2B #SaaS #BusinessGrowth #Leadership #Sales",
    "#Innovation #BusinessStrategy #GrowthMindset #Entrepreneurship",
    "#FutureOfWork #Productivity #ScaleUp #ROI #BusinessDevelopment",
    "#B2BGrowth #StartupLife #DigitalTransformation #Results",
]


def _template_post(topic: str, audience: str, benefit: str, cta_type: str) -> str:
    idx = len(topic) % len(_HOOKS)

    hook       = _HOOKS[idx]
    transition = _TRANSITIONS[idx % len(_TRANSITIONS)]
    proof      = _SOCIAL_PROOF[idx % len(_SOCIAL_PROOF)]
    closer     = _CLOSERS[idx % len(_CLOSERS)]
    hashtags   = _HASHTAG_SETS[idx % len(_HASHTAG_SETS)]

    benefit_block = textwrap.fill(benefit, width=72)

    post = f"""{hook}

If you're a {audience}, you already know how competitive {topic} has become. The businesses pulling ahead aren't working harder — they're making smarter decisions, faster.

{transition}

{benefit_block}

{proof}

If you're serious about results in {topic}, this is worth 15 minutes of your time.

{closer}

>> {cta_type}

---
{hashtags}
"""
    return post.strip()


# ---------------------------------------------------------------------------
# Claude API generator
# ---------------------------------------------------------------------------

def _claude_post(topic: str, audience: str, benefit: str, cta_type: str) -> str:
    import anthropic  # noqa: PLC0415

    prompt = (
        "You are a senior B2B copywriter specialising in LinkedIn content.\n\n"
        "Write a single LinkedIn post with the following brief:\n"
        f"Topic: {topic}\n"
        f"Target Audience: {audience}\n"
        f"Key Benefit: {benefit}\n"
        f"CTA type: {cta_type}\n\n"
        "Requirements:\n"
        "- Tone: confident, professional, direct — never salesy or cliche\n"
        "- Open with a bold hook (statement or question) — no 'I am excited to share'\n"
        "- Speak directly to the target audience's pain point\n"
        "- Highlight the key benefit clearly and concisely\n"
        "- Include a clear, specific CTA in the final lines\n"
        "- End with 4-6 relevant hashtags on the last line\n"
        "- Length: 150-250 words\n"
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
# Draft builder
# ---------------------------------------------------------------------------

def _build_draft(
    post_text:       str,
    topic:           str,
    audience:        str,
    benefit:         str,
    cta_type:        str,
    created_at:      str,
    generation_mode: str,
) -> str:
    return (
        f"---\n"
        f"created: {created_at}\n"
        f"status: pending\n"
        f"skill: linkedin_post_generator\n"
        f"action_type: linkedin\n"
        f"risk_level: MEDIUM\n"
        f"requires_approval: true\n"
        f"generation_mode: {generation_mode}\n"
        f"topic: {topic}\n"
        f"audience: {audience}\n"
        f"---\n"
        f"\n"
        f"## LinkedIn Post Draft\n"
        f"\n"
        f"{post_text}\n"
        f"\n"
        f"---\n"
        f"\n"
        f"## Brief\n"
        f"\n"
        f"**Target Audience:** {audience}\n"
        f"**Key Benefit:** {benefit}\n"
        f"**CTA Type:** {cta_type}\n"
        f"**Generated by:** {generation_mode}\n"
        f"\n"
        f"## Approval Instructions\n"
        f"\n"
        f"1. Review the post above for accuracy and tone.\n"
        f"2. Edit the draft directly in this file if changes are needed.\n"
        f"3. Move this file to `/Approved` to authorise publishing.\n"
        f"4. `approval_workflow` will handle execution after approval.\n"
        f"\n"
        f"> **This post will NOT be published automatically.**\n"
        f"> Human approval is mandatory before any action is taken.\n"
    )


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run(
    topic:    str = "business growth",
    audience: str = "business owners and decision-makers",
    benefit:  str = "save time and increase revenue",
    cta_type: str = "Book a free demo",
) -> str:
    """
    Generate a LinkedIn post draft and save it to /Pending_Approval.
    Returns a summary string.
    """
    PENDING_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)

    log_path   = LOGS_DIR / "linkedin_post_generator.log"
    created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    _log(log_path, f"started | topic='{topic}' | audience='{audience}' | benefit='{benefit}'")

    # --- Generate post ---
    generation_mode = "template"
    post_text       = ""
    generation_note = ""

    if ANTHROPIC_API_KEY:
        try:
            post_text       = _claude_post(topic, audience, benefit, cta_type)
            generation_mode = f"claude-api ({ANTHROPIC_MODEL})"
            _log(log_path, f"Post generated via Claude API model={ANTHROPIC_MODEL}")
        except ImportError:
            generation_note = "anthropic package not installed — fell back to template."
            _log(log_path, f"WARN: {generation_note}")
            post_text = _template_post(topic, audience, benefit, cta_type)
        except Exception as exc:  # noqa: BLE001
            generation_note = f"Claude API error ({exc}) — fell back to template."
            _log(log_path, f"WARN: {generation_note}")
            post_text = _template_post(topic, audience, benefit, cta_type)
    else:
        _log(log_path, "ANTHROPIC_API_KEY not set — using template generator.")
        post_text = _template_post(topic, audience, benefit, cta_type)

    # --- Build and save draft ---
    draft_content = _build_draft(
        post_text       = post_text,
        topic           = topic,
        audience        = audience,
        benefit         = benefit,
        cta_type        = cta_type,
        created_at      = created_at,
        generation_mode = generation_mode,
    )

    slug       = _slugify(topic)
    draft_name = f"LINKEDIN_DRAFT_{slug}.md"
    draft_path = PENDING_DIR / draft_name

    counter = 1
    while draft_path.exists():
        draft_name = f"LINKEDIN_DRAFT_{slug}_{counter}.md"
        draft_path = PENDING_DIR / draft_name
        counter   += 1

    draft_path.write_text(draft_content, encoding="utf-8")
    _log(log_path, f"Draft saved: Pending_Approval/{draft_name} | mode={generation_mode}")

    summary_lines = [
        f"[OK] Draft created successfully",
        f"     File    : Pending_Approval/{draft_name}",
        f"     Topic   : {topic}",
        f"     Audience: {audience}",
        f"     Benefit : {benefit}",
        f"     CTA     : {cta_type}",
        f"     Mode    : {generation_mode}",
    ]
    if generation_note:
        summary_lines.append(f"     Note    : {generation_note}")

    summary = "\n".join(summary_lines)
    _log(log_path, f"completed: {draft_name}")
    return summary


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Generate a LinkedIn business sales post draft (Silver Tier).",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument("--topic",    default=None, help="Topic / Campaign theme")
    parser.add_argument("--audience", default=None, help="Target audience description")
    parser.add_argument("--benefit",  default=None, help="Key benefit of the product/service")
    parser.add_argument("--cta_type", default=None, help="CTA type (e.g. 'Book a free demo')")
    args = parser.parse_args()

    # If any argument is missing, fall back to interactive mode
    if any(v is None for v in [args.topic, args.audience, args.benefit, args.cta_type]):
        inputs = _collect_inputs()
        topic    = args.topic    or inputs["topic"]
        audience = args.audience or inputs["audience"]
        benefit  = args.benefit  or inputs["benefit"]
        cta_type = args.cta_type or inputs["cta_type"]
    else:
        topic    = args.topic
        audience = args.audience
        benefit  = args.benefit
        cta_type = args.cta_type

    result = run(
        topic    = topic,
        audience = audience,
        benefit  = benefit,
        cta_type = cta_type,
    )

    print("\n" + result)
    print("\nThis post will NOT be published automatically.")
    print("Move the draft from Pending_Approval/ to Approved/ to trigger execution.\n")
    print("LINKEDIN_SKILL_READY")
