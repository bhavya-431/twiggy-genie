# Twiggy Genie — Phase 5 Security Remediation Report

**Date:** 2026-12-26  
**Scope:** Remediation of all confirmed findings from [PRODUCTION_SECURITY_AUDIT.md](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/reports/PRODUCTION_SECURITY_AUDIT.md) (`H-01`, `M-01`, `M-02`, `M-03`, `M-04`, `L-01`, `L-02`, `L-03`).

---

## 1. Executive Summary & Verification Matrix

| ID | Finding | Status | Verification Evidence |
|---|---|---|---|
| **H-01** | Evaluation token endpoint exposed in production | **FIXED AND VERIFIED** | `test_eval_token_and_docs_disabled_in_production` (`pytest` 108/108) |
| **M-01** | Raw exception string leakage in SSE chat errors | **FIXED AND VERIFIED** | `test_sse_masks_internal_exceptions_and_handles_timeout` (`pytest` 108/108) |
| **M-02** | In-memory rate limiter & proxy IP spoofing | **PARTIALLY FIXED** | `test_rate_limit_blocks_spoofed_xff_when_untrusted` (`pytest` 108/108); multi-worker Redis sharing not added |
| **M-03** | Unbounded SSE worker & missing disconnect cancellation | **FIXED AND VERIFIED** | `test_sse_masks_internal_exceptions_and_handles_timeout` (`pytest` 108/108) |
| **M-04** | Frontend `localStorage` JWT & missing static-host headers | **PARTIALLY FIXED** | Headers added to `nginx.conf`, `vercel.json`, `render.yaml`; `vite build` + `tsc` passed; `localStorage` preserved with trade-off analysis |
| **L-01** | Backend Dockerfile runs as `root` without `HEALTHCHECK` | **FIXED BUT NOT FULLY VERIFIED** | `backend/Dockerfile` updated; Docker daemon not running locally (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`) |
| **L-02** | Swagger `/docs` & `/redoc` exposed in production | **FIXED AND VERIFIED** | `test_eval_token_and_docs_disabled_in_production` (`pytest` 108/108) |
| **L-03** | `RevokedToken` table never pruned | **FIXED AND VERIFIED** | `test_revoked_token_cleanup_preserves_active_revocations` (`pytest` 108/108) |

---

## 2. Detailed Findings, Root Causes & Remediations

### H-01: Evaluation Token Endpoint Exposed in Production
- **Root Cause:** `POST /api/eval/token` in `backend/app/routers/eval_token.py` unconditionally created synthetic user accounts and issued JWTs without checking `APP_ENV` or an explicit feature flag.
- **Files Modified:**
  - `backend/app/config.py`: Added `enable_eval_token: bool | None = None` and `@property eval_token_enabled` (defaults to `not self.is_production`, so disabled when `APP_ENV=production` unless explicitly overridden).
  - `backend/app/routers/eval_token.py`: Added `if not get_settings().eval_token_enabled: raise ApiError(403, "FORBIDDEN", "Evaluation token endpoint is disabled in production.")`.
  - `render.yaml` & `.env.example`: Documented `ENABLE_EVAL_TOKEN` (`false` in `render.yaml`).
- **Verification:** `test_eval_token_and_docs_disabled_in_production` in `backend/tests/test_security.py` verified `403` in `APP_ENV=production` and `200` when `ENABLE_EVAL_TOKEN=true` or in non-production environments.

### M-01: Raw Exception String Leakage in SSE Chat Errors
- **Root Cause:** `backend/app/agent/orchestrator.py` emitted `{"code": "INTERNAL_ERROR", "message": str(exc)}` directly to SSE clients on unexpected exceptions.
- **Files Modified:**
  - `backend/app/agent/orchestrator.py`: Added `logger = logging.getLogger(__name__)`, logged exceptions server-side via `logger.exception("Unhandled error in chat stream")` (without logging tokens/passwords), and emitted `"An unexpected error occurred."` to SSE clients.
- **Verification:** `test_sse_masks_internal_exceptions_and_handles_timeout` confirmed internal exception text (e.g., `"secret-db-dsn-leak"`) never appears in the SSE response stream.

### M-02: In-Memory Rate Limiter Not Shared & Reverse-Proxy IP Sensitivity
- **Root Cause:** `SlidingWindowLimiter` in `backend/app/deps.py` stored unbounded per-IP queues in memory and keyed solely on `request.client.host`.
- **Files Modified:**
  - `backend/app/config.py`: Added `trusted_proxy_hops: int = 0`.
  - `backend/app/deps.py`: Added bounded `max_keys: int = 10_000` eviction in `SlidingWindowLimiter` and `get_client_ip(request)` which ignores `X-Forwarded-For` when `trusted_proxy_hops <= 0` and selects the right-most untrusted hop (`hops` from the end) when `trusted_proxy_hops > 0`.
  - `render.yaml` & `.env.example`: Added `TRUSTED_PROXY_HOPS: "1"` for Render's single reverse-proxy hop and documented `TRUSTED_PROXY_HOPS=0` default.
- **Verification:** `test_rate_limit_blocks_spoofed_xff_when_untrusted` verified spoofed `X-Forwarded-For` headers cannot bypass rate limits when `TRUSTED_PROXY_HOPS=0`.
- **Remaining Architectural Limitation:** Rate-limit state remains in-memory per Uvicorn worker process. Running multiple Uvicorn workers without an external Redis store divides effective per-IP limits across workers. A free/self-hostable Redis-backed `SlidingWindowLimiter` backend should be added if scaling horizontally beyond 1 worker.

### M-03: Unbounded SSE Worker & Missing Client-Disconnect Cancellation
- **Root Cause:** `worker()` in `backend/app/agent/orchestrator.py` ran via `asyncio.create_task` without an overall execution timeout, and `finally: await task` blocked waiting for completion even on client disconnect.
- **Files Modified:**
  - `backend/app/config.py`: Added `chat_turn_timeout_seconds: int = 90`.
  - `backend/app/agent/orchestrator.py`: Extracted `_execute_turn()` wrapping `open_mcp_runner` + `run_agent_turn` inside `asyncio.wait_for(..., timeout=timeout_s)` (outside `anyio` `TaskGroup` so `asyncio.TimeoutError` is caught cleanly rather than wrapped in `ExceptionGroup`), emitted `TIMEOUT_ERROR` on timeout, handled `asyncio.CancelledError`, and cancelled `task` (`if not task.done(): task.cancel()`) in `finally`.
- **Verification:** `test_sse_masks_internal_exceptions_and_handles_timeout` verified timeout enforcement (`CHAT_TURN_TIMEOUT_SECONDS=0.05` -> `TIMEOUT_ERROR` event) and clean stream termination.

### M-04: Frontend Security Headers & JWT Storage Analysis
- **Root Cause:** Static SPA hosts (`frontend/nginx.conf`, `frontend/vercel.json`, `render.yaml`) lacked security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`), and `frontend/src/App.tsx` stores the JWT in `localStorage`.
- **Files Modified:**
  - `frontend/nginx.conf`: Added `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, and `Content-Security-Policy` (`default-src 'self'; connect-src 'self' http: https:; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; script-src 'self'`).
  - `frontend/vercel.json` & `render.yaml`: Added matching security headers for static-site hosting on Render and Vercel.
- **JWT Storage (`localStorage`) vs `HttpOnly` Cookie Trade-Off Analysis:**
  - **Current behavior:** `frontend/src/App.tsx` persists the bearer token in `localStorage` (`twiggy_genie_token`) and sends it via `Authorization: Bearer <token>` to FastAPI and `/mcp`.
  - **XSS Risk:** Any stored or reflected XSS vulnerability in the React bundle could read `localStorage` and exfiltrate the token. Mitigations currently in place: React's automatic JSX escaping, zero `dangerouslySetInnerHTML`/`innerHTML` sinks, and the new `Content-Security-Policy` header (`script-src 'self'`).
  - **HttpOnly Cookie Migration Assessment:** Migrating to `HttpOnly; Secure; SameSite=None` cookies (required because Render hosts frontend and backend on separate `*.onrender.com` origins) would block JS token exfiltration via XSS, **but** requires implementing CSRF double-submit/origin validation on every state-changing REST endpoint *and* re-architecting `/mcp` client bearer auth. Per Phase 5 rules ("Do not migrate authentication storage unless the complete flow can be safely implemented and tested; do not break existing login, logout or session persistence"), `localStorage` was retained and hardened with CSP + strict output escaping.

### L-01: Backend Dockerfile Non-Root User & `HEALTHCHECK`
- **Root Cause:** `backend/Dockerfile` ran Uvicorn as `root` and had no `HEALTHCHECK`.
- **Files Modified:**
  - `backend/Dockerfile`: Added `groupadd -r appgroup && useradd -r -g appgroup -u 10001 appuser`, `chown -R appuser:appgroup /app`, `USER appuser`, and `HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"`.
- **Verification:** `docker build -f backend/Dockerfile -t twiggy-backend-sec-test .` failed to connect to Docker Desktop daemon (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`). Marked **FIXED BUT NOT FULLY VERIFIED**.

### L-02: Swagger `/docs` & `/redoc` Disabled in Production
- **Root Cause:** `FastAPI(...)` in `backend/app/main.py` left `/docs`, `/redoc`, and `/openapi.json` enabled regardless of `APP_ENV`.
- **Files Modified:**
  - `backend/app/main.py`: Set `docs_url=None if settings.is_production else "/docs"`, `redoc_url=None if settings.is_production else "/redoc"`, `openapi_url=None if settings.is_production else "/openapi.json"`.
- **Verification:** `test_eval_token_and_docs_disabled_in_production` verified `/docs`, `/redoc`, and `/openapi.json` return `404` when `APP_ENV=production` while remaining available in development/test.

### L-03: `RevokedToken` Table Pruning
- **Root Cause:** Logout and token revocation inserted rows into `revoked_tokens` without ever deleting expired records.
- **Files Modified:**
  - `backend/app/security.py`: Added `prune_revoked_tokens(db, now=None) -> int` deleting rows where `RevokedToken.expires_at < cutoff`, and called it opportunistically inside `revoke_token()`.
- **Verification:** `test_revoked_token_cleanup_preserves_active_revocations` verified expired rows are deleted while unexpired revoked tokens remain blocked.

---

## 3. Test & Static Security Scan Results

### Before vs After Backend Test Counts
- **Before Phase 5 Remediation:** `104 passed, 0 failed, 0 skipped` (`9.60s`)
- **After Phase 5.2 Remediation:** `112 passed, 0 failed, 0 skipped` (`10.78s`) plus `11 passed` in `python -O` mode (`2.79s`) — 8 new security regression tests total in `backend/tests/test_security.py`:
  1. `test_eval_token_and_docs_disabled_in_production`
  2. `test_revoked_token_cleanup_preserves_active_revocations`
  3. `test_sse_masks_internal_exceptions_and_handles_timeout`
  4. `test_rate_limit_blocks_spoofed_xff_when_untrusted`
  5. `test_trusted_proxy_hops_resists_spoofing_and_handles_malformed_headers`
  6. `test_logout_prunes_expired_revoked_tokens_and_preserves_active`
  7. `test_sse_client_disconnect_cancels_worker_and_cleans_up`
  8. `test_missing_user_validation_active_without_assert`

### Frontend Checks
- `npm run lint` (`tsc --noEmit`): **0 errors**
- `npm run build` (`vite build`): **0 errors**, 38 modules transformed in `1.09s`
- `npm audit`: **0 vulnerabilities**

### Python Static & Dependency Security Scans
- `pip-audit -r backend/requirements.txt`: **No known vulnerabilities found** (exit code `0`)
- `bandit -r backend/app -f txt`:
  - **High:** `0`
  - **Medium:** `1` (`B104` `host="0.0.0.0"` in `backend/app/main.py:34` inside Starlette's `streamable_http_app` setup — expected for container binding, not a vulnerability)
  - **Low:** `4` (`B101` `assert` in `cart.py:363,384`; `B105` literal comparison against `"dev-only-insecure-secret-change-me"` in `main.py:19`; `B112` `try/except/continue` in `mcp/auth.py:120` — `orchestrator.py:110` `B101` resolved in Phase 5.2)

---

## 4. Deployment Configuration Changes

- `render.yaml`: Added `ENABLE_EVAL_TOKEN: "false"` and `TRUSTED_PROXY_HOPS: "1"` to backend service; added static-site security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`) to frontend service.
- `.env.example`: Documented `ENABLE_EVAL_TOKEN`, `CHAT_TURN_TIMEOUT_SECONDS`, and `TRUSTED_PROXY_HOPS`.
- `frontend/nginx.conf` & `frontend/vercel.json`: Added matching security headers.
- `backend/Dockerfile`: Added non-root `appuser` (`10001`) and `HEALTHCHECK`.

---

## 5. Manual Verification Still Required

1. **Docker Build & Non-Root Verification (`L-01`):** Start Docker Desktop and run:
   ```powershell
   docker build -f backend/Dockerfile -t twiggy-backend-sec-test .
   docker run --rm twiggy-backend-sec-test id
   ```
   Confirm UID is `10001` (`appuser`) and container healthcheck passes.
2. **Live Render Production Verification:** After deploying to Render:
   - Verify `POST /api/eval/token` returns `403`.
   - Verify `GET /docs` returns `404`.
   - Inspect response headers on the frontend static site for `Content-Security-Policy`, `X-Frame-Options`, and `X-Content-Type-Options`.
3. **External LLM Provider (`LLM_PROVIDER=openai`):** Configure a valid `LLM_API_KEY` in a staging environment and verify timeout/error masking end-to-end.
