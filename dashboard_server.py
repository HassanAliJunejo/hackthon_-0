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
        if platform not in ("instagram", "facebook", "linkedin", "twitter", "generic"):
            platform = "generic"

        # Build post content — put content in FRONTMATTER where executor expects it
        content_text = description.replace('"', '\\"')
        title_escaped = title.replace('"', '\\"')
        if hashtags:
            if content_text:
                content_text += "\n\n" + hashtags

        # Handle image upload for Instagram
        image_field = ""
        if platform == "instagram" and "image" in request.files:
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

def _background_post_worker():
    """Worker thread that processes the approve-and-post queue."""
    while True:
        item = task_queue.get()
        if item is None:
            break  # poison pill to stop thread

        approved_file, platform, dirs_map = item
        result_msg = "Unknown error"

        try:
            import asyncio
            from social_media_executor_v2 import execute
            result = asyncio.run(execute(approved_file, headless=False, dry_run=False))
            result_msg = result.strip()

            # Move to Done if actually succeeded
            if "[FAILED]" not in result and "[ERROR]" not in result and approved_file.exists():
                done_file = dirs_map["done"] / approved_file.name
                shutil.move(str(approved_file), str(done_file))
        except ImportError:
            result_msg = "Executor not found — file approved but not posted."
        except Exception as e:
            result_msg = f"Post failed: {type(e).__name__}: {e}"

        # Write result to a status file so the dashboard can read it
        status_file = approved_file.with_suffix(".result.md")
        if not status_file.exists():
            status_file = dirs_map["approved"] / f"{approved_file.stem}.result.md"
        try:
            status_file.write_text(
                f"# Post Result\n\nStatus: {result_msg}\n",
                encoding="utf-8"
            )
        except Exception:
            pass

        task_queue.task_done()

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
    counter = 1
    while approved_file.exists():
        approved_file = DIRS["approved"] / f"{pending_file.stem}_{counter}{pending_file.suffix}"
        counter += 1

    try:
        shutil.move(str(pending_file), str(approved_file))
    except Exception as e:
        return jsonify({"error": f"Failed to approve: {str(e)}"}), 500

    # Queue the posting for background execution
    if platform in ("instagram", "facebook", "linkedin", "twitter"):
        task_queue.put((approved_file, platform, DIRS))
        return jsonify({
            "success": True,
            "message": f"✅ Approved! Posting to {platform} in background. Check Logs folder for result.",
            "platform": platform,
            "queued": True,
        })

    return jsonify({
        "success": True,
        "message": f"File approved. Platform '{platform}' not supported for auto-posting.",
        "queued": False,
    })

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
    
    app.run(host="0.0.0.0", port=5000, debug=True)
