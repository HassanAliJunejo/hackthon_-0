"""
Agent Skill: update_dashboard
------------------------------
Counts .md files in /Needs_Action (pending) and /Done (completed),
updates the Task Summary table in Dashboard.md, then appends a
timestamped entry to the Recent Activity table.

No external APIs. All work is strictly inside the project directory.
"""

import re
from datetime import datetime, timezone
from pathlib import Path


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR      = Path(__file__).resolve().parent.parent
NEEDS_ACTION   = _BASE_DIR / "Needs_Action"
DONE_DIR       = _BASE_DIR / "Done"
DASHBOARD_PATH = _BASE_DIR / "Dashboard.md"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _count_md(folder: Path) -> int:
    """Return number of .md files directly inside *folder*."""
    if not folder.exists():
        return 0
    return sum(1 for f in folder.iterdir() if f.is_file() and f.suffix == ".md")


def _replace_count(text: str, label: str, new_value: int) -> str:
    """
    Replace the count cell in a markdown table row that starts with *label*.
    Matches:  | Pending Tasks        | 3     |
    Replaces the number while preserving surrounding whitespace/pipes.
    """
    pattern = rf"(\|\s*{re.escape(label)}\s*\|\s*)(\d+)(\s*\|)"
    replacement = rf"\g<1>{new_value}\g<3>"
    updated, n = re.subn(pattern, replacement, text)
    if n == 0:
        # Row missing — append it inside the Task Summary table
        table_end = re.search(r"(\| Completed Tasks.*?\|)", updated)
        if table_end:
            insert_at = table_end.end()
            row = f"\n| {label:<20} | {new_value:<5} |"
            updated = updated[:insert_at] + row + updated[insert_at:]
    return updated


def _update_last_updated(text: str, date_str: str) -> str:
    """Replace the **Last Updated:** value."""
    return re.sub(
        r"(\*\*Last Updated:\*\*\s*)[\d-]+",
        rf"\g<1>{date_str}",
        text,
    )


def _append_activity_row(text: str, timestamp: str) -> str:
    """
    Append a new row to the ## Recent Activity table.
    Inserts after the last table row (line starting with '|') that follows
    the ## Recent Activity heading, before the trailing '---' separator.
    """
    action  = f"[{timestamp}] Dashboard updated"
    new_row = f"| {timestamp[:10]} | {action:<45} | Completed |"

    lines       = text.splitlines()
    in_activity = False
    last_row_idx = None

    for i, line in enumerate(lines):
        if re.match(r"^##\s+Recent Activity", line):
            in_activity = True
            continue
        if in_activity:
            if line.startswith("|"):
                last_row_idx = i
            elif line.strip() == "---" and last_row_idx is not None:
                # Stop at the next section separator
                break

    if last_row_idx is not None:
        lines.insert(last_row_idx + 1, new_row)
    else:
        # Fallback: append before the final blockquote
        lines.append(new_row)

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run() -> str:
    """
    Update Dashboard.md with current file counts and a new activity entry.

    Returns a one-line summary string.
    """
    if not DASHBOARD_PATH.exists():
        return "update_dashboard: Dashboard.md not found — aborting."

    pending   = _count_md(NEEDS_ACTION)
    completed = _count_md(DONE_DIR)

    now       = datetime.now(timezone.utc)
    date_str  = now.strftime("%Y-%m-%d")
    timestamp = now.strftime("%Y-%m-%d %H:%M")

    text = DASHBOARD_PATH.read_text(encoding="utf-8")

    text = _update_last_updated(text, date_str)
    text = _replace_count(text, "Pending Tasks",   pending)
    text = _replace_count(text, "Completed Tasks", completed)
    text = _append_activity_row(text, timestamp)

    DASHBOARD_PATH.write_text(text, encoding="utf-8")

    return (
        f"update_dashboard: Pending={pending} | Completed={completed} | "
        f"Dashboard.md updated at {timestamp} UTC"
    )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    result = run()
    print(result)
    print("\nDASHBOARD_SKILL_READY")
