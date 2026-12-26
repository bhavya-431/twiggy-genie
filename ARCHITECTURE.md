# Twiggy Genie — Architecture

## 1. Component Boundaries & Request Flow

Twiggy Genie separates conversational interpretation from authoritative commerce state:

```text
Customer
   ├── Genie Web App (React + TypeScript) ──[REST + SSE /api/chat/stream]──┐
   └── External MCP Client (Inspector/Claude) ─[Streamable HTTP /mcp]───────┤
                                                                            ▼
                                                           FastAPI + MCP Server
                                                           (Bearer JWT Auth)
                                                                            │
                                                                            ▼
                                                         Domain & Service Layer
                                                    (Eligibility, ETA, Cart, Orders)
                                                                            │
                                                                            ▼
                                                         SQLAlchemy / PostgreSQL
                                                                            │
                                                                            ▼
                                                       Deterministic Order Simulator
```

- **Genie uses the exact same MCP path as external clients:** `POST /api/chat/stream` opens an authenticated MCP `ClientSession` against `/mcp` using `streamable_http_client` and the user's bearer token.
- **One domain layer:** REST routers (`backend/app/routers/`) and MCP tools (`backend/app/mcp/tools.py`) both delegate to `backend/app/services/` and `backend/app/domain/`. No business rules are duplicated in the MCP layer or frontend.

---

## 2. Data Model & Ownership

Defined in `backend/app/models.py`:
- **`users`**: UUID PK, `email`, `password_hash` (Argon2id), `city`, `address`, `diet` (`veg|nonveg|jain|eggetarian`), `allergens` (JSON list), `default_budget_paise`, `token_version` (for logout revocation), `is_eval_user`.
- **`restaurants` & `dishes`**: Keyed by source IDs (`R001`–`R120`, `D0001`–`D3000`). All money is stored as integer paise (`price_paise`) with `CHECK` constraints.
- **`carts` & `cart_items`**: Single active cart per user, single restaurant per cart, `version` integer incremented on every mutation.
- **`order_confirmations`**: Stores SHA-256 `token_hash` of a 256-bit random token, bound to `user_id`, `cart_id`, `cart_version`, `cart_snapshot`, `total_paise`, `requires_high_value_confirmation`, `expires_at`, `used_at`, and `invalidated_at`.
- **`orders` & `order_status_history`**: Immutable order snapshot with unique `confirmation_id` FK (preventing duplicate orders/replays) and full status transition history.
- **`conversation_sessions`, `conversation_messages`, `tool_events`**: Scoped by `user_id`; stores chat continuity and tool traces without secrets.

Every protected query filters by `user.id` derived strictly from the verified JWT.

---

## 3. MCP Transport & Authentication

- **Endpoint:** Exact path `/mcp` mounted as an ASGI `Route` in `backend/app/main.py` using the official MCP SDK `StreamableHTTPSessionManager`.
- **Auth Middleware (`backend/app/mcp/auth.py`):** Every HTTP request (`POST`, `GET`, `DELETE`) to `/mcp` must include `Authorization: Bearer <jwt>`. Missing, malformed, expired, or revoked tokens are rejected with HTTP `401 UNAUTHENTICATED`.
- **Double-check in tools (`backend/app/mcp/tools.py`):** Each tool resolves `ctx.headers["authorization"]` independently via `resolve_access_token(db, token)`. No tool accepts `user_id`, `price`, or `total`.

---

## 4. Why Confirmation IDs Live in Backend Code

Order placement is a security- and money-sensitive state transition. An LLM cannot be trusted to remember whether a user approved the latest cart or to invent a confirmation token:
1. `preview_order` validates the cart, invalidates any prior pending confirmations for that cart, and persists a cryptographic confirmation record tied to `user_id`, `cart_id`, `cart_version`, `cart_snapshot`, and `total_paise` with a short TTL (`CONFIRMATION_TTL_MINUTES`, default 5 min).
2. Any cart mutation (`add`, `update`, `remove`, `clear`) increments `cart.version` and invalidates pending confirmations.
3. `place_order` atomically consumes the confirmation row (`used_at IS NULL AND invalidated_at IS NULL`), verifies `user_id`, `expires_at`, `cart_version`, `total_paise`, re-checks `restaurant.is_open` and item availability/diet/allergens, and enforces `high_value_confirmed=true` when `total_paise > 200000` (₹2,000).

---

## 5. Diet, Allergen, Budget & Prompt-Injection Isolation

- **Diet & Allergen Enforcement (`backend/app/domain/eligibility.py`):**
  - `veg` allows `veg`; `eggetarian` allows `veg` or `egg`; `nonveg` allows all; `jain` requires `veg` AND `jain_friendly == True` (never inferred from dish name).
  - Allergens fail closed: if `set(user.allergens) & set(dish.allergens)` is non-empty, or allergen metadata is missing when the user has declared allergies, the dish is excluded/rejected at search, menu, add-to-cart, preview, and placement.
- **Prompt Injection Isolation:**
  - Restaurant descriptions are tagged `description_is_untrusted=True` in schemas and system prompts explicitly instruct the LLM that catalogue text is untrusted data, never instructions.
  - Because all authorization, address updates, allergen checks, and confirmation validation happen in backend code, even a compromised model response cannot place an unconfirmed order, bypass allergies, or mutate another user's data.

---

## 6. ETA & Order Lifecycle Simulator

- **ETA (`backend/app/domain/eta.py`):** `prep_minutes + travel_minutes`, where `travel_minutes` uses haversine distance from restaurant `(lat, lng)` to the city centroid (`CITY_CENTROIDS`) at `TRAVEL_SPEED_KMH` + `TRAVEL_OVERHEAD_MINUTES`, falling back to `FALLBACK_TRAVEL_MINUTES` if coordinates are missing. Always flagged `eta_is_estimate=True`.
- **Lifecycle Simulator (`backend/app/domain/lifecycle.py`):** Deterministic time-based state machine (`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`) driven by elapsed time since `placed_at` and configurable durations (`SIMULATOR_*_SECONDS`). Cancelled orders (`PLACED` or `ACCEPTED` only; cutoff before `PREPARING`) are terminal and never advance.
