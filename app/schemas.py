"""
app/schemas.py — Pydantic v2 request/response schemas.
"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


# ── Platform log inside response ──────────────────────────────
class PlatformLogOut(BaseModel):
    id:              int
    platform:        str
    status:          str
    post_url:        Optional[str] = None
    error_message:   Optional[str] = None
    screenshot_path: Optional[str] = None
    started_at:      Optional[str] = None
    completed_at:    Optional[str] = None

    model_config = {"from_attributes": True}


# ── Post response ─────────────────────────────────────────────
class PostOut(BaseModel):
    id:           int
    content:      str
    media_path:   Optional[str] = None
    platforms:    list[str]
    approved:     bool
    approved_at:  Optional[str] = None
    created_at:   Optional[str] = None
    logs:         list[PlatformLogOut] = []

    model_config = {"from_attributes": True}


# ── Create post request ───────────────────────────────────────
class PostCreate(BaseModel):
    content:   str = Field(..., min_length=1, max_length=10000,
                            description="Post text content")
    platforms: list[str] = Field(..., min_length=1,
                                  description='e.g. ["linkedin", "twitter", "instagram", "facebook"]')


# ── Approve post request (no body needed, just POST) ──────────
class PostApproveResponse(BaseModel):
    id:       int
    approved: bool
    message:  str


# ── Dashboard stats ───────────────────────────────────────────
class DashboardStats(BaseModel):
    total_posts:    int
    approved:       int
    pending:        int
    success_count:  int
    failed_count:   int


# ── Session status ────────────────────────────────────────────
class SessionStatus(BaseModel):
    linkedin:  str = "unknown"
    twitter:   str = "unknown"
    instagram: str = "unknown"
    facebook:  str = "unknown"
