"""
Agent Skill: process_needs_action
----------------------------------
Scans /Needs_Action for .md files, generates a structured PLAN file in /Plans
for each one, then moves the source file to /Done.

No external APIs are called. All work is strictly within the project directory.
"""

import os
import shutil
import re
from datetime import datetime, timezone
from pathlib import Path


# ---------------------------------------------------------------------------
# Paths (resolved relative to this file so the skill works from any cwd)
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent.parent
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"
PLANS_DIR        = _BASE_DIR / "Plans"
DONE_DIR         = _BASE_DIR / "Done"
DASHBOARD_PATH   = _BASE_DIR / "Dashboard.md"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _slugify(name: str) -> str:
    """Convert a filename stem to a safe slug for the plan filename."""
    slug = name.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug


def _summarize_content(content: str) -> str:
    """
    Extract a one-line objective from the file content.
    Uses the first non-empty, non-heading line as the summary.
    Falls back to the filename if nothing useful is found.
    """
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        # Skip markdown headings (##, #) — use the heading text itself
        if line.startswith("#"):
            return line.lstrip("#").strip()
        return line
    return "(No description provided)"


def _build_plan(source_file: str, objective: str, created_at: str) -> str:
    return f"""---
created: {created_at}
status: pending
source_file: {source_file}
---

## Objective
{objective}

## Steps
- [ ] Analyze request
- [ ] Draft solution plan
- [ ] Update Dashboard
- [ ] Mark complete
"""


def _update_dashboard(processed: list[dict]) -> None:
    """Append processed entries to the Dashboard activity table."""
    if not DASHBOARD_PATH.exists() or not processed:
        return

    text = DASHBOARD_PATH.read_text(encoding="utf-8")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # Build new rows
    new_rows = "\n".join(
        f"| {today} | Plan created: {p['plan_file']} | Completed |"
        for p in processed
    )

    # Insert before the closing quote-block line or at end of activity table
    if "## Recent Activity" in text:
        # Find the last table row and append after it
        lines = text.splitlines()
        insert_idx = None
        in_activity = False
        for i, line in enumerate(lines):
            if "## Recent Activity" in line:
                in_activity = True
            if in_activity and line.startswith("|"):
                insert_idx = i
        if insert_idx is not None:
            lines.insert(insert_idx + 1, new_rows)
            text = "\n".join(lines) + "\n"

    # Update pending task count
    count_match = re.search(r"(\| Pending Tasks\s*\|\s*)(\d+)", text)
    if count_match:
        current = int(count_match.group(2))
        text = text[: count_match.start(2)] + str(current + len(processed)) + text[count_match.end(2):]

    DASHBOARD_PATH.write_text(text, encoding="utf-8")


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run() -> str:
    """
    Process all .md files in /Needs_Action.

    Returns a summary string suitable for logging.
    """
    # Ensure directories exist (safe no-op if already present)
    NEEDS_ACTION_DIR.mkdir(parents=True, exist_ok=True)
    PLANS_DIR.mkdir(parents=True, exist_ok=True)
    DONE_DIR.mkdir(parents=True, exist_ok=True)

    md_files = sorted(NEEDS_ACTION_DIR.glob("*.md"))

    if not md_files:
        return "process_needs_action: no .md files found in Needs_Action — nothing to do."

    processed = []
    errors    = []

    for md_path in md_files:
        try:
            content   = md_path.read_text(encoding="utf-8")
            objective = _summarize_content(content)
            created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            # Build plan filename: PLAN_<slug>.md
            slug      = _slugify(md_path.stem)
            plan_name = f"PLAN_{slug}.md"
            plan_path = PLANS_DIR / plan_name

            # Avoid overwriting an existing plan
            counter = 1
            while plan_path.exists():
                plan_name = f"PLAN_{slug}_{counter}.md"
                plan_path = PLANS_DIR / plan_name
                counter  += 1

            # Write plan
            plan_content = _build_plan(
                source_file=md_path.name,
                objective=objective,
                created_at=created_at,
            )
            plan_path.write_text(plan_content, encoding="utf-8")

            # Move source to Done (rename = atomic on same filesystem)
            dest = DONE_DIR / md_path.name
            # If a file with same name already exists in Done, suffix it
            if dest.exists():
                dest = DONE_DIR / f"{md_path.stem}_{created_at.replace(':', '-')}.md"
            shutil.move(str(md_path), str(dest))

            processed.append({"source": md_path.name, "plan_file": plan_name})

        except Exception as exc:  # noqa: BLE001
            errors.append(f"{md_path.name}: {exc}")

    # Update dashboard
    _update_dashboard(processed)

    # Build result summary
    lines = [f"process_needs_action: processed {len(processed)} file(s)."]
    for p in processed:
        lines.append(f"  [OK]  {p['source']} -> Plans/{p['plan_file']} | moved to Done/")
    for e in errors:
        lines.append(f"  [ERR] {e}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    result = run()
    print(result)
    print("\nAGENT_SKILL_CREATED")
