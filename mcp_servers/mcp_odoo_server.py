"""
MCP Odoo Server
---------------
FastAPI microservice for Odoo integration via JSON-RPC 2.0.

All logging is handled by core/logger.py (universal audit logger).
Log outputs: Logs/audit.jsonl | Logs/audit.md | Logs/audit.log

Endpoints:
    POST /create-invoice           -- Create a customer invoice in Odoo
    POST /create-expense           -- Create an employee expense in Odoo
    GET  /weekly-financial-summary -- Summarise invoices + expenses for the last 7 days
    GET  /health                   -- Liveness / auth check

Error handling (Gold Tier):
    - 3 retry attempts with exponential backoff (1s -> 2s -> 4s)
    - Per-call REQUEST_TIMEOUT + distinct socket/connect timeout handling
    - Auth/logic errors fail-fast (no retry)
    - On final failure: task saved to /Needs_Action as "Retry Required"

Configuration (.env at project root):
    ODOO_URL         -- e.g. http://localhost:8069   (required)
    ODOO_DB          -- database name                (required)
    ODOO_USERNAME    -- login user                   (required)
    ODOO_PASSWORD    -- login password               (required)
    REQUEST_TIMEOUT  -- per-call HTTP timeout secs   (default: 20)

Run (from project root):
    uvicorn mcp_servers.mcp_odoo_server:app --host 0.0.0.0 --port 8001 --reload
    python mcp_servers/mcp_odoo_server.py
"""

from __future__ import annotations

import os
import re
import socket
import sys
import time
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Optional

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Bootstrap: ensure project root is on sys.path for core package import
# ---------------------------------------------------------------------------
_BASE_DIR = Path(__file__).resolve().parent.parent   # project root
if str(_BASE_DIR) not in sys.path:
    sys.path.insert(0, str(_BASE_DIR))

from core.logger import get_logger  # noqa: E402

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
load_dotenv(_BASE_DIR / ".env")

ODOO_URL        = os.getenv("ODOO_URL", "").rstrip("/")
ODOO_DB         = os.getenv("ODOO_DB", "")
ODOO_USERNAME   = os.getenv("ODOO_USERNAME", "")
ODOO_PASSWORD   = os.getenv("ODOO_PASSWORD", "")
REQUEST_TIMEOUT = int(os.getenv("REQUEST_TIMEOUT", "20"))

_REQUIRED = {
    "ODOO_URL": ODOO_URL, "ODOO_DB": ODOO_DB,
    "ODOO_USERNAME": ODOO_USERNAME, "ODOO_PASSWORD": ODOO_PASSWORD,
}
_MISSING = [k for k, v in _REQUIRED.items() if not v]

MAX_RETRIES    = 3
RETRY_BASE_SEC = 1   # exponential: 1s -> 2s -> 4s

# ---------------------------------------------------------------------------
# Logger
# ---------------------------------------------------------------------------
logger = get_logger("mcp_odoo_server")

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
NEEDS_ACTION_DIR = _BASE_DIR / "Needs_Action"


# ---------------------------------------------------------------------------
# Needs_Action fallback writer
# ---------------------------------------------------------------------------

def _ts_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(text: str, max_len: int = 40) -> str:
    slug = text.lower().strip()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"[\s_-]+", "_", slug)
    return slug[:max_len]


def _save_to_needs_action(
    action:   str,
    detail:   str,
    payload:  dict,
    error:    str,
    attempts: int,
) -> Path:
    """
    Write a Retry Required task file to /Needs_Action so the orchestration
    pipeline can re-queue the failed Odoo operation for human review.
    """
    NEEDS_ACTION_DIR.mkdir(parents=True, exist_ok=True)

    ts       = _ts_utc()
    slug     = _slugify(action)
    filename = f"retry_odoo_{slug}.md"
    dest     = NEEDS_ACTION_DIR / filename

    counter = 1
    while dest.exists():
        filename = f"retry_odoo_{slug}_{counter}.md"
        dest     = NEEDS_ACTION_DIR / filename
        counter += 1

    payload_rows = "\n".join(
        f"| `{k}` | {str(v)[:80]} |" for k, v in payload.items()
    )

    content = (
        f"---\n"
        f"source: mcp_odoo_server\n"
        f"status: retry_required\n"
        f"action: {action}\n"
        f"created: {ts}\n"
        f"attempts_made: {attempts}\n"
        f"requires_approval: false\n"
        f"---\n"
        f"\n"
        f"# Retry Required -- Odoo Operation Failure\n"
        f"\n"
        f"The MCP Odoo Server failed to complete **{action}** after "
        f"**{attempts} attempt(s)**. This task has been returned to the "
        f"pipeline for review and re-queuing.\n"
        f"\n"
        f"## Operation Details\n"
        f"\n"
        f"| Field        | Value |\n"
        f"|---|---|\n"
        f"| **Action**   | {action} |\n"
        f"| **Detail**   | {detail} |\n"
        f"| **Failed**   | {ts} |\n"
        f"| **Attempts** | {attempts}/{MAX_RETRIES} |\n"
        f"| **Odoo URL** | {ODOO_URL} |\n"
        f"\n"
        f"## Payload\n"
        f"\n"
        f"| Field | Value |\n"
        f"|---|---|\n"
        f"{payload_rows}\n"
        f"\n"
        f"## Error\n"
        f"\n"
        f"```\n"
        f"{error}\n"
        f"```\n"
        f"\n"
        f"## Actions\n"
        f"\n"
        f"- [ ] Verify Odoo server is reachable at `{ODOO_URL}`\n"
        f"- [ ] Check ODOO_DB / ODOO_USERNAME / ODOO_PASSWORD in `.env`\n"
        f"- [ ] Re-queue by moving this file to `/Approved` once resolved\n"
        f"- [ ] Or execute manually in Odoo and move to `/Done`\n"
    )

    dest.write_text(content, encoding="utf-8")
    return dest


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class OdooRPCError(Exception):
    """Raised when Odoo returns a JSON-RPC error payload."""


class _RetryExhausted(Exception):
    """Raised when all retry attempts are exhausted."""
    def __init__(self, attempts: int, last_error: Exception) -> None:
        self.attempts   = attempts
        self.last_error = last_error
        super().__init__(str(last_error))


# ---------------------------------------------------------------------------
# Odoo JSON-RPC 2.0 client
# ---------------------------------------------------------------------------

class OdooClient:
    """
    Thread-safe Odoo JSON-RPC 2.0 client.
    Retry: up to MAX_RETRIES with exponential backoff.
    Timeouts: REQUEST_TIMEOUT seconds per HTTP call.
    Auth/logic errors fail-fast (OdooRPCError is never retried).
    """

    def __init__(self) -> None:
        self._session:  requests.Session = requests.Session()
        self._uid:      Optional[int]    = None
        self._lock                       = threading.Lock()
        self._call_id                    = 0

    def _next_id(self) -> int:
        self._call_id += 1
        return self._call_id

    def _post(self, path: str, payload: dict) -> Any:
        """
        Raw HTTP POST with retry + exponential backoff.
        Raises OdooRPCError immediately on Odoo logic errors.
        Raises _RetryExhausted if all transient-error attempts fail.
        """
        url      = f"{ODOO_URL}{path}"
        last_exc: Exception = RuntimeError("No attempts made")

        for attempt in range(1, MAX_RETRIES + 1):
            detail_ctx = f"path={path} | attempt={attempt}/{MAX_RETRIES}"
            try:
                resp = self._session.post(
                    url, json=payload, timeout=REQUEST_TIMEOUT
                )
                resp.raise_for_status()
                data = resp.json()

                if "error" in data and data["error"]:
                    err = data["error"]
                    msg = err.get("data", {}).get("message") or err.get("message", str(err))
                    raise OdooRPCError(msg)

                return data.get("result")

            except OdooRPCError:
                raise  # logic errors must not be retried

            except requests.exceptions.Timeout as exc:
                last_exc = exc
                logger.warn(
                    "ODOO_TIMEOUT",
                    detail=f"{detail_ctx} | timeout={REQUEST_TIMEOUT}s",
                    error=str(exc),
                )

            except socket.timeout as exc:
                last_exc = exc
                logger.warn(
                    "ODOO_SOCKET_TIMEOUT",
                    detail=detail_ctx,
                    error=str(exc),
                )

            except requests.exceptions.ConnectionError as exc:
                last_exc = exc
                logger.warn(
                    "ODOO_CONN_ERROR",
                    detail=detail_ctx,
                    error=str(exc),
                )

            except requests.exceptions.HTTPError as exc:
                last_exc = exc
                code = exc.response.status_code if exc.response is not None else 0

                if code in (401, 403):
                    raise OdooRPCError(
                        f"HTTP {code}: Authentication or permission denied at {path}."
                    ) from exc

                logger.warn(
                    "ODOO_HTTP_ERROR",
                    detail=f"{detail_ctx} | http={code}",
                    error=str(exc),
                )

            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                logger.warn(
                    "ODOO_UNEXPECTED",
                    detail=detail_ctx,
                    error=f"{type(exc).__name__}: {exc}",
                )

            if attempt < MAX_RETRIES:
                wait = RETRY_BASE_SEC * (2 ** (attempt - 1))
                logger.warn(
                    "ODOO_RETRY",
                    detail=f"retrying in {wait}s | next={attempt + 1}/{MAX_RETRIES}",
                )
                time.sleep(wait)

        raise _RetryExhausted(attempts=MAX_RETRIES, last_error=last_exc)

    def _authenticate(self) -> int:
        payload = {
            "jsonrpc": "2.0", "method": "call", "id": self._next_id(),
            "params": {
                "db": ODOO_DB, "login": ODOO_USERNAME, "password": ODOO_PASSWORD,
            },
        }
        result = self._post("/web/session/authenticate", payload)
        uid    = (result or {}).get("uid")
        if not uid:
            raise OdooRPCError(
                "Authentication failed — check ODOO_DB / ODOO_USERNAME / ODOO_PASSWORD."
            )
        return uid

    def _call_kw(self, model: str, method: str,
                 args: list, kwargs: dict | None = None) -> Any:
        kwargs = kwargs or {}
        with self._lock:
            if self._uid is None:
                self._uid = self._authenticate()

        payload = {
            "jsonrpc": "2.0", "method": "call", "id": self._next_id(),
            "params": {
                "model": model, "method": method, "args": args, "kwargs": kwargs,
            },
        }
        try:
            return self._post("/web/dataset/call_kw", payload)
        except _RetryExhausted:
            raise
        except OdooRPCError as exc:
            if "Authentication" in str(exc) or "session" in str(exc).lower():
                logger.warn("ODOO_REAUTH", detail="session expired — re-authenticating")
                with self._lock:
                    self._uid = self._authenticate()
                return self._post("/web/dataset/call_kw", payload)
            raise

    # ------------------------------------------------------------------
    # Domain helpers
    # ------------------------------------------------------------------

    def find_partner(self, name: str) -> int:
        results = self._call_kw(
            "res.partner", "search_read",
            [[["name", "ilike", name]]],
            {"fields": ["id", "name"], "limit": 1},
        )
        if not results:
            raise OdooRPCError(f"Partner not found: '{name}'")
        return results[0]["id"]

    def find_employee(self, name: str) -> int:
        results = self._call_kw(
            "hr.employee", "search_read",
            [[["name", "ilike", name]]],
            {"fields": ["id", "name"], "limit": 1},
        )
        if not results:
            raise OdooRPCError(f"Employee not found: '{name}'")
        return results[0]["id"]

    def create_invoice(
        self,
        partner_id:  int,
        description: str,
        amount:      float,
        due_date:    Optional[str],
    ) -> int:
        vals: dict[str, Any] = {
            "move_type":  "out_invoice",
            "partner_id": partner_id,
            "invoice_line_ids": [(0, 0, {
                "name": description, "price_unit": amount, "quantity": 1,
            })],
        }
        if due_date:
            vals["invoice_date_due"] = due_date
        return self._call_kw("account.move", "create", [vals])

    def create_expense(
        self,
        employee_id:  int,
        description:  str,
        amount:       float,
        expense_date: str,
    ) -> int:
        vals: dict[str, Any] = {
            "name": description, "employee_id": employee_id,
            "unit_amount": amount, "quantity": 1, "date": expense_date,
        }
        return self._call_kw("hr.expense", "create", [vals])

    def weekly_financial_summary(self) -> dict:
        since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")

        invoices = self._call_kw(
            "account.move", "search_read",
            [[["move_type", "in", ["out_invoice", "in_invoice"]],
              ["invoice_date", ">=", since]]],
            {"fields": ["name", "move_type", "amount_total", "state",
                        "invoice_date", "partner_id"], "limit": 200},
        ) or []

        expenses = self._call_kw(
            "hr.expense", "search_read",
            [[["date", ">=", since]]],
            {"fields": ["name", "unit_amount", "date", "employee_id", "state"],
             "limit": 200},
        ) or []

        inv_totals: dict[str, float] = {}
        inv_counts: dict[str, int]   = {}
        for inv in invoices:
            s             = inv.get("state", "unknown")
            inv_totals[s] = inv_totals.get(s, 0.0) + (inv.get("amount_total") or 0.0)
            inv_counts[s] = inv_counts.get(s, 0) + 1

        exp_total   = sum((e.get("unit_amount") or 0.0) for e in expenses)
        exp_counts: dict[str, int] = {}
        for exp in expenses:
            s             = exp.get("state", "unknown")
            exp_counts[s] = exp_counts.get(s, 0) + 1

        return {
            "period":   f"{since} -> {datetime.now(timezone.utc).strftime('%Y-%m-%d')}",
            "invoices": {
                "total_records":   len(invoices),
                "by_state":        inv_counts,
                "amount_by_state": {k: round(v, 2) for k, v in inv_totals.items()},
            },
            "expenses": {
                "total_records": len(expenses),
                "total_amount":  round(exp_total, 2),
                "by_state":      exp_counts,
            },
        }


_odoo = OdooClient()


# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(application: FastAPI):
    if _MISSING:
        raise RuntimeError(f"Missing required .env variables: {', '.join(_MISSING)}")
    logger.info("SERVER_START", detail=f"odoo_url={ODOO_URL} | db={ODOO_DB}")
    yield
    logger.info("SERVER_STOP", detail="mcp_odoo_server shutting down")


# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="MCP Odoo Server",
    description=(
        "Gold Tier microservice — Odoo JSON-RPC 2.0 integration with retry logic, "
        "timeout handling, and automatic Needs_Action fallback on failure. "
        "All activity logged via core/logger.py."
    ),
    version="2.1.0",
    lifespan=lifespan,
)


# ---------------------------------------------------------------------------
# Request / Response models
# ---------------------------------------------------------------------------

class InvoiceRequest(BaseModel):
    customer_name: str           = Field(..., description="Odoo partner name (partial match accepted)")
    description:   str           = Field(..., description="Line-item description")
    amount:        float         = Field(..., gt=0, description="Invoice amount (positive)")
    due_date:      Optional[str] = Field(None, description="Due date YYYY-MM-DD (optional)")


class InvoiceResponse(BaseModel):
    status:     str
    message:    str
    invoice_id: Optional[int]
    timestamp:  str
    attempts:   int


class ExpenseRequest(BaseModel):
    employee_name: str           = Field(..., description="Odoo employee name (partial match accepted)")
    description:   str           = Field(..., description="Expense description")
    amount:        float         = Field(..., gt=0, description="Expense amount (positive)")
    expense_date:  Optional[str] = Field(None, description="Expense date YYYY-MM-DD (defaults to today)")


class ExpenseResponse(BaseModel):
    status:     str
    message:    str
    expense_id: Optional[int]
    timestamp:  str
    attempts:   int


# ---------------------------------------------------------------------------
# Shared failure handler
# ---------------------------------------------------------------------------

def _handle_final_failure(
    action:     str,
    detail:     str,
    payload:    dict,
    exc:        _RetryExhausted,
) -> str:
    """Log, save to Needs_Action, and return HTTPException detail string."""
    logger.failed(
        action   = action,
        detail   = detail,
        error    = str(exc.last_error),
        attempts = exc.attempts,
    )

    needs_action_msg = ""
    try:
        dest = _save_to_needs_action(
            action   = action,
            detail   = detail,
            payload  = payload,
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

    return (
        f"{action} failed after {exc.attempts} attempts. "
        f"Last error: {exc.last_error}."
        f"{needs_action_msg}"
    )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.post("/create-invoice", response_model=InvoiceResponse, status_code=200)
def create_invoice(payload: InvoiceRequest) -> InvoiceResponse:
    """
    Create a draft customer invoice in Odoo.
    Retries up to 3 times. On final failure, saves to /Needs_Action.
    """
    ts     = _ts_utc()
    detail = f"customer={payload.customer_name} | amount={payload.amount}"
    logger.attempt("CREATE_INVOICE", detail=detail)

    try:
        partner_id = _odoo.find_partner(payload.customer_name)
        inv_id     = _odoo.create_invoice(
            partner_id  = partner_id,
            description = payload.description,
            amount      = payload.amount,
            due_date    = payload.due_date,
        )
        logger.success("CREATE_INVOICE", detail=f"{detail} | invoice_id={inv_id}")
        return InvoiceResponse(
            status     = "success",
            message    = f"Invoice created (id={inv_id}) for '{payload.customer_name}'.",
            invoice_id = inv_id,
            timestamp  = ts,
            attempts   = 1,
        )

    except OdooRPCError as exc:
        logger.error("CREATE_INVOICE", detail=detail, error=str(exc))
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    except _RetryExhausted as exc:
        msg = _handle_final_failure(
            action  = "CREATE_INVOICE",
            detail  = detail,
            payload = payload.model_dump(),
            exc     = exc,
        )
        raise HTTPException(status_code=503, detail=msg) from exc

    except Exception as exc:  # noqa: BLE001
        logger.error("CREATE_INVOICE", detail=detail, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.post("/create-expense", response_model=ExpenseResponse, status_code=200)
def create_expense(payload: ExpenseRequest) -> ExpenseResponse:
    """
    Create an employee expense record in Odoo.
    Retries up to 3 times. On final failure, saves to /Needs_Action.
    """
    ts           = _ts_utc()
    expense_date = payload.expense_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    detail       = f"employee={payload.employee_name} | amount={payload.amount}"
    logger.attempt("CREATE_EXPENSE", detail=detail)

    try:
        employee_id = _odoo.find_employee(payload.employee_name)
        exp_id      = _odoo.create_expense(
            employee_id  = employee_id,
            description  = payload.description,
            amount       = payload.amount,
            expense_date = expense_date,
        )
        logger.success("CREATE_EXPENSE", detail=f"{detail} | expense_id={exp_id}")
        return ExpenseResponse(
            status     = "success",
            message    = f"Expense created (id={exp_id}) for '{payload.employee_name}'.",
            expense_id = exp_id,
            timestamp  = ts,
            attempts   = 1,
        )

    except OdooRPCError as exc:
        logger.error("CREATE_EXPENSE", detail=detail, error=str(exc))
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    except _RetryExhausted as exc:
        msg = _handle_final_failure(
            action  = "CREATE_EXPENSE",
            detail  = detail,
            payload = payload.model_dump(),
            exc     = exc,
        )
        raise HTTPException(status_code=503, detail=msg) from exc

    except Exception as exc:  # noqa: BLE001
        logger.error("CREATE_EXPENSE", detail=detail, error=str(exc))
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.get("/weekly-financial-summary")
def weekly_financial_summary() -> dict:
    """
    Return a financial summary for the past 7 days.
    Retries up to 3 times. Read-only: no Needs_Action file on failure.
    """
    ts = _ts_utc()
    logger.attempt("WEEKLY_SUMMARY", detail="period=last-7-days")

    try:
        summary = _odoo.weekly_financial_summary()
        logger.success(
            "WEEKLY_SUMMARY",
            detail=f"invoices={summary['invoices']['total_records']} expenses={summary['expenses']['total_records']}",
        )
        return {"status": "success", "timestamp": ts, "summary": summary}

    except OdooRPCError as exc:
        logger.error("WEEKLY_SUMMARY", detail="period=last-7-days", error=str(exc))
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    except _RetryExhausted as exc:
        logger.failed(
            "WEEKLY_SUMMARY",
            detail   = "period=last-7-days",
            error    = str(exc.last_error),
            attempts = exc.attempts,
        )
        raise HTTPException(
            status_code=503,
            detail=(
                f"Weekly summary failed after {exc.attempts} attempts. "
                f"Last error: {exc.last_error}. "
                "Review Logs/audit.log for per-attempt details."
            ),
        ) from exc

    except Exception as exc:  # noqa: BLE001
        logger.error("WEEKLY_SUMMARY", detail="period=last-7-days", error=str(exc))
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.get("/health")
def health() -> dict:
    """Liveness check."""
    logger.info("HEALTH_CHECK", detail=f"odoo={ODOO_URL} | db={ODOO_DB}")
    return {
        "status":          "ok",
        "odoo_url":        ODOO_URL,
        "odoo_db":         ODOO_DB,
        "user":            ODOO_USERNAME,
        "max_retries":     MAX_RETRIES,
        "request_timeout": REQUEST_TIMEOUT,
        "logger":          "core/logger.py",
        "version":         "2.1.0",
    }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "mcp_servers.mcp_odoo_server:app",
        host="0.0.0.0",
        port=8001,
    )
