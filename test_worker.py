"""Test background posting worker"""
import asyncio
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dashboard_server import task_queue, posting_results, posting_results_lock, DIRS, _background_post_worker
import threading

# Create test file
test_file = DIRS["pending"] / "POST_linkedin_worker_test.md"
test_file.write_text("""---
platform: linkedin
content: "Testing background worker directly!"
---

Test
""", encoding="utf-8")

print(f"Test file created: {test_file}")
print(f"Test file exists: {test_file.exists()}")

# Create approved destination
approved_file = DIRS["approved"] / test_file.name

# Manually put task in queue
print("\n=== Putting task in queue ===")
task_queue.put((approved_file, "linkedin", DIRS))
print(f"Queue size: {task_queue.qsize()}")
print(f"Target file: {approved_file}")

# Copy file to approved first (simulate approve)
import shutil
if not approved_file.exists():
    shutil.copy(str(test_file), str(approved_file))
    print(f"File copied to Approved: {approved_file.exists()}")

print("\n=== Starting background worker for ONE task ===")

# Run worker in a thread
worker_thread = threading.Thread(target=_background_post_worker, daemon=True)
worker_thread.start()

print("Worker thread started, waiting...")

# Wait for task to be processed
import time
for i in range(30):
    time.sleep(1)
    if task_queue.qsize() == 0:
        print(f"\nTask processed! Checking results...")
        break
    print(f"Waiting... ({i+1}s)")

print(f"\nPosting results count: {len(posting_results)}")
with posting_results_lock:
    for filename, result in posting_results.items():
        print(f"\n=== Result for {filename} ===")
        print(f"Success: {result['success']}")
        print(f"Message: {result['message'][:100]}")
        print(f"Platform: {result['platform']}")
        print(f"Timestamp: {result['timestamp']}")

print("\n=== Done ===")
