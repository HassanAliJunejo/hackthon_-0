# Personal AI Employee — System Architecture
**Classification:** Internal Technical Reference
**Tier:** Gold
**Last Updated:** 2026-03-06
**Version:** 2.1.0

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Folder Structure](#2-folder-structure)
3. [Data Flow Diagram](#3-data-flow-diagram)
4. [MCP Server Architecture](#4-mcp-server-architecture)
5. [Error Handling Strategy](#5-error-handling-strategy)
6. [Security Design](#6-security-design)
7. [Lessons Learned](#7-lessons-learned)
8. [Future Improvements](#8-future-improvements)

---

## 1. System Overview

The **Personal AI Employee** is an autonomous, file-driven agent system designed to monitor
external inputs, reason over them, and execute business and personal workflows — all under
mandatory human oversight before any consequential action is taken.

The system operates across three runtime layers:

```
┌─────────────────────────────────────────────────────────┐
│  LAYER 1 — WATCHERS  (passive, read-only observers)     │
│  filesystem_watcher.py  |  gmail_watcher.py             │
└───────────────────────────────┬─────────────────────────┘
                                │ writes .md files
┌───────────────────────────────▼─────────────────────────┐
│  LAYER 2 — PIPELINE  (reason → approve → execute)       │
│  reasoning_loop  →  Pending_Approval  →  approval_workflow│
│  Orchestrator (2-min cycle)  |  Ralph Loop (drain mode)  │
└───────────────────────────────┬─────────────────────────┘
                                │ calls
┌───────────────────────────────▼─────────────────────────┐
│  LAYER 3 — MCP SERVICES  (stateful external integrations)│
│  mcp_email_server (8000)  |  mcp_odoo_server (8001)      │
└─────────────────────────────────────────────────────────┘
```

### Design Principles

| Principle | Implementation |
|---|---|
| **Human-in-the-loop** | Every external action requires a file moved to `/Approved` by a human |
| **Append-only audit trail** | `Logs/audit.jsonl`, `Logs/audit.md`, `Logs/audit.log` — never overwritten |
| **Filesystem as message bus** | All inter-component communication is via `.md` files in known directories |
| **Graceful degradation** | MCP servers fall back to `/Needs_Action` on failure; watchers never block |
| **Dual-mode generation** | Claude API when key is set; template engine as zero-dependency fallback |

---

## 2. Folder Structure

```
hackthon-0/                          ← Project root
│
├── .env                             ← All secrets (never committed)
├── ARCHITECTURE.md                  ← This document
├── Company_Handbook.md              ← Business rules and operating guidelines
├── Dashboard.md                     ← Live task counts, updated each cycle
│
├── orchestrator.py                  ← 2-minute continuous pipeline loop
├── ralph_loop.py                    ← Drain-mode autonomous loop (run-to-completion)
├── filesystem_watcher.py            ← Watchdog observer on /Inbox
├── gmail_watcher.py                 ← Gmail OAuth2 poller (every 2 min)
│
├── core/                            ← Shared infrastructure
│   ├── __init__.py
│   └── logger.py                   ← Universal audit logger (NDJSON + MD + plain)
│
├── skills/                          ← Modular agent skills
│   ├── reasoning_loop.py           ← Heuristic analyser → PLAN_*.md
│   ├── approval_workflow.py        ← Executes human-approved plans
│   ├── process_needs_action.py     ← Batch processor → Plans/
│   ├── update_dashboard.py         ← Refreshes Dashboard.md counts
│   ├── linkedin_post_generator.py  ← LinkedIn draft generator
│   ├── social_media_publisher.py   ← Facebook/Instagram draft generator
│   ├── x_publisher.py             ← X/Twitter draft + Tweepy poster
│   └── weekly_ceo_briefing.py     ← Monday CEO briefing → Reports/
│
├── mcp_servers/                     ← MCP microservices
│   ├── __init__.py
│   └── mcp_odoo_server.py          ← FastAPI, port 8001, Odoo JSON-RPC 2.0
│
├── mcp_email_server.py              ← FastAPI, port 8000, SMTP gateway
│
├── scripts/
│   └── authorize_google.py         ← One-time OAuth2 setup for Gmail/Calendar
│
├── Inbox/                           ← Drop zone; filesystem_watcher monitors here
├── Needs_Action/                    ← Incoming work items (email_*.md, retry_*.md)
├── Plans/                           ← Plans produced by reasoning_loop (low-risk)
├── Pending_Approval/                ← Plans awaiting human review (high/medium risk)
├── Approved/                        ← Human-approved plans ready for execution
├── Done/                            ← Completed items (plans + sources)
│
├── Logs/                            ← All logs (append-only)
│   ├── audit.jsonl                 ← NDJSON structured audit trail (all servers)
│   ├── audit.md                    ← Markdown audit table (human-readable)
│   ├── audit.log                   ← Plain text audit log
│   ├── gmail_watcher.log
│   ├── gmail_seen.json             ← Dedup state for Gmail watcher
│   ├── orchestrator.log
│   ├── reasoning_loop.log
│   ├── approval_workflow.log
│   ├── social_log.md               ← X/Twitter activity log
│   └── weekly_ceo_briefing.log
│
└── Reports/                         ← Generated outputs
    ├── CEO_Weekly_Briefing.md      ← Latest CEO briefing (overwritten weekly)
    ├── CEO_Weekly_Briefing_YYYY-WNN.md  ← Dated archive
    ├── x_analytics_YYYY-WNN.md    ← Weekly X/Twitter analytics
    └── social_summary.md           ← Facebook/Instagram post history
```

---

## 3. Data Flow Diagram

### 3.1 Primary Ingestion Flow

```
External World
      │
      ├── Gmail API ──────────────────► gmail_watcher.py
      │                                        │
      ├── File Drop (Inbox/) ─────────► filesystem_watcher.py
      │                                        │
      │                              writes email_*.md / meta_*.md
      │                                        │
      │                                        ▼
      │                                  Needs_Action/
      │                                        │
      │                              reasoning_loop.skill
      │                                        │
      │                         ┌──────────────┴──────────────┐
      │                         │                             │
      │                    LOW RISK                      MED/HIGH RISK
      │                         │                             │
      │                    Plans/ + Done/            Pending_Approval/
      │                                                       │
      │                                          ← HUMAN REVIEWS & MOVES →
      │                                                       │
      │                                                  Approved/
      │                                                       │
      │                                         approval_workflow.skill
      │                                                       │
      │                                      ┌────────────────┴───────────────┐
      │                                      │                                │
      │                               email action                    other actions
      │                                      │                                │
      │                          POST /send-email                   logged as manual
      │                         mcp_email_server                             │
      │                                      │                                │
      │                                    Done/                           Done/
```

### 3.2 Orchestration Loop (orchestrator.py — every 120s)

```
  ┌─────────────────────────────────────────┐
  │              CYCLE START                │
  └──────────────┬──────────────────────────┘
                 │
       ┌─────────▼──────────┐
       │  reasoning_loop    │  scan Needs_Action/ → write PLAN_*.md
       └─────────┬──────────┘
                 │
       ┌─────────▼──────────┐
       │ approval_workflow  │  scan Approved/ → execute via MCP servers
       └─────────┬──────────┘
                 │
       ┌─────────▼──────────┐
       │  update_dashboard  │  recount dirs → refresh Dashboard.md
       └─────────┬──────────┘
                 │
            sleep 120s
                 │
  ┌─────────────►└──────────────────────────┐
```

### 3.3 Ralph Loop (ralph_loop.py — drain mode)

```
  START
    │
    ▼
  ┌──────┐   is_quiescent?  ─── YES ──► STOP (clean)
  │ SCAN │
  └──┬───┘
     │ NO
     ▼
  ┌────────┐
  │ REASON │  reasoning_loop.run()  →  Plans / Pending_Approval
  └──┬─────┘
     │
     ▼
  ┌────────────┐
  │ DEPENDENCY │  check depends_on: frontmatter in Approved/
  └──┬─────────┘
     │
     ▼
  ┌─────────┐
  │ EXECUTE │  approval_workflow.run() on unblocked plans
  └──┬──────┘
     │
     ▼
  ┌───────┐   errors >= 10?  ─── YES ──► STOP (error threshold)
  │ ERROR │
  └──┬────┘
     │ NO
     ▼
  ┌────────────┐   max_iter reached?  ──► STOP (safety cap)
  │ RE-EVALUATE│   idle >= threshold?  ──► STOP (awaiting human)
  └──┬─────────┘
     │ CONTINUE
     └──────────────► SCAN (next iteration)
```

### 3.4 MCP Server Request Flow

```
  Caller (approval_workflow / skill)
         │
         │  HTTP POST
         ▼
  ┌─────────────────────────────────────┐
  │         FastAPI endpoint            │
  │                                     │
  │  core/logger.log(ATTEMPT)           │
  │         │                           │
  │         ▼                           │
  │  ┌─────────────────────────────┐    │
  │  │  Attempt 1  (timeout=N s)   │    │
  │  │  Attempt 2  (wait 1s)       │    │
  │  │  Attempt 3  (wait 2s)       │    │
  │  └──────────┬──────────────────┘    │
  │             │                       │
  │      ┌──────┴───────┐               │
  │    SUCCESS        FAILED            │
  │      │               │              │
  │  logger.success   logger.failed     │
  │      │               │              │
  │   200 OK        _save_to_needs_action()
  │               Needs_Action/retry_*.md
  │                    503 returned     │
  └─────────────────────────────────────┘
```

---

## 4. MCP Server Architecture

The system implements two Model Context Protocol servers as standalone FastAPI
microservices. They are stateless HTTP services backed by external systems (SMTP, Odoo).

### 4.1 mcp_email_server.py — Port 8000

```
  POST /send-email
  ┌──────────────────────────────────────────────────┐
  │  EmailRequest { to, subject, body }              │
  │                                                  │
  │  _send_smtp_with_retry()                         │
  │    └─ smtplib.SMTP(SMTP_HOST, SMTP_PORT,         │
  │                    timeout=SMTP_TIMEOUT)          │
  │       └─ STARTTLS → login → sendmail             │
  │                                                  │
  │  Auth failures  ──► 502 immediately (no retry)   │
  │  Timeout/network ──► retry x3 (1s, 2s, 4s)      │
  │  All retries fail ──► Needs_Action/ + 503        │
  └──────────────────────────────────────────────────┘

  GET  /health     liveness check
  GET  /           server index + endpoint listing
```

| Config Var | Default | Description |
|---|---|---|
| `EMAIL_ADDRESS` | — | Sender address (required) |
| `EMAIL_PASSWORD` | — | App password (required) |
| `SMTP_HOST` | `smtp.gmail.com` | SMTP server |
| `SMTP_PORT` | `587` | STARTTLS port |
| `SMTP_TIMEOUT` | `15` | Per-attempt timeout (seconds) |

### 4.2 mcp_odoo_server.py — Port 8001

```
  POST /create-invoice
  POST /create-expense
  GET  /weekly-financial-summary
  GET  /health
  ┌──────────────────────────────────────────────────┐
  │  OdooClient (singleton, thread-safe)             │
  │    └─ requests.Session  (connection reuse)       │
  │    └─ RLock             (thread safety)          │
  │    └─ uid cache         (session reuse)          │
  │                                                  │
  │  _post(path, payload)                            │
  │    └─ JSON-RPC 2.0 over HTTP                     │
  │    └─ retry x3 (1s, 2s, 4s) on transient errors │
  │    └─ REQUEST_TIMEOUT per call                   │
  │    └─ auto re-auth on session expiry             │
  │                                                  │
  │  Auth/logic errors ──► OdooRPCError (422, no retry)
  │  Timeout/network ───► retry x3                  │
  │  All retries fail ──► Needs_Action/ + 503        │
  │  Read ops (summary) ──► no Needs_Action on fail  │
  └──────────────────────────────────────────────────┘
```

| Config Var | Default | Description |
|---|---|---|
| `ODOO_URL` | — | Odoo base URL (required) |
| `ODOO_DB` | — | Database name (required) |
| `ODOO_USERNAME` | — | Login user (required) |
| `ODOO_PASSWORD` | — | Login password (required) |
| `REQUEST_TIMEOUT` | `20` | Per-call HTTP timeout (seconds) |

### 4.3 Universal Logger (core/logger.py)

Both servers share a single logging module. All writes are atomic (RLock-protected)
and fault-tolerant (failures go to stderr, never crash the caller).

```
  get_logger("source_skill")
         │
         ▼
  BoundLogger.log(action, status, detail, error)
         │
         ├──► Logs/audit.jsonl   (NDJSON — one object per line)
         ├──► Logs/audit.md      (Markdown table row)
         └──► Logs/audit.log     (plain timestamped line)
```

**Log schema (per entry):**

| Field | Type | Example |
|---|---|---|
| `timestamp` | ISO 8601 UTC | `2026-03-06T09:15:00Z` |
| `action` | string (max 40) | `SEND_EMAIL` |
| `status` | enum | `SUCCESS` / `FAILED` / `ATTEMPT` / `WARN` / `ERROR` / `SKIP` / `INFO` |
| `source_skill` | string (max 30) | `mcp_email_server` |
| `detail` | string (max 100) | `to=user@example.com \| attempt=2/3` |
| `error` | string (max 120) | `Connection refused` |

---

## 5. Error Handling Strategy

The system uses a four-layer error model. Each layer handles what it can and
escalates what it cannot.

### Layer 1 — Retry (transient failures)

All MCP server calls retry up to **3 times** with exponential backoff:

```
Attempt 1  ──► fail ──► wait 1s
Attempt 2  ──► fail ──► wait 2s
Attempt 3  ──► fail ──► escalate to Layer 2
```

**Retry criteria:** network errors, timeouts, HTTP 5xx.
**No-retry criteria:** auth failures (401/403), Odoo RPC logic errors — these
will not resolve on retry and must be fixed by a human.

### Layer 2 — Needs_Action Fallback (unrecoverable at runtime)

When all retries are exhausted, the server writes a structured `retry_*.md`
file to `/Needs_Action` containing:

- Original payload (all fields)
- Error message from last attempt
- Attempt count
- Checklist of remediation steps
- Frontmatter: `status: retry_required`, `requires_approval: false`

The orchestration pipeline picks this file up on the next cycle, routes it
through `reasoning_loop`, and surfaces it for human review.

### Layer 3 — Human-in-the-Loop (approval gate)

No external action executes without a human moving a plan file from
`/Pending_Approval` to `/Approved`. This is an architectural constraint,
not just a policy. The approval_workflow skill only reads `/Approved`;
it has no mechanism to auto-approve.

### Layer 4 — Loop Safety (ralph_loop.py)

The autonomous loop has three independent stop conditions to prevent runaway execution:

| Condition | Default | Behaviour |
|---|---|---|
| Max iterations | 50 | Hard stop with report |
| Idle threshold | 3 consecutive idle cycles | Stop and report pending approvals |
| Error threshold | 10 cumulative errors | Hard abort |

### Error Classification

| Error Type | Handler | Logged | Needs_Action |
|---|---|---|---|
| SMTP timeout | Retry x3 | WARN per attempt | Yes, on final fail |
| SMTP auth failure | Fail-fast | FAILED | Yes |
| Odoo timeout | Retry x3 | WARN per attempt | Yes, on final fail |
| Odoo RPC logic error | Fail-fast | ERROR | Yes |
| Odoo session expiry | Re-auth once, then retry | WARN | Only if re-auth also fails |
| Skill import error | Logged, loop continues | ERROR | No |
| Logger write failure | stderr fallback | N/A | No |

---

## 6. Security Design

### 6.1 Credential Management

All secrets are stored in `.env` at the project root and loaded via `python-dotenv`.
The file is never committed to version control.

```
.env  ──► load_dotenv()  ──► os.getenv()  ──► module constants
```

**Credentials in use:**

| Credential | Purpose | Env Var |
|---|---|---|
| Gmail OAuth2 token | Read-only Gmail access | `token.json` (file) |
| Gmail App Password | SMTP sending | `EMAIL_PASSWORD` |
| Odoo credentials | ERP access | `ODOO_URL/DB/USERNAME/PASSWORD` |
| Anthropic API key | LLM generation | `ANTHROPIC_API_KEY` |
| X/Twitter OAuth | Tweet posting | `X_API_KEY/SECRET/TOKEN/SECRET` |
| Facebook Graph token | FB/IG posting | `FB_PAGE_ACCESS_TOKEN` |

### 6.2 Approval Gate (primary security control)

The approval gate is the most important security control in the system.
The filesystem convention enforces it:

```
Pending_Approval/  ──► (human physically moves file) ──► Approved/
                                │
                          approval_workflow reads ONLY from Approved/
                          It has no read access to Pending_Approval/
```

A file cannot be auto-approved. There is no code path that moves a file
from `Pending_Approval/` to `Approved/` programmatically.

### 6.3 Read-Only Watchers

Both watchers enforce a strict read-only contract with external systems:

- `gmail_watcher.py` uses `gmail.readonly` scope. It cannot send, delete,
  mark as read, or modify any Gmail resource.
- `filesystem_watcher.py` copies files from `/Inbox` to `/Needs_Action`.
  It never deletes, modifies, or moves the originals.

### 6.4 Scope Minimisation

| Component | Access |
|---|---|
| Gmail watcher | Read-only inbox metadata (headers + snippet only, no body) |
| Filesystem watcher | Read `/Inbox`, write `/Needs_Action` only |
| MCP Email server | Send email via SMTP only; no read access to mailbox |
| MCP Odoo server | Create invoices/expenses; read financial data |
| Social skills | Generate drafts only; post only after approval |

### 6.5 Input Handling

- All content written to `/Needs_Action` is sanitised before plan generation
  (newlines stripped from log fields, cell lengths capped in markdown tables)
- No user-controlled content is ever interpolated into shell commands
- No `eval()`, `exec()`, or dynamic imports from untrusted paths

### 6.6 Transport Security

- SMTP uses STARTTLS (port 587) — plaintext connection upgraded before credentials
- Odoo communication uses the same transport as the configured `ODOO_URL` (HTTPS in production)
- All external API calls set explicit timeouts to prevent indefinite hangs

---

## 7. Lessons Learned

### 7.1 Filesystem as Message Bus Works Well at This Scale

Using `.md` files as the primary communication channel between components
provides natural human readability, zero dependencies, and built-in persistence
across restarts. Every state transition is visible and inspectable.

The limitation becomes apparent at higher volume: many files in `/Pending_Approval`
create visual clutter and slow glob-based scanning. A database-backed queue would
be needed beyond ~1,000 items/day.

### 7.2 Duplicate Keys in .env Are Silent Failures

`python-dotenv` takes the last value when a key appears more than once in `.env`.
An empty `EMAIL_PASSWORD=` line added below the real value silently cleared the
credential, causing a runtime error that appeared to be a missing configuration.

**Resolution:** Single declaration per key; comments explain each value inline.

### 7.3 Typos in Environment Variable Names Are Hard to Debug

`STMP_HOST` vs `SMTP_HOST` caused the SMTP host to fall back to the default silently.
The server started and appeared healthy but would have connected to the right host
by coincidence (the default matched).

**Resolution:** Explicit startup validation that checks all required env vars before
accepting requests (lifespan event in FastAPI).

### 7.4 Approval Backlog Accumulates Rapidly

The `reasoning_loop` marks nearly all email-related items as requiring approval
because email keywords always trigger the approval gate. With an active Gmail
inbox this fills `/Pending_Approval` quickly.

**Resolution:** Tighten keyword heuristics; add a `LOW_RISK_EMAIL_DOMAINS`
allowlist to auto-approve known senders. Alternatively, use Claude API classification
instead of keyword matching for more accurate risk assessment.

### 7.5 Module-Level Validation Breaks uvicorn Reload on Windows

Raising `RuntimeError` at import time (before the lifespan event) killed uvicorn
worker processes silently on Windows during hot reload. The error appeared as a
generic subprocess exit rather than a meaningful message.

**Resolution:** Defer all validation to the FastAPI `lifespan` async context manager
which runs after import and surfaces errors cleanly.

### 7.6 The Universal Logger Must Never Crash the Caller

An early implementation of `core/logger.py` allowed file write exceptions to
propagate. A full disk or permission error would then crash the MCP server
mid-request. Wrapping all writes in a broad `except` with stderr fallback
ensures the logging layer is truly transparent to callers.

---

## 8. Future Improvements

### 8.1 Near-Term (next sprint)

| Item | Rationale |
|---|---|
| **Claude API risk classifier** | Replace keyword heuristics in `reasoning_loop` with LLM-based classification for accurate risk assessment and fewer false-positive approvals |
| **Approval backlog cleanup script** | One-time script to bulk-resolve duplicate `PLAN_*.md` files that accumulate from repeated orchestrator cycles on the same source |
| **Gmail full-body reader** | Current watcher reads only snippets; full body needed for accurate action extraction |
| **`.env` validator script** | Run at startup to check all required vars, catch typos, and warn on empty optional keys |
| **Dashboard auto-refresh** | Browser-based live view of Dashboard.md instead of manual file opens |

### 8.2 Medium-Term (architecture evolution)

| Item | Rationale |
|---|---|
| **SQLite task queue** | Replace file-based queue with SQLite for sub-millisecond lookups, atomic state transitions, and deduplication at volume |
| **Calendar watcher** | Add Google Calendar event monitoring to trigger scheduling skills |
| **Webhook ingestion endpoint** | Accept real-time events from Slack, GitHub, Stripe etc. directly rather than polling |
| **Skill dependency graph** | Formalise skill dependencies so Ralph Loop can order execution correctly without frontmatter heuristics |
| **Multi-user approval UI** | Simple web UI for reviewing and approving items in `/Pending_Approval` — removes need to manually move files in Explorer |

### 8.3 Long-Term (platform scale)

| Item | Rationale |
|---|---|
| **Async skill execution** | Convert skills to async coroutines so multiple can run concurrently without blocking the orchestrator loop |
| **Distributed MCP servers** | Deploy MCP servers as separate containerised services with health checks and auto-restart |
| **Audit log rotation** | Implement log rotation for `audit.jsonl` as it grows unboundedly; archive to cold storage weekly |
| **Role-based approval** | Different approval roles (financial, comms, ops) with separate approval directories and notification channels |
| **Skill marketplace** | Standardised `BaseSkill` interface so new skills can be dropped into `/skills` and auto-discovered without editing the orchestrator |

---

## Appendix A — Component Responsibility Matrix

| Component | Reads From | Writes To | Calls |
|---|---|---|---|
| `filesystem_watcher` | Inbox/ | Needs_Action/ | — |
| `gmail_watcher` | Gmail API | Needs_Action/ | Gmail API |
| `reasoning_loop` | Needs_Action/ | Plans/, Pending_Approval/ | — |
| `approval_workflow` | Approved/, Needs_Action/ | Done/ | MCP email server |
| `orchestrator` | — | Logs/ | reasoning_loop, approval_workflow, update_dashboard |
| `ralph_loop` | all dirs | Logs/ | reasoning_loop, approval_workflow |
| `update_dashboard` | all dirs | Dashboard.md | — |
| `mcp_email_server` | — | Logs/, Needs_Action/ | SMTP |
| `mcp_odoo_server` | — | Logs/, Needs_Action/ | Odoo JSON-RPC |
| `linkedin_post_generator` | — | Pending_Approval/, Logs/ | Claude API (optional) |
| `social_media_publisher` | — | Pending_Approval/, Reports/ | Claude API, Graph API |
| `x_publisher` | — | Pending_Approval/, Logs/ | Claude API, Tweepy |
| `weekly_ceo_briefing` | Logs/, Reports/, Needs_Action/ | Reports/, Logs/ | MCP Odoo, Claude API |
| `core/logger` | — | Logs/audit.* | — |

---

## Appendix B — Port Reference

| Port | Service | Protocol |
|---|---|---|
| 8000 | mcp_email_server | HTTP (FastAPI / uvicorn) |
| 8001 | mcp_odoo_server | HTTP (FastAPI / uvicorn) |
| 8069 | Odoo (external) | HTTP |
| 587 | Gmail SMTP | STARTTLS |

---

*This document reflects the system as of version 2.1.0 (2026-03-06).*
*Update this file whenever a component is added, removed, or significantly changed.*
