"""
Ralph Loop -- Autonomous Orchestration Engine
----------------------------------------------
Drives the agent's full task pipeline in a controlled loop until the system
reaches a quiescent state (no actionable work remaining).

Loop phases (per iteration):
  1. SCAN       -- count items in Needs_Action / Approved / Pending_Approval
  2. REASON     -- run reasoning_loop skill on all Needs_Action files
  3. DEPENDENCY -- check plan dependency graph; defer blocked plans
  4. EXECUTE    -- run approval_workflow on all Approved plans
  5. ERROR      -- surface and record any skill failures
  6. RE-EVALUATE-- recount directories; decide whether to continue

Stop conditions:
  - Needs_Action is empty AND Approved is empty  (clean quiescence)
  - Max iteration limit reached (safety cap -- default 50)
  - Consecutive idle iterations >= idle threshold (default 3)

Items in /Pending_Approval are NOT resolved autonomously -- they require
human sign-off. The loop reports them and exits cleanly when no other
actionable work remains.

Usage:
  python ralph_loop.py                     # run with defaults
  python ralph_loop.py --max-iter 100      # raise iteration cap
  python ralph_loop.py --idle-threshold 5  # raise idle tolerance
  python ralph_loop.py --dry-run           # scan only, no execution

Environment variables (.env):
  RALPH_MAX_ITERATIONS  -- integer, default 50
  RALPH_IDLE_THRESHOLD  -- integer, default 3
  RALPH_ITER_DELAY_SEC  -- float, seconds to sleep between iterations, default 1.0
"""

import argparse
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Bootstrap: add project root to sys.path so skills are importable
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

load_dotenv()

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
MAX_ITERATIONS  = int(os.getenv("RALPH_MAX_ITERATIONS",  "50"))
IDLE_THRESHOLD  = int(os.getenv("RALPH_IDLE_THRESHOLD",  "3"))
ITER_DELAY_SEC  = float(os.getenv("RALPH_ITER_DELAY_SEC", "1.0"))

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"
APPROVED_DIR     = _BASE_DIR / "Approved"
PENDING_DIR      = _BASE_DIR / "Pending_Approval"
PLANS_DIR        = _BASE_DIR / "Plans"
DONE_DIR         = _BASE_DIR / "Done"
LOGS_DIR         = _BASE_DIR / "Logs"
RALPH_LOG        = LOGS_DIR / "ralph_loop.log"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(message: str, level: str = "INFO") -> None:
    """Append a timestamped entry to ralph_loop.log and print to stdout."""
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{_ts()}] [{level}] {message}"
    with RALPH_LOG.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line)


def _log_separator(label: str = "") -> None:
    border = "-" * 60
    _log(border)
    if label:
        _log(f"  {label}")
        _log(border)


# ---------------------------------------------------------------------------
# Directory state snapshot
# ---------------------------------------------------------------------------

class SystemState:
    """Snapshot of directory counts at a point in time."""

    def __init__(self) -> None:
        NEEDS_ACTION_DIR.mkdir(parents=True, exist_ok=True)
        APPROVED_DIR.mkdir(parents=True, exist_ok=True)
        PENDING_DIR.mkdir(parents=True, exist_ok=True)
        PLANS_DIR.mkdir(parents=True, exist_ok=True)
        DONE_DIR.mkdir(parents=True, exist_ok=True)

        self.needs_action  = self._count_md(NEEDS_ACTION_DIR)
        self.approved      = self._count_md(APPROVED_DIR)
        self.pending       = self._count_md(PENDING_DIR)
        self.plans         = self._count_md(PLANS_DIR)
        self.done          = self._count_md(DONE_DIR)

    @staticmethod
    def _count_md(directory: Path) -> int:
        return len(list(directory.glob("*.md")))

    @property
    def actionable(self) -> int:
        """Work the loop can act on without human input."""
        return self.needs_action + self.approved

    @property
    def is_quiescent(self) -> bool:
        """True when there is nothing autonomous to do."""
        return self.actionable == 0

    def summary(self) -> str:
        return (
            f"needs_action={self.needs_action} | approved={self.approved} | "
            f"pending={self.pending} | plans={self.plans} | done={self.done}"
        )


# ---------------------------------------------------------------------------
# Frontmatter parser (shared utility)
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> dict[str, str]:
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
# Phase 1: SCAN
# ---------------------------------------------------------------------------

def phase_scan(iteration: int) -> SystemState:
    state = SystemState()
    _log(
        f"[iter={iteration}] SCAN complete | {state.summary()}",
        "INFO",
    )
    return state


# ---------------------------------------------------------------------------
# Phase 2: REASON
# ---------------------------------------------------------------------------

def phase_reason(dry_run: bool) -> tuple[str, list[str]]:
    """
    Run reasoning_loop skill on all files in /Needs_Action.
    Returns (summary_text, list_of_errors).
    """
    errors: list[str] = []
    if not any(NEEDS_ACTION_DIR.glob("*.md")):
        return "reasoning_loop: nothing to process.", errors

    if dry_run:
        count = len(list(NEEDS_ACTION_DIR.glob("*.md")))
        return f"[DRY-RUN] Would reason over {count} file(s) in Needs_Action.", errors

    try:
        from skills.reasoning_loop import run as reasoning_run  # noqa: PLC0415
        summary = reasoning_run()
        return summary, errors
    except ImportError as exc:
        msg = f"Could not import reasoning_loop skill: {exc}"
        errors.append(msg)
        return f"[ERROR] {msg}", errors
    except Exception as exc:  # noqa: BLE001
        msg = f"reasoning_loop raised: {exc}"
        errors.append(msg)
        return f"[ERROR] {msg}", errors


# ---------------------------------------------------------------------------
# Phase 3: DEPENDENCY CHECK
# ---------------------------------------------------------------------------

class DependencyStatus:
    def __init__(self, plan_path: Path, blocked_by: list[str]) -> None:
        self.plan_path  = plan_path
        self.blocked_by = blocked_by

    @property
    def is_blocked(self) -> bool:
        return bool(self.blocked_by)


def phase_dependency_check() -> list[DependencyStatus]:
    """
    Scan /Approved for plans that declare `depends_on:` in their frontmatter.

    A plan is BLOCKED if any of its declared dependencies still exist in
    /Needs_Action (unresolved tasks).  Blocked plans are logged but left in
    /Approved so the loop can retry them after dependencies are resolved.

    Returns a list of DependencyStatus objects (one per approved plan).
    """
    statuses: list[DependencyStatus] = []
    needs_action_files = {f.name for f in NEEDS_ACTION_DIR.glob("*.md")}

    for plan_path in sorted(APPROVED_DIR.glob("*.md")):
        try:
            text = plan_path.read_text(encoding="utf-8")
            meta = _parse_frontmatter(text)
            raw_deps = meta.get("depends_on", "").strip()

            if not raw_deps:
                statuses.append(DependencyStatus(plan_path, []))
                continue

            # depends_on supports comma-separated filenames
            declared  = [d.strip() for d in raw_deps.split(",") if d.strip()]
            blocked   = [dep for dep in declared if dep in needs_action_files]
            statuses.append(DependencyStatus(plan_path, blocked))

            if blocked:
                _log(
                    f"DEPENDENCY BLOCKED: {plan_path.name} waiting on "
                    f"{', '.join(blocked)}",
                    "WARN",
                )
        except Exception as exc:  # noqa: BLE001
            _log(f"DEPENDENCY CHECK error for {plan_path.name}: {exc}", "ERROR")
            statuses.append(DependencyStatus(plan_path, []))

    blocked_count   = sum(1 for s in statuses if s.is_blocked)
    unblocked_count = sum(1 for s in statuses if not s.is_blocked)
    _log(
        f"DEPENDENCY CHECK: {unblocked_count} unblocked | {blocked_count} blocked",
        "INFO",
    )
    return statuses


# ---------------------------------------------------------------------------
# Phase 4: EXECUTE
# ---------------------------------------------------------------------------

def phase_execute(
    dep_statuses: list[DependencyStatus],
    dry_run: bool,
) -> tuple[str, list[str]]:
    """
    Run approval_workflow on unblocked approved plans.
    Blocked plans are skipped this iteration.
    Returns (summary_text, list_of_errors).
    """
    errors: list[str] = []
    unblocked = [s for s in dep_statuses if not s.is_blocked]

    if not unblocked:
        return "approval_workflow: no unblocked plans to execute.", errors

    if dry_run:
        return (
            f"[DRY-RUN] Would execute {len(unblocked)} unblocked plan(s).",
            errors,
        )

    try:
        from skills.approval_workflow import run as approval_run  # noqa: PLC0415
        summary = approval_run()
        return summary, errors
    except ImportError as exc:
        msg = f"Could not import approval_workflow skill: {exc}"
        errors.append(msg)
        return f"[ERROR] {msg}", errors
    except Exception as exc:  # noqa: BLE001
        msg = f"approval_workflow raised: {exc}"
        errors.append(msg)
        return f"[ERROR] {msg}", errors


# ---------------------------------------------------------------------------
# Phase 5: ERROR HANDLER
# ---------------------------------------------------------------------------

class ErrorTracker:
    """Tracks cumulative skill errors and enforces an abort threshold."""

    ABORT_THRESHOLD = 10  # hard-stop if this many errors accumulate

    def __init__(self) -> None:
        self._errors: list[tuple[int, str, str]] = []  # (iter, phase, msg)

    def record(self, iteration: int, phase: str, errors: list[str]) -> None:
        for msg in errors:
            self._errors.append((iteration, phase, msg))
            _log(f"[iter={iteration}] [phase={phase}] ERROR: {msg}", "ERROR")

    @property
    def total(self) -> int:
        return len(self._errors)

    @property
    def should_abort(self) -> bool:
        return self.total >= self.ABORT_THRESHOLD

    def report(self) -> str:
        if not self._errors:
            return "No errors recorded."
        lines = [f"Total errors: {self.total}"]
        for it, ph, msg in self._errors:
            lines.append(f"  iter={it} phase={ph}: {msg}")
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# Phase 6: RE-EVALUATE (stop-condition logic)
# ---------------------------------------------------------------------------

class LoopDecision:
    CONTINUE = "continue"
    STOP_QUIESCENT = "stop_quiescent"
    STOP_MAX_ITER  = "stop_max_iter"
    STOP_IDLE      = "stop_idle"
    STOP_ERRORS    = "stop_errors"


def phase_reevaluate(
    prev_state:        SystemState,
    curr_state:        SystemState,
    iteration:         int,
    max_iterations:    int,
    idle_count:        int,
    idle_threshold:    int,
    error_tracker:     ErrorTracker,
) -> tuple[str, int]:
    """
    Decide whether to continue the loop.

    Returns (LoopDecision, updated_idle_count).
    """
    if error_tracker.should_abort:
        _log(
            f"Aborting: {error_tracker.total} errors reached abort threshold "
            f"({ErrorTracker.ABORT_THRESHOLD}).",
            "ERROR",
        )
        return LoopDecision.STOP_ERRORS, idle_count

    if iteration >= max_iterations:
        _log(
            f"Max iterations ({max_iterations}) reached. Stopping.",
            "WARN",
        )
        return LoopDecision.STOP_MAX_ITER, idle_count

    if curr_state.is_quiescent:
        _log("System is quiescent. All actionable work resolved.", "INFO")
        return LoopDecision.STOP_QUIESCENT, idle_count

    # Detect idle: system state did not change this iteration
    if curr_state.actionable == prev_state.actionable:
        idle_count += 1
        _log(
            f"No progress this iteration (idle_count={idle_count}/{idle_threshold}).",
            "WARN",
        )
        if idle_count >= idle_threshold:
            _log(
                f"Idle threshold reached. Remaining work requires human input.",
                "WARN",
            )
            return LoopDecision.STOP_IDLE, idle_count
    else:
        idle_count = 0  # reset on any progress

    return LoopDecision.CONTINUE, idle_count


# ---------------------------------------------------------------------------
# Final report builder
# ---------------------------------------------------------------------------

def _final_report(
    decision:      str,
    iteration:     int,
    final_state:   SystemState,
    error_tracker: ErrorTracker,
    elapsed_sec:   float,
) -> str:
    reason_map = {
        LoopDecision.STOP_QUIESCENT: "All actionable tasks resolved (quiescent state).",
        LoopDecision.STOP_MAX_ITER:  f"Safety limit: max iterations ({iteration}) reached.",
        LoopDecision.STOP_IDLE:      "Idle threshold reached: remaining work needs human input.",
        LoopDecision.STOP_ERRORS:    "Error threshold reached: too many skill failures.",
    }
    reason = reason_map.get(decision, "Unknown stop reason.")

    lines = [
        "",
        "=" * 60,
        "  RALPH LOOP -- FINAL REPORT",
        "=" * 60,
        f"  Stop reason  : {reason}",
        f"  Iterations   : {iteration}",
        f"  Elapsed      : {elapsed_sec:.1f}s",
        f"  Final state  : {final_state.summary()}",
        "",
    ]

    if final_state.pending > 0:
        lines.append(
            f"  PENDING APPROVALS: {final_state.pending} item(s) in "
            f"/Pending_Approval awaiting human review."
        )
    if final_state.done > 0:
        lines.append(f"  DONE: {final_state.done} file(s) moved to /Done.")
    if error_tracker.total > 0:
        lines.append(f"\n  ERRORS:\n{error_tracker.report()}")

    lines.append("=" * 60)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def run(
    max_iterations: int  = MAX_ITERATIONS,
    idle_threshold: int  = IDLE_THRESHOLD,
    iter_delay_sec: float = ITER_DELAY_SEC,
    dry_run:        bool = False,
) -> str:
    """
    Run the autonomous orchestration loop.

    Returns the final report string.
    """
    for d in (NEEDS_ACTION_DIR, APPROVED_DIR, PENDING_DIR, PLANS_DIR, DONE_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    _log_separator("RALPH LOOP STARTING")
    _log(
        f"Config: max_iter={max_iterations} | idle_threshold={idle_threshold} | "
        f"delay={iter_delay_sec}s | dry_run={dry_run}"
    )

    error_tracker = ErrorTracker()
    idle_count    = 0
    iteration     = 0
    start_time    = time.monotonic()
    decision      = LoopDecision.CONTINUE
    prev_state    = phase_scan(0)

    while decision == LoopDecision.CONTINUE:
        iteration += 1
        _log_separator(f"ITERATION {iteration}")

        # ── Phase 1: SCAN ────────────────────────────────────────────────
        curr_state = phase_scan(iteration)

        if curr_state.is_quiescent:
            decision = LoopDecision.STOP_QUIESCENT
            _log("Nothing to do. Exiting loop.", "INFO")
            break

        # ── Phase 2: REASON ──────────────────────────────────────────────
        if curr_state.needs_action > 0:
            _log(f"[iter={iteration}] REASON: processing {curr_state.needs_action} Needs_Action file(s)")
            reason_summary, reason_errors = phase_reason(dry_run)
            _log(f"[iter={iteration}] REASON result: {reason_summary}")
            error_tracker.record(iteration, "REASON", reason_errors)
        else:
            _log(f"[iter={iteration}] REASON: Needs_Action is empty, skipping.")

        # ── Phase 3: DEPENDENCY CHECK ────────────────────────────────────
        _log(f"[iter={iteration}] DEPENDENCY CHECK: scanning /Approved plans")
        dep_statuses = phase_dependency_check()

        # ── Phase 4: EXECUTE ─────────────────────────────────────────────
        unblocked_count = sum(1 for s in dep_statuses if not s.is_blocked)
        if unblocked_count > 0:
            _log(f"[iter={iteration}] EXECUTE: {unblocked_count} unblocked plan(s)")
            exec_summary, exec_errors = phase_execute(dep_statuses, dry_run)
            _log(f"[iter={iteration}] EXECUTE result: {exec_summary}")
            error_tracker.record(iteration, "EXECUTE", exec_errors)
        else:
            _log(f"[iter={iteration}] EXECUTE: no unblocked plans, skipping.")

        # ── Phase 5: ERROR CHECK ─────────────────────────────────────────
        if error_tracker.should_abort:
            decision = LoopDecision.STOP_ERRORS
            break

        # ── Phase 6: RE-EVALUATE ─────────────────────────────────────────
        next_state = SystemState()
        decision, idle_count = phase_reevaluate(
            prev_state     = curr_state,
            curr_state     = next_state,
            iteration      = iteration,
            max_iterations = max_iterations,
            idle_count     = idle_count,
            idle_threshold = idle_threshold,
            error_tracker  = error_tracker,
        )
        prev_state = next_state

        if decision == LoopDecision.CONTINUE and iter_delay_sec > 0:
            time.sleep(iter_delay_sec)

    # ── Final report ─────────────────────────────────────────────────────
    elapsed    = time.monotonic() - start_time
    final_state = SystemState()
    report     = _final_report(decision, iteration, final_state, error_tracker, elapsed)

    _log(report)
    _log(f"ralph_loop finished | decision={decision} | iterations={iteration}")

    return report


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Ralph Loop -- autonomous task orchestration engine.",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--max-iter",
        type=int,
        default=MAX_ITERATIONS,
        metavar="N",
        help=f"Maximum iterations before safety stop (default: {MAX_ITERATIONS})",
    )
    parser.add_argument(
        "--idle-threshold",
        type=int,
        default=IDLE_THRESHOLD,
        metavar="N",
        help=f"Consecutive idle iterations before stopping (default: {IDLE_THRESHOLD})",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=ITER_DELAY_SEC,
        metavar="SEC",
        help=f"Seconds to sleep between iterations (default: {ITER_DELAY_SEC})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Scan only -- do not invoke any skills or move any files",
    )
    args = parser.parse_args()

    result = run(
        max_iterations = args.max_iter,
        idle_threshold = args.idle_threshold,
        iter_delay_sec = args.delay,
        dry_run        = args.dry_run,
    )

    print(result)
    print("\nRALPH_LOOP_READY")
