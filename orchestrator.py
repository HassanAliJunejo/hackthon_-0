"""
Orchestrator -- Silver Tier
----------------------------
Main loop that runs every 2 minutes:
  1. reasoning_loop   -- scan Needs_Action/, produce plans
  2. approval_workflow -- execute human-approved plans from Approved/
  3. update_dashboard -- refresh Dashboard.md counts + activity log
  4. log_activity     -- append a cycle summary to Logs/orchestrator.log

All output is also printed to the console.

Usage:
    python orchestrator.py
    python orchestrator.py --interval 120   # seconds (default: 120)
    python orchestrator.py --once           # single cycle then exit
"""

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
LOGS_DIR  = _BASE_DIR / "Logs"

# ---------------------------------------------------------------------------
# Skill imports
# ---------------------------------------------------------------------------
# Add skills/ folder to path so imports resolve regardless of cwd.
sys.path.insert(0, str(_BASE_DIR / "skills"))

import reasoning_loop    as _rl_mod   # noqa: E402
import approval_workflow as _aw_mod   # noqa: E402
import update_dashboard  as _ud_mod   # noqa: E402


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _log(log_path: Path, message: str) -> None:
    """Append a timestamped entry to the orchestrator log (append-only)."""
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = f"[{ts}] {message}"
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(entry + "\n")
    print(entry)


def _banner(label: str) -> None:
    """Print a visual section divider."""
    width = 60
    bar   = "-" * width
    print(f"\n{bar}")
    print(f"  {label}")
    print(bar)


# ---------------------------------------------------------------------------
# Single orchestration cycle
# ---------------------------------------------------------------------------

def _run_cycle(log_path: Path, cycle_num: int) -> None:
    ts_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _banner(f"CYCLE #{cycle_num}  started at {ts_now}")
    _log(log_path, f"=== CYCLE #{cycle_num} START ===")

    # --- Step 1: reasoning_loop ---
    _banner("Step 1/3  reasoning_loop")
    _log(log_path, "STEP 1: reasoning_loop -- scanning Needs_Action/")
    try:
        rl_result = _rl_mod.run()
        _log(log_path, f"reasoning_loop OK -- {rl_result}")
        print(rl_result)
    except Exception as exc:  # noqa: BLE001
        err = f"reasoning_loop FAILED: {exc}"
        _log(log_path, err)
        print(f"[ERROR] {err}")

    # --- Step 2: approval_workflow ---
    _banner("Step 2/3  approval_workflow")
    _log(log_path, "STEP 2: approval_workflow -- scanning Approved/")
    try:
        aw_result = _aw_mod.run()
        _log(log_path, f"approval_workflow OK -- {aw_result}")
        print(aw_result)
    except Exception as exc:  # noqa: BLE001
        err = f"approval_workflow FAILED: {exc}"
        _log(log_path, err)
        print(f"[ERROR] {err}")

    # --- Step 3: update_dashboard ---
    _banner("Step 3/3  update_dashboard")
    _log(log_path, "STEP 3: update_dashboard -- refreshing Dashboard.md")
    try:
        ud_result = _ud_mod.run()
        _log(log_path, f"update_dashboard OK -- {ud_result}")
        print(ud_result)
    except Exception as exc:  # noqa: BLE001
        err = f"update_dashboard FAILED: {exc}"
        _log(log_path, err)
        print(f"[ERROR] {err}")

    _log(log_path, f"=== CYCLE #{cycle_num} COMPLETE ===\n")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Silver Tier Orchestrator")
    parser.add_argument(
        "--interval",
        type=int,
        default=120,
        metavar="SECONDS",
        help="Loop interval in seconds (default: 120)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single cycle then exit",
    )
    args = parser.parse_args()

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / "orchestrator.log"

    _log(log_path, "Orchestrator starting up")
    print(f"\n  Silver Tier Orchestrator")
    print(f"  Interval : {args.interval}s")
    print(f"  Mode     : {'single-shot' if args.once else 'continuous'}")
    print(f"  Log      : {log_path}")

    cycle = 1
    try:
        while True:
            _run_cycle(log_path, cycle)

            if args.once:
                _log(log_path, "Single-shot mode -- exiting.")
                break

            next_run = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            _log(
                log_path,
                f"Sleeping {args.interval}s until next cycle. "
                f"(started at {next_run})",
            )
            print(f"\n  Next cycle in {args.interval}s. Press Ctrl+C to stop.\n")

            time.sleep(args.interval)
            cycle += 1

    except KeyboardInterrupt:
        _log(log_path, "Orchestrator stopped by user (KeyboardInterrupt).")
        print("\n  Orchestrator stopped.")


if __name__ == "__main__":
    main()
