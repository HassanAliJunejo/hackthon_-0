"""
core/logger.py -- Universal Audit Logger
-----------------------------------------
Gold Tier shared logging infrastructure. Every MCP server and skill writes
through this module to ensure a consistent, searchable audit trail.

Outputs (all append-only, all in /Logs):
  audit.jsonl   -- NDJSON structured log (one JSON object per line)
                   Machine-readable; ideal for log aggregators / grep
  audit.md      -- Markdown table (human-readable dashboard view)
  audit.log     -- Plain timestamped text (compatible with tail / editors)

Each log entry captures:
  timestamp     -- ISO 8601 UTC
  action        -- What was attempted (e.g. SEND_EMAIL, CREATE_INVOICE)
  status        -- Outcome: SUCCESS | FAILED | ATTEMPT | WARN | ERROR | SKIP
  source_skill  -- Which server / skill produced this entry
  detail        -- Short human-readable context string
  error         -- Error message if status is FAILED / ERROR, else ""

Usage:
  from core.logger import get_logger

  logger = get_logger("mcp_email_server")

  logger.info("SEND_EMAIL",  detail="to=user@example.com | subject=Hello")
  logger.warn("SMTP_RETRY",  detail="attempt=2/3")
  logger.error("SEND_EMAIL", detail="to=user@example.com", error="Connection refused")
  logger.log(action="SEND_EMAIL", status="SUCCESS", detail="to=user@example.com")

Thread safety:
  A single module-level RLock serialises all writes. The logger is safe to
  use from multiple threads (FastAPI worker threads, background tasks).

Fault tolerance:
  If any file write fails the logger catches the exception, writes a
  last-resort message to stderr, and returns without raising. The calling
  server is never crashed by a logging failure.
"""

from __future__ import annotations

import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR  = Path(__file__).resolve().parent.parent   # project root
_LOGS_DIR  = _BASE_DIR / "Logs"

AUDIT_JSONL = _LOGS_DIR / "audit.jsonl"
AUDIT_MD    = _LOGS_DIR / "audit.md"
AUDIT_LOG   = _LOGS_DIR / "audit.log"

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
StatusLiteral = Literal["SUCCESS", "FAILED", "ATTEMPT", "WARN", "ERROR", "SKIP", "INFO"]

_MD_HEADER = (
    "# Audit Log\n\n"
    "| Timestamp (UTC)          | Source Skill            | Action                  "
    "| Status   | Detail                                        | Error                       |\n"
    "|--------------------------|-------------------------|-------------------------|"
    "----------|-----------------------------------------------|-----------|\n"
)

_LOCK = threading.RLock()
_MD_INITIALISED = False


# ---------------------------------------------------------------------------
# Internal file initialiser
# ---------------------------------------------------------------------------

def _ensure_files() -> None:
    """Create log files with headers if they do not exist. Called once per process."""
    global _MD_INITIALISED  # noqa: PLW0603
    _LOGS_DIR.mkdir(parents=True, exist_ok=True)

    if not AUDIT_MD.exists():
        AUDIT_MD.write_text(_MD_HEADER, encoding="utf-8")

    if not AUDIT_JSONL.exists():
        AUDIT_JSONL.write_text("", encoding="utf-8")

    if not AUDIT_LOG.exists():
        AUDIT_LOG.write_text("", encoding="utf-8")

    _MD_INITIALISED = True


# ---------------------------------------------------------------------------
# Core write function (not public -- use BoundLogger or module-level log())
# ---------------------------------------------------------------------------

def _write(
    action:       str,
    status:       str,
    source_skill: str,
    detail:       str = "",
    error:        str = "",
) -> None:
    """
    Write one audit entry to all three output files.
    Thread-safe. Never raises -- falls back to stderr on any write failure.
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Sanitise fields (no newlines inside table cells or JSON strings)
    def _clean(s: str) -> str:
        return s.replace("\n", " ").replace("\r", " ").replace("|", "/")

    action_c  = _clean(action)[:40]
    status_c  = _clean(status)[:10]
    skill_c   = _clean(source_skill)[:30]
    detail_c  = _clean(detail)[:100]
    error_c   = _clean(error)[:120]

    record = {
        "timestamp":    ts,
        "action":       action_c,
        "status":       status_c,
        "source_skill": skill_c,
        "detail":       detail_c,
        "error":        error_c,
    }

    try:
        with _LOCK:
            if not _MD_INITIALISED:
                _ensure_files()

            # ── NDJSON ────────────────────────────────────────────────────
            with AUDIT_JSONL.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

            # ── Markdown table ────────────────────────────────────────────
            md_row = (
                f"| {ts} "
                f"| {skill_c:<23} "
                f"| {action_c:<23} "
                f"| {status_c:<8} "
                f"| {detail_c:<45} "
                f"| {error_c:<27} |\n"
            )
            with AUDIT_MD.open("a", encoding="utf-8") as fh:
                fh.write(md_row)

            # ── Plain text ────────────────────────────────────────────────
            error_suffix = f" | ERROR: {error_c}" if error_c else ""
            plain_line   = (
                f"[{ts}] [{status_c}] [{skill_c}] {action_c}"
                f" | {detail_c}{error_suffix}\n"
            )
            with AUDIT_LOG.open("a", encoding="utf-8") as fh:
                fh.write(plain_line)

    except Exception as exc:  # noqa: BLE001
        # Last-resort: write to stderr and continue -- never crash the caller
        print(
            f"[core.logger WRITE FAILURE] {ts} | {source_skill} | {action} | {exc}",
            file=sys.stderr,
        )


# ---------------------------------------------------------------------------
# BoundLogger -- the primary public interface
# ---------------------------------------------------------------------------

class BoundLogger:
    """
    A logger bound to a specific source_skill.
    Obtain via get_logger("skill_name").

    Methods
    -------
    log(action, status, detail, error)   -- generic entry point
    info(action, detail)                 -- shorthand for status=INFO
    warn(action, detail, error)          -- shorthand for status=WARN
    error(action, detail, error)         -- shorthand for status=ERROR
    attempt(action, detail)              -- shorthand for status=ATTEMPT
    success(action, detail)              -- shorthand for status=SUCCESS
    failed(action, detail, error)        -- shorthand for status=FAILED
    """

    def __init__(self, source_skill: str) -> None:
        self._skill = source_skill

    def log(
        self,
        action:  str,
        status:  str,
        detail:  str = "",
        error:   str = "",
    ) -> None:
        _write(
            action       = action,
            status       = status,
            source_skill = self._skill,
            detail       = detail,
            error        = error,
        )

    def info(self, action: str, detail: str = "") -> None:
        self.log(action=action, status="INFO", detail=detail)

    def warn(self, action: str, detail: str = "", error: str = "") -> None:
        self.log(action=action, status="WARN", detail=detail, error=error)

    def error(self, action: str, detail: str = "", error: str = "") -> None:
        self.log(action=action, status="ERROR", detail=detail, error=error)

    def attempt(self, action: str, detail: str = "") -> None:
        self.log(action=action, status="ATTEMPT", detail=detail)

    def success(self, action: str, detail: str = "", attempts: int = 1) -> None:
        suffix = f" | attempts={attempts}" if attempts > 1 else ""
        self.log(action=action, status="SUCCESS", detail=detail + suffix)

    def failed(self, action: str, detail: str = "", error: str = "", attempts: int = 0) -> None:
        suffix = f" | attempts={attempts}" if attempts else ""
        self.log(action=action, status="FAILED", detail=detail + suffix, error=error)

    def skip(self, action: str, detail: str = "") -> None:
        self.log(action=action, status="SKIP", detail=detail)

    @property
    def source_skill(self) -> str:
        return self._skill


# ---------------------------------------------------------------------------
# Registry -- one BoundLogger instance per source_skill name
# ---------------------------------------------------------------------------

_registry: dict[str, BoundLogger] = {}
_registry_lock = threading.Lock()


def get_logger(source_skill: str) -> BoundLogger:
    """
    Return (or create) a BoundLogger for source_skill.

    This is the only function most callers need:

        from core.logger import get_logger
        logger = get_logger("mcp_email_server")
        logger.success("SEND_EMAIL", detail="to=user@example.com")
    """
    with _registry_lock:
        if source_skill not in _registry:
            _registry[source_skill] = BoundLogger(source_skill)
        return _registry[source_skill]


# ---------------------------------------------------------------------------
# Module-level convenience (optional -- for scripts that don't want a bound logger)
# ---------------------------------------------------------------------------

def log(
    action:       str,
    status:       str,
    source_skill: str,
    detail:       str = "",
    error:        str = "",
) -> None:
    """Direct log call without needing a BoundLogger instance."""
    _write(
        action       = action,
        status       = status,
        source_skill = source_skill,
        detail       = detail,
        error        = error,
    )


# ---------------------------------------------------------------------------
# Query helpers (read-only, for briefings / dashboards)
# ---------------------------------------------------------------------------

def read_recent(n: int = 50, source_skill: str | None = None) -> list[dict]:
    """
    Return the last n entries from audit.jsonl as a list of dicts.
    Optionally filter by source_skill.
    Returns [] if the file does not exist or cannot be parsed.
    """
    if not AUDIT_JSONL.exists():
        return []
    try:
        lines = AUDIT_JSONL.read_text(encoding="utf-8").splitlines()
        entries: list[dict] = []
        for line in reversed(lines):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if source_skill and entry.get("source_skill") != source_skill:
                    continue
                entries.append(entry)
                if len(entries) >= n:
                    break
            except json.JSONDecodeError:
                continue
        return list(reversed(entries))
    except Exception:  # noqa: BLE001
        return []


def count_by_status(source_skill: str | None = None) -> dict[str, int]:
    """
    Return a dict of {status: count} across all audit entries.
    Optionally filter by source_skill.
    """
    counts: dict[str, int] = {}
    if not AUDIT_JSONL.exists():
        return counts
    try:
        for line in AUDIT_JSONL.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
                if source_skill and entry.get("source_skill") != source_skill:
                    continue
                s = entry.get("status", "UNKNOWN")
                counts[s] = counts.get(s, 0) + 1
            except json.JSONDecodeError:
                continue
    except Exception:  # noqa: BLE001
        pass
    return counts


# ---------------------------------------------------------------------------
# Initialise on import
# ---------------------------------------------------------------------------
try:
    _ensure_files()
except Exception:  # noqa: BLE001
    pass  # deferred -- _write() will retry on first actual log call
