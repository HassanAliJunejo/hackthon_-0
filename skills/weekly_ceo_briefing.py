"""
Agent Skill: weekly_ceo_briefing
----------------------------------
Gold Tier skill. Gathers live data from four sources, then generates a
professional executive briefing in /Reports/CEO_Weekly_Briefing.md.

Data sources:
  1. Odoo financial summary  -- via MCP Odoo server (GET /weekly-financial-summary)
                                 Falls back to parsing /Logs/odoo_log.md if server offline.
  2. Social media analytics  -- /Logs/social_log.md + /Reports/x_analytics_*.md
                                 + /Reports/social_summary.md
  3. Email activity          -- /Logs/gmail_watcher.log + Logs/gmail_seen.json
  4. Completed tasks         -- /Done, /Plans, /Needs_Action, /Pending_Approval counts

Report sections:
  - Revenue
  - Expenses
  - Cash Flow
  - Marketing Performance
  - Operational Risks
  - Recommendations

Generation modes (auto-selected):
  1. Claude API  -- if ANTHROPIC_API_KEY is present in .env
  2. Template    -- structured markdown (no API key required)

Outputs:
  /Reports/CEO_Weekly_Briefing.md          -- latest (always overwritten)
  /Reports/CEO_Weekly_Briefing_YYYY-WNN.md -- dated archive

Usage:
  python skills/weekly_ceo_briefing.py

Programmatic:
  from skills.weekly_ceo_briefing import run
  summary = run()

Environment variables (.env):
  ANTHROPIC_API_KEY   -- enables Claude API generation
  ANTHROPIC_MODEL     -- defaults to claude-sonnet-4-6
  MCP_ODOO_URL        -- defaults to http://localhost:8001
"""

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL   = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
MCP_ODOO_URL      = os.getenv("MCP_ODOO_URL", "http://localhost:8001").rstrip("/")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR    = Path(__file__).resolve().parent.parent
REPORTS_DIR  = _BASE_DIR / "Reports"
LOGS_DIR     = _BASE_DIR / "Logs"
DONE_DIR     = _BASE_DIR / "Done"
PLANS_DIR    = _BASE_DIR / "Plans"
NEEDS_ACTION = _BASE_DIR / "Needs_Action"
PENDING_DIR  = _BASE_DIR / "Pending_Approval"

ODOO_LOG     = LOGS_DIR / "odoo_log.md"
SOCIAL_LOG   = LOGS_DIR / "social_log.md"
GMAIL_LOG    = LOGS_DIR / "gmail_watcher.log"
GMAIL_SEEN   = LOGS_DIR / "gmail_seen.json"
SOCIAL_SUM   = REPORTS_DIR / "social_summary.md"

BRIEFING_LATEST  = REPORTS_DIR / "CEO_Weekly_Briefing.md"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log(log_path: Path, message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(f"[{ts}] {message}\n")


# ---------------------------------------------------------------------------
# Data Gatherer 1: Odoo Financial Summary
# ---------------------------------------------------------------------------

def _gather_odoo_data(log_path: Path) -> dict:
    """
    Attempt GET /weekly-financial-summary from the MCP Odoo server.
    Falls back to a best-effort parse of /Logs/odoo_log.md if unreachable.
    Returns a normalised dict with keys: period, revenue, expenses, notes.
    """
    url = f"{MCP_ODOO_URL}/weekly-financial-summary"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=10) as resp:
            data    = json.loads(resp.read().decode("utf-8"))
            summary = data.get("summary", {})
            inv     = summary.get("invoices", {})
            exp     = summary.get("expenses", {})
            amounts = inv.get("amount_by_state", {})

            revenue  = amounts.get("posted", 0.0) + amounts.get("paid", 0.0)
            expenses = exp.get("total_amount", 0.0)
            _log(log_path, f"Odoo data fetched via MCP server | period={summary.get('period', 'N/A')}")
            return {
                "source":   "odoo_mcp",
                "period":   summary.get("period", "last 7 days"),
                "revenue":  revenue,
                "expenses": expenses,
                "inv_by_state": inv.get("by_state", {}),
                "exp_by_state": exp.get("by_state", {}),
                "inv_total_records": inv.get("total_records", 0),
                "exp_total_records": exp.get("total_records", 0),
                "notes":    "",
            }
    except urllib.error.URLError:
        _log(log_path, f"WARN: MCP Odoo server unreachable at {url} — falling back to odoo_log.md")
    except Exception as exc:  # noqa: BLE001
        _log(log_path, f"WARN: Odoo MCP error ({exc}) — falling back to odoo_log.md")

    # ── Fallback: parse odoo_log.md ─────────────────────────────────────
    if not ODOO_LOG.exists():
        _log(log_path, "WARN: odoo_log.md not found. Financial data unavailable.")
        return {
            "source": "unavailable", "period": "N/A",
            "revenue": 0.0, "expenses": 0.0,
            "inv_by_state": {}, "exp_by_state": {},
            "inv_total_records": 0, "exp_total_records": 0,
            "notes": "Odoo MCP server offline and odoo_log.md not found.",
        }

    text    = ODOO_LOG.read_text(encoding="utf-8")
    lines   = text.splitlines()
    success = sum(1 for l in lines if "SUCCESS" in l)
    errors  = sum(1 for l in lines if "ERROR" in l or "RPC_ERR" in l)
    invoices_created = sum(1 for l in lines if "CREATE_INVOICE" in l and "SUCCESS" in l)
    expenses_created = sum(1 for l in lines if "CREATE_EXPENSE" in l and "SUCCESS" in l)

    _log(log_path, f"Odoo data parsed from odoo_log.md | success={success} errors={errors}")
    return {
        "source":   "odoo_log",
        "period":   "last 7 days (from log)",
        "revenue":  0.0,
        "expenses": 0.0,
        "inv_by_state": {"created": invoices_created},
        "exp_by_state": {"created": expenses_created},
        "inv_total_records": invoices_created,
        "exp_total_records": expenses_created,
        "notes": (
            f"Odoo MCP server was offline. Log analysis: "
            f"{success} successful operations, {errors} errors this period."
        ),
    }


# ---------------------------------------------------------------------------
# Data Gatherer 2: Social Media Analytics
# ---------------------------------------------------------------------------

def _gather_social_data(log_path: Path) -> dict:
    """
    Aggregate social media activity from social_log.md, x_analytics files,
    and social_summary.md.
    """
    drafts_created = 0
    tweets_posted  = 0
    social_errors  = 0
    platforms_seen: set[str] = set()

    # social_log.md (x_publisher)
    if SOCIAL_LOG.exists():
        for line in SOCIAL_LOG.read_text(encoding="utf-8").splitlines():
            low = line.lower()
            if "draft saved" in low:
                drafts_created += 1
            if "tweet posted" in low:
                tweets_posted += 1
                platforms_seen.add("X/Twitter")
            if "error" in low or "failed" in low:
                social_errors += 1

    # social_summary.md (facebook/instagram from social_media_publisher)
    fb_ig_drafts = 0
    if SOCIAL_SUM.exists():
        for line in SOCIAL_SUM.read_text(encoding="utf-8").splitlines():
            if line.startswith("|") and "pending" in line.lower():
                fb_ig_drafts += 1
            if "facebook" in line.lower():
                platforms_seen.add("Facebook")
            if "instagram" in line.lower():
                platforms_seen.add("Instagram")

    # Latest x_analytics report
    analytics_notes = ""
    analytics_files = sorted(REPORTS_DIR.glob("x_analytics_*.md"), reverse=True) if REPORTS_DIR.exists() else []
    if analytics_files:
        latest = analytics_files[0]
        analytics_notes = f"Latest X analytics: {latest.name}"

    _log(log_path, f"Social data gathered | drafts={drafts_created} posted={tweets_posted} fb_ig_drafts={fb_ig_drafts}")
    return {
        "drafts_created":    drafts_created,
        "tweets_posted":     tweets_posted,
        "fb_ig_drafts":      fb_ig_drafts,
        "social_errors":     social_errors,
        "platforms_active":  sorted(platforms_seen) if platforms_seen else ["N/A"],
        "analytics_notes":   analytics_notes,
    }


# ---------------------------------------------------------------------------
# Data Gatherer 3: Email Activity
# ---------------------------------------------------------------------------

def _gather_email_data(log_path: Path) -> dict:
    """
    Summarise Gmail watcher activity for the past week.
    """
    total_seen    = 0
    emails_in_na  = len(list(NEEDS_ACTION.glob("email_*.md"))) if NEEDS_ACTION.exists() else 0
    emails_done   = len(list(DONE_DIR.glob("email_*.md")))     if DONE_DIR.exists()     else 0
    poll_cycles   = 0
    new_this_week = 0

    if GMAIL_SEEN.exists():
        try:
            data       = json.loads(GMAIL_SEEN.read_text(encoding="utf-8"))
            total_seen = len(data.get("seen_ids", []))
        except (json.JSONDecodeError, KeyError):
            total_seen = 0

    if GMAIL_LOG.exists():
        for line in GMAIL_LOG.read_text(encoding="utf-8").splitlines():
            if "--- Poll cycle" in line:
                poll_cycles += 1
            if "NEW EMAIL:" in line:
                new_this_week += 1

    _log(log_path, f"Email data gathered | new={new_this_week} pending={emails_in_na} done={emails_done}")
    return {
        "total_seen":    total_seen,
        "new_this_week": new_this_week,
        "pending_action": emails_in_na,
        "processed_done": emails_done,
        "poll_cycles":   poll_cycles,
    }


# ---------------------------------------------------------------------------
# Data Gatherer 4: Task Completion
# ---------------------------------------------------------------------------

def _gather_task_data(log_path: Path) -> dict:
    """
    Count items across all workflow directories for operational visibility.
    """
    def _md_count(d: Path) -> int:
        return len(list(d.glob("*.md"))) if d.exists() else 0

    done          = _md_count(DONE_DIR)
    plans         = _md_count(PLANS_DIR)
    needs_action  = _md_count(NEEDS_ACTION)
    pending       = _md_count(PENDING_DIR)

    # Attempt to read Dashboard.md last-updated line
    dashboard_note = ""
    dashboard_path = _BASE_DIR / "Dashboard.md"
    if dashboard_path.exists():
        for line in dashboard_path.read_text(encoding="utf-8").splitlines():
            if "last updated" in line.lower() or "Last Updated" in line:
                dashboard_note = line.strip().lstrip("#").strip()
                break

    _log(log_path, f"Task data gathered | done={done} plans={plans} needs_action={needs_action} pending={pending}")
    return {
        "done":           done,
        "plans":          plans,
        "needs_action":   needs_action,
        "pending_approval": pending,
        "dashboard_note": dashboard_note,
    }


# ---------------------------------------------------------------------------
# Risk assessor
# ---------------------------------------------------------------------------

def _assess_risks(odoo: dict, email: dict, tasks: dict, social: dict) -> list[str]:
    """Return list of risk strings for the Operational Risks section."""
    risks: list[str] = []

    if odoo["source"] == "unavailable":
        risks.append("CRITICAL: Odoo MCP server offline — financial data could not be retrieved.")
    elif odoo["source"] == "odoo_log":
        risks.append("MEDIUM: Odoo MCP server was unreachable during briefing generation; figures sourced from log files only.")

    if tasks["pending_approval"] > 5:
        risks.append(f"MEDIUM: {tasks['pending_approval']} items are pending human approval — review backlog in /Pending_Approval.")

    if email["pending_action"] > 10:
        risks.append(f"MEDIUM: {email['pending_action']} emails remain unprocessed in /Needs_Action.")

    if social["social_errors"] > 0:
        risks.append(f"LOW: {social['social_errors']} social media errors recorded this period — review /Logs/social_log.md.")

    if tasks["needs_action"] > 0:
        risks.append(f"LOW: {tasks['needs_action']} item(s) still in /Needs_Action awaiting reasoning pipeline.")

    if not risks:
        risks.append("No material operational risks identified this period.")

    return risks


# ---------------------------------------------------------------------------
# Recommendations generator
# ---------------------------------------------------------------------------

def _build_recommendations(odoo: dict, email: dict, tasks: dict, social: dict) -> list[str]:
    recs: list[str] = []

    if tasks["pending_approval"] > 0:
        recs.append(f"Review and clear {tasks['pending_approval']} item(s) in /Pending_Approval to maintain pipeline velocity.")
    if email["pending_action"] > 5:
        recs.append(f"Triage {email['pending_action']} pending emails; consider delegating high-volume inbox processing.")
    if social["drafts_created"] > 0 and social["tweets_posted"] == 0:
        recs.append(f"{social['drafts_created']} social draft(s) await approval — approve or reject to maintain posting cadence.")
    if odoo["source"] in ("unavailable", "odoo_log"):
        recs.append("Restore Odoo MCP server connectivity to enable real-time financial reporting.")
    if tasks["done"] > 0:
        recs.append(f"{tasks['done']} tasks completed this cycle — acknowledge team performance and close out sprint.")
    if not recs:
        recs.append("System is operating within normal parameters. Continue current operating cadence.")

    return recs


# ---------------------------------------------------------------------------
# Template briefing builder
# ---------------------------------------------------------------------------

def _build_template_briefing(
    odoo: dict, social: dict, email: dict, tasks: dict,
    risks: list[str], recs: list[str],
    generated_at: str, week_tag: str,
) -> str:
    cash_flow = odoo["revenue"] - odoo["expenses"]
    cf_sign   = "+" if cash_flow >= 0 else ""

    inv_states = ", ".join(f"{k}: {v}" for k, v in odoo["inv_by_state"].items()) or "N/A"
    exp_states = ", ".join(f"{k}: {v}" for k, v in odoo["exp_by_state"].items()) or "N/A"
    platforms  = ", ".join(social["platforms_active"])
    risks_md   = "\n".join(f"- {r}" for r in risks)
    recs_md    = "\n".join(f"- {r}" for r in recs)

    odoo_note = f"\n> {odoo['notes']}" if odoo.get("notes") else ""

    return f"""---
generated: {generated_at}
week: {week_tag}
skill: weekly_ceo_briefing
classification: EXECUTIVE CONFIDENTIAL
---

# CEO Weekly Briefing
**Week:** {week_tag}
**Generated:** {generated_at}
**Prepared by:** Personal AI Employee — Gold Tier

---

## Executive Summary

This briefing covers the period **{odoo['period']}**. Key highlights: revenue of
**${odoo['revenue']:,.2f}**, operational expenses of **${odoo['expenses']:,.2f}**,
and a net cash position change of **{cf_sign}${cash_flow:,.2f}**. Marketing
activity recorded **{social['drafts_created']}** draft(s) and **{social['tweets_posted']}**
published post(s). The operations pipeline completed **{tasks['done']}** task(s).

---

## Revenue

| Metric | Value |
|---|---|
| Confirmed Revenue (posted/paid invoices) | ${odoo['revenue']:,.2f} |
| Invoice Records This Period | {odoo['inv_total_records']} |
| Invoice Status Breakdown | {inv_states} |
| Data Source | {odoo['source'].replace('_', ' ').title()} |
| Period | {odoo['period']} |
{odoo_note}

---

## Expenses

| Metric | Value |
|---|---|
| Total Expenses | ${odoo['expenses']:,.2f} |
| Expense Records This Period | {odoo['exp_total_records']} |
| Expense Status Breakdown | {exp_states} |

---

## Cash Flow

| Metric | Value |
|---|---|
| Revenue | ${odoo['revenue']:,.2f} |
| Expenses | ${odoo['expenses']:,.2f} |
| Net Position Change | {cf_sign}${cash_flow:,.2f} |
| Assessment | {'Positive — revenue exceeds expenses.' if cash_flow >= 0 else 'Negative — expenses exceed revenue. Review cost centres.'} |

---

## Marketing Performance

| Platform | Metric | Value |
|---|---|---|
| X / Twitter | Drafts Created | {social['drafts_created']} |
| X / Twitter | Posts Published | {social['tweets_posted']} |
| Facebook / Instagram | Drafts Pending | {social['fb_ig_drafts']} |
| All Platforms | Active | {platforms} |
| All Platforms | Errors Recorded | {social['social_errors']} |

{f'**Analytics note:** {social["analytics_notes"]}' if social['analytics_notes'] else ''}

---

## Operational Overview

### Email Activity

| Metric | Value |
|---|---|
| New Emails This Week | {email['new_this_week']} |
| Currently Pending Action | {email['pending_action']} |
| Processed to Done | {email['processed_done']} |
| Total Emails Tracked (lifetime) | {email['total_seen']} |
| Gmail Watcher Poll Cycles | {email['poll_cycles']} |

### Task Pipeline

| Directory | Count |
|---|---|
| Needs Action | {tasks['needs_action']} |
| Plans | {tasks['plans']} |
| Pending Approval | {tasks['pending_approval']} |
| Done | {tasks['done']} |

{f'*{tasks["dashboard_note"]}*' if tasks['dashboard_note'] else ''}

---

## Operational Risks

{risks_md}

---

## Recommendations

{recs_md}

---

*This briefing was generated automatically by the Personal AI Employee system.*
*Data accuracy depends on Odoo MCP server availability and log completeness.*
*For questions, review the relevant log files in /Logs.*
"""


# ---------------------------------------------------------------------------
# Claude API briefing builder
# ---------------------------------------------------------------------------

def _build_claude_briefing(
    odoo: dict, social: dict, email: dict, tasks: dict,
    risks: list[str], recs: list[str],
    generated_at: str, week_tag: str,
) -> str:
    import anthropic  # noqa: PLC0415

    cash_flow = odoo["revenue"] - odoo["expenses"]

    data_summary = f"""
WEEK: {week_tag}
GENERATED: {generated_at}

FINANCIAL DATA (source: {odoo['source']}):
- Period: {odoo['period']}
- Revenue (posted/paid invoices): ${odoo['revenue']:,.2f}
- Total Expenses: ${odoo['expenses']:,.2f}
- Net Cash Flow: ${cash_flow:,.2f}
- Invoice records: {odoo['inv_total_records']} | States: {odoo['inv_by_state']}
- Expense records: {odoo['exp_total_records']} | States: {odoo['exp_by_state']}
- Notes: {odoo.get('notes', 'None')}

SOCIAL MEDIA:
- Platforms active: {', '.join(social['platforms_active'])}
- Drafts created: {social['drafts_created']}
- Posts published: {social['tweets_posted']}
- Facebook/Instagram pending drafts: {social['fb_ig_drafts']}
- Errors: {social['social_errors']}
- {social['analytics_notes']}

EMAIL ACTIVITY:
- New emails this week: {email['new_this_week']}
- Pending action: {email['pending_action']}
- Processed to done: {email['processed_done']}
- Total tracked: {email['total_seen']}

TASK PIPELINE:
- Needs Action: {tasks['needs_action']}
- Plans: {tasks['plans']}
- Pending Approval: {tasks['pending_approval']}
- Done: {tasks['done']}

IDENTIFIED RISKS:
{chr(10).join(f'- {r}' for r in risks)}

RECOMMENDATIONS:
{chr(10).join(f'- {r}' for r in recs)}
"""

    prompt = (
        "You are a Chief of Staff preparing a weekly executive briefing for a CEO.\n\n"
        "Using the structured data below, produce a professional CEO Weekly Briefing in Markdown.\n\n"
        "Requirements:\n"
        "- Executive, precise, confident tone — no filler language\n"
        "- Open with a concise Executive Summary paragraph (3-4 sentences max)\n"
        "- Include exactly these sections: Revenue, Expenses, Cash Flow, "
        "Marketing Performance, Operational Risks, Recommendations\n"
        "- Use tables where data lends itself to comparison\n"
        "- Bold key figures\n"
        "- Recommendations must be numbered, actionable, and specific\n"
        "- Risks must be clearly tiered (CRITICAL / MEDIUM / LOW)\n"
        "- Include the YAML frontmatter block at the top as provided\n"
        "- End with a one-line data provenance note\n"
        "- Length: 500-800 words\n\n"
        f"FRONTMATTER:\n"
        f"---\n"
        f"generated: {generated_at}\n"
        f"week: {week_tag}\n"
        f"skill: weekly_ceo_briefing\n"
        f"classification: EXECUTIVE CONFIDENTIAL\n"
        f"---\n\n"
        f"DATA:\n{data_summary}\n\n"
        "Return ONLY the Markdown briefing document. No commentary."
    )

    client   = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
    response = client.messages.create(
        model=ANTHROPIC_MODEL,
        max_tokens=1500,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip()


# ---------------------------------------------------------------------------
# Main skill entry point
# ---------------------------------------------------------------------------

def run() -> str:
    """
    Gather all data sources, generate a CEO weekly briefing, and save it
    to /Reports/CEO_Weekly_Briefing.md.
    Returns a summary string.
    """
    for d in (REPORTS_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    log_path     = LOGS_DIR / "weekly_ceo_briefing.log"
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    week_tag     = datetime.now(timezone.utc).strftime("%Y-W%W")

    _log(log_path, f"weekly_ceo_briefing started | week={week_tag}")

    # ── Gather data ────────────────────────────────────────────────────────
    _log(log_path, "Gathering Odoo financial data...")
    odoo   = _gather_odoo_data(log_path)

    _log(log_path, "Gathering social media analytics...")
    social = _gather_social_data(log_path)

    _log(log_path, "Gathering email activity...")
    email  = _gather_email_data(log_path)

    _log(log_path, "Gathering task pipeline data...")
    tasks  = _gather_task_data(log_path)

    risks = _assess_risks(odoo, email, tasks, social)
    recs  = _build_recommendations(odoo, email, tasks, social)

    _log(log_path, f"Data gathered | risks={len(risks)} recs={len(recs)}")

    # ── Generate briefing ──────────────────────────────────────────────────
    generation_mode = "template"
    briefing_text   = ""

    if ANTHROPIC_API_KEY:
        try:
            briefing_text   = _build_claude_briefing(
                odoo, social, email, tasks,
                risks, recs, generated_at, week_tag,
            )
            generation_mode = f"claude-api ({ANTHROPIC_MODEL})"
            _log(log_path, f"Briefing generated via Claude API | model={ANTHROPIC_MODEL}")
        except ImportError:
            _log(log_path, "WARN: anthropic package not installed — falling back to template.")
            briefing_text = _build_template_briefing(
                odoo, social, email, tasks,
                risks, recs, generated_at, week_tag,
            )
        except Exception as exc:  # noqa: BLE001
            _log(log_path, f"WARN: Claude API error ({exc}) — falling back to template.")
            briefing_text = _build_template_briefing(
                odoo, social, email, tasks,
                risks, recs, generated_at, week_tag,
            )
    else:
        _log(log_path, "ANTHROPIC_API_KEY not set — using template generator.")
        briefing_text = _build_template_briefing(
            odoo, social, email, tasks,
            risks, recs, generated_at, week_tag,
        )

    # ── Save outputs ───────────────────────────────────────────────────────
    # Latest (always overwrite)
    BRIEFING_LATEST.write_text(briefing_text, encoding="utf-8")
    _log(log_path, f"Briefing saved: Reports/CEO_Weekly_Briefing.md | mode={generation_mode}")

    # Dated archive copy
    archive_name = f"CEO_Weekly_Briefing_{week_tag}.md"
    archive_path = REPORTS_DIR / archive_name
    archive_path.write_text(briefing_text, encoding="utf-8")
    _log(log_path, f"Archive saved: Reports/{archive_name}")

    summary = "\n".join([
        "[OK] CEO Weekly Briefing generated successfully",
        f"     Latest   : Reports/CEO_Weekly_Briefing.md",
        f"     Archive  : Reports/{archive_name}",
        f"     Week     : {week_tag}",
        f"     Mode     : {generation_mode}",
        f"     Revenue  : ${odoo['revenue']:,.2f}",
        f"     Expenses : ${odoo['expenses']:,.2f}",
        f"     Risks    : {len(risks)}",
        f"     Recs     : {len(recs)}",
    ])

    _log(log_path, f"weekly_ceo_briefing completed: {archive_name}")
    return summary


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    result = run()
    print("\n" + result)
    print("\nCEO_BRIEFING_READY")
