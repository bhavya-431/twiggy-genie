# Twiggy Genie — Phase 5.1 Independent Remediation Review

**Review Type:** Read-Only Independent Code & Security Review  
**Date:** 2026-12-26  
**Scope:** Complete Phase 5 `git diff` across backend, frontend, Docker, Render Blueprint, `.env.example`, and test suite (`reports/PRODUCTION_SECURITY_AUDIT.md`, `reports/SECURITY_REMEDIATION_REPORT.md`).  
**Code Modified During Review:** None (read-only).

---

## 1. Verified Fixes

| ID | Finding | Code Verification | Test Verification |
|---|---|---|---|
| **H-01** | Production `/api/eval/token` exposure | Verified in [config.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/config.py#L42-L46) (`eval_token_enabled` defaults to `not self.is_production`) and [eval_token.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/routers/eval_token.py#L19-L24) (raises `403 FORBIDDEN`). `render.yaml` explicitly sets `ENABLE_EVAL_TOKEN: "false"`. | `test_eval_token_and_docs_disabled_in_production` (`pytest`: 108/108 passed). |
| **M-01** | Raw exception leakage in SSE errors | Verified in [orchestrator.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/agent/orchestrator.py#L189-L194): logs via `logger.exception(...)` server-side and emits generic `"An unexpected error occurred."` to SSE clients. | `test_sse_masks_internal_exceptions_and_handles_timeout` (`pytest`: 108/108 passed). |
| **M-03** | SSE timeout & disconnect task cleanup | Verified in [orchestrator.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/agent/orchestrator.py#L112-L209): `_execute_turn()` wraps `open_mcp_runner(...)` inside `asyncio.wait_for(..., timeout=timeout_s)` so `TimeoutError` is caught cleanly outside `anyio`'s `TaskGroup`; `finally:` cancels `task` if not done and awaits `asyncio.gather(task, return_exceptions=True)`, ensuring `open_mcp_runner` exit and `db_inner.close()` run without leaking tasks or DB sessions. | `test_sse_masks_internal_exceptions_and_handles_timeout` verified `TIMEOUT_ERROR` emission. |
| **L-02** | Swagger `/docs` & `/redoc` in production | Verified in [main.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/main.py#L46-L48): `docs_url`, `redoc_url`, and `openapi_url` are `None` when `settings.is_production`. | `test_eval_token_and_docs_disabled_in_production` verified `404` for `/docs` and `/redoc`. |
| **L-03** | `RevokedToken` table pruning | Verified in [security.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/security.py#L56-L74): `prune_revoked_tokens` deletes rows where `RevokedToken.expires_at < cutoff` and `revoke_token` opportunistically prunes expired rows without touching active revocations. | `test_revoked_token_cleanup_preserves_active_revocations` (`pytest`: 108/108 passed). |

---

## 2. Incorrect or Incomplete Fixes

1. **L-01 (`backend/Dockerfile` non-root & `HEALTHCHECK`) — Incomplete Verification & Hardcoded Port:**
   - **Verification gap:** `docker build -f backend/Dockerfile -t twiggy-backend-sec-test .` failed because the local Docker Desktop daemon is not running (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`). Non-root `appuser` (`uid 10001`) startup and `seed_dataset.py` file permissions inside the container have not been runtime-verified.
   - **Port mismatch risk:** `CMD` binds Uvicorn to `--port ${PORT:-8000}`, whereas `HEALTHCHECK` hardcodes `http://127.0.0.1:8000/health`. If `PORT` is overridden to a non-8000 value in a Docker runtime, Docker's `HEALTHCHECK` will fail even when the app is healthy. (Note: `render.yaml` deploys via `runtime: python` and uses Render's own `healthCheckPath: /health`, so Render is unaffected.)
2. **M-02 (`SlidingWindowLimiter` & `get_client_ip`) — Architectural Limitation:**
   - `SlidingWindowLimiter` in [deps.py](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/backend/app/deps.py#L44-L82) bounds memory (`max_keys=10_000`) and `get_client_ip` safely ignores `X-Forwarded-For` when `TRUSTED_PROXY_HOPS=0` and reads `parts[-hops]` when `TRUSTED_PROXY_HOPS > 0`. However, state remains in-memory per worker process; multi-worker deployments without Redis will not share rate-limit counters.
3. **M-04 (`localStorage` JWT & Static Headers):**
   - `render.yaml` static-site `headers:` syntax (`path: /*`, `name`, `value`) was verified against official Render Blueprint documentation.
   - `frontend/nginx.conf`, `frontend/vercel.json`, and `render.yaml` all enforce `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, and `Content-Security-Policy` (`connect-src 'self' https://*.onrender.com` on Render/Vercel; `connect-src 'self'` on Nginx).
   - JWT remains in `localStorage` (`twiggy_genie_token`) per Phase 5 scope to preserve cross-origin Render auth and `/mcp` bearer header flow; XSS risk is mitigated by React escaping, zero `dangerouslySetInnerHTML` sinks, and `script-src 'self'` CSP, though `HttpOnly` cookies were not implemented.

---

## 3. Newly Discovered Vulnerabilities & Bandit Investigation

- **No new Critical, High, or Medium vulnerabilities introduced** by Phase 5 changes.
- **Bandit Scan Investigation (`bandit -r backend/app -f txt`):**
  - **Medium (`B104` in `backend/app/main.py:34`):** `host="0.0.0.0"` passed to `mcp_server.streamable_http_app(...)`. Starlette's `mcp_http_app` is mounted onto FastAPI rather than opening its own listening socket, so this is a false positive for socket exposure.
  - **Low (`B101` in `backend/app/agent/orchestrator.py:110` and `backend/app/services/cart.py:363,384`):** `assert` statements are stripped if Python is ever invoked with `-O`. In `orchestrator.py:110` (`assert user_inner is not None`), an explicit `if user_inner is None: raise ApiError(...)` would be safer than `assert`.
  - **Low (`B105` in `backend/app/main.py:19`):** Comparison against `"dev-only-insecure-secret-change-me"` to block insecure default `JWT_SECRET` in production — intentional defensive check, false positive.
  - **Low (`B112` in `backend/app/mcp/auth.py:120`):** `try/except/continue` during token lookup/validation — pre-existing, not introduced in Phase 5.

---

## 4. Potential Regressions & Missing Tests

### Regression Check
- **Auth, Cart, Orders, Catalogue, MCP, AI Agent:** All **108/108** backend `pytest` tests passed (`11.67s`), `tsc --noEmit` reported **0 errors**, `vite build` succeeded (`1.09s`), `pip-audit` found **0 vulnerabilities**, and `npm audit` found **0 vulnerabilities**.
- **JWT handling:** No changes were made to JWT signing, claims (`sub`, `jti`, `tv`, `exp`), or `get_current_user`; only expired `RevokedToken` pruning was added.

### Missing Tests Identified
1. **SSE client disconnect / cancellation test:** `test_sse_masks_internal_exceptions_and_handles_timeout` tests `TIMEOUT_ERROR` and exception masking, but does not simulate a mid-stream client disconnect to assert `task.cancelled()` and DB session cleanup.
2. **Trusted proxy positive test (`TRUSTED_PROXY_HOPS=1`):** Tests cover `TRUSTED_PROXY_HOPS=0` spoofing resistance, but not `TRUSTED_PROXY_HOPS=1` verifying `X-Forwarded-For: <spoofed>, <real_ip>` buckets on `<real_ip>`.
3. **Logout opportunistic pruning test:** Tests call `prune_revoked_tokens()` directly, not `POST /api/auth/logout` (`revoke_token()`).

---

## 5. Required Changes (Before Merging Docker Changes / Next Hardening Pass)

1. **Verify `backend/Dockerfile` build & non-root runtime (`L-01`):** Start Docker Desktop and run `docker build -f backend/Dockerfile -t twiggy-backend-sec-test .` and `docker run --rm twiggy-backend-sec-test id`.
2. **Make `HEALTHCHECK` port-aware in `backend/Dockerfile`:** Read `os.environ.get("PORT", "8000")` instead of hardcoding `8000`.
3. **Replace `assert user_inner is not None` in `backend/app/agent/orchestrator.py:110`** with an explicit check so `-O` optimization cannot bypass it.
4. **Add the 3 missing regression tests** listed in Section 4.

---

## 6. Deployment Blockers

- **Docker container deployment:** Blocked until Docker Desktop daemon is started and `backend/Dockerfile` build + non-root runtime (`L-01`) is verified.
- **Render Python + Static Site deployment:** No unresolved Critical or High vulnerabilities remain; however, post-deploy verification of `POST /api/eval/token -> 403`, `GET /docs -> 404`, `FRONTEND_ORIGIN` CORS, and static-site CSP headers is required immediately after deploying.

---

## 7. Final Recommendation

**Phase 5.2 Update (2026-12-26):** Items 2, 3, and 4 from Section 5 (port-aware `HEALTHCHECK` in `backend/Dockerfile`, explicit `user_inner is None` validation in `orchestrator.py`, and all missing regression tests) have been implemented and verified (`112/112` pytest, `11/11` in `python -O`). Item 1 (`docker build` / non-root runtime verification) remains blocked solely because Docker Desktop daemon is not running locally (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`). See [PHASE_5_2_VERIFICATION_REPORT.md](file:///c:/Users/bhavy/Desktop/catergoies/twiggy%20project/reports/PHASE_5_2_VERIFICATION_REPORT.md).
