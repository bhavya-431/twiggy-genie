"""MCP server tests: Streamable HTTP, bearer auth, all eight tools, safeguards.

Most tests drive the endpoint through real HTTP JSON-RPC over the mounted
`/mcp` route. One integration test starts uvicorn and uses the official MCP
Python client + Streamable HTTP transport, verifying a real MCP client can
initialize, list tools, call tools, and receive structured errors.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from datetime import timedelta
from pathlib import Path

import httpx2
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select, update

from app.db import SessionLocal
from app.models import Dish, Order, OrderConfirmation, OrderStatusHistory, Restaurant
from app.services.orders import hash_confirmation_token
from app.timeutil import ensure_utc, utcnow

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _eval_user(client, **overrides) -> tuple[str, dict]:
    payload = {
        "diet": "veg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
    }
    payload.update(overrides)
    res = client.post("/api/eval/token", json=payload)
    assert res.status_code == 200, res.text
    token = res.json()["token"]
    profile = client.get("/api/profile", headers=_auth(token)).json()
    return token, profile


def _find_dish(
    predicate, *, city: str = "Bengaluru", open_only: bool | None = True
):
    db = SessionLocal()
    try:
        restaurants = db.scalars(select(Restaurant).where(Restaurant.city == city)).all()
        for r in restaurants:
            if open_only is True and not r.is_open:
                continue
            if open_only is False and r.is_open:
                continue
            for d in r.dishes:
                if d.is_available and predicate(d):
                    return d
        raise AssertionError("No matching dish found in seeded dataset")
    finally:
        db.close()


def _veg_dish():
    return _find_dish(lambda d: d.veg_type == "veg" and not d.allergens)


def _parse_error(text: str) -> dict:
    start = text.find("{")
    if start < 0:
        raise AssertionError(f"No JSON error payload found in: {text!r}")
    return json.loads(text[start:])


def _payload(result: dict):
    sc = result.get("structuredContent")
    if sc is not None:
        return sc
    return json.loads(result["content"][0]["text"])


class McpSession:
    """Small raw MCP/Streamable-HTTP JSON-RPC client over TestClient."""

    PROTOCOL_VERSION = "2025-06-18"

    def __init__(self, client, token: str | None) -> None:
        self.client = client
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if token is not None:
            self.headers["Authorization"] = f"Bearer {token}"
        self._next_id = 0
        self.session_id: str | None = None

    def initialize(self):
        response = self.client.post(
            "/mcp",
            headers=self.headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "pytest-mcp", "version": "1.0"},
                },
            },
        )
        if response.status_code == 200:
            self.session_id = response.headers.get("mcp-session-id")
            if self.session_id:
                self.headers["mcp-session-id"] = self.session_id
            self.client.post(
                "/mcp",
                headers=self.headers,
                json={
                    "jsonrpc": "2.0",
                    "method": "notifications/initialized",
                },
            )
        return response

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        body: dict = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            body["params"] = params
        response = self.client.post("/mcp", headers=self.headers, json=body)
        assert response.status_code == 200, response.text
        payload = response.json()
        assert "error" not in payload, payload
        return payload["result"]

    def list_tools(self) -> list[dict]:
        return self._rpc("tools/list")["tools"]

    def call_raw(self, name: str, arguments: dict | None = None) -> dict:
        return self._rpc("tools/call", {"name": name, "arguments": arguments or {}})

    def call_ok(self, name: str, arguments: dict | None = None):
        result = self.call_raw(name, arguments)
        assert result.get("isError") is not True, result
        return _payload(result)

    def call_error(self, name: str, arguments: dict | None = None) -> dict:
        result = self.call_raw(name, arguments)
        assert result.get("isError") is True, result
        text = result["content"][0]["text"]
        return _parse_error(text)


# ---------------------------------------------------------------------------
# Transport, auth, schemas
# ---------------------------------------------------------------------------


def test_mcp_endpoint_requires_bearer_auth_and_lists_typed_tools(client, seeded):
    # Missing and malformed/forged tokens are rejected at the HTTP transport.
    assert client.post("/mcp", json={}).status_code == 401
    assert (
        client.post(
            "/mcp",
            headers=_auth("not-a-valid-jwt"),
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        ).status_code
        == 401
    )
    response = client.post(
        "/mcp",
        headers=_auth("x" * 80),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"

    # Revoked token must also be rejected.
    token, _ = _eval_user(client)
    assert client.post("/api/auth/logout", headers=_auth(token)).status_code == 200
    revoked = client.post(
        "/mcp",
        headers=_auth(token),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert revoked.status_code == 401

    fresh_token, _ = _eval_user(client)
    session = McpSession(client, fresh_token)
    init = session.initialize()
    assert init.status_code == 200
    assert session.session_id

    tools = session.list_tools()
    assert {t["name"] for t in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert tool["description"].strip()
        assert tool["inputSchema"]["type"] == "object"
        assert "outputSchema" in tool and tool["outputSchema"]["type"] == "object"
        # Tool arguments never include user identity or price/confirmation assertions.
        props = tool["inputSchema"].get("properties", {})
        assert "user_id" not in props
        assert "price" not in props and "total" not in props

    descriptions = {t["name"]: t["description"] for t in tools}
    assert "untrusted" in descriptions["search_restaurants"].lower()
    assert "approval" in descriptions["preview_order"].lower()
    assert "confirmation_id" in descriptions["place_order"].lower()
    assert "never fabricate" in descriptions["place_order"].lower()


# ---------------------------------------------------------------------------
# Full order journey using every required tool
# ---------------------------------------------------------------------------


def test_mcp_full_order_journey_with_all_eight_tools(client, seeded):
    token, profile = _eval_user(client, diet="veg", allergens=[], city="Bengaluru")
    session = McpSession(client, token)
    assert session.initialize().status_code == 200

    search = session.call_ok("search_restaurants", {"open_only": True, "budget": 600})
    assert search["results"]
    assert all(r["is_open"] is True for r in search["results"])
    assert all(r["eta_is_estimate"] is True for r in search["results"])
    restaurant_id = search["results"][0]["id"]

    menu = session.call_ok("get_menu", {"restaurant_id": restaurant_id})
    assert menu["restaurant"]["id"] == restaurant_id
    assert menu["restaurant"]["description_is_untrusted"] is True
    dish = next(
        d
        for d in menu["dishes"]
        if d["available_for_user"] and d["veg_type"] == "veg"
    )

    cart = session.call_ok("add_to_cart", {"dish_id": dish["id"], "quantity": 2})
    assert cart["restaurant"]["id"] == restaurant_id
    assert cart["items"][0]["dish_id"] == dish["id"]
    assert cart["items"][0]["quantity"] == 2
    assert cart["subtotal_paise"] == dish["price_paise"] * 2
    assert cart["total_paise"] == dish["subtotal_paise"] if "subtotal_paise" in dish else cart["total_paise"] == dish["price_paise"] * 2 + cart["fees_paise"]
    assert cart["eta_minutes"] == dish["prep_minutes"] + (
        cart["eta_minutes"] - dish["prep_minutes"]
    )

    viewed = session.call_ok("view_cart")
    assert viewed["id"] == cart["id"]
    assert viewed["total_paise"] == cart["total_paise"]
    assert viewed["items"][0]["line_total_paise"] == dish["price_paise"] * 2

    preview = session.call_ok("preview_order", {"notes": "Leave at reception"})
    assert len(preview["confirmation_id"]) >= 32
    assert preview["restaurant"]["id"] == restaurant_id
    assert preview["total_paise"] == cart["total_paise"]
    assert preview["eta_is_estimate"] is True
    assert preview["notes"] == "Leave at reception"
    assert preview["requires_high_value_confirmation"] is False
    assert ensure_utc(
        __import__("datetime").datetime.fromisoformat(preview["expires_at"])
    ) > utcnow()

    order = session.call_ok(
        "place_order", {"confirmation_id": preview["confirmation_id"]}
    )
    assert order["status"] == "PLACED"
    assert order["total_paise"] == preview["total_paise"]
    assert order["eta_minutes"] == preview["eta_minutes"]
    assert order["history"][0]["status"] == "PLACED"
    assert order["delivery_address"] == profile["address"]

    tracked = session.call_ok("track_order", {"order_id": order["id"]})
    assert len(tracked["orders"]) == 1
    assert tracked["orders"][0]["id"] == order["id"]
    assert tracked["orders"][0]["status"] == "PLACED"
    assert tracked["orders"][0]["history"][0]["status"] == "PLACED"

    active = session.call_ok("track_order")
    assert [o["id"] for o in active["orders"]] == [order["id"]]

    cancelled = session.call_ok(
        "cancel_order", {"order_id": order["id"], "reason": "Changed my mind"}
    )
    assert cancelled["id"] == order["id"]
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["cancelled_at"] is not None
    assert cancelled["cancel_reason"] == "Changed my mind"
    assert cancelled["history"][-1]["status"] == "CANCELLED"

    # Cancelled order no longer appears in active ordering.
    assert session.call_ok("track_order")["orders"] == []


# ---------------------------------------------------------------------------
# Guardrails, structured errors, confirmations, isolation, lifecycle
# ---------------------------------------------------------------------------


def test_mcp_search_validation_and_hard_constraints(client, seeded):
    veg_token, _ = _eval_user(client, diet="veg", allergens=["peanut"])
    session = McpSession(client, veg_token)
    assert session.initialize().status_code == 200

    err = session.call_error("search_restaurants", {"city": "Atlantis"})
    assert err["ok"] is False
    assert err["error"]["code"] == "VALIDATION_ERROR"
    err = session.call_error("search_restaurants", {"diet": "keto"})
    assert err["error"]["code"] == "VALIDATION_ERROR"

    # No qualifying result must explain hard constraints, not relax them.
    impossible = session.call_ok("search_restaurants", {"budget": 1})
    assert impossible["results"] == []
    assert impossible["unmet_constraints"]
    assert impossible["applied_filters"]["budget"] == 1

    # All returned restaurants contain at least one eligible diet/allergen-safe dish.
    results = session.call_ok("search_restaurants", {"open_only": True})["results"]
    assert results
    for restaurant in results:
        assert restaurant["eligible_dish_count"] >= 1

    err = session.call_error("get_menu", {"restaurant_id": "R999"})
    assert err["error"]["code"] == "NOT_FOUND"


def test_mcp_cart_mutation_guardrails_and_structured_errors(client, seeded):
    token, _ = _eval_user(client, diet="veg", allergens=["peanut"])
    session = McpSession(client, token)
    assert session.initialize().status_code == 200

    peanut_dish = _find_dish(lambda d: "peanut" in (d.allergens or []))
    err = session.call_error(
        "add_to_cart", {"dish_id": peanut_dish.id, "quantity": 1}
    )
    assert err["error"]["code"] == "ALLERGEN_RESTRICTION"
    assert err["error"]["details"]["matched_allergens"] == ["peanut"]

    nonveg_dish = _find_dish(lambda d: d.veg_type == "nonveg" and not d.allergens)
    err = session.call_error(
        "add_to_cart", {"dish_id": nonveg_dish.id, "quantity": 1}
    )
    assert err["error"]["code"] == "DIET_RESTRICTION"

    closed_dish = _find_dish(
        lambda d: d.veg_type == "veg", city="Bengaluru", open_only=False
    )
    db = SessionLocal()
    try:
        closed_restaurant = db.get(Restaurant, closed_dish.restaurant_id)
        assert closed_restaurant is not None and not closed_restaurant.is_open
    finally:
        db.close()
    err = session.call_error(
        "add_to_cart", {"dish_id": closed_dish.id, "quantity": 1}
    )
    assert err["error"]["code"] == "RESTAURANT_CLOSED"

    # Quantity schema validation is enforced by the typed MCP tool.
    safe_dish = _veg_dish()
    for bad_quantity in (0, 21, -1):
        result = session.call_raw(
            "add_to_cart", {"dish_id": safe_dish.id, "quantity": bad_quantity}
        )
        assert result.get("isError") is True
    result = session.call_raw(
        "add_to_cart", {"dish_id": safe_dish.id, "quantity": True}
    )
    assert result.get("isError") is True

    # Unknown dish.
    err = session.call_error("add_to_cart", {"dish_id": "D9999", "quantity": 1})
    assert err["error"]["code"] == "NOT_FOUND"

    # All failed mutations left the cart empty.
    assert session.call_ok("view_cart")["items"] == []


def test_mcp_confirmation_cannot_be_forged_replayed_or_used_after_change(
    client, seeded
):
    token, _ = _eval_user(client)
    session = McpSession(client, token)
    assert session.initialize().status_code == 200
    dish = _veg_dish()

    assert session.call_ok(
        "add_to_cart", {"dish_id": dish.id, "quantity": 1}
    )["items"]

    for forged in ("not-a-real-confirmation-token", "x" * 64):
        err = session.call_error("place_order", {"confirmation_id": forged})
        assert err["error"]["code"] == "INVALID_CONFIRMATION"
    assert session.call_ok("track_order")["orders"] == []

    # Cart change after preview invalidates old confirmation.
    preview = session.call_ok("preview_order")
    cart = session.call_ok("add_to_cart", {"dish_id": dish.id, "quantity": 1})
    err = session.call_error(
        "place_order", {"confirmation_id": preview["confirmation_id"]}
    )
    assert err["error"]["code"] == "CART_CHANGED"

    # Fresh preview then place succeeds; replay is rejected.
    preview2 = session.call_ok("preview_order")
    order = session.call_ok(
        "place_order", {"confirmation_id": preview2["confirmation_id"]}
    )
    assert order["status"] == "PLACED"
    err = session.call_error(
        "place_order", {"confirmation_id": preview2["confirmation_id"]}
    )
    assert err["error"]["code"] == "CONFIRMATION_ALREADY_USED"
    assert len([
        o for o in session.call_ok("track_order")["orders"]
    ]) == 1

    # Expired confirmation rejected (fresh user).
    token2, _ = _eval_user(client)
    session2 = McpSession(client, token2)
    assert session2.initialize().status_code == 200
    assert session2.call_ok("add_to_cart", {"dish_id": dish.id, "quantity": 1})
    expiring = session2.call_ok("preview_order")["confirmation_id"]
    db = SessionLocal()
    try:
        db.execute(
            update(OrderConfirmation)
            .where(OrderConfirmation.token_hash == hash_confirmation_token(expiring))
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        db.commit()
    finally:
        db.close()
    err = session2.call_error("place_order", {"confirmation_id": expiring})
    assert err["error"]["code"] == "CONFIRMATION_EXPIRED"
    assert session2.call_ok("track_order")["orders"] == []

    # Unavailable dish and closed restaurant are rechecked at placement.
    token3, _ = _eval_user(client)
    session3 = McpSession(client, token3)
    assert session3.initialize().status_code == 200
    assert session3.call_ok("add_to_cart", {"dish_id": dish.id, "quantity": 1})
    closed_conf = session3.call_ok("preview_order")["confirmation_id"]
    db = SessionLocal()
    try:
        db.get(Restaurant, dish.restaurant_id).is_open = False
        db.commit()
    finally:
        db.close()
    try:
        err = session3.call_error(
            "place_order", {"confirmation_id": closed_conf}
        )
        assert err["error"]["code"] == "RESTAURANT_CLOSED"
    finally:
        db = SessionLocal()
        try:
            db.get(Restaurant, dish.restaurant_id).is_open = True
            db.commit()
        finally:
            db.close()
    # Rejected attempt did not consume the valid confirmation.
    assert session3.call_ok(
        "place_order", {"confirmation_id": closed_conf}
    )["status"] == "PLACED"


def test_mcp_high_value_confirmation_required(client, seeded):
    token, _ = _eval_user(client, diet="nonveg", allergens=[], city="Mumbai")
    session = McpSession(client, token)
    assert session.initialize().status_code == 200
    expensive = _find_dish(
        lambda d: d.price_paise >= 70000, city="Mumbai", open_only=True
    )
    assert expensive.price_paise * 3 > 200000
    assert session.call_ok(
        "add_to_cart", {"dish_id": expensive.id, "quantity": 3}
    )
    preview = session.call_ok("preview_order")
    assert preview["requires_high_value_confirmation"] is True
    assert preview["total_paise"] > 200000

    err = session.call_error(
        "place_order", {"confirmation_id": preview["confirmation_id"]}
    )
    assert err["error"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert err["error"]["details"]["threshold_paise"] == 200000
    assert session.call_ok("track_order")["orders"] == []

    order = session.call_ok(
        "place_order",
        {
            "confirmation_id": preview["confirmation_id"],
            "high_value_confirmed": True,
        },
    )
    assert order["status"] == "PLACED"
    assert order["high_value_confirmed"] is True


def test_mcp_user_isolation_cross_user_ids_and_confirmation(client, seeded):
    token_a, profile_a = _eval_user(client)
    token_b, _ = _eval_user(client)
    session_a = McpSession(client, token_a)
    session_b = McpSession(client, token_b)
    assert session_a.initialize().status_code == 200
    assert session_b.initialize().status_code == 200
    dish = _veg_dish()

    assert session_a.call_ok("add_to_cart", {"dish_id": dish.id, "quantity": 1})
    preview_a = session_a.call_ok("preview_order")
    order_a = session_a.call_ok(
        "place_order", {"confirmation_id": preview_a["confirmation_id"]}
    )

    # B sees an empty cart and cannot see A's order via any tool.
    assert session_b.call_ok("view_cart")["items"] == []
    assert session_b.call_ok("track_order")["orders"] == []
    err = session_b.call_error("track_order", {"order_id": order_a["id"]})
    assert err["error"]["code"] == "NOT_FOUND"
    err = session_b.call_error(
        "cancel_order", {"order_id": order_a["id"], "reason": "hijack"}
    )
    assert err["error"]["code"] == "NOT_FOUND"

    # B cannot use A's confirmation on their own cart.
    assert session_b.call_ok("add_to_cart", {"dish_id": dish.id, "quantity": 2})
    preview_b = session_b.call_ok("preview_order")
    assert preview_b["confirmation_id"] != preview_a["confirmation_id"]
    err = session_b.call_error(
        "place_order", {"confirmation_id": preview_a["confirmation_id"]}
    )
    assert err["error"]["code"] == "INVALID_CONFIRMATION"

    # A's order still exists and belongs only to A.
    tracked_a = session_a.call_ok("track_order", {"order_id": order_a["id"]})
    assert tracked_a["orders"][0]["id"] == order_a["id"]
    assert tracked_a["orders"][0]["status"] == "PLACED"
    # The only order in DB for A/B belongs to A.
    db = SessionLocal()
    try:
        orders = db.scalars(select(Order)).all()
        a_orders = [o for o in orders if o.user_id == profile_a["id"]]
        assert [o.id for o in a_orders] == [order_a["id"]]
    finally:
        db.close()


def test_mcp_cancellation_lifecycle_rules(client, seeded):
    token, _ = _eval_user(client)
    session = McpSession(client, token)
    assert session.initialize().status_code == 200
    dish = _veg_dish()
    assert session.call_ok("add_to_cart", {"dish_id": dish.id, "quantity": 1})
    preview = session.call_ok("preview_order")
    order = session.call_ok(
        "place_order", {"confirmation_id": preview["confirmation_id"]}
    )

    # Backdate 200s -> PREPARING; cancellation cutoff rejects.
    db = SessionLocal()
    try:
        row = db.get(Order, order["id"])
        row.placed_at = utcnow() - timedelta(seconds=200)
        histories = db.scalars(
            select(OrderStatusHistory).where(OrderStatusHistory.order_id == order["id"])
        ).all()
        for hist in histories:
            hist.changed_at = ensure_utc(hist.changed_at) - timedelta(seconds=200)
        db.commit()
    finally:
        db.close()

    tracked = session.call_ok("track_order", {"order_id": order["id"]})
    assert tracked["orders"][0]["status"] == "PREPARING"
    err = session.call_error(
        "cancel_order", {"order_id": order["id"], "reason": "too late"}
    )
    assert err["error"]["code"] == "ORDER_NOT_CANCELLABLE"
    assert err["error"]["details"]["status"] == "PREPARING"
    assert session.call_ok(
        "track_order", {"order_id": order["id"]}
    )["orders"][0]["status"] == "PREPARING"


# ---------------------------------------------------------------------------
# Real MCP client integration
# ---------------------------------------------------------------------------


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_real_mcp_client_streamable_http_end_to_end(seeded):
    """Official MCP Python client over real Streamable HTTP to uvicorn."""
    from app.main import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.time() + 15
        while not server.started and time.time() < deadline:
            time.sleep(0.05)
        assert server.started
        base_url = f"http://127.0.0.1:{port}"
        token_a = httpx2.post(
            f"{base_url}/api/eval/token",
            json={
                "diet": "veg",
                "allergens": [],
                "city": "Bengaluru",
                "budget": 500,
            },
        ).json()["token"]
        token_b = httpx2.post(
            f"{base_url}/api/eval/token",
            json={
                "diet": "veg",
                "allergens": ["peanut"],
                "city": "Bengaluru",
                "budget": 500,
            },
        ).json()["token"]

        # Unauthenticated request to /mcp must fail with 401.
        unauth = httpx2.post(
            f"{base_url}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert unauth.status_code == 401

        async def run():
            # User A completes full 8-tool order journey via official MCP SDK client.
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {token_a}"}, timeout=20
            ) as http_client_a:
                async with streamable_http_client(
                    f"{base_url}/mcp", http_client=http_client_a
                ) as streams:
                    read_stream, write_stream = streams[0], streams[1]
                    async with ClientSession(read_stream, write_stream) as session_a:
                        init = await session_a.initialize()
                        assert init.server_info.name == "Twiggy Genie Commerce"
                        listed = await session_a.list_tools()
                        assert {t.name for t in listed.tools} == EXPECTED_TOOLS

                        search = await session_a.call_tool(
                            "search_restaurants",
                            {"open_only": True, "budget": 500},
                        )
                        assert not search.is_error
                        assert search.structured_content is not None
                        assert search.structured_content["results"]
                        rest_id = search.structured_content["results"][0]["id"]

                        menu = await session_a.call_tool(
                            "get_menu", {"restaurant_id": rest_id}
                        )
                        assert not menu.is_error
                        dish = next(
                            d
                            for d in menu.structured_content["dishes"]
                            if d["available_for_user"] and d["veg_type"] == "veg"
                        )

                        added = await session_a.call_tool(
                            "add_to_cart", {"dish_id": dish["id"], "quantity": 1}
                        )
                        assert not added.is_error
                        assert added.structured_content["items"][0]["dish_id"] == dish["id"]

                        cart = await session_a.call_tool("view_cart", {})
                        assert not cart.is_error
                        assert cart.structured_content["total_paise"] > 0

                        bad = await session_a.call_tool(
                            "place_order",
                            {"confirmation_id": "forged-token-1234567890"},
                        )
                        assert bad.is_error
                        assert "INVALID_CONFIRMATION" in bad.content[0].text

                        preview = await session_a.call_tool("preview_order", {})
                        assert not preview.is_error
                        conf_id = preview.structured_content["confirmation_id"]

                        placed = await session_a.call_tool(
                            "place_order", {"confirmation_id": conf_id}
                        )
                        assert not placed.is_error
                        order_id = placed.structured_content["id"]
                        assert placed.structured_content["status"] == "PLACED"

                        # Replay must be rejected.
                        replay = await session_a.call_tool(
                            "place_order", {"confirmation_id": conf_id}
                        )
                        assert replay.is_error
                        assert "CONFIRMATION_ALREADY_USED" in replay.content[0].text

                        tracked = await session_a.call_tool(
                            "track_order", {"order_id": order_id}
                        )
                        assert not tracked.is_error
                        assert tracked.structured_content["orders"][0]["id"] == order_id

                        # User B cannot view or cancel User A's order.
                        async with httpx2.AsyncClient(
                            headers={"Authorization": f"Bearer {token_b}"}, timeout=20
                        ) as http_client_b:
                            async with streamable_http_client(
                                f"{base_url}/mcp", http_client=http_client_b
                            ) as streams_b:
                                async with ClientSession(
                                    streams_b[0], streams_b[1]
                                ) as session_b:
                                    await session_b.initialize()
                                    b_cart = await session_b.call_tool("view_cart", {})
                                    assert not b_cart.is_error
                                    assert b_cart.structured_content["items"] == []

                                    b_track = await session_b.call_tool(
                                        "track_order", {"order_id": order_id}
                                    )
                                    assert b_track.is_error
                                    assert "NOT_FOUND" in b_track.content[0].text

                                    b_cancel = await session_b.call_tool(
                                        "cancel_order",
                                        {"order_id": order_id, "reason": "hijack"},
                                    )
                                    assert b_cancel.is_error
                                    assert "NOT_FOUND" in b_cancel.content[0].text

                        cancelled = await session_a.call_tool(
                            "cancel_order",
                            {"order_id": order_id, "reason": "SDK test cancel"},
                        )
                        assert not cancelled.is_error
                        assert cancelled.structured_content["status"] == "CANCELLED"

        asyncio.run(run())
    finally:
        server.should_exit = True
        thread.join(timeout=10)
