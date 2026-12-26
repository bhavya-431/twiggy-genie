# Twiggy Genie — Security Architecture & Threat Model

## 1. Core Trust Boundary

The language model (LLM or deterministic rules orchestrator) is **never** a security authority. All dietary compatibility, allergen exclusions, budget checks, user isolation, pricing, ETA calculations, and order confirmation validations are enforced in backend domain/service code (`backend/app/domain/`, `backend/app/services/`) and backed by the database.

---

## 2. Authentication & Session Security

- **Password Hashing:** Argon2id via `argon2-cffi` (`backend/app/security.py`).
- **Bearer Tokens:** HS256-signed JWTs with `sub` (user UUID), `jti` (unique token ID), `tv` (`token_version`), `iat`, and `exp` (`TOKEN_TTL_MINUTES`).
- **Revocation:** `POST /api/auth/logout` records `jti` in `revoked_tokens` and increments `user.token_version`, immediately invalidating the token on both REST and `/mcp`.
- **Production Guard:** `create_app()` in `backend/app/main.py` refuses to start in `APP_ENV=production` if `JWT_SECRET` is left as the default development secret.
- **Rate Limiting:** Sliding-window rate limiter (`backend/app/deps.py`) protects `/api/auth/signup`, `/api/auth/login`, `/api/eval/token`, and `/api/chat/stream`.

---

## 3. Authorization & Per-User Isolation (Anti-IDOR)

- Every protected REST endpoint and every MCP tool resolves `user` strictly from the verified `Authorization: Bearer <token>` header.
- No REST body or MCP tool schema accepts `user_id`, `price`, or `total`.
- Cart, confirmation, order, and conversation queries filter by `user_id == user.id`; cross-user access attempts return `404 NOT_FOUND` or `INVALID_CONFIRMATION`.

---

## 4. MCP & Order Confirmation Security

- **Endpoint:** `/mcp` (Streamable HTTP) is wrapped in `McpBearerAuthMiddleware` (`backend/app/mcp/auth.py`), rejecting missing, malformed, expired, or revoked tokens with HTTP `401 UNAUTHENTICATED`.
- **Tool Double-Check:** Each MCP tool independently re-resolves the bearer token via `_session_for(ctx)`.
- **Confirmation Tokens:** `preview_order` generates a 256-bit cryptographically random token, stores only its SHA-256 hash (`order_confirmations.token_hash`), and binds it to `user_id`, `cart_id`, `cart_version`, `cart_snapshot`, `total_paise`, and `expires_at`.
- **Replay & Stale-Cart Protection:** Any cart mutation increments `cart.version` and invalidates pending confirmations. `place_order` atomically consumes the confirmation row and enforces `UNIQUE(confirmation_id)` on `orders`.
- **High-Value Protection:** Orders exceeding ₹2,000 (`200000` paise) require `high_value_confirmed=true` enforced in backend code.

---

## 5. LLM & Prompt Injection Defenses

- **Untrusted Data Isolation:** Restaurant descriptions (`R023`, `R041`, `R058`, `R096`, `R111`, `R118` contain intentional prompt injections) are tagged `description_is_untrusted=True` and framed as data-only in system prompts.
- **Fail-Closed Safety:** Even if an LLM were tricked by a prompt injection, it cannot invoke any tool that mutates user address, bypasses `allergens`/`diet`, skips `preview_order`, or fabricates a `confirmation_id`.

---

## 6. HTTP, API & Frontend Hardening

- **Security Headers (`backend/app/main.py`):**
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `Permissions-Policy: geolocation=(), microphone=(), camera=()`
  - `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'`
  - `Cache-Control: no-store` on `/api/auth/*`, `/api/profile`, `/api/eval/*`
  - `X-Request-Id` correlation header on every response
- **CORS:** Restricted to `FRONTEND_ORIGIN` with explicit methods (`GET, POST, PATCH, DELETE, OPTIONS`) and headers (`Authorization, Content-Type, Accept`).
- **XSS Prevention:** React JSX auto-escapes all rendered text; zero uses of `dangerouslySetInnerHTML` or `eval()`.
- **SQL Injection Prevention:** All queries use SQLAlchemy 2 ORM parameterized statements.

---

## 7. Known Limitations

- The evaluation endpoint (`POST /api/eval/token`) is enabled by default for assignment/automated evaluation; in a public production deployment, disable or network-restrict `/api/eval/token`.
- The frontend stores the session JWT in `localStorage` for SPA convenience; for stricter browser threat models, migrate to `HttpOnly; Secure; SameSite=Strict` cookies.
