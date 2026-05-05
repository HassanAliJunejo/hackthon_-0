"""
app/main.py — FastAPI backend for Social Media Auto-Poster Dashboard.

Routes:
  GET  /                      → Dashboard HTML
  GET  /api/posts             → List all posts
  GET  /api/posts/{id}        → Single post with logs
  POST /api/posts             → Create new post (text + optional media)
  POST /api/posts/{id}/approve → Approve a post (triggers auto-posting)
  GET  /api/stats             → Dashboard stats
  GET  /api/sessions          → Session status for each platform
  GET  /api/logs              → All platform logs
"""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Depends, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .database import get_db, init_db
from .models import Post, PlatformLog
from .schemas import (
    PostCreate, PostOut, PostApproveResponse, DashboardStats, SessionStatus, PlatformLogOut,
)
from .background import start_worker, enqueue
from .session_manager import ensure_session_dirs, session_status

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Social Media Auto-Poster", version="1.0.0")

templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# ---------------------------------------------------------------------------
# Startup
# ---------------------------------------------------------------------------

@app.on_event("startup")
async def startup():
    await init_db()
    ensure_session_dirs()
    start_worker()


@app.on_event("shutdown")
async def shutdown():
    from .background import stop_worker
    await stop_worker()


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request})


# ---------------------------------------------------------------------------
# API: Posts
# ---------------------------------------------------------------------------

@app.get("/api/posts", response_model=list[PostOut])
async def list_posts(db: AsyncSession = Depends(get_db)):
    """List all posts, newest first."""
    result = await db.execute(select(Post).order_by(Post.created_at.desc()))
    posts = result.scalars().all()
    return posts


@app.get("/api/posts/{post_id}", response_model=PostOut)
async def get_post(post_id: int, db: AsyncSession = Depends(get_db)):
    """Get a single post with its platform logs."""
    post = await db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Post not found")
    return post


@app.post("/api/posts", response_model=PostOut, status_code=201)
async def create_post(
    content: str = Form(...),
    platforms: str = Form(...),  # JSON array as string: '["linkedin","twitter"]'
    image: Optional[UploadFile] = File(None),
    db: AsyncSession = Depends(get_db),
):
    """
    Create a new post.
    - content: post text
    - platforms: JSON list like ["linkedin", "twitter", "instagram", "facebook"]
    - image: optional image/video file upload
    """
    import json

    media_path = None
    if image and image.filename:
        # Validate: only images and videos
        ext = Path(image.filename).suffix.lower()
        allowed = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".mp4", ".mov", ".avi"}
        if ext not in allowed:
            raise HTTPException(400, f"Unsupported file type: {ext}. Allowed: {allowed}")

        # Save upload
        dest = UPLOAD_DIR / f"{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{image.filename}"
        with open(dest, "wb") as f:
            shutil.copyfileobj(image.file, f)
        media_path = str(dest)

    try:
        platform_list = json.loads(platforms)
    except (json.JSONDecodeError, TypeError):
        raise HTTPException(400, "Invalid platforms. Must be a JSON array of platform names.")

    valid = {"linkedin", "twitter", "instagram", "facebook"}
    for p in platform_list:
        if p not in valid:
            raise HTTPException(400, f"Invalid platform: {p}. Valid: {valid}")

    post = Post(
        content=content,
        media_path=media_path,
        platforms=platform_list,
        approved=False,
    )
    db.add(post)
    await db.commit()
    await db.refresh(post)
    return post


@app.post("/api/posts/{post_id}/approve", response_model=PostApproveResponse)
async def approve_post(post_id: int, db: AsyncSession = Depends(get_db)):
    """
    Approve a post — triggers automatic posting to all target platforms.
    Returns immediately; actual posting happens in background.
    """
    post = await db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Post not found")
    if post.approved:
        return PostApproveResponse(id=post.id, approved=True, message="Already approved")

    post.approved = True
    post.approved_at = datetime.now(timezone.utc)
    await db.commit()

    # Trigger background posting
    enqueue(post_id)

    return PostApproveResponse(
        id=post.id,
        approved=True,
        message=f"Post approved. Auto-posting to {', '.join(post.platforms)} in background.",
    )


@app.delete("/api/posts/{post_id}", status_code=204)
async def delete_post(post_id: int, db: AsyncSession = Depends(get_db)):
    """Delete a post and its logs."""
    post = await db.get(Post, post_id)
    if not post:
        raise HTTPException(404, "Post not found")
    await db.delete(post)
    await db.commit()


# ---------------------------------------------------------------------------
# API: Stats & Logs
# ---------------------------------------------------------------------------

@app.get("/api/stats", response_model=DashboardStats)
async def stats(db: AsyncSession = Depends(get_db)):
    """Dashboard statistics."""
    total = (await db.execute(select(func.count(Post.id)))).scalar() or 0
    approved = (await db.execute(select(func.count(Post.id)).where(Post.approved == True))).scalar() or 0
    pending = total - approved

    success = (await db.execute(
        select(func.count(PlatformLog.id)).where(PlatformLog.status == "success")
    )).scalar() or 0
    failed = (await db.execute(
        select(func.count(PlatformLog.id)).where(PlatformLog.status == "failed")
    )).scalar() or 0

    return DashboardStats(
        total_posts=total,
        approved=approved,
        pending=pending,
        success_count=success,
        failed_count=failed,
    )


@app.get("/api/sessions", response_model=SessionStatus)
async def sessions():
    """Check session status for each platform."""
    return SessionStatus(
        linkedin=session_status("linkedin"),
        twitter=session_status("twitter"),
        instagram=session_status("instagram"),
        facebook=session_status("facebook"),
    )


@app.get("/api/logs", response_model=list[PlatformLogOut])
async def logs(db: AsyncSession = Depends(get_db)):
    """All platform logs, newest first."""
    result = await db.execute(
        select(PlatformLog).order_by(PlatformLog.started_at.desc())
    )
    return result.scalars().all()


# ---------------------------------------------------------------------------
# Serve uploaded files
# ---------------------------------------------------------------------------

@app.get("/uploads/{filename}")
async def serve_upload(filename: str):
    """Serve an uploaded media file."""
    path = UPLOAD_DIR / filename
    if not path.exists():
        raise HTTPException(404, "File not found")
    return FileResponse(path)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
