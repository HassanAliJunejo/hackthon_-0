"""
filesystem_watcher.py
----------------------
Monitors /Inbox for new files. When a file appears:
  1. Copies it to /Needs_Action
  2. Creates a metadata .md file in /Needs_Action describing the file

Original file in /Inbox is never deleted.
Runs continuously until Ctrl+C.
"""

import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from watchdog.events import FileCreatedEvent, FileSystemEventHandler
from watchdog.observers import Observer


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR        = Path(__file__).resolve().parent
INBOX_DIR       = BASE_DIR / "Inbox"
NEEDS_ACTION    = BASE_DIR / "Needs_Action"


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------

class InboxHandler(FileSystemEventHandler):
    """Reacts to file creation events inside /Inbox."""

    def on_created(self, event: FileCreatedEvent) -> None:
        if event.is_directory:
            return

        src_path = Path(event.src_path)

        # Brief pause — let the OS finish writing the file before we read it
        time.sleep(0.5)

        # Skip hidden / temp files (e.g. .tmp, ~$doc.docx)
        if src_path.name.startswith((".", "~")):
            print(f"[SKIP]  Ignored temporary file: {src_path.name}")
            return

        self._process(src_path)

    # ------------------------------------------------------------------

    def _process(self, src_path: Path) -> None:
        now        = datetime.now(timezone.utc)
        timestamp  = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        human_time = now.strftime("%Y-%m-%d %H:%M:%S UTC")

        # Resolve destination — avoid overwriting existing files
        dest_path = NEEDS_ACTION / src_path.name
        if dest_path.exists():
            stem   = src_path.stem
            suffix = src_path.suffix
            dest_path = NEEDS_ACTION / f"{stem}_{now.strftime('%H%M%S')}{suffix}"

        # --- Copy file -------------------------------------------------
        try:
            shutil.copy2(str(src_path), str(dest_path))
            print(f"[COPY]  {src_path.name} -> Needs_Action/{dest_path.name}")
        except Exception as exc:
            print(f"[ERROR] Failed to copy {src_path.name}: {exc}")
            return

        # --- File metadata ---------------------------------------------
        try:
            size_bytes = src_path.stat().st_size
            size_human = _human_size(size_bytes)
        except Exception:
            size_bytes = 0
            size_human = "unknown"

        # --- Write metadata .md ----------------------------------------
        meta_name = f"meta_{dest_path.stem}.md"
        meta_path = NEEDS_ACTION / meta_name

        meta_content = f"""# Inbox File Metadata

## File Details

| Field             | Value                         |
|-------------------|-------------------------------|
| Original Filename | `{src_path.name}`             |
| Copied As         | `{dest_path.name}`            |
| File Size         | {size_human} ({size_bytes} bytes) |
| Received          | {human_time}                  |
| ISO Timestamp     | {timestamp}                   |
| Source Path       | `{src_path}`                  |

## Status
- [ ] Analyze request
- [ ] Draft solution plan
- [ ] Update Dashboard
- [ ] Mark complete
"""

        try:
            meta_path.write_text(meta_content, encoding="utf-8")
            print(f"[META]  Metadata written -> Needs_Action/{meta_name}")
        except Exception as exc:
            print(f"[ERROR] Failed to write metadata for {src_path.name}: {exc}")
            return

        print(f"[OK]    Done processing: {src_path.name}\n")


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _human_size(n: int) -> str:
    """Convert byte count to a human-readable string."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    # Ensure directories exist
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    NEEDS_ACTION.mkdir(parents=True, exist_ok=True)

    print("=" * 55)
    print("  Filesystem Watcher — Personal AI Employee")
    print("=" * 55)
    print(f"  Watching : {INBOX_DIR}")
    print(f"  Output   : {NEEDS_ACTION}")
    print("  Press Ctrl+C to stop.")
    print("=" * 55 + "\n")

    handler  = InboxHandler()
    observer = Observer()
    observer.schedule(handler, str(INBOX_DIR), recursive=False)
    observer.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n[STOP]  Watcher stopped by user.")
    finally:
        observer.stop()
        observer.join()
        print("[EXIT]  Observer shut down cleanly.")


if __name__ == "__main__":
    main()
