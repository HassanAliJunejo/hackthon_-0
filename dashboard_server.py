"""
dashboard_server.py - Personal AI Employee Web Dashboard
---------------------------------------------------------
Professional web-based dashboard for managing the autoposting system.

Features:
  - Real-time system monitoring
  - File management (Inbox, Needs_Action, Pending, Approved, Done)
  - Orchestrator control (start/stop)
  - Task approval workflow
  - Log viewer
  - Analytics & statistics

Usage:
    python dashboard_server.py
    # Open browser: http://localhost:5000
"""

import json
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, render_template, request, redirect, url_for, flash

# Import Twitter status tracker (optional)
try:
    from twitter_logger import get_tracker
    TWITTER_TRACKER_AVAILABLE = True
except ImportError:
    TWITTER_TRACKER_AVAILABLE = False

# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

app = Flask(
    __name__,
    template_folder=str(_BASE_DIR / "templates"),
    static_folder=str(_BASE_DIR / "static"),
)
app.secret_key = os.urandom(24)

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
DIRS = {
    "inbox": _BASE_DIR / "Inbox",
    "needs_action": _BASE_DIR / "Needs_Action",
    "plans": _BASE_DIR / "Plans",
    "pending": _BASE_DIR / "Pending_Approval",
    "approved": _BASE_DIR / "Approved",
    "done": _BASE_DIR / "Done",
    "failed": _BASE_DIR / "Failed",
    "logs": _BASE_DIR / "Logs",
    "reports": _BASE_DIR / "Reports",
}

# ---------------------------------------------------------------------------
# Orchestrator State
# ---------------------------------------------------------------------------
orchestrator_state = {
    "running": False,
    "process": None,
    "pid": None,
    "started_at": None,
    "cycles": 0,
}

# ---------------------------------------------------------------------------
# Helper Functions
# ---------------------------------------------------------------------------

def count_files(directory):
    """Count .md files in a directory."""
    try:
        return len(list(directory.glob("*.md")))
    except:
        return 0

def get_recent_files(directory, limit=10):
    """Get recent .md files sorted by modification time."""
    try:
        files = list(directory.glob("*.md"))
        files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        return files[:limit]
    except:
        return []

def read_file_content(file_path):
    """Read file content safely."""
    try:
        return file_path.read_text(encoding="utf-8")
    except:
        return "Error reading file"

def parse_frontmatter(content):
    """Parse YAML-style frontmatter."""
    import re
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", content, re.DOTALL)
    if not match:
        return {}
    meta = {}
    for line in match.group(1).splitlines():
        if ":" in line:
            key, _, val = line.partition(":")
            meta[key.strip().lower()] = val.strip()
    return meta

def get_audit_logs(limit=50):
    """Read recent audit logs."""
    audit_file = DIRS["logs"] / "audit.jsonl"
    if not audit_file.exists():
        return []
    try:
        lines = audit_file.read_text(encoding="utf-8").splitlines()
        entries = []
        for line in reversed(lines[-limit:]):
            try:
                entries.append(json.loads(line.strip()))
            except:
                continue
        return list(reversed(entries))
    except:
        return []

def get_orchestrator_logs():
    """Read orchestrator log."""
    log_file = DIRS["logs"] / "orchestrator.log"
    if not log_file.exists():
        return []
    try:
        lines = log_file.read_text(encoding="utf-8").splitlines()
        return lines[-100:]  # Last 100 lines
    except:
        return []

def calculate_stats():
    """Calculate system statistics."""
    stats = {
        "inbox": count_files(DIRS["inbox"]),
        "needs_action": count_files(DIRS["needs_action"]),
        "plans": count_files(DIRS["plans"]),
        "pending": count_files(DIRS["pending"]),
        "approved": count_files(DIRS["approved"]),
        "done": count_files(DIRS["done"]),
        "total_processed": count_files(DIRS["done"]) + count_files(DIRS["pending"]),
    }
    return stats

# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """Main dashboard page."""
    stats = calculate_stats()
    recent_activity = []
    
    # Get recent files from each directory
    for dir_name, dir_path in DIRS.items():
        files = get_recent_files(dir_path, limit=5)
        for f in files:
            recent_activity.append({
                "name": f.name,
                "directory": dir_name,
                "modified": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "size": f.stat().st_size,
            })
    
    recent_activity.sort(key=lambda x: x["modified"], reverse=True)
    
    return render_template(
        "dashboard.html",
        stats=stats,
        recent_activity=recent_activity[:20],
        orchestrator=orchestrator_state,
    )

@app.route("/api/stats")
def api_stats():
    """API endpoint for statistics."""
    return jsonify(calculate_stats())

@app.route("/api/files/<directory>")
def api_files(directory):
    """API endpoint to list files in a directory."""
    if directory not in DIRS:
        return jsonify({"error": "Invalid directory"}), 400
    
    files = get_recent_files(DIRS[directory], limit=50)
    file_list = []
    for f in files:
        meta = {}
        try:
            content = f.read_text(encoding="utf-8")
            meta = parse_frontmatter(content)
        except:
            pass
        
        file_list.append({
            "name": f.name,
            "path": str(f),
            "modified": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "size": f.stat().st_size,
            "metadata": meta,
        })
    
    return jsonify({
        "directory": directory,
        "count": len(file_list),
        "files": file_list,
    })

@app.route("/api/file/view/<path:filename>")
def api_view_file(filename):
    """View file content."""
    # Security: prevent directory traversal
    full_path = (_BASE_DIR / filename).resolve()
    if not str(full_path).startswith(str(_BASE_DIR)):
        return jsonify({"error": "Access denied"}), 403
    
    if not full_path.exists():
        return jsonify({"error": "File not found"}), 404
    
    content = read_file_content(full_path)
    meta = parse_frontmatter(content)
    
    return jsonify({
        "filename": full_path.name,
        "path": str(full_path),
        "metadata": meta,
        "content": content,
    })

@app.route("/api/file/move", methods=["POST"])
def api_move_file():
    """Move file from one directory to another."""
    data = request.json
    source_path = data.get("source")
    target_dir = data.get("target")
    
    if not source_path or not target_dir:
        return jsonify({"error": "Missing parameters"}), 400
    
    if target_dir not in DIRS:
        return jsonify({"error": "Invalid target directory"}), 400
    
    source = Path(source_path)
    if not source.exists():
        return jsonify({"error": "Source file not found"}), 404
    
    # Generate unique filename
    dest = DIRS[target_dir] / source.name
    counter = 1
    while dest.exists():
        dest = DIRS[target_dir] / f"{source.stem}_{counter}{source.suffix}"
        counter += 1
    
    try:
        shutil.move(str(source), str(dest))
        return jsonify({
            "success": True,
            "message": f"File moved to {target_dir}/{dest.name}",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/file/delete/<path:filename>", methods=["DELETE"])
def api_delete_file(filename):
    """Delete a file."""
    full_path = (_BASE_DIR / filename).resolve()
    if not str(full_path).startswith(str(_BASE_DIR)):
        return jsonify({"error": "Access denied"}), 403
    
    if not full_path.exists():
        return jsonify({"error": "File not found"}), 404
    
    try:
        full_path.unlink()
        return jsonify({"success": True, "message": "File deleted"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/logs/audit")
def api_audit_logs():
    """Get recent audit logs."""
    limit = request.args.get("limit", 50, type=int)
    return jsonify(get_audit_logs(limit))

@app.route("/api/logs/orchestrator")
def api_orchestrator_logs():
    """Get orchestrator logs."""
    return jsonify(get_orchestrator_logs())

@app.route("/api/orchestrator/start", methods=["POST"])
def api_orchestrator_start():
    """Start orchestrator."""
    if orchestrator_state["running"]:
        return jsonify({"error": "Orchestrator already running"}), 400
    
    import subprocess
    
    try:
        process = subprocess.Popen(
            [sys.executable, str(_BASE_DIR / "orchestrator.py"), "--interval", "30"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0,
        )
        
        orchestrator_state["running"] = True
        orchestrator_state["pid"] = process.pid
        orchestrator_state["started_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
        return jsonify({
            "success": True,
            "message": f"Orchestrator started (PID: {process.pid})",
            "pid": process.pid,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/orchestrator/stop", methods=["POST"])
def api_orchestrator_stop():
    """Stop orchestrator."""
    if not orchestrator_state["running"]:
        return jsonify({"error": "Orchestrator not running"}), 400
    
    import subprocess
    
    try:
        if orchestrator_state["pid"]:
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/F", "/PID", str(orchestrator_state["pid"])], 
                             capture_output=True)
            else:
                os.kill(orchestrator_state["pid"], 9)
        
        orchestrator_state["running"] = False
        orchestrator_state["pid"] = None
        
        return jsonify({"success": True, "message": "Orchestrator stopped"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/orchestrator/status")
def api_orchestrator_status():
    """Get orchestrator status."""
    return jsonify(orchestrator_state)

@app.route("/api/approve/<path:filename>", methods=["POST"])
def api_approve(filename):
    """Approve a pending file (move from Pending to Approved)."""
    pending_file = DIRS["pending"] / filename
    if not pending_file.exists():
        return jsonify({"error": "File not found"}), 404
    
    dest = DIRS["approved"] / filename
    counter = 1
    while dest.exists():
        dest = DIRS["approved"] / f"{pending_file.stem}_{counter}{pending_file.suffix}"
        counter += 1
    
    try:
        shutil.move(str(pending_file), str(dest))
        return jsonify({
            "success": True,
            "message": f"File approved and moved to Approved/{dest.name}",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/reject/<path:filename>", methods=["POST"])
def api_reject(filename):
    """Reject a pending file (move back to Needs_Action)."""
    pending_file = DIRS["pending"] / filename
    if not pending_file.exists():
        return jsonify({"error": "File not found"}), 404
    
    # Extract source filename from plan
    content = read_file_content(pending_file)
    meta = parse_frontmatter(content)
    source_file = meta.get("source_file", filename.replace("PLAN_", ""))
    
    dest = DIRS["needs_action"] / source_file
    counter = 1
    while dest.exists():
        dest = DIRS["needs_action"] / f"{Path(source_file).stem}_{counter}{Path(source_file).suffix}"
        counter += 1
    
    try:
        shutil.move(str(pending_file), str(dest))
        return jsonify({
            "success": True,
            "message": f"File rejected and moved to Needs_Action/{dest.name}",
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/create-task", methods=["GET", "POST"])
def create_task():
    """Create a new task and auto-convert to a post draft in Pending_Approval."""
    if request.method == "POST":
        title = request.form.get("title", "Untitled Task").strip()
        description = request.form.get("description", "").strip()
        platform = request.form.get("platform", "generic").strip().lower()
        priority = request.form.get("priority", "medium").strip().lower()
        hashtags = request.form.get("hashtags", "").strip()

        # Validate
        if not title or not description:
            flash("Title and Description are required!", "danger")
            return redirect(url_for("create_task"))
        if platform not in ("instagram", "facebook", "linkedin", "twitter", "whatsapp", "generic"):
            platform = "generic"

        # Build post content — put content in FRONTMATTER where executor expects it
        content_text = description.replace('"', '\\"')
        title_escaped = title.replace('"', '\\"')
        if hashtags:
            if content_text:
                content_text += "\n\n" + hashtags

        # Handle image upload for Instagram and LinkedIn
        image_field = ""
        if platform in ["instagram", "linkedin"] and "image" in request.files:
            img_file = request.files["image"]
            if img_file and img_file.filename and img_file.filename != "":
                # Save image to images/ directory
                images_dir = _BASE_DIR / "images"
                images_dir.mkdir(parents=True, exist_ok=True)
                safe_name = "".join(c if c.isalnum() or c in "-_." else "_" for c in img_file.filename)
                img_path = images_dir / safe_name
                img_file.save(str(img_path))
                image_field = f'\nimage: "images/{safe_name}"'

        ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
        safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in title.lower())[:40]
        filename = f"POST_{platform}_{safe_title}_{ts}.md"

        post_content = f"""---
platform: {platform}
content: "{content_text}"
title: "{title_escaped}"{image_field}
created: {datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
status: pending_approval
priority: {priority}
source: dashboard
requires_approval: true
---

# {title}

## Notes
- Created via Dashboard
- Awaiting approval before posting
"""

        # Save directly to Pending_Approval for approval workflow
        pending_file = DIRS["pending"] / filename
        counter = 1
        while pending_file.exists():
            pending_file = DIRS["pending"] / f"POST_{platform}_{safe_title}_{counter}.md"
            counter += 1

        pending_file.write_text(post_content, encoding="utf-8")

        flash(f"Task '{title}' created and sent for approval! Check Pending Approval tab.", "success")
        return redirect(url_for("index"))

    return render_template("create_task.html")

# ---------------------------------------------------------------------------
# Background Task Queue for Approve & Post
# ---------------------------------------------------------------------------
import threading
import queue

task_queue = queue.Queue()

# Store posting results for dashboard display
posting_results = {}
posting_results_lock = threading.Lock()

def _background_post_worker():
    """Worker thread that processes the approve-and-post queue."""
    import traceback
    
    while True:
        item = task_queue.get()
        if item is None:
            break  # poison pill to stop thread

        approved_file, platform, dirs_map = item
        result_msg = "Unknown error"
        success = False
        error_details = None
        
        # Implement locking mechanism
        lock_file = approved_file.with_suffix(".lock")
        if lock_file.exists():
            print(f"[POST WORKER] Skipping {approved_file.name} - already being processed by another worker/lock.")
            task_queue.task_done()
            continue
            
        try:
            lock_file.touch()
            
            print(f"\n[POST WORKER] Starting post for: {approved_file.name}")
            print(f"[POST WORKER] Platform: {platform}")
            
            # Wait for file to exist (race condition fix)
            # The file may not have been moved to Approved yet by the API endpoint
            print(f"[POST WORKER] Waiting for file to exist...")
            for wait_count in range(20):  # Wait up to 10 seconds
                if approved_file.exists():
                    print(f"[POST WORKER] File found after {wait_count}s")
                    break
                import time
                time.sleep(0.5)
            else:
                # File never appeared
                result_msg = f"File not found in Approved after waiting: {approved_file.name}"
                error_details = {"type": "FileNotFoundError", "message": str(approved_file)}
                print(f"[POST WORKER] ERROR: {result_msg}")
                
                # Store result and continue
                with posting_results_lock:
                    posting_results[approved_file.name] = {
                        "success": False,
                        "message": result_msg,
                        "platform": platform,
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "error": error_details
                    }
                task_queue.task_done()
                if lock_file.exists(): lock_file.unlink()
                continue

            try:
                import asyncio
                from social_media_executor_v3 import execute

                # LinkedIn/Facebook/Instagram often need headed mode for interactive login if session expires
                use_headless = False

                print(f"[POST WORKER] Using headless={use_headless}")
                print(f"[POST WORKER] Calling executor (V3)...")
                
                result = asyncio.run(execute(approved_file, headless=use_headless, dry_run=False))
                result_msg = result.strip()
                
                print(f"[POST WORKER] Executor result: {result_msg[:100]}")
                
                success = "[SUCCESS]" in result_msg or "[SUCCESS]" in result.upper()

                # Cleanup and move file
                if approved_file.exists():
                    if success:
                        done_file = dirs_map["done"] / approved_file.name
                        shutil.move(str(approved_file), str(done_file))
                        result_msg += " [MOVED_TO_DONE]"
                        print(f"[POST WORKER] SUCCESS - moved to Done")
                    else:
                        # Move to Failed folder on any failure
                        failed_dir = dirs_map.get("failed")
                        if failed_dir:
                            failed_dir.mkdir(parents=True, exist_ok=True)
                            failed_file = failed_dir / approved_file.name
                            shutil.move(str(approved_file), str(failed_file))
                            result_msg += " [MOVED_TO_FAILED]"
                            print(f"[POST WORKER] FAILED - moved to Failed folder")

            except ImportError as e:
                result_msg = "Executor not found — file approved but not posted."
                error_details = {"type": "ImportError", "module": "social_media_executor_v2"}
                print(f"[POST WORKER] ImportError: {e}")
            except Exception as e:
                result_msg = f"Post failed: {type(e).__name__}: {e}"
                error_details = {"type": type(e).__name__, "message": str(e)}
                print(f"[POST WORKER] Exception: {e}")
                print(f"[POST WORKER] Traceback: {traceback.format_exc()}")
                
                # Try to move to failed even on exception
                if approved_file.exists():
                    failed_dir = dirs_map.get("failed")
                    if failed_dir:
                        failed_dir.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(approved_file), str(failed_dir / approved_file.name))
                        print(f"[POST WORKER] Exception - moved to Failed folder")

        finally:
            # Always remove the lock
            if lock_file.exists():
                lock_file.unlink()

        # Store result for dashboard display
        print(f"[POST WORKER] Storing result: success={success}")
        with posting_results_lock:
            posting_results[approved_file.name] = {
                "success": success,
                "message": result_msg,
                "platform": platform,
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "error": error_details if not success else None
            }
        print(f"[POST WORKER] Result stored in posting_results")

        # Write result to a status file
        status_file = approved_file.with_suffix(".result.md")
        if not status_file.exists():
            # If original moved, write result to Done/Failed folder as appropriate? 
            # For now, put in Approved if possible or same dir as moved file
            if success:
                status_file = dirs_map["done"] / f"{approved_file.stem}.result.md"
            else:
                status_file = dirs_map.get("failed", dirs_map["approved"]) / f"{approved_file.stem}.result.md"
        try:
            status_file.write_text(
                f"# Post Result\n\n"
                f"**Status:** {'SUCCESS' if success else 'FAILED'}\n"
                f"**Platform:** {platform}\n"
                f"**Time:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"**Message:** {result_msg}\n",
                encoding="utf-8"
            )
            print(f"[POST WORKER] Result file written: {status_file}")
        except Exception as e:
            print(f"[POST WORKER] Failed to write result file: {e}")

        task_queue.task_done()
        print(f"[POST WORKER] Task done\n")

# Start the background worker thread
post_thread = threading.Thread(target=_background_post_worker, daemon=True)
post_thread.start()


@app.route("/api/approve-and-post/<path:filename>", methods=["POST"])
def api_approve_and_post(filename):
    """Approve a pending file AND queue it for background posting."""
    pending_file = DIRS["pending"] / filename
    if not pending_file.exists():
        return jsonify({"error": "File not found in Pending"}), 404

    # Read and parse
    content = pending_file.read_text(encoding="utf-8")
    meta = parse_frontmatter(content)
    platform = meta.get("platform", "").lower()

    # Move to Approved first (so it disappears from Pending immediately)
    approved_file = DIRS["approved"] / filename
    
    # If it already exists in Approved, we might be retrying a failed/stuck post
    # but we should avoid creating POST_platform_title_1_2_3.md infinitely.
    if approved_file.exists():
        # Check if the content is the same, if so, just reuse it
        if approved_file.read_text(encoding="utf-8") == content:
            print(f"[APPROVE] File {filename} already exists in Approved with same content. Reusing.")
        else:
            # Create a unique name if content differs
            counter = 1
            while approved_file.exists():
                approved_file = DIRS["approved"] / f"{pending_file.stem}_{counter}{pending_file.suffix}"
                counter += 1

    try:
        if pending_file.exists():
            shutil.move(str(pending_file), str(approved_file))
        elif not approved_file.exists():
            return jsonify({"error": "File disappeared from Pending and not found in Approved"}), 500
    except Exception as e:
        return jsonify({"error": f"Failed to approve: {str(e)}"}), 500

    # Queue the posting for background execution
    if platform in ("instagram", "facebook", "linkedin", "twitter", "whatsapp"):
        task_queue.put((approved_file, platform, DIRS))
        return jsonify({
            "success": True,
            "message": f"✅ Approved! Posting to {platform.upper()} in background. Check the 'Posting Status' tab for results.",
            "platform": platform,
            "queued": True,
            "approved_file": approved_file.name,
        })

    return jsonify({
        "success": True,
        "message": f"File approved. Platform '{platform}' not supported for auto-posting.",
        "queued": False,
    })


@app.route("/api/posting-results")
def api_posting_results():
    """Get recent posting results from background tasks."""
    with posting_results_lock:
        results = dict(posting_results)
    
    # Convert to list and sort by timestamp
    result_list = []
    for filename, data in results.items():
        result_list.append({
            "filename": filename,
            **data
        })
    
    result_list.sort(key=lambda x: x["timestamp"], reverse=True)
    
    return jsonify({
        "count": len(result_list),
        "results": result_list[:50]  # Last 50 results
    })


@app.route("/api/posting-result/<filename>")
def api_posting_result_single(filename):
    """Get posting result for a specific file."""
    with posting_results_lock:
        result = posting_results.get(filename)
    
    if not result:
        return jsonify({"error": "Result not found", "filename": filename}), 404
    
    return jsonify({"filename": filename, **result})


# ---------------------------------------------------------------------------
# Twitter/X Status Tracking API Endpoints
# ---------------------------------------------------------------------------

@app.route("/api/twitter/status")
def api_twitter_status_all():
    """Get all recent Twitter posting statuses for dashboard display."""
    if not TWITTER_TRACKER_AVAILABLE:
        return jsonify({
            "error": "Twitter status tracker not available",
            "statuses": [],
            "summary": {}
        }), 503

    try:
        tracker = get_tracker()
        limit = request.args.get("limit", 50, type=int)
        status_filter = request.args.get("status", None)  # all, success, failed, posting
        
        if status_filter and status_filter != "all":
            statuses = tracker.get_recent_statuses(limit=limit, status_filter=status_filter)
        else:
            statuses = tracker.get_recent_statuses(limit=limit)
        
        summary = tracker.get_status_summary()
        
        return jsonify({
            "success": True,
            "statuses": statuses,
            "summary": summary,
            "count": len(statuses)
        })
    except Exception as e:
        return jsonify({
            "error": f"Failed to retrieve Twitter statuses: {str(e)}",
            "statuses": [],
            "summary": {}
        }), 500


@app.route("/api/twitter/status/<status_id>")
def api_twitter_status_single(status_id):
    """Get a specific Twitter post status by ID."""
    if not TWITTER_TRACKER_AVAILABLE:
        return jsonify({"error": "Twitter status tracker not available"}), 503

    try:
        tracker = get_tracker()
        status = tracker.get_status(status_id)
        
        if status:
            return jsonify({
                "success": True,
                "status": status
            })
        else:
            return jsonify({
                "error": f"Status ID {status_id} not found",
                "status": None
            }), 404
    except Exception as e:
        return jsonify({"error": f"Failed to retrieve status: {str(e)}"}), 500


@app.route("/api/twitter/summary")
def api_twitter_summary():
    """Get Twitter posting summary for dashboard overview."""
    if not TWITTER_TRACKER_AVAILABLE:
        return jsonify({"error": "Twitter status tracker not available"}), 503

    try:
        tracker = get_tracker()
        summary = tracker.get_status_summary()
        
        return jsonify({
            "success": True,
            "summary": summary
        })
    except Exception as e:
        return jsonify({"error": f"Failed to retrieve summary: {str(e)}"}), 500


@app.route("/api/twitter/errors")
def api_twitter_errors():
    """Get recent Twitter posting errors with details."""
    if not TWITTER_TRACKER_AVAILABLE:
        return jsonify({"error": "Twitter status tracker not available"}), 503

    try:
        tracker = get_tracker()
        limit = request.args.get("limit", 20, type=int)
        
        failed_statuses = tracker.get_recent_statuses(limit=limit, status_filter="failed")
        
        errors = []
        for status in failed_statuses:
            errors.append({
                "id": status["id"],
                "post_file": status["post_file"],
                "content": status["content"][:100],
                "error_code": status["error_code"],
                "error_message": status["error_message"],
                "step_failed": status["step_failed"],
                "failed_at": status.get("failed_at"),
                "attempts": status["attempts"]
            })
        
        return jsonify({
            "success": True,
            "errors": errors,
            "count": len(errors)
        })
    except Exception as e:
        return jsonify({"error": f"Failed to retrieve errors: {str(e)}"}), 500

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=" * 60)
    print("  PERSONAL AI EMPLOYEE - WEB DASHBOARD")
    print("=" * 60)
    print(f"  Starting dashboard server...")
    print(f"  Open browser: http://localhost:5000")
    print(f"  Press Ctrl+C to stop")
    print("=" * 60)
    
    # Ensure all directories exist
    for d in DIRS.values():
        d.mkdir(parents=True, exist_ok=True)

    # Disable reloader to prevent killing background post workers
    app.run(host="0.0.0.0", port=5000, debug=True, use_reloader=False)
