"""
Agent Skill: reasoning_loop
----------------------------
Silver Tier skill. Scans /Needs_Action for .md files. For each file:
  - Performs deep heuristic analysis of content
  - Produces a detailed PLAN_<slug>.md in /Plans with risk assessment
  - If the action involves email, LinkedIn, or an external API:
      moves the PLAN to /Pending_Approval (awaits human approval)
      source file remains in /Needs_Action until approved
  - Otherwise:
      moves the source file to /Done
      PLAN remains in /Plans

Plan frontmatter: created / status / risk_level / requires_approval
All actions are logged to /Logs/reasoning_loop.log
"""

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path


# ---------------------------------------------------------------------------
# Paths (resolved relative to this file so the skill works from any cwd)
# ---------------------------------------------------------------------------
_BASE_DIR        = Path(__file__).resolve().parent.parent
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"
PLANS_DIR        = _BASE_DIR / "Plans"
DONE_DIR         = _BASE_DIR / "Done"
PENDING_DIR      = _BASE_DIR / "Pending_Approval"
LOGS_DIR         = _BASE_DIR / "Logs"


# ---------------------------------------------------------------------------
# Keyword sets for approval detection
# ---------------------------------------------------------------------------
_EMAIL_KEYWORDS = {
    "email", "send", "reply", "forward", "gmail", "smtp",
    "message", "mail", "outbox", "compose",
}
_LINKEDIN_KEYWORDS = {
    "linkedin", "post", "publish", "article", "share",
    "connection", "profile", "network", "announcement",
}
_API_KEYWORDS = {
    "api", "webhook", "http", "https", "endpoint", "request",
    "integration", "slack", "twitter", "facebook", "instagram",
    "rest", "graphql", "curl", "fetch", "external", "third-party",
}

_HIGH_RISK_KEYWORDS = {
    "delete", "remove", "drop", "purge", "terminate", "shutdown",
    "payment", "invoice", "transfer", "wire", "financial", "bank",
    "password", "credential", "secret", "token", "key", "irreversible",
}
_MEDIUM_RISK_KEYWORDS = {
    "update", "modify", "change", "edit", "configure", "deploy",
    "migrate", "replace", "override", "reset",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _slugify(name: str) -> str:
    """Convert a filename stem to a safe slug."""
    slug = name.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug


def _tokens(text: str) -> set[str]:
    """Return lowercase word tokens from text."""
    return set(re.findall(r"[a-z]+", text.lower()))


def _detect_approval_triggers(tokens: set[str]) -> tuple[bool, list[str]]:
    """Return (requires_approval, list_of_trigger_reasons)."""
    reasons: list[str] = []
    if tokens & _EMAIL_KEYWORDS:
        reasons.append("email / messaging action detected")
    if tokens & _LINKEDIN_KEYWORDS:
        reasons.append("LinkedIn / social publishing detected")
    if tokens & _API_KEYWORDS:
        reasons.append("external API / webhook detected")
    return bool(reasons), reasons


def _assess_risk(tokens: set[str], requires_approval: bool) -> str:
    if tokens & _HIGH_RISK_KEYWORDS:
        return "HIGH"
    if requires_approval or tokens & _MEDIUM_RISK_KEYWORDS:
        return "MEDIUM"
    return "LOW"


def _extract_objective(content: str) -> str:
    """Return the first meaningful line or heading text."""
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            return line.lstrip("#").strip()
        return line
    return "(No description provided)"


def _extract_sections(content: str) -> dict[str, str]:
    """Best-effort extraction of ## sections from the source file."""
    sections: dict[str, str] = {}
    current_heading: str | None = None
    buffer: list[str] = []

    for line in content.splitlines():
        if line.startswith("##"):
            if current_heading is not None:
                sections[current_heading] = "\n".join(buffer).strip()
            current_heading = line.lstrip("#").strip()
            buffer = []
        elif current_heading is not None:
            buffer.append(line)

    if current_heading is not None:
        sections[current_heading] = "\n".join(buffer).strip()

    return sections


def _build_detailed_plan(content: str) -> str:
    """
    Construct the Detailed Plan section from parsed content sections.
    Falls back to a truncated view of the raw content when no ## sections exist.
    """
    sections = _extract_sections(content)
    if sections:
        lines: list[str] = []
        for heading, body in sections.items():
            snippet = body[:400] + ("..." if len(body) > 400 else "")
            lines.append(f"**{heading}**\n{snippet}" if snippet else f"**{heading}** *(empty)*")
        return "\n\n".join(lines)
    # Fallback: first 500 chars of raw content
    raw = content.strip()
    return raw[:500] + ("..." if len(raw) > 500 else "")


def _build_plan(
    source_file: str,
    content: str,
    created_at: str,
    risk_level: str,
    requires_approval: bool,
    approval_reasons: list[str],
) -> str:
    objective     = _extract_objective(content)
    detailed_plan = _build_detailed_plan(content)

    # Risk narrative
    risk_narratives = {
        "HIGH": (
            "This task carries HIGH risk. It involves destructive, financial, or "
            "credential-related operations. Human review is mandatory before any "
            "execution step is taken."
        ),
        "MEDIUM": (
            "This task carries MEDIUM risk. It modifies state or communicates externally. "
            "Verify all parameters and confirm approval is on record before proceeding."
        ),
        "LOW": (
            "This task carries LOW risk. It is a read-only or purely local operation "
            "with no external side effects anticipated."
        ),
    }
    risk_note = risk_narratives[risk_level]

    approval_block = (
        "YES — " + "; ".join(approval_reasons)
        if requires_approval
        else "NO — action is local and non-sensitive"
    )

    execution_steps: list[str] = [
        "- [ ] Review source file and confirm objective is correctly understood",
        "- [ ] Validate that all required inputs and resources are available",
    ]
    if requires_approval:
        execution_steps += [
            "- [ ] Human reviews this plan in /Pending_Approval",
            "- [ ] Human moves approved plan to /Approved to authorise execution",
            "- [ ] Execute only the steps listed in this plan — no scope creep",
            "- [ ] Log full outcome to /Logs/reasoning_loop.log",
        ]
    else:
        execution_steps += [
            "- [ ] Execute plan steps in order",
            "- [ ] Log outcome to /Logs/reasoning_loop.log",
            "- [ ] Move source file to /Done",
        ]
    execution_steps.append("- [ ] Update Dashboard.md")

    return (
        f"---\n"
        f"created: {created_at}\n"
        f"status: pending\n"
        f"source_file: {source_file}\n"
        f"risk_level: {risk_level}\n"
        f"requires_approval: {'true' if requires_approval else 'false'}\n"
        f"---\n"
        f"\n"
        f"## Objective\n"
        f"{objective}\n"
        f"\n"
        f"## Detailed Plan\n"
        f"{detailed_plan}\n"
        f"\n"
        f"## Risks\n"
        f"**Risk level:** {risk_level}\n"
        f"\n"
        f"{risk_note}\n"
        f"\n"
        f"**Approval required:** {approval_block}\n"
        f"\n"
        f"## Execution Steps\n"
        + "\n".join(execution_steps)
        + "\n"
    )


def _unique_path(directory: Path, filename: str, timestamp: str) -> Path:
    """Return a non-colliding path inside directory."""
    dest = directory / filename
    if not dest.exists():
        return dest
    stem = Path(filename).stem
    safe_ts = timestamp.replace(":", "-")
    return directory / f"{stem}_{safe_ts}.md"


def _log(log_path: Path, message: str) -> None:
    """Append a timestamped log entry (append-only per Silver Tier policy)."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] {message}\n")


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run() -> str:
    """
    Scan /Needs_Action and produce detailed plans with risk assessment.

    Returns a summary string suitable for logging or display.
    """
    for d in (NEEDS_ACTION_DIR, PLANS_DIR, DONE_DIR, PENDING_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    log_path = LOGS_DIR / "reasoning_loop.log"
    _log(log_path, "reasoning_loop started")

    md_files = sorted(NEEDS_ACTION_DIR.glob("*.md"))

    if not md_files:
        msg = "reasoning_loop: no .md files found in Needs_Action — nothing to do."
        _log(log_path, msg)
        return msg

    processed: list[dict] = []
    errors:    list[str]  = []

    for md_path in md_files:
        try:
            content    = md_path.read_text(encoding="utf-8")
            tokens     = _tokens(content)
            created_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            requires_approval, approval_reasons = _detect_approval_triggers(tokens)
            risk_level = _assess_risk(tokens, requires_approval)

            # ── DEDUPLICATION CHECK ──────────────────────────────────────
            # If requires_approval and a plan already exists in Pending_Approval
            # for this source file, skip processing to prevent duplicates
            if requires_approval:
                existing_plans = list(PENDING_DIR.glob(f"PLAN_{_slugify(md_path.stem)}*.md"))
                if existing_plans:
                    _log(
                        log_path,
                        f"SKIP (duplicate): {md_path.name} — plan already in Pending_Approval "
                        f"({len(existing_plans)} existing plan(s))",
                    )
                    continue  # Skip this file, move to next

            # Unique plan filename
            slug      = _slugify(md_path.stem)
            plan_name = f"PLAN_{slug}.md"
            plan_path = PLANS_DIR / plan_name
            counter   = 1
            while plan_path.exists():
                plan_name = f"PLAN_{slug}_{counter}.md"
                plan_path = PLANS_DIR / plan_name
                counter  += 1

            # Write plan to /Plans
            plan_content = _build_plan(
                source_file=md_path.name,
                content=content,
                created_at=created_at,
                risk_level=risk_level,
                requires_approval=requires_approval,
                approval_reasons=approval_reasons,
            )
            plan_path.write_text(plan_content, encoding="utf-8")
            _log(
                log_path,
                f"PLAN written: Plans/{plan_name} | risk={risk_level} | "
                f"requires_approval={requires_approval}",
            )

            if requires_approval:
                # Move PLAN to /Pending_Approval; source stays in Needs_Action
                dest = _unique_path(PENDING_DIR, plan_name, created_at)
                shutil.move(str(plan_path), str(dest))
                _log(
                    log_path,
                    f"PLAN moved to Pending_Approval/{dest.name} — "
                    f"source stays in Needs_Action until approved",
                )
                destination_label = f"Pending_Approval/{dest.name}"
            else:
                # Move source file to /Done
                dest = _unique_path(DONE_DIR, md_path.name, created_at)
                shutil.move(str(md_path), str(dest))
                _log(log_path, f"SOURCE moved to Done/{dest.name}")
                destination_label = f"Plans/{plan_name} | source -> Done/{dest.name}"

            processed.append({
                "source":      md_path.name,
                "plan_file":   plan_name,
                "risk":        risk_level,
                "approval":    requires_approval,
                "destination": destination_label,
            })

        except Exception as exc:  # noqa: BLE001
            err_msg = f"{md_path.name}: {exc}"
            errors.append(err_msg)
            _log(log_path, f"ERROR: {err_msg}")

    _log(
        log_path,
        f"reasoning_loop completed: {len(processed)} processed, {len(errors)} errors",
    )

    lines = [f"reasoning_loop: processed {len(processed)} file(s)."]
    for p in processed:
        tag = "[PENDING_APPROVAL]" if p["approval"] else "[DONE]"
        lines.append(
            f"  {tag}  {p['source']} | risk={p['risk']} -> {p['destination']}"
        )
    for e in errors:
        lines.append(f"  [ERR]  {e}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    result = run()
    print(result)
    print("\nREASONING_LOOP_READY")
    print("PLAN.MD")
