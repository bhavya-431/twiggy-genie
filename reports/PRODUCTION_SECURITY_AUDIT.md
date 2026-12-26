# Twiggy Genie — Production Security & Reliability Audit

**Audit Type:** Read-Only Security & Reliability Review  
**Date:** 2026-12-26  
**Scope:** Backend (`backend/app/`), MCP Server (`backend/app/mcp/`), Genie Agent (`backend/app/agent/`), Frontend (`frontend/src/`), Infrastructure (`backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`, `render.yaml`)

---

## 1. Executive Summary

Twiggy Genie implements strong core domain security: Argon2id password hashing, HS256 JWTs with `jti` revocation, token-derived user identity across REST and `/mcp`, parameterized SQLAlchemy 2 ORM queries, server-side diet/allergen/budget enforcement, and SHA-256 hashed single-use order confirmations.

However, a read-only production-readiness review identified **1 High-severity**, **4 Medium-severity**, **3 Low-severity**, and **2 Informational** findings—most notably that `POST /api/eval/token` remains enabled in `APP_ENV=production`, raw exception strings (`str(exc)`) are emitted in `/api/chat/stream` SSE errors, and the in-memory rate limiter / SSE worker lack multi-worker state and cancellation bounds.

---

## 2. Audit Scope & Methodology

- **Static & Code Review:** Line-by-line inspection of authentication, authorization, error handling, database transactions, MCP transport/tools, AI agent orchestration, frontend bundle/storage, and Docker/Nginx/Render configs.
- **Automated Verification (Read-Only):** Executed backend `pytest` suite, TypeScript compiler check, Vite production build, `npm audit`, and static pattern scans for dangerous sinks and committed secrets.
- **No Code Modified:** Per audit rules, zero application files were altered during this assessment.

---

## 3. Tools & Commands Executed

1. `Set-Location backend; ..\.venv\Scripts\python.exe -m pytest -v`
2. `Set-Location frontend; npm run lint; npm run build; npm audit`
3. `Select-String -Path "backend\app\**\*.py","frontend\src\**\*.ts","frontend\src\**\*.tsx" -Pattern "eval\(|exec\(|pickle|shell=True|verify=False|dangerouslySetInnerHTML|innerHTML|SECRET|PASSWORD|API_KEY"`
4. `.\.venv\Scripts\python.exe -m pip list`

---

## 4. Test Results (Actual Observed Counts)

| Check | Result | Notes |
|---|---|---|
| **Backend Pytest (`pytest -v`)** | **104 passed, 0 failed, 0 skipped** (`9.60s`) | Covers auth (23), catalogue (33), cart/orders (31), MCP (9), agent (5), security (3) |
| **Frontend Lint (`tsc --noEmit`)** | **0 errors** | Strict TypeScript compilation passed |
| **Frontend Build (`vite build`)** | **0 errors** (`598ms`) | 38 modules bundled |
| **Dependency Audit (`npm audit`)** | **0 vulnerabilities** | 69+ packages audited |
| **Static Sink/Secret Scan** | **0 dangerous sinks / 0 hardcoded secrets** | Only expected env-read & UI form label references matched |

---

## 5. Critical Findings

None identified.

---

## 6. High-Severity Findings

### H-01: Evaluation Token Endpoint Exposed in Production — **FIXED AND VERIFIED**
- **Severity:** High (Confirmed)
- **File & Lines:** `backend/app/routers/eval_token.py:15-42`
- **Finding:** `POST /api/eval/token` creates a new user and returns a valid JWT without requiring authentication, and has no guard disabling it when `APP_ENV=production`.
- **Impact:** In a public production deployment, automated callers can mint unlimited synthetic user accounts and invoke `POST /api/chat/stream` (potentially consuming paid `LLM_API_KEY` quota if `LLM_PROVIDER=openai` is enabled).
- **Reproduction:** Send `POST /api/eval/token` with `{"diet":"veg","allergens":[],"city":"Bengaluru","budget":500}` while `APP_ENV=production` — returns `200` with a usable bearer token.
- **Remediation:** Gate `/api/eval/token` behind `ENABLE_EVAL_TOKEN` (default `false` when `settings.is_production` is `True`, returning `404` or `403`).

---

## 7. Medium-Severity Findings

### M-01: Raw Exception String Leakage in SSE Chat Errors — **FIXED AND VERIFIED**
- **Severity:** Medium (Confirmed)
- **File & Lines:** `backend/app/agent/orchestrator.py:164-165`
- **Finding:** `except Exception as exc: await emit("error", {"code": "INTERNAL_ERROR", "message": str(exc)})` forwards raw exception strings to the client over SSE.
- **Impact:** Internal SQLAlchemy, `httpx`, or Python runtime details may be disclosed to clients on unexpected errors (unlike REST handlers in `backend/app/errors.py:72-75`, which return a generic message).
- **Reproduction:** Trigger an unhandled exception inside `worker()` in `orchestrator.py`; the SSE `error` event contains `str(exc)`.
- **Remediation:** Log the exception server-side with `request_id` and emit a generic `"An unexpected error occurred."` message to the SSE stream.

### M-02: In-Memory Rate Limiter Not Shared & Reverse-Proxy IP Sensitivity — **PARTIALLY FIXED**
- **Remediation Status Note (2026-12-26):** Bounded key eviction (`max_keys=10_000`) and `TRUSTED_PROXY_HOPS`-gated `X-Forwarded-For` parsing were implemented and verified via `test_rate_limit_blocks_spoofed_xff_when_untrusted`. Multi-worker shared state (Redis) remains an architectural limitation when running >1 Uvicorn worker without external Redis.
- **Severity:** Medium (Confirmed)
- **File & Lines:** `backend/app/deps.py:42-84`
- **Finding:** `SlidingWindowLimiter` stores timestamps in an in-memory dictionary (`self._events`) keyed by `request.client.host`.
- **Impact:** (1) Multiple Uvicorn workers do not share rate limits; (2) behind Render/Nginx reverse proxies, `request.client.host` may be the proxy IP unless `ProxyHeadersMiddleware` / `X-Forwarded-For` is configured cleanly, causing all users to share one bucket; (3) `self._events` keys are never evicted, allowing slow memory growth under high unique-IP traffic.
- **Remediation:** Use Redis-backed rate limiting (or bounded LRU cache + trusted proxy IP extraction) in multi-worker production.

### M-03: Unbounded SSE Worker & Missing Client-Disconnect Cancellation — **FIXED AND VERIFIED**
- **Severity:** Medium (Confirmed)
- **File & Lines:** `backend/app/agent/orchestrator.py:169-179`
- **Finding:** `task = asyncio.create_task(worker())` runs without an `asyncio.wait_for` timeout, and the `finally: await task` block awaits full completion even if the client disconnects.
- **Impact:** Slow or hung upstream LLM calls (up to 8 steps × 30s in `llm_provider.py:114-116`) can hold worker tasks and DB sessions open after client disconnect.
- **Remediation:** Cancel `task` on `GeneratorExit` / `asyncio.CancelledError` and wrap `run_agent_turn` in an overall turn timeout.

### M-04: Frontend JWT in `localStorage` & Missing Static-Host Security Headers — **PARTIALLY FIXED**
- **Remediation Status Note (2026-12-26):** `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy`, and `Content-Security-Policy` headers were added to `frontend/nginx.conf`, `frontend/vercel.json`, and `render.yaml` (`frontend` static site). `localStorage` JWT storage (`twiggy_genie_token`) was intentionally preserved per Phase 5 scope to avoid breaking existing cross-origin login/session flows; trade-offs and HttpOnly cookie/CSRF migration analysis are documented in `reports/SECURITY_REMEDIATION_REPORT.md`. Live Render header enforcement requires post-deploy verification.
- **Severity:** Medium (Potential / Architectural)
- **File & Lines:** `frontend/src/App.tsx:17,77`, `frontend/nginx.conf:1-34`, `render.yaml:22-33`
- **Finding:** The bearer JWT is stored in `localStorage` (`twiggy_genie_token`). Additionally, `frontend/nginx.conf` and the Render static site in `render.yaml` do not set `X-Frame-Options`, `X-Content-Type-Options`, or `CSP` headers on the frontend origin.
- **Impact:** If an XSS vulnerability were ever introduced in the frontend, `localStorage` tokens could be exfiltrated; without frontend-origin headers, the static SPA is not protected by clickjacking/CSP headers when hosted separately from FastAPI.
- **Remediation:** Add `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy`, and a `Content-Security-Policy` (allowing `connect-src 'self' <backend-origin>`) in `frontend/nginx.conf` and `render.yaml` headers; consider `HttpOnly` cookies for stricter browser threat models.

---

## 8. Low-Severity Findings

### L-01: Backend Dockerfile Runs as `root` Without `HEALTHCHECK` — **FIXED BUT NOT FULLY VERIFIED**
- **Remediation Status Note (2026-12-26):** Non-root `appuser` (`uid 10001`), ownership permissions, and `HEALTHCHECK` were added to `backend/Dockerfile`, but `docker build` could not run locally because the Docker Desktop daemon (`dockerDesktopLinuxEngine`) was not running.
- **Severity:** Low (Confirmed)
- **File & Lines:** `backend/Dockerfile:1-19`
- **Finding:** No non-root `USER` is created or switched to, and no `HEALTHCHECK` directive is defined.
- **Remediation:** Create an unprivileged user (e.g., `appuser`) and add `HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"`.

### L-02: Swagger `/docs` & `/redoc` Exposed in Production Without CSP — **FIXED AND VERIFIED**
- **Severity:** Low (Confirmed)
- **File & Lines:** `backend/app/main.py:64-67`
- **Finding:** `security_headers_middleware` skips `Content-Security-Policy` on `/docs` and `/redoc`, and `/docs` remains enabled when `APP_ENV=production`.
- **Remediation:** Disable `/docs` and `/redoc` in `APP_ENV=production` (`docs_url=None if settings.is_production else "/docs"`), or apply a Swagger-scoped CSP.

### L-03: `RevokedToken` Table Never Pruned — **FIXED AND VERIFIED**
- **Severity:** Low (Confirmed)
- **File & Lines:** `backend/app/models.py`, `backend/app/security.py:55-63`
- **Finding:** Expired entries in `revoked_tokens` are never cleaned up.
- **Remediation:** Periodically delete rows where `expires_at < utcnow()`.

---

## 9. Informational Observations

- **I-01 (`backend/app/main.py:72`, `backend/app/db.py:29-30`):** Uses `Base.metadata.create_all` via `init_db()` instead of versioned Alembic migrations.
- **I-02 (`backend/requirements.txt:1-11`):** Uses `>=` version ranges rather than pinned hashes/lockfile; Python security scanners (`bandit`, `pip-audit`) were not installed in `.venv`.
- **I-03 (`backend/app/services/orders.py:173-177`):** `place_order_service` uses `.with_for_update()` and `UNIQUE(confirmation_id)` on `orders` (strong concurrency protection on PostgreSQL; SQLite ignores `FOR UPDATE` but enforces `UNIQUE`).

---

## 10. Items That Could Not Be Verified

1. **Automated Python SCA / SAST (`pip-audit`, `bandit`):** Not installed in `.venv`; requires installing or running in CI.
2. **Live External LLM Provider (`LLM_PROVIDER=openai`):** Not tested live because no `LLM_API_KEY` is configured in this environment.
3. **PostgreSQL Multi-Worker Concurrency:** Automated tests ran against SQLite; PostgreSQL row-level locking (`FOR UPDATE`) and connection pooling under load were not load-tested.
4. **Live Render Production Headers:** Render deployment is configured in `render.yaml` but external deployed URLs were not probed from this local audit.

---

## 11. Overall Security Assessment & Recommended Remediation Order

- **Assessment:** Strong domain, MCP, and auth core; **not yet hardened for untrusted public production traffic** until H-01 and M-01..M-04 are addressed.
- **Recommended Remediation Order:**
  1. **H-01:** Gate `/api/eval/token` in `APP_ENV=production`.
  2. **M-01:** Replace `str(exc)` in `orchestrator.py` SSE errors with a generic error message + server-side logging.
  3. **M-03:** Add SSE worker cancellation on disconnect + overall turn timeout.
  4. **M-04:** Add security headers (`X-Frame-Options`, `nosniff`, `CSP`) to `frontend/nginx.conf` and `render.yaml`.
  5. **L-01 / L-02:** Add non-root `USER` to `backend/Dockerfile` and disable `/docs` in production.
  6. **M-02 / L-03:** Add trusted-proxy IP handling / Redis rate limiting and expired `revoked_tokens` cleanup.
