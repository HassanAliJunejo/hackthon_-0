"""
master_orchestrator.py
-----------------------
Continuously monitors ./Approved for POST_*.md files and publishes them
to social media via social_media_executor_v2.execute().

Workflow per detected file:
    1. Parse YAML frontmatter (platform + content)
    2. Call executor  -- up to 3 attempts with backoff
    3. SUCCESS        -- move file to ./Done/
    4. ALL FAIL       -- move file to ./Logs/failed/ and append error report

Loop interval: 30 seconds (configurable via --interval or ORCHESTRATOR_INTERVAL env var)

Usage:
    python master_orchestrator.py                  # headed browser (default)
    python master_orchestrator.py --headless       # headless browser
    python master_orchestrator.py --interval 60    # poll every 60 s
    python master_orchestrator.py --dry-run        # parse only, no posting
    python master_orchestrator.py --once           # single scan then exit

Environment variables (.env):
    ORCHESTRATOR_INTERVAL   -- poll interval in seconds (default: 30)
    ORCHESTRATOR_HEADLESS   -- "true" to force headless mode
    ORCHESTRATOR_DRY_RUN    -- "true" to force dry-run mode
"""

import argparse
import asyncio
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

load_dotenv(_BASE_DIR / ".env")

# Import executor V3 (deterministic, no LLM/vision)
from social_media_executor_v3 import execute, parse_input_file  # noqa: E402

# Import Twitter status tracker (optional)
try:
    from twitter_logger import get_tracker, PostStatus
    TRACKER_AVAILABLE = True
except ImportError:
    TRACKER_AVAILABLE = False

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
POLL_INTERVAL  = int(os.getenv("ORCHESTRATOR_INTERVAL", "30"))
# Force headless to False for interactive session recovery
FORCE_HEADLESS = False
FORCE_DRY_RUN  = os.getenv("ORCHESTRATOR_DRY_RUN",  "").lower() == "true"

MAX_RETRIES      = 3
RETRY_BASE_SEC   = 5    # backoff: 5s -> 10s -> 20s

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
APPROVED_DIR    = _BASE_DIR / "Approved"
DONE_DIR        = _BASE_DIR / "Done"
LOGS_DIR        = _BASE_DIR / "Logs"
FAILED_DIR      = LOGS_DIR / "failed"
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"
ORCH_LOG        = LOGS_DIR / "master_orchestrator.log"

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _print_log(level: str, message: str) -> None:
    line = f"[{_ts()}] [{level}] {message}"
    print(line)
    try:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        with ORCH_LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass  # logger must never crash the loop


def info(message: str)    -> None: _print_log("INFO",    message)
def success(message: str) -> None: _print_log("SUCCESS", message)
def error(message: str)   -> None: _print_log("ERROR",   message)
def warn(message: str)    -> None: _print_log("WARN",    message)


# ---------------------------------------------------------------------------
# File-move helpers
# ---------------------------------------------------------------------------

def _unique_dest(directory: Path, filename: str) -> Path:
    dest = directory / filename
    if not dest.exists():
        return dest
    stem    = Path(filename).stem
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return directory / f"{stem}_{ts_slug}.md"


def _move(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(dest_dir, src.name)
    shutil.move(str(src), str(dest))
    return dest


def _move_to_failed(src: Path, error_summary: str) -> Path:
    """Move file to Logs/failed/ and append an error report block."""
    FAILED_DIR.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(FAILED_DIR, src.name)

    try:
        original = src.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        original = "(could not read original content)"

    report = (
        f"\n\n---\n"
        f"## Orchestrator Failure Report\n\n"
        f"**File      :** {src.name}\n"
        f"**Failed at :** {_ts()}\n"
        f"**Attempts  :** {MAX_RETRIES}/{MAX_RETRIES}\n\n"
        f"### Error\n\n"
        f"```\n{error_summary}\n```\n\n"
        f"### Next Steps\n\n"
        f"- Check `/Logs/master_orchestrator.log` for full trace\n"
        f"- Verify platform credentials and browser session (`./session_linkedin/` or `./session/`)\n"
        f"- Fix the issue, then move this file back to `/Approved` to retry\n"
    )

    dest.write_text(original + report, encoding="utf-8")

    # Remove original from Approved so it isn't re-processed
    try:
        src.unlink()
    except Exception:  # noqa: BLE001
        pass

    return dest


def _move_to_needs_action(src: Path, error_summary: str) -> Path:
    """Move file to Needs_Action/ for manual review after all retries exhausted."""
    NEEDS_ACTION_DIR.mkdir(parents=True, exist_ok=True)
    dest = _unique_dest(NEEDS_ACTION_DIR, src.name)

    try:
        original = src.read_text(encoding="utf-8")
    except Exception:  # noqa: BLE001
        original = "(could not read original content)"

    report = (
        f"\n\n---\n"
        f"## Needs Manual Review\n\n"
        f"**File      :** {src.name}\n"
        f"**Moved at  :** {_ts()}\n"
        f"**Attempts  :** {MAX_RETRIES}/{MAX_RETRIES}\n\n"
        f"### Error\n\n"
        f"```\n{error_summary}\n```\n\n"
        f"### Action Required\n\n"
        f"1. Check `/Logs/executor_v3.log` and `/Logs/master_orchestrator.log`\n"
        f"2. Verify browser session: `python linkedin_session_manager.py`\n"
        f"3. Fix the issue, then move back to `Approved/` to retry\n"
    )

    dest.write_text(original + report, encoding="utf-8")

    # Remove original from Approved
    try:
        src.unlink()
    except Exception:  # noqa: BLE001
        pass

    return dest


# ---------------------------------------------------------------------------
# Single file processor
# ---------------------------------------------------------------------------

async def process_file(
    md_path:  Path,
    headless: bool,
    dry_run:  bool,
) -> None:
    """
    Attempt to post the content in md_path up to MAX_RETRIES times.
    Moves the file to Done/ on success, Logs/failed/ after all retries fail.
    Enhanced with Twitter status tracking.
    """
    info(f"Detected: {md_path.name}")

    # ── Validate input before touching the browser ───────────────────────
    try:
        meta     = parse_input_file(md_path)
        platform = meta["platform"]
        content  = meta["content"]
    except Exception as exc:  # noqa: BLE001
        error(f"Parse failed for {md_path.name}: {exc}")
        dest = _move_to_failed(md_path, f"Parse error: {exc}")
        error(f"Moved to failed: {dest.name}")
        
        # Update Twitter status tracker if applicable
        if TRACKER_AVAILABLE and platform == "twitter":
            tracker = get_tracker()
            # Create a failed status for tracking
            status_id = tracker.create_status(
                post_file=md_path.name,
                content=content if 'content' in dir() else "unknown",
                platform="twitter",
                source="orchestrator"
            )
            tracker.mark_failure(
                status_id,
                error_code="PARSE_ERROR",
                error_message=str(exc),
                step_failed="input_parsing"
            )
        return

    info(f"Platform: {platform.upper()} | Content: {content[:60]}{'...' if len(content) > 60 else ''}")

    # Create Twitter status tracker entry if this is a Twitter post
    tracker = get_tracker() if TRACKER_AVAILABLE else None
    status_id = None
    if tracker and platform == "twitter":
        status_id = tracker.create_status(
            post_file=md_path.name,
            content=content,
            platform="twitter",
            source="orchestrator"
        )
        info(f"Twitter status created: {status_id}")

    # ── Retry loop ────────────────────────────────────────────────────────
    last_result = ""

    for attempt in range(1, MAX_RETRIES + 1):
        info(f"Attempt {attempt}/{MAX_RETRIES} for {md_path.name}")
        
        # Update retry status in tracker
        if tracker and status_id and attempt > 1:
            tracker.update_status(status_id, "retrying", attempts=attempt, step="retry")

        try:
            result = await execute(
                md_path  = md_path,
                headless = headless,
                dry_run  = dry_run,
            )
            last_result = result
        except Exception as exc:  # noqa: BLE001
            last_result = f"Executor raised exception: {exc}"
            error(f"Attempt {attempt} exception: {exc}")
            result = ""

        if "[SUCCESS]" in last_result or (dry_run and "[DRY-RUN]" in last_result):
            success(f"Posted successfully: {md_path.name} -> Done/")
            dest = _move(md_path, DONE_DIR)
            success(f"Moved to: Done/{dest.name}")
            
            # Update Twitter status if applicable (extract tweet URL from result)
            if tracker and status_id and platform == "twitter":
                tweet_url = None
                tweet_id = None
                if "URL:" in last_result:
                    tweet_url = last_result.split("URL:")[-1].strip()
                    if "/status/" in tweet_url:
                        tweet_id = tweet_url.split("/status/")[-1].split("?")[0]
                
                tracker.mark_success(
                    status_id,
                    tweet_id=tweet_id or "unknown",
                    tweet_url=tweet_url or "posted_via_playwright",
                    response_data={"method": "orchestrator_playwright"}
                )
            return

        error(f"Attempt {attempt} failed: {last_result}")

        if attempt < MAX_RETRIES:
            wait = RETRY_BASE_SEC * (2 ** (attempt - 1))   # 5s -> 10s -> 20s
            warn(f"Retrying in {wait}s ... (attempt {attempt + 1}/{MAX_RETRIES})")
            await asyncio.sleep(wait)

    # ── All attempts exhausted ────────────────────────────────────────────
    error(f"All {MAX_RETRIES} attempts failed for {md_path.name}")
    dest = _move_to_failed(md_path, last_result)
    error(f"Moved to failed log: Logs/failed/{dest.name}")

    # Also move to Needs_Action for manual review
    needs_dest = _move_to_needs_action(md_path, last_result)
    error(f"Moved to Needs_Action: {needs_dest.name}")

    # Update Twitter status tracker with final failure
    if tracker and status_id and platform == "twitter":
        tracker.mark_failure(
            status_id,
            error_code="MAX_RETRIES_EXHAUSTED",
            error_message=last_result,
            step_failed="final_attempt",
            error_details={"attempts": MAX_RETRIES, "last_result": last_result}
        )


# ---------------------------------------------------------------------------
# Main scan loop
# ---------------------------------------------------------------------------

async def scan_once(headless: bool, dry_run: bool) -> int:
    """
    Scan Approved/ for POST_*.md files and process each one sequentially.
    Returns the number of files processed.
    """
    APPROVED_DIR.mkdir(parents=True, exist_ok=True)
    files = sorted(APPROVED_DIR.glob("POST_*.md"))

    if not files:
        info("Scan complete — no POST_*.md files found in Approved/")
        return 0

    info(f"Found {len(files)} file(s) to process")

    for md_path in files:
        # Guard: file may have been moved by a previous iteration
        if not md_path.exists():
            warn(f"Skipping {md_path.name} — already moved")
            continue
        await process_file(md_path, headless=headless, dry_run=dry_run)

    return len(files)


async def run_loop(
    interval:  int,
    headless:  bool,
    dry_run:   bool,
    once:      bool,
) -> None:
    """Main continuous monitoring loop."""

    for d in (APPROVED_DIR, DONE_DIR, FAILED_DIR, LOGS_DIR, NEEDS_ACTION_DIR):
        d.mkdir(parents=True, exist_ok=True)

    info("=" * 60)
    info("  Master Orchestrator  --  Gold Tier")
    info("=" * 60)
    info(f"  Watching : {APPROVED_DIR}")
    info(f"  Pattern  : POST_*.md")
    info(f"  Interval : {interval}s")
    info(f"  Headless : {headless}")
    info(f"  Dry-run  : {dry_run}")
    info(f"  Max retry: {MAX_RETRIES} (backoff: {RETRY_BASE_SEC}s base)")
    info(f"  Log      : {ORCH_LOG}")
    info("=" * 60)

    cycle = 0
    while True:
        cycle += 1
        info(f"--- Scan cycle #{cycle} ---")

        try:
            processed = await scan_once(headless=headless, dry_run=dry_run)
            if processed:
                info(f"Cycle #{cycle} done: {processed} file(s) processed")
        except Exception as exc:  # noqa: BLE001
            error(f"Unexpected error in scan cycle #{cycle}: {exc}")

        if once:
            info("Single-shot mode — exiting.")
            break

        info(f"Sleeping {interval}s until next scan. Press Ctrl+C to stop.")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Master Orchestrator — monitors Approved/ for POST_*.md files\n"
            "and publishes them to social media via social_media_executor_v3."
        ),
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=POLL_INTERVAL,
        metavar="SECONDS",
        help=f"Poll interval in seconds (default: {POLL_INTERVAL})",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=FORCE_HEADLESS,
        help="Run browser headless (requires saved session in ./session/)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=FORCE_DRY_RUN,
        help="Parse files only — do not open browser or post",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single scan cycle then exit",
    )
    args = parser.parse_args()

    try:
        asyncio.run(
            run_loop(
                interval = args.interval,
                headless = args.headless,
                dry_run  = args.dry_run,
                once     = args.once,
            )
        )
    except KeyboardInterrupt:
        print(f"\n[{_ts()}] [INFO] Orchestrator stopped by user.")


if __name__ == "__main__":
    main()
