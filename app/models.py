"""
app/models.py — SQLAlchemy ORM models for posts and platform logs.

Tables:
  posts          — each social media post draft
  platform_logs  — per-platform result of posting (success/fail + URL)
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, Integer, String, Text, JSON
)
from sqlalchemy.orm import relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Post(Base):
    """A post draft that can target multiple platforms."""
    __tablename__ = "posts"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    content         = Column(Text, nullable=False)          # post text
    media_path      = Column(String(500), nullable=True)    # image/video absolute path
    platforms       = Column(JSON, nullable=False)          # ["linkedin", "twitter", ...]
    approved        = Column(Boolean, default=False)
    approved_at     = Column(DateTime, nullable=True)
    created_at      = Column(DateTime, default=_utcnow)

    # One-to-many: each platform gets its own log entry
    platform_logs   = relationship("PlatformLog", back_populates="post", cascade="all, delete-orphan")

    def to_dict(self) -> dict:
        return {
            "id":           self.id,
            "content":      self.content,
            "media_path":   self.media_path,
            "platforms":    self.platforms,
            "approved":     self.approved,
            "approved_at":  self.approved_at.isoformat() if self.approved_at else None,
            "created_at":   self.created_at.isoformat() if self.created_at else None,
            "logs":         [log.to_dict() for log in self.platform_logs],
        }


class PlatformLog(Base):
    """Result of attempting to post on a single platform."""
    __tablename__ = "platform_logs"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    post_id         = Column(Integer, ForeignKey("posts.id"), nullable=False)
    platform        = Column(String(50), nullable=False)    # linkedin | twitter | instagram | facebook
    status          = Column(String(20), nullable=False)    # success | failed | pending
    post_url        = Column(String(1000), nullable=True)   # live URL on success
    error_message   = Column(Text, nullable=True)
    screenshot_path = Column(String(500), nullable=True)    # path to error screenshot
    started_at      = Column(DateTime, default=_utcnow)
    completed_at    = Column(DateTime, nullable=True)

    post = relationship("Post", back_populates="platform_logs")

    def to_dict(self) -> dict:
        return {
            "id":             self.id,
            "post_id":        self.post_id,
            "platform":       self.platform,
            "status":         self.status,
            "post_url":       self.post_url,
            "error_message":  self.error_message,
            "screenshot_path": self.screenshot_path,
            "started_at":     self.started_at.isoformat() if self.started_at else None,
            "completed_at":   self.completed_at.isoformat() if self.completed_at else None,
        }
