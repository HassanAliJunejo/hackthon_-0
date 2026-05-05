"""
twitter_logger.py
-----------------
Centralized logging and status tracking for Twitter/X posting operations.

Provides:
  - Real-time status tracking (PENDING -> POSTING -> SUCCESS/FAILED)
  - Detailed response capture (Tweet ID, URL, timestamps, error codes)
  - Specific error categorization (Auth, Rate Limit, Duplicate, Network, etc.)
  - JSON-based status database for easy frontend consumption
  - Thread-safe operations for concurrent posting

Status Database Location:
  Logs/twitter_status.json

Usage:
    from twitter_logger import TwitterStatusTracker
    
    tracker = TwitterStatusTracker()
    
    # Before posting
    status_id = tracker.create_status(
        post_file="POST_twitter_campaign_2026-04-07.md",
        content="Hello world #AI",
        platform="twitter",
        source="dashboard"  # or "orchestrator", "api"
    )
    
    # During posting (optional progress update)
    tracker.update_status(status_id, "posting", step="opening_composer")
    
    # On success
    tracker.mark_success(
        status_id,
        tweet_id="1234567890",
        tweet_url="https://x.com/user/status/1234567890",
        response_data={"id": "1234567890", "text": "Hello world #AI"}
    )
    
    # On failure
    tracker.mark_failure(
        status_id,
        error_code="RATE_LIMIT",
        error_message="Rate limit exceeded. Try again in 15 minutes.",
        error_details={"rate_limit_reset": "2026-04-07T19:00:00Z"},
        step_failed="click_post"
    )
"""

import json
import threading
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class PostStatus(str, Enum):
    """Status enum for Twitter post lifecycle."""
    PENDING = "pending"
    POSTING = "posting"
    SUCCESS = "success"
    FAILED = "failed"
    RETRYING = "retrying"


class TwitterErrorCode(str, Enum):
    """Categorized Twitter API error codes."""
    # Authentication errors
    AUTH_FAILED = "AUTH_FAILED"
    AUTH_EXPIRED = "AUTH_EXPIRED"
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    
    # Rate limiting
    RATE_LIMIT = "RATE_LIMIT"
    RATE_LIMIT_DAILY = "RATE_LIMIT_DAILY"
    
    # Content errors
    DUPLICATE_TWEET = "DUPLICATE_TWEET"
    TWEET_TOO_LONG = "TWEET_TOO_LONG"
    INVALID_CONTENT = "INVALID_CONTENT"
    FORBIDDEN_WORDS = "FORBIDDEN_WORDS"
    
    # API errors
    API_ERROR = "API_ERROR"
    API_TIMEOUT = "API_TIMEOUT"
    API_UNAVAILABLE = "API_UNAVAILABLE"
    
    # Browser automation errors (for Playwright path)
    SELECTOR_NOT_FOUND = "SELECTOR_NOT_FOUND"
    PAGE_NAVIGATION_FAILED = "PAGE_NAVIGATION_FAILED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    ELEMENT_NOT_INTERACTABLE = "ELEMENT_NOT_INTERACTABLE"
    
    # Network errors
    NETWORK_ERROR = "NETWORK_ERROR"
    CONNECTION_TIMEOUT = "CONNECTION_TIMEOUT"
    
    # Generic
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


# Mapping of common Twitter API error codes to our categories
TWITTER_API_ERROR_MAP = {
    32: TwitterErrorCode.AUTH_FAILED,           # Could not authenticate
    89: TwitterErrorCode.AUTH_EXPIRED,          # Invalid or expired token
    99: TwitterErrorCode.INVALID_CREDENTIALS,   # Unable to verify credentials
    185: TwitterErrorCode.RATE_LIMIT,           # User is over daily status update limit
    186: TwitterErrorCode.TWEET_TOO_LONG,       # Status is over 280 characters
    187: TwitterErrorCode.DUPLICATE_TWEET,      # Status is a duplicate
    226: TwitterErrorCode.FORBIDDEN_WORDS,      # This request looks like it might be spam
    231: TwitterErrorCode.AUTH_FAILED,          # User has been logged out
    326: TwitterErrorCode.RATE_LIMIT,           # Rate limit exceeded
    327: TwitterErrorCode.RATE_LIMIT,           # Rate limit exceeded
    135: TwitterErrorCode.API_ERROR,            # Could not authenticate (generic)
    420: TwitterErrorCode.RATE_LIMIT_DAILY,     # Enhance your calm (v1.1)
}


# ---------------------------------------------------------------------------
# Status Tracker
# ---------------------------------------------------------------------------

class TwitterStatusTracker:
    """Thread-safe Twitter post status tracker with JSON backend."""
    
    def __init__(self, db_path: Optional[Path] = None):
        if db_path is None:
            # Default: Logs/twitter_status.json
            self.db_path = Path(__file__).parent / "Logs" / "twitter_status.json"
        else:
            self.db_path = db_path
        
        self._lock = threading.Lock()
        self._ensure_db_exists()
    
    def _ensure_db_exists(self) -> None:
        """Create the database file if it doesn't exist."""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.db_path.exists():
            self._write_db({"statuses": [], "metadata": {"version": "1.0", "created": self._now()}})
    
    def _read_db(self) -> dict:
        """Read the entire database (thread-safe)."""
        with self._lock:
            try:
                return json.loads(self.db_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, FileNotFoundError):
                return {"statuses": [], "metadata": {"version": "1.0", "created": self._now()}}
    
    def _write_db(self, data: dict) -> None:
        """Write the entire database (thread-safe)."""
        with self._lock:
            self.db_path.write_text(
                json.dumps(data, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )
    
    @staticmethod
    def _now() -> str:
        """Return current UTC timestamp in ISO format."""
        return datetime.now(timezone.utc).isoformat()
    
    def _generate_id(self) -> str:
        """Generate a unique status ID."""
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
        return f"tw_{ts}"
    
    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------
    
    def create_status(
        self,
        post_file: str,
        content: str,
        platform: str = "twitter",
        source: str = "unknown",
        metadata: Optional[dict] = None,
    ) -> str:
        """
        Create a new status entry (before posting begins).
        
        Args:
            post_file: Name of the post file (e.g., "POST_twitter_campaign.md")
            content: The tweet content
            platform: Platform name (twitter, x, etc.)
            source: Source of the post (dashboard, orchestrator, api, manual)
            metadata: Additional metadata
        
        Returns:
            status_id: Unique ID for this status entry
        """
        db = self._read_db()
        status_id = self._generate_id()
        
        status_entry = {
            "id": status_id,
            "status": PostStatus.PENDING.value,
            "post_file": post_file,
            "content": content,
            "platform": platform,
            "source": source,
            "created_at": self._now(),
            "updated_at": self._now(),
            "tweet_id": None,
            "tweet_url": None,
            "error_code": None,
            "error_message": None,
            "error_details": None,
            "step_failed": None,
            "attempts": 0,
            "max_attempts": 3,
            "response_data": None,
            "metadata": metadata or {},
        }
        
        db["statuses"].append(status_entry)
        self._write_db(db)
        
        return status_id
    
    def update_status(
        self,
        status_id: str,
        new_status: str,
        step: Optional[str] = None,
        attempts: Optional[int] = None,
    ) -> bool:
        """
        Update status (e.g., PENDING -> POSTING -> RETRYING).
        
        Args:
            status_id: The status ID to update
            new_status: New status value
            step: Current step in posting process (optional)
            attempts: Number of attempts made (optional)
        
        Returns:
            success: True if updated, False if not found
        """
        db = self._read_db()
        
        for entry in db["statuses"]:
            if entry["id"] == status_id:
                entry["status"] = new_status
                entry["updated_at"] = self._now()
                if step:
                    entry["metadata"]["current_step"] = step
                if attempts is not None:
                    entry["attempts"] = attempts
                self._write_db(db)
                return True
        
        return False
    
    def mark_success(
        self,
        status_id: str,
        tweet_id: str,
        tweet_url: str,
        response_data: Optional[dict] = None,
    ) -> bool:
        """
        Mark a post as successful with response details.
        
        Args:
            status_id: The status ID to update
            tweet_id: Twitter's tweet ID
            tweet_url: Full URL to the tweet
            response_data: Full API response data (optional)
        
        Returns:
            success: True if updated, False if not found
        """
        db = self._read_db()
        
        for entry in db["statuses"]:
            if entry["id"] == status_id:
                entry["status"] = PostStatus.SUCCESS.value
                entry["tweet_id"] = tweet_id
                entry["tweet_url"] = tweet_url
                entry["response_data"] = response_data
                entry["updated_at"] = self._now()
                entry["completed_at"] = self._now()
                self._write_db(db)
                return True
        
        return False
    
    def mark_failure(
        self,
        status_id: str,
        error_code: str,
        error_message: str,
        error_details: Optional[dict] = None,
        step_failed: Optional[str] = None,
    ) -> bool:
        """
        Mark a post as failed with detailed error information.
        
        Args:
            status_id: The status ID to update
            error_code: Categorized error code (see TwitterErrorCode)
            error_message: Human-readable error message
            error_details: Additional error details (optional)
            step_failed: Which step failed (optional)
        
        Returns:
            success: True if updated, False if not found
        """
        db = self._read_db()
        
        for entry in db["statuses"]:
            if entry["id"] == status_id:
                entry["status"] = PostStatus.FAILED.value
                entry["error_code"] = error_code
                entry["error_message"] = error_message
                entry["error_details"] = error_details
                entry["step_failed"] = step_failed
                entry["updated_at"] = self._now()
                entry["failed_at"] = self._now()
                self._write_db(db)
                return True
        
        return False
    
    def get_status(self, status_id: str) -> Optional[dict]:
        """Get a single status entry by ID."""
        db = self._read_db()
        for entry in db["statuses"]:
            if entry["id"] == status_id:
                return entry
        return None
    
    def get_recent_statuses(
        self,
        limit: int = 50,
        status_filter: Optional[str] = None,
    ) -> list[dict]:
        """
        Get recent status entries, optionally filtered by status.
        
        Args:
            limit: Maximum number of entries to return
            status_filter: Filter by status (e.g., "success", "failed")
        
        Returns:
            List of status entries, newest first
        """
        db = self._read_db()
        statuses = db["statuses"]
        
        if status_filter:
            statuses = [s for s in statuses if s["status"] == status_filter]
        
        # Sort by created_at descending (newest first)
        statuses.sort(key=lambda x: x["created_at"], reverse=True)
        
        return statuses[:limit]
    
    def get_status_summary(self) -> dict:
        """Get a summary of all statuses (for dashboard overview)."""
        db = self._read_db()
        statuses = db["statuses"]
        
        summary = {
            "total": len(statuses),
            "pending": 0,
            "posting": 0,
            "success": 0,
            "failed": 0,
            "retrying": 0,
            "recent_success": [],
            "recent_failed": [],
        }
        
        for s in statuses:
            status = s["status"]
            if status in summary:
                summary[status] += 1
        
        # Get 5 most recent success/failed
        sorted_statuses = sorted(statuses, key=lambda x: x["created_at"], reverse=True)
        summary["recent_success"] = [
            s for s in sorted_statuses if s["status"] == "success"
        ][:5]
        summary["recent_failed"] = [
            s for s in sorted_statuses if s["status"] == "failed"
        ][:5]
        
        return summary
    
    def classify_tweepy_error(self, exception: Exception) -> tuple[str, str, dict]:
        """
        Classify a Tweepy exception into our error code system.
        
        Args:
            exception: The caught exception from Tweepy
        
        Returns:
            (error_code, error_message, error_details)
        """
        error_details = {}
        error_message = str(exception)
        
        # Try to extract Twitter API error code from exception
        api_code = None
        if hasattr(exception, 'api_code'):
            api_code = exception.api_code
        elif hasattr(exception, 'response') and exception.response is not None:
            api_code = exception.response.status_code
        
        if api_code and api_code in TWITTER_API_ERROR_MAP:
            error_code = TWITTER_API_ERROR_MAP[api_code].value
            error_details["api_code"] = api_code
        else:
            # Try to parse from error message
            msg_lower = error_message.lower()
            if "authentication" in msg_lower or "auth" in msg_lower:
                error_code = TwitterErrorCode.AUTH_FAILED.value
            elif "rate limit" in msg_lower or "rate-limit" in msg_lower:
                error_code = TwitterErrorCode.RATE_LIMIT.value
            elif "duplicate" in msg_lower:
                error_code = TwitterErrorCode.DUPLICATE_TWEET.value
            elif "over 280" in msg_lower or "too long" in msg_lower:
                error_code = TwitterErrorCode.TWEET_TOO_LONG.value
            elif "timeout" in msg_lower:
                error_code = TwitterErrorCode.API_TIMEOUT.value
            else:
                error_code = TwitterErrorCode.UNKNOWN_ERROR.value
        
        return error_code, error_message, error_details
    
    def classify_playwright_error(self, step: str, exception: Exception) -> tuple[str, str, dict]:
        """
        Classify a Playwright browser automation exception.
        
        Args:
            step: The step that failed (e.g., "open_composer", "click_post")
            exception: The caught exception from Playwright
        
        Returns:
            (error_code, error_message, error_details)
        """
        error_message = str(exception)
        error_details = {"step": step}
        msg_lower = error_message.lower()
        
        # Classify based on error message content
        if "selector" in msg_lower or "not found" in msg_lower:
            error_code = TwitterErrorCode.SELECTOR_NOT_FOUND.value
        elif "navigation" in msg_lower or "timeout" in msg_lower:
            error_code = TwitterErrorCode.PAGE_NAVIGATION_FAILED.value
        elif "session" in msg_lower or "logged out" in msg_lower:
            error_code = TwitterErrorCode.SESSION_EXPIRED.value
        elif "interact" in msg_lower or "click" in msg_lower:
            error_code = TwitterErrorCode.ELEMENT_NOT_INTERACTABLE.value
        elif "network" in msg_lower or "connection" in msg_lower:
            error_code = TwitterErrorCode.NETWORK_ERROR.value
        else:
            error_code = TwitterErrorCode.UNKNOWN_ERROR.value
        
        return error_code, error_message, error_details


# ---------------------------------------------------------------------------
# Module-level convenience functions
# ---------------------------------------------------------------------------

# Global tracker instance (singleton pattern)
_tracker_instance: Optional[TwitterStatusTracker] = None
_tracker_lock = threading.Lock()


def get_tracker() -> TwitterStatusTracker:
    """Get or create the global tracker instance."""
    global _tracker_instance
    if _tracker_instance is None:
        with _tracker_lock:
            if _tracker_instance is None:
                _tracker_instance = TwitterStatusTracker()
    return _tracker_instance


def create_status(post_file: str, content: str, platform: str = "twitter", **kwargs) -> str:
    """Create a new status entry (convenience function)."""
    return get_tracker().create_status(post_file, content, platform, **kwargs)


def update_status(status_id: str, new_status: str, **kwargs) -> bool:
    """Update status (convenience function)."""
    return get_tracker().update_status(status_id, new_status, **kwargs)


def mark_success(status_id: str, tweet_id: str, tweet_url: str, **kwargs) -> bool:
    """Mark success (convenience function)."""
    return get_tracker().mark_success(status_id, tweet_id, tweet_url, **kwargs)


def mark_failure(status_id: str, error_code: str, error_message: str, **kwargs) -> bool:
    """Mark failure (convenience function)."""
    return get_tracker().mark_failure(status_id, error_code, error_message, **kwargs)


def get_recent_statuses(**kwargs) -> list[dict]:
    """Get recent statuses (convenience function)."""
    return get_tracker().get_recent_statuses(**kwargs)


def get_status_summary() -> dict:
    """Get status summary (convenience function)."""
    return get_tracker().get_status_summary()
