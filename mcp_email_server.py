"""
MCP Email Server
----------------
FastAPI microservice that sends emails via SMTP.

All logging is handled by core/logger.py (universal audit logger).
Log outputs: Logs/audit.jsonl | Logs/audit.md | Logs/audit.log

Endpoint:
    POST /send-email
    Body: { "to": str, "subject": str, "body": str }

Error handling (Gold Tier):
    - 3 retry attempts with exponential backoff (1s -> 2s -> 4s)
    - Per-attempt and aggregate timeout enforcement
    - Auth failures fail-fast (no retry)
    - On final failure: task saved to /Needs_Action as "Retry Required"

Configuration (.env):
    EMAIL_ADDRESS   -- sender address               (required)
    EMAIL_PASSWORD  -- SMTP password / app-password  (required)
    SMTP_HOST       -- defaults to smtp.gmail.com
    SMTP_PORT       -- defaults to 587  (STARTTLS)
    SMTP_TIMEOUT    -- per-attempt timeout seconds   (default: 15)

Run:
    uvicorn mcp_email_server:app --host 0.0.0.0 --port 8000 --reload
"""

import os
import re
import smtplib
import socket
import sys
import time
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, EmailStr

# ---------------------------------------------------------------------------
# Bootstrap: ensure project root is on sys.path for core package import
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

from core.logger import get_logger  # noqa: E402

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv(_BASE_DIR / ".env")

SMTP_HOST      = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT      = int(os.getenv("SMTP_PORT", "587"))
SMTP_TIMEOUT   = int(os.getenv("SMTP_TIMEOUT", "15"))
EMAIL_ADDRESS  = os.getenv("EMAIL_ADDRESS", "")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD", "")

MAX_RETRIES    = 3
RETRY_BASE_SEC = 1   # exponential: 1s -> 2s -> 4s

if not EMAIL_ADDRESS or not EMAIL_PASSWORD:
    raise RuntimeError(
        "EMAIL_ADDRESS and EMAIL_PASSWORD must be set in .env before starting the server."
    )

# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------
logger = get_logger("mcp_email_server")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="MCP Email Server",
    description=(
        "Gold Tier microservice — sends emails via SMTP with retry logic, "
        "timeout handling, and automatic Needs_Action fallback on failure. "
        "All activity logged via core/logger.py."
    ),
    version="2.1.0",
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------
class EmailRequest(BaseModel):
    to:      EmailStr
    subject: str
    body:    str


class EmailResponse(BaseModel):
    status:    str
    message:   str
    timestamp: str
    attempts:  int


# ---------------------------------------------------------------------------
# Needs_Action fallback writer
# ---------------------------------------------------------------------------

def _slugify(text: str, max_len: int = 40) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug[:max_len]


def _ts_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _save_to_needs_action(
    to:       str,
    subject:  str,
    body:     str,
    error:    str,
    attempts: int,
) -> Path:
    """
    Write a Retry Required task file to /Needs_Action so the orchestration
    pipeline can re-queue the failed email for human review.
    """
    NEEDS_ACTION_DIR.mkdir(parents=True, exist_ok=True)

    ts        = _ts_utc()
    slug      = _slugify(subject or "no_subject")
    filename  = f"retry_email_{slug}.md"
    dest      = NEEDS_ACTION_DIR / filename

    counter = 1
    while dest.exists():
        filename = f"retry_email_{slug}_{counter}.md"
        dest     = NEEDS_ACTION_DIR / filename
        counter += 1

    content = (
        f"---\n"
        f"source: mcp_email_server\n"
        f"status: retry_required\n"
        f"action: send_email\n"
        f"created: {ts}\n"
        f"attempts_made: {attempts}\n"
        f"requires_approval: false\n"
        f"---\n"
        f"\n"
        f"# Retry Required -- Email Send Failure\n"
        f"\n"
        f"The MCP Email Server failed to deliver the following email after "
        f"**{attempts} attempt(s)**. This task has been returned to the pipeline "
        f"for review and re-queuing.\n"
        f"\n"
        f"## Email Details\n"
        f"\n"
        f"| Field       | Value |\n"
        f"|-------------|-------|\n"
        f"| **To**      | {to} |\n"
        f"| **Subject** | {subject} |\n"
        f"| **Failed**  | {ts} |\n"
        f"| **Attempts**| {attempts}/{MAX_RETRIES} |\n"
        f"\n"
        f"## Error\n"
        f"\n"
        f"```\n"
        f"{error}\n"
        f"```\n"
        f"\n"
        f"## Body (original)\n"
        f"\n"
        f"{body}\n"
        f"\n"
        f"## Actions\n"
        f"\n"
        f"- [ ] Verify SMTP credentials in `.env`\n"
        f"- [ ] Check SMTP host reachability\n"
        f"- [ ] Re-queue by moving this file to `/Approved` once fixed\n"
        f"- [ ] Or handle manually and move to `/Done`\n"
    )

    dest.write_text(content, encoding="utf-8")
    return dest


# ---------------------------------------------------------------------------
# SMTP helper with retry + timeout
# ---------------------------------------------------------------------------

class _RetryExhausted(Exception):
    def __init__(self, attempts: int, last_error: Exception) -> None:
        self.attempts   = attempts
        self.last_error = last_error
        super().__init__(str(last_error))


def _send_smtp_with_retry(to: str, subject: str, body: str) -> int:
    """
    Attempt SMTP delivery up to MAX_RETRIES times with exponential backoff.
    Returns the attempt number on success.
    Raises smtplib.SMTPAuthenticationError immediately (no retry).
    Raises _RetryExhausted if all attempts fail.
    """
    last_exc: Exception = RuntimeError("No attempts made")

    for attempt in range(1, MAX_RETRIES + 1):
        detail = f"to={to} | attempt={attempt}/{MAX_RETRIES}"
        try:
            msg            = MIMEMultipart("alternative")
            msg["From"]    = EMAIL_ADDRESS
            msg["To"]      = to
            msg["Subject"] = subject
            msg.attach(MIMEText(body, "plain", "utf-8"))

            with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT) as server:
                server.ehlo()
                server.starttls()
                server.login(EMAIL_ADDRESS, EMAIL_PASSWORD)
                server.sendmail(EMAIL_ADDRESS, [to], msg.as_string())

            return attempt

        except smtplib.SMTPAuthenticationError:
            raise  # fail-fast -- retrying bad credentials is pointless

        except socket.timeout as exc:
            last_exc = exc
            logger.warn(
                "SMTP_TIMEOUT",
                detail=f"{detail} | host={SMTP_HOST}:{SMTP_PORT} | timeout={SMTP_TIMEOUT}s",
                error=str(exc),
            )

        except (smtplib.SMTPException, OSError, ConnectionError) as exc:
            last_exc = exc
            logger.warn(
                "SMTP_ERROR",
                detail=detail,
                error=f"{type(exc).__name__}: {exc}",
            )

        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            logger.warn(
                "SMTP_UNEXPECTED",
                detail=detail,
                error=f"{type(exc).__name__}: {exc}",
            )

        if attempt < MAX_RETRIES:
            wait = RETRY_BASE_SEC * (2 ** (attempt - 1))
            logger.warn("SMTP_RETRY", detail=f"retrying in {wait}s | next={attempt + 1}/{MAX_RETRIES}")
            time.sleep(wait)

    raise _RetryExhausted(attempts=MAX_RETRIES, last_error=last_exc)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get("/")
def root() -> dict:
    """Server index — lists available endpoints."""
    return {
        "server":    "MCP Email Server",
        "version":   "2.1.0",
        "status":    "running",
        "endpoints": {
            "POST /send-email": "Send an email via SMTP",
            "GET  /health":     "Liveness check",
            "GET  /docs":       "Interactive API documentation",
        },
    }


@app.post("/send-email", response_model=EmailResponse, status_code=200)
def send_email(payload: EmailRequest) -> EmailResponse:
    """
    Send an email via SMTP with automatic retry (up to 3 attempts).

    On auth failure   -> 502 immediately (no retry).
    On transient fail -> retry with exponential backoff.
    After 3 failures  -> task saved to /Needs_Action as Retry Required; 503 returned.
    All outcomes logged via core/logger.py.
    """
    ts     = _ts_utc()
    detail = f"to={payload.to} | subject={payload.subject[:60]}"
    logger.attempt("SEND_EMAIL", detail=detail)

    try:
        attempts = _send_smtp_with_retry(
            to      = str(payload.to),
            subject = payload.subject,
            body    = payload.body,
        )
        logger.success("SEND_EMAIL", detail=detail, attempts=attempts)
        return EmailResponse(
            status    = "success",
            message   = f"Email delivered to {payload.to} (attempt {attempts}/{MAX_RETRIES})",
            timestamp = ts,
            attempts  = attempts,
        )

    except smtplib.SMTPAuthenticationError as exc:
        logger.failed(
            "SEND_EMAIL",
            detail  = detail,
            error   = f"AUTH_FAIL: {exc}",
            attempts = 1,
        )
        raise HTTPException(
            status_code=502,
            detail=(
                "SMTP authentication failed — bad credentials. "
                "For Gmail use an App Password. "
                f"Detail: {exc}"
            ),
        ) from exc

    except _RetryExhausted as exc:
        logger.failed(
            "SEND_EMAIL",
            detail   = detail,
            error    = str(exc.last_error),
            attempts = exc.attempts,
        )

        needs_action_msg = ""
        try:
            dest = _save_to_needs_action(
                to       = str(payload.to),
                subject  = payload.subject,
                body     = payload.body,
                error    = str(exc.last_error),
                attempts = exc.attempts,
            )
            logger.warn(
                "NEEDS_ACTION_SAVED",
                detail=f"retry file: Needs_Action/{dest.name}",
            )
            needs_action_msg = f" Task queued for review: Needs_Action/{dest.name}"
        except Exception as save_exc:  # noqa: BLE001
            logger.error(
                "NEEDS_ACTION_WRITE_FAILED",
                detail=detail,
                error=str(save_exc),
            )
            needs_action_msg = " WARNING: Could not write Needs_Action file."

        raise HTTPException(
            status_code=503,
            detail=(
                f"Email delivery failed after {exc.attempts} attempts. "
                f"Last error: {exc.last_error}."
                f"{needs_action_msg}"
            ),
        ) from exc

    except Exception as exc:  # noqa: BLE001
        logger.error("SEND_EMAIL", detail=detail, error=str(exc))
        raise HTTPException(
            status_code=500,
            detail=f"Unexpected server error: {exc}",
        ) from exc


@app.get("/health")
def health() -> dict:
    """Liveness check."""
    logger.info("HEALTH_CHECK", detail=f"smtp={SMTP_HOST}:{SMTP_PORT}")
    return {
        "status":       "ok",
        "smtp_host":    SMTP_HOST,
        "smtp_port":    SMTP_PORT,
        "smtp_timeout": SMTP_TIMEOUT,
        "max_retries":  MAX_RETRIES,
        "sender":       EMAIL_ADDRESS,
        "logger":       "core/logger.py",
        "version":      "2.1.0",
    }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("mcp_email_server:app", host="0.0.0.0", port=8000)
