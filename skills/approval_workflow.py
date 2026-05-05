"""
Agent Skill: approval_workflow
-------------------------------
Silver Tier skill. Polls /Approved for human-approved plan files.

For each PLAN_*.md found in /Approved:
  1. Parses the plan frontmatter to confirm approval is required
  2. Locates the source file in /Needs_Action (via source_file frontmatter)
  3. Detects the action type (email / LinkedIn / external API / generic)
  4. Executes the approved action via the local MCP server
     (currently: POST /send-email for email actions)
  5. Moves the plan  -> /Done
  6. Moves the source -> /Done
  7. Logs every step to /Logs/approval_workflow.log

NEVER auto-approves. Only processes files already present in /Approved.
Files remain untouched if execution fails — human must re-review.

Configuration (.env):
    MCP_EMAIL_URL -- defaults to http://localhost:8000/send-email
"""

import asyncio
import json
import os
import re
import shutil
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv()

MCP_EMAIL_URL = os.getenv("MCP_EMAIL_URL", "http://localhost:8000/send-email")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR        = Path(__file__).resolve().parent.parent
APPROVED_DIR     = _BASE_DIR / "Approved"
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"
DONE_DIR         = _BASE_DIR / "Done"
LOGS_DIR         = _BASE_DIR / "Logs"

# ---------------------------------------------------------------------------
# Keyword sets for action-type detection (mirrors reasoning_loop)
# ---------------------------------------------------------------------------
_EMAIL_KEYWORDS    = {"email", "send", "reply", "forward", "gmail", "smtp",
                      "message", "mail", "outbox", "compose"}
_LINKEDIN_KEYWORDS = {"linkedin", "post", "publish", "article", "share",
                      "connection", "profile", "network", "announcement"}
_API_KEYWORDS      = {"api", "webhook", "http", "https", "endpoint", "request",
                      "integration", "slack", "twitter", "facebook", "instagram",
                      "rest", "graphql", "curl", "fetch", "external"}

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log(log_path: Path, message: str) -> None:
    """Append a timestamped entry (append-only per Silver Tier policy)."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] {message}\n")


# ---------------------------------------------------------------------------
# Frontmatter parser
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> dict[str, str]:
    """
    Extract YAML-style frontmatter between the opening and closing --- delimiters.
    Returns a dict of key -> value strings (all lowercase keys).
    """
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.DOTALL)
    if not match:
        return {}
    meta: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            key, _, val = line.partition(":")
            meta[key.strip().lower()] = val.strip()
    return meta


# ---------------------------------------------------------------------------
# Action-type detector
# ---------------------------------------------------------------------------

def _detect_action_type(text: str) -> str:
    """
    Return the primary action type detected in the plan text.
    Priority: email > linkedin > api > generic
    """
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    if tokens & _EMAIL_KEYWORDS:
        return "email"
    if tokens & _LINKEDIN_KEYWORDS:
        return "linkedin"
    if tokens & _API_KEYWORDS:
        return "api"
    return "generic"


# ---------------------------------------------------------------------------
# Email parameter extractor
# ---------------------------------------------------------------------------

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.IGNORECASE)

def _extract_email_params(source_content: str, plan_content: str) -> dict[str, str]:
    """
    Best-effort extraction of to / subject / body from source or plan content.

    Parsing strategy (tried in order):
    1. Explicit field lines: 'to:', 'subject:', 'body:'
    2. First email address found in source -> 'to'
    3. First heading or line -> 'subject'
    4. Remaining content -> 'body'
    """
    combined = source_content + "\n" + plan_content

    params: dict[str, str] = {"to": "", "subject": "", "body": ""}

    # Strategy 1 — explicit field lines (case-insensitive)
    for line in combined.splitlines():
        lower = line.lower().strip()
        if lower.startswith("to:") and not params["to"]:
            params["to"] = line.partition(":")[2].strip()
        elif lower.startswith("subject:") and not params["subject"]:
            params["subject"] = line.partition(":")[2].strip()
        elif lower.startswith("body:") and not params["body"]:
            params["body"] = line.partition(":")[2].strip()

    # Strategy 2 — regex email address for 'to'
    if not params["to"]:
        found = _EMAIL_RE.search(source_content)
        if found:
            params["to"] = found.group(0)

    # Strategy 3 — first meaningful line as subject
    if not params["subject"]:
        for line in source_content.splitlines():
            line = line.strip().lstrip("#").strip()
            if line:
                params["subject"] = line[:80]
                break

    # Strategy 4 — full source content as body fallback
    if not params["body"]:
        params["body"] = source_content.strip()

    return params


# ---------------------------------------------------------------------------
# MCP executor
# ---------------------------------------------------------------------------

def _execute_email(
    params: dict[str, str],
    log_path: Path,
    plan_name: str,
) -> tuple[bool, str]:
    """
    POST to the MCP email server. Returns (success, detail_message).
    """
    if not params["to"]:
        return False, "Could not determine recipient email address from source file."

    payload = json.dumps({
        "to":      params["to"],
        "subject": params["subject"] or "(no subject)",
        "body":    params["body"]    or "(no body)",
    }).encode("utf-8")

    req = urllib.request.Request(
        MCP_EMAIL_URL,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            response_body = json.loads(resp.read().decode("utf-8"))
            detail = response_body.get("message", "Email sent.")
            return True, detail

    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return False, f"MCP HTTP {exc.code}: {body}"

    except urllib.error.URLError as exc:
        return False, (
            f"MCP server unreachable at {MCP_EMAIL_URL} — "
            f"is mcp_email_server.py running? Detail: {exc.reason}"
        )


def _execute_social_media(plan_path: Path, log_path: Path) -> tuple[bool, str]:
    """
    Execute social media post via social_media_executor_v3.
    Supports: LinkedIn, Facebook, Instagram, Twitter/X
    """
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "social_media_executor_v3",
            str(_BASE_DIR / "social_media_executor_v3.py")
        )
        executor = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(executor)
        
        # Parse the plan file to get platform and content
        plan_content = plan_path.read_text(encoding="utf-8")
        meta = _parse_frontmatter(plan_content)
        
        platform = meta.get("platform", "")
        content = meta.get("content", "")
        
        if not platform or not content:
            return False, "Missing platform or content in plan file"
        
        _log(log_path, f"Executing social media post (V3): platform={platform}, content_preview={content[:60]}")
        
        # Execute the post (headed mode to allow manual login if session expires)
        result = asyncio.run(executor.execute(md_path=plan_path, headless=False, dry_run=False))
        
        if "[SUCCESS]" in result:
            return True, f"Posted to {platform} successfully"
        else:
            return False, result
            
    except Exception as e:
        return False, f"Social media execution failed: {str(e)}"


def _execute_unsupported(action_type: str) -> tuple[bool, str]:
    """
    Actions other than email have no automated MCP handler yet.
    Log them as requiring manual execution.
    """
    return False, (
        f"Action type '{action_type}' has no automated MCP handler. "
        "Human must execute this action manually, then move plan to /Done."
    )


# ---------------------------------------------------------------------------
# File-move helper
# ---------------------------------------------------------------------------

def _unique_dest(directory: Path, filename: str) -> Path:
    """Return a non-colliding destination path."""
    dest = directory / filename
    if not dest.exists():
        return dest
    ts    = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    stem  = Path(filename).stem
    return directory / f"{stem}_{ts}.md"


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run() -> str:
    """
    Process all approved plans in /Approved.

    Returns a summary string suitable for logging or display.
    NEVER auto-approves — only acts on files the human has explicitly moved
    to /Approved.
    """
    for d in (APPROVED_DIR, NEEDS_ACTION_DIR, DONE_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    log_path = LOGS_DIR / "approval_workflow.log"
    _log(log_path, "approval_workflow started — scanning /Approved")

    plan_files = sorted(APPROVED_DIR.glob("*.md"))

    if not plan_files:
        msg = "approval_workflow: /Approved is empty — no plans to execute."
        _log(log_path, msg)
        return msg

    executed: list[dict] = []
    skipped:  list[str]  = []

    for plan_path in plan_files:
        # Check for lock file (dashboard server worker might be processing this)
        lock_path = plan_path.with_suffix(".lock")
        if lock_path.exists():
            _log(log_path, f"SKIP: {plan_path.name} is locked by another process.")
            skipped.append(f"{plan_path.name} (locked)")
            continue

        plan_content = plan_path.read_text(encoding="utf-8")
        meta         = _parse_frontmatter(plan_content)

        # Safety guard — never process a plan that wasn't flagged for approval
        if meta.get("requires_approval", "").lower() != "true":
            msg = (
                f"{plan_path.name}: requires_approval=false in frontmatter — "
                "skipped (should not have been placed in /Approved)."
            )
            skipped.append(msg)
            _log(log_path, f"SKIP: {msg}")
            continue

        source_file_name = meta.get("source_file", "")
        source_path      = NEEDS_ACTION_DIR / source_file_name if source_file_name else None
        source_content   = ""

        if source_path and source_path.exists():
            source_content = source_path.read_text(encoding="utf-8")
        else:
            _log(
                log_path,
                f"WARN: source file '{source_file_name}' not found in /Needs_Action — "
                "proceeding with plan content only.",
            )

        action_type = _detect_action_type(plan_content + "\n" + source_content)
        _log(log_path, f"EXECUTE: {plan_path.name} | action_type={action_type} | risk={meta.get('risk_level', '?')}")

        # --- Execute ---
        if action_type == "email":
            params           = _extract_email_params(source_content, plan_content)
            success, detail  = _execute_email(params, log_path, plan_path.name)
        elif action_type in ("linkedin", "api"):  # api includes social media
            # Check if it's a social media post
            if any(keyword in plan_content.lower() for keyword in 
                   ["linkedin", "facebook", "instagram", "twitter", "platform"]):
                success, detail = _execute_social_media(plan_path, log_path)
            else:
                success, detail = _execute_unsupported(action_type)
        else:
            success, detail  = _execute_unsupported(action_type)

        _log(log_path, f"RESULT: {'OK' if success else 'FAIL'} | {detail}")

        if success:
            # Move plan to /Done
            plan_dest = _unique_dest(DONE_DIR, plan_path.name)
            shutil.move(str(plan_path), str(plan_dest))
            _log(log_path, f"PLAN moved to Done/{plan_dest.name}")

            # Move source to /Done if it exists
            if source_path and source_path.exists():
                src_dest = _unique_dest(DONE_DIR, source_path.name)
                shutil.move(str(source_path), str(src_dest))
                _log(log_path, f"SOURCE moved to Done/{src_dest.name}")
                source_dest_label = f"Done/{src_dest.name}"
            else:
                source_dest_label = "source not found / already moved"

            executed.append({
                "plan":        plan_path.name,
                "action":      action_type,
                "success":     True,
                "detail":      detail,
                "plan_dest":   f"Done/{plan_dest.name}",
                "source_dest": source_dest_label,
            })
        else:
            # Leave plan in /Approved — human must review the failure
            executed.append({
                "plan":    plan_path.name,
                "action":  action_type,
                "success": False,
                "detail":  detail,
            })

    _log(
        log_path,
        f"approval_workflow completed: "
        f"{sum(1 for e in executed if e['success'])} executed, "
        f"{sum(1 for e in executed if not e['success'])} failed, "
        f"{len(skipped)} skipped.",
    )

    # Build summary
    lines = [
        f"approval_workflow: {len(plan_files)} plan(s) found in /Approved.",
    ]
    for e in executed:
        if e["success"]:
            lines.append(
                f"  [OK]   {e['plan']} | action={e['action']} "
                f"-> plan={e['plan_dest']} | source={e['source_dest']}"
            )
        else:
            lines.append(
                f"  [FAIL] {e['plan']} | action={e['action']} | reason: {e['detail']}"
            )
    for s in skipped:
        lines.append(f"  [SKIP] {s}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    result = run()
    print(result)
    print("\nAPPROVAL_WORKFLOW_READY")
