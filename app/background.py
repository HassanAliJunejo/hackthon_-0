"""
app/background.py — Async background posting queue.

After a post is approved, this module:
  1. Creates PlatformLog entries for each target platform
  2. Posts to each platform sequentially (one browser at a time)
  3. Updates each PlatformLog with result (URL / error / screenshot)
  4. Logs everything

Uses an in-memory asyncio.Queue so the API returns immediately
while posting happens in the background.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Post, PlatformLog
from .posters.linkedin import LinkedInPoster
from .posters.twitter import TwitterPoster
from .posters.instagram import InstagramPoster
from .posters.facebook import FacebookPoster

# Poster instances (created once, reused)
POSTERS = {
    "linkedin":  LinkedInPoster(),
    "twitter":   TwitterPoster(),
    "instagram": InstagramPoster(),
    "facebook":  FacebookPoster(),
}

# Global queue and worker task
_queue: Optional[asyncio.Queue] = None
_worker: Optional[asyncio.Task] = None


def start_worker() -> asyncio.Queue:
    """Start the background worker. Call once on FastAPI startup."""
    global _queue, _worker
    _queue = asyncio.Queue()
    _worker = asyncio.create_task(_process_queue())
    return _queue


async def stop_worker() -> None:
    """Drain queue and stop. Call on FastAPI shutdown."""
    global _worker
    if _queue:
        await _queue.join()
    if _worker:
        _worker.cancel()
        try:
            await _worker
        except asyncio.CancelledError:
            pass


def enqueue(post_id: int) -> None:
    """Add a post_id to the background queue."""
    if _queue:
        _queue.put_nowait(post_id)


async def _process_queue() -> None:
    """Worker loop: process one post at a time."""
    while True:
        post_id = await _queue.get()
        try:
            await _execute_post(post_id)
        except Exception as exc:
            print(f"[BACKGROUND] Error processing post {post_id}: {exc}")
        finally:
            _queue.task_done()


async def _execute_post(post_id: int) -> None:
    """
    Post to ALL target platforms for a given post.
    Each platform runs sequentially to avoid browser conflicts.
    Results are written to PlatformLog rows.
    """
    # We need a fresh DB session for background work
    from .database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        post = await db.get(Post, post_id)
        if not post:
            return
        if not post.approved:
            return

        text = post.content
        media = post.media_path
        platforms = post.platforms  # list of strings

        for platform in platforms:
            # Create log entry
            log = PlatformLog(
                post_id=post_id,
                platform=platform,
                status="pending",
            )
            db.add(log)
            await db.commit()
            await db.refresh(log)

            log.started_at = datetime.now(timezone.utc)

            poster = POSTERS.get(platform)
            if not poster:
                log.status = "failed"
                log.error_message = f"Unknown platform: {platform}"
                log.completed_at = datetime.now(timezone.utc)
                await db.commit()
                continue

            try:
                # Prefer headed (headless=False) so user can see and manually login if needed.
                headless_for_post = False
                result = await poster.post(text, media_path=media, headless=headless_for_post)

                if result.get("success"):
                    log.status = "success"
                    log.post_url = result.get("url")
                else:
                    log.status = "failed"
                    log.error_message = result.get("error", "Unknown error")
                    log.screenshot_path = result.get("screenshot")

            except Exception as exc:
                log.status = "failed"
                log.error_message = str(exc)

            log.completed_at = datetime.now(timezone.utc)
            await db.commit()

        print(f"[BACKGROUND] Post #{post_id} completed for platforms: {platforms}")
