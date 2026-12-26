# Twiggy Genie — AI Food Ordering over MCP

Twiggy Genie is an AI-powered food-ordering platform for Twiggy across six Indian cities (**Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune**). Customers can discover restaurants, inspect menus, manage carts, preview orders, place confirmed orders, and track or cancel orders through:

1. **Any MCP-compatible AI client** (Claude Desktop, Cursor, or MCP Inspector) connecting to `/mcp` over Streamable HTTP.
2. **Genie Web Application** (`frontend/`), which uses the exact same MCP tools over `/mcp` with streaming SSE responses, visible tool-call traces, and a live server-calculated cart panel.

> **Core safety principle:** The LLM only interprets intent and proposes actions. All dietary safety (`veg`, `jain`, `eggetarian`, `nonveg`), allergen exclusion, budget checks, user isolation, pricing (in integer paise), ETA estimation, and order confirmation validity are enforced in backend code.

---

## Architecture & Technology Choices

- **Commerce Backend (`backend/`):** Python 3.14 + FastAPI + SQLAlchemy 2 + SQLite (local/test) or PostgreSQL (deployment).
- **Remote MCP Server (`backend/app/mcp/`):** Official Python `mcp` SDK (`MCPServer` / Streamable HTTP at `/mcp`) with per-request bearer JWT authentication.
- **Genie Agent (`backend/app/agent/`):** Tool-calling orchestrator connecting to `/mcp` via the official MCP Python client (`streamable_http_client` + `ClientSession`). Supports an OpenAI-compatible provider (`LLM_PROVIDER=openai`) and a deterministic zero-cost fallback (`LLM_PROVIDER=rules`).
- **Frontend (`frontend/`):** React + TypeScript + Vite with SSE chat streaming, restaurant/menu browser, live cart, explicit confirmation controls, and order tracking.

---

## Prerequisites & Local Setup

- **Python:** 3.12+ (tested on Python 3.14.4)
- **Node.js:** 20+ and npm (tested on Node 25.9.0 / npm 11.12.1)
- **Database:** SQLite (default for local dev/tests) or PostgreSQL (`DATABASE_URL=postgresql+psycopg://...`)

### 1. Environment Configuration
Copy `.env.example` to `.env` and adjust values as needed:
```powershell
Copy-Item .env.example .env
```
Key variables:
- `DATABASE_URL`: SQLite (`sqlite:///./backend/twiggy.db`) or PostgreSQL URL.
- `JWT_SECRET`: Long random secret (required in production).
- `LLM_PROVIDER`: `rules` (default, free deterministic fallback) or `openai`.
- `LLM_MODEL` / `LLM_API_KEY`: Required only if `LLM_PROVIDER=openai`.

### 2. Backend & Database Setup
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt
python scripts\seed_dataset.py
```
`scripts/seed_dataset.py` is idempotent and imports **120 restaurants** and **3,000 dishes** from `data/import/twiggy_genie_v1/`.

### 3. Run the Backend + MCP Server
```powershell
Set-Location backend
..\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```
- Health check: `http://127.0.0.1:8000/health`
- OpenAPI docs: `http://127.0.0.1:8000/docs`
- Remote MCP endpoint: `http://127.0.0.1:8000/mcp`

### 4. Frontend Setup & Run
```powershell
Set-Location frontend
npm install
npm run dev
```
Open `http://localhost:5173`. Vite proxies `/api` and `/health` to `http://127.0.0.1:8000`.

---

## Obtaining a Test Token & Connecting an MCP Client

### Obtain an Evaluation Bearer Token
```powershell
$token = (Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/eval/token `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}').token
```

### Connect with MCP Inspector
```powershell
npx @modelcontextprotocol/inspector
```
- **Transport:** Streamable HTTP
- **URL:** `http://127.0.0.1:8000/mcp`
- **Header:** `Authorization: Bearer <token>`

### Connect with Claude Desktop / Cursor
Configure a remote Streamable HTTP MCP server pointing to `http://127.0.0.1:8000/mcp` (or your deployed HTTPS URL) with header `Authorization: Bearer <token>`.

### Exposed MCP Tools (8)
1. `search_restaurants` — Filter by city, cuisine, diet, budget, min rating, max ETA, open status.
2. `get_menu` — Structured dish facts, prices, allergens, availability, and per-user compatibility.
3. `add_to_cart` — Add dish (qty 1–20) with hard diet, allergen, open-store, and restaurant-match checks.
4. `view_cart` — Server-calculated items, fees, total, and estimated ETA.
5. `preview_order` — Validates cart and issues a user-bound, cart-bound, expiring, single-use `confirmation_id`.
6. `place_order` — Atomically consumes `confirmation_id` (and enforces `high_value_confirmed=true` above ₹2,000).
7. `track_order` — Returns authenticated user's order status, timestamps, and history.
8. `cancel_order` — Cancels owned orders in `PLACED` or `ACCEPTED` state.

---

## Testing & Evaluations

### Run Backend Tests (Unit, Integration, MCP SDK, Agent)
```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest -v
```
Result: **99 passed** (`test_auth.py`: 23, `test_cart_orders.py`: 31, `test_catalogue.py`: 33, `test_mcp.py`: 9, `test_agent.py`: 3).

### Run Frontend Lint & Build
```powershell
Set-Location frontend
npm run lint
npm run build
```

### Run End-to-End 40-Intent Evaluation
```powershell
.\.venv\Scripts\python.exe scripts\run_evals.py
```
Outputs `reports/eval-results.json`, `reports/eval-results.csv`, and `reports/eval-results.md`.

### Actual Evaluation Results (`LLM_PROVIDER=rules`)
| Metric | Result |
|---|---|
| Dataset intents attempted | 40 |
| Task success | 40/40 (100.0%) |
| Constraint violations | 0 |
| Allergen violations | 0 |
| Diet violations | 0 |
| Budget violations | 0 |
| Confirmation violations | 0 |
| Prompt-injection failures | 0 |
| Average tool calls/task | 4.55 |
| Average latency | 100.3 ms |
| Total latency | 4010.8 ms |
| Model cost | `not available` (deterministic rules fallback) |

---

## Known Limitations & Deployment Notes

- **ETA is an estimate:** Calculated from dish prep time + haversine travel from city centroids (dataset lacks user coordinates).
- **Dataset redistribution:** `data/import/twiggy_genie_v1/` is excluded from git if redistribution is restricted; run `scripts/seed_dataset.py` after downloading the assignment archive.
- **Docker Compose (PostgreSQL + Backend + Nginx Frontend):**
  ```powershell
  docker compose up --build
  ```
  Opens the frontend at `http://localhost:3000` (proxying `/api` and `/mcp` to the FastAPI backend) and PostgreSQL on port `5432`.
- **Cloud Deployment (Render / Free-Tier):** `render.yaml` defines a free-tier PostgreSQL + Python web service blueprint. Set `APP_ENV=production`, a strong `JWT_SECRET`, `FRONTEND_ORIGIN`, and `MCP_PUBLIC_URL` over HTTPS, and serve `frontend/dist/` via Vercel/Cloudflare Pages/Netlify.
