"""Deterministic rules-based Genie agent orchestrator over MCP tools.

Provides a zero-cost, reproducible fallback when `LLM_PROVIDER=rules` (or when
no external LLM API key is configured). Every commerce read and mutation goes
through `McpToolRunner` (`/mcp`), never bypassing backend rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..constants import CITIES, CUISINES
from ..models import User
from ..services.cart import clear_cart_service, remove_cart_item_service
from .mcp_client import McpToolRunner

EventEmitter = Callable[[str, dict[str, Any]], Awaitable[None]]

_AFFIRMATIVE_RE = re.compile(
    r"^\s*(yes|yep|yeah|confirm|confirm\s+(?:the\s+)?order|place\s+(?:the\s+)?order|go ahead|proceed|"
    r"approve|ok(?:ay)?,?\s*(?:place|confirm|go ahead|order|yes)|"
    r"yes,?\s*(?:please|confirm|place|order))\s*[!.]*\s*$",
    re.IGNORECASE,
)
_HIGH_VALUE_AFFIRMATIVE_RE = re.compile(
    r"(confirm\s+high[\s-]*value|high[\s-]*value\s+confirm|above\s*2000|"
    r"over\s*2000|yes.*2000|confirm\s+anyway)",
    re.IGNORECASE,
)
_AMBIGUOUS_RE = re.compile(
    r"^\s*(something\s+(nice|good|tasty|yummy)|anything|surprise\s+me|"
    r"get\s+me\s+something(?:\s+good|\s+nice)?|order\s+food|hungry|food)\s*[!?.]*\s*$",
    re.IGNORECASE,
)
_QTY_CHANGE_RE = re.compile(
    r"^\s*(?:make\s+it|change\s+(?:quantity|qty)\s+to|set\s+(?:quantity|qty)\s+to)\s+"
    r"(one|two|three|four|five|six|seven|eight|nine|ten|\d+)\s*[!.]*\s*$",
    re.IGNORECASE,
)
_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_CUISINE_KEYWORDS = {
    "south indian": "South Indian",
    "dosa": "South Indian",
    "idli": "South Indian",
    "chinese": "Chinese",
    "noodles": "Chinese",
    "fried rice": "Chinese",
    "manchurian": "Chinese",
    "street food": "Street Food",
    "chaat": "Street Food",
    "healthy": "Healthy",
    "salad": "Healthy",
    "north indian": "North Indian",
    "paneer": "North Indian",
    "dal": "North Indian",
    "seafood": "Seafood",
    "prawn": "Seafood",
    "fish": "Seafood",
    "biryani": "Biryani",
    "dessert": "Desserts",
    "desserts": "Desserts",
    "sweet": "Desserts",
    "cake": "Desserts",
    "gulab jamun": "Desserts",
    "ice cream": "Desserts",
}

_DISH_ALLERGEN_HINTS = {
    "prawn": "shellfish",
    "shrimp": "shellfish",
    "crab": "shellfish",
    "lobster": "shellfish",
    "egg": "egg",
    "omelette": "egg",
    "peanut": "peanut",
    "paneer": "dairy",
    "cheese": "dairy",
    "milk": "dairy",
    "butter": "dairy",
    "ghee": "dairy",
    "naan": "gluten",
    "roti": "gluten",
    "bread": "gluten",
    "noodle": "gluten",
    "soy": "soy",
    "tofu": "soy",
    "almond": "tree_nut",
    "cashew": "tree_nut",
    "pistachio": "tree_nut",
}

_UNSUPPORTED_CUISINES = {
    "italian": "Italian",
    "italin": "Italian",
    "mexican": "Mexican",
    "thai": "Thai",
    "japanese": "Japanese",
    "sushi": "Japanese",
    "korean": "Korean",
    "continental": "Continental",
    "lebanese": "Lebanese",
    "mediterranean": "Mediterranean",
    "pizza": "Italian",
    "pasta": "Italian",
}

_STOP_KEYWORDS = {
    "order",
    "food",
    "something",
    "under",
    "below",
    "with",
    "without",
    "for",
    "the",
    "and",
    "please",
    "want",
    "get",
    "give",
    "show",
    "arrives",
    "minutes",
    "mins",
    "vegetarian",
    "veg",
    "nonveg",
    "jain",
    "allergic",
    "spicy",
    "mild",
    "light",
    "people",
    "person",
    "office",
    "make",
    "from",
    "whatever",
    "they",
    "recommend",
    "snacks",
    "snack",
    "dinner",
    "lunch",
    "breakfast",
    "meal",
    "peanuts",
    "peanut",
    "dairy",
    "gluten",
    "soy",
    "shellfish",
    "egg",
    "eggs",
    "nuts",
    "that",
    "within",
    "less",
    "than",
    "item",
    "items",
    "dish",
    "dishes",
    "good",
    "nice",
    "tasty",
    "best",
    "one",
    "more",
    "also",
    "too",
    "both",
    "need",
    "have",
    "can",
    "you",
    "find",
    "add",
    "option",
    "options",
    "keep",
    "budget",
    "set",
    "actually",
    "remove",
    "delete",
    "final",
    "order",
}
_NONVEG_KEYWORDS = ("chicken", "mutton", "lamb", "fish", "prawn", "shrimp", "meat", "beef", "pork")
_EGG_KEYWORDS = ("egg", "omelette")


@dataclass
class AgentTurnOutput:
    reply: str
    state: dict[str, Any] = field(default_factory=dict)
    cart: dict[str, Any] | None = None
    preview: dict[str, Any] | None = None
    order: dict[str, Any] | None = None
    restaurants: list[dict[str, Any]] | None = None
    menu: dict[str, Any] | None = None


def _fmt_rupees(paise: int) -> str:
    if paise % 100 == 0:
        return f"₹{paise // 100}"
    return f"₹{paise / 100:.2f}"


def _extract_quantity(text: str) -> int:
    m_x = re.search(r"\b(?:x\s*(\d+)|(\d+)\s*x)\b", text, re.IGNORECASE)
    if m_x:
        val = int(m_x.group(1) or m_x.group(2))
        if 1 <= val <= 20:
            return val
    m = re.search(r"\b(\d+)\s+(?=[a-zA-Z])", text)
    if m:
        val = int(m.group(1))
        if 1 <= val <= 20:
            return val
    m_word = re.search(
        r"\b(two|three|four|five|six|seven|eight|nine|ten)\s+(?=[a-zA-Z])",
        text,
        re.IGNORECASE,
    )
    if m_word:
        raw = m_word.group(1).lower()
        if raw not in {"for"}:
            return _NUMBER_WORDS.get(raw, 1)
    if re.search(r"\bcouple\s+of\b", text, re.IGNORECASE):
        return 2
    m2 = re.search(
        r"\bfor\s+(two|three|four|five|six|seven|eight|nine|ten|\d+)\b",
        text,
        re.IGNORECASE,
    )
    if m2:
        raw = m2.group(1).lower()
        val = _NUMBER_WORDS.get(raw, int(raw) if raw.isdigit() else 2)
        if 1 <= val <= 20:
            return val
    return 1


def _extract_budget(text: str) -> int | None:
    m = re.search(
        r"(?:under|below|less than|within|max|budget(?:\s+of)?)\s*(?:₹|rs\.?|inr)?\s*(\d+)",
        text,
        re.IGNORECASE,
    )
    if m:
        return int(m.group(1))
    return None


def _extract_max_eta(text: str) -> int | None:
    m = re.search(
        r"(?:in|within|under|below)\s*(\d+)\s*(?:min|mins|minutes)\b",
        text,
        re.IGNORECASE,
    )
    if m:
        return int(m.group(1))
    return None


def _extract_city(text: str) -> str | None:
    lower = text.lower()
    for city in CITIES:
        if city.lower() in lower:
            return city
    return None


def _extract_cuisine(text: str) -> str | None:
    lower = text.lower()
    for kw, cuisine in _CUISINE_KEYWORDS.items():
        if kw in lower:
            return cuisine
    for cuisine in CUISINES:
        if cuisine.lower() in lower:
            return cuisine
    return None


def _extract_restaurant_name(text: str) -> str | None:
    m = re.search(r"\bfrom\s+([A-Za-z0-9 '&-]+?)(?:,|\.|whatever|$)", text, re.IGNORECASE)
    if m:
        candidate = m.group(1).strip()
        if candidate and candidate.lower() not in {"a restaurant", "anywhere", "nearby"}:
            return candidate
    return None


def _dish_score(
    dish: dict[str, Any],
    keywords: list[str],
    *,
    want_spicy: bool,
    want_mild: bool,
    want_cheapest: bool = False,
) -> tuple[Any, ...]:
    name_lower = dish["name"].lower()
    kw_hits = sum(1 for kw in keywords if kw in name_lower)
    spice = dish.get("spice_level", 0)
    spice_bonus = 0
    if want_spicy and spice >= 3:
        spice_bonus = 2
    elif want_mild and spice <= 2:
        spice_bonus = 2
    if want_cheapest:
        return (kw_hits, spice_bonus, -dish.get("price_paise", 0), dish.get("rating", 0.0))
    return (kw_hits, spice_bonus, dish.get("rating", 0.0), -dish.get("price_paise", 0))


_PLURAL_STEMS = {
    "biryanis": "biryani",
    "dosas": "dosa",
    "idlis": "idli",
    "idly": "idli",
    "curries": "curry",
    "rolls": "roll",
    "kebabs": "kebab",
    "rotis": "roti",
    "parathas": "paratha",
    "samosas": "samosa",
    "pakoras": "pakora",
    "thalis": "thali",
    "desserts": "dessert",
    "salads": "salad",
    "bowls": "bowl",
    "snacks": "snack",
}


async def run_rules_turn(
    *,
    message: str,
    user: User,
    runner: McpToolRunner,
    session_state: dict[str, Any],
    emit: EventEmitter | None = None,
    db: Any = None,
) -> AgentTurnOutput:
    """Execute one conversational turn using MCP tools and deterministic rules."""
    text = message.strip()
    lower = text.lower()
    state = dict(session_state or {})
    pending = state.get("pending_confirmation")

    # 1. Explicit high-value confirmation or normal order confirmation
    if pending:
        is_hv_needed = bool(pending.get("requires_high_value_confirmation"))
        hv_asked = bool(pending.get("high_value_asked"))
        is_hv_confirm = bool(_HIGH_VALUE_AFFIRMATIVE_RE.search(text))
        is_plain_confirm = bool(_AFFIRMATIVE_RE.match(text))

        if is_hv_confirm or is_plain_confirm:
            if is_hv_needed and not is_hv_confirm and not hv_asked:
                # Ask for the separate explicit high-value confirmation (> Rs 2000).
                pending["high_value_asked"] = True
                state["pending_confirmation"] = pending
                total_str = _fmt_rupees(pending["total_paise"])
                return AgentTurnOutput(
                    reply=(
                        f"This order total is {total_str}, which exceeds ₹2,000. "
                        "Please confirm explicitly that you want to place this high-value order "
                        "(reply 'confirm high value' or click Confirm High-Value Order)."
                    ),
                    state=state,
                    preview=pending,
                )

            if is_hv_needed and (is_hv_confirm or (hv_asked and is_plain_confirm)):
                res = await runner.call_tool(
                    "place_order",
                    {
                        "confirmation_id": pending["confirmation_id"],
                        "high_value_confirmed": True,
                    },
                    purpose="Place high-value confirmed order",
                )
            elif not is_hv_needed and (is_plain_confirm or is_hv_confirm):
                res = await runner.call_tool(
                    "place_order",
                    {
                        "confirmation_id": pending["confirmation_id"],
                        "high_value_confirmed": False,
                    },
                    purpose="Place confirmed order",
                )
            else:
                res = None

            if res is not None:
                if res.ok:
                    order = res.data
                    state.pop("pending_confirmation", None)
                    state["last_order_id"] = order["id"]
                    cart_res = await runner.call_tool("view_cart", {}, purpose="Refresh cart after order")
                    if emit:
                        await emit("order_update", {"order": order})
                        if cart_res.ok:
                            await emit("cart_update", {"cart": cart_res.data})
                    return AgentTurnOutput(
                        reply=(
                            f"Order placed! Order ID: `{order['id']}` — Status: **{order['status']}**, "
                            f"Total: {_fmt_rupees(order['total_paise'])}, "
                            f"Estimated delivery: ~{order['eta_minutes']} mins (estimate)."
                        ),
                        state=state,
                        cart=cart_res.data if cart_res.ok else None,
                        order=order,
                    )
                err = res.error or {}
                state.pop("pending_confirmation", None)
                return AgentTurnOutput(
                    reply=f"Could not place the order ({err.get('code', 'ERROR')}): {err.get('message', 'Please preview again.')}",
                    state=state,
                )

    # 2. Vague "okay" with no active preview
    if lower in {"ok", "okay", "sure", "fine"} and not pending:
        return AgentTurnOutput(
            reply="What would you like to order today? Tell me a cuisine, dish, budget, or delivery time.",
            state=state,
        )

    # 3. Ambiguous food request
    if _AMBIGUOUS_RE.match(text):
        return AgentTurnOutput(
            reply=(
                f"I'd be happy to help! What kind of food are you in the mood for in {user.city} "
                "(for example: South Indian, North Indian, Biryani, Chinese, or Desserts), and do you have a budget or spice preference?"
            ),
            state=state,
        )

    # 4. Order tracking
    if any(p in lower for p in ("where is my order", "track my order", "track order", "order status")):
        res = await runner.call_tool("track_order", {}, purpose="Track active orders")
        if not res.ok:
            return AgentTurnOutput(
                reply=f"Unable to track orders: {(res.error or {}).get('message', 'Unknown error')}",
                state=state,
            )
        orders = res.data.get("orders", [])
        if not orders:
            return AgentTurnOutput(reply="You have no active orders right now.", state=state)
        o = orders[0]
        if emit:
            await emit("order_update", {"order": o})
        return AgentTurnOutput(
            reply=(
                f"Your order `{o['id']}` is currently **{o['status']}** "
                f"(Total: {_fmt_rupees(o['total_paise'])}, ETA estimate: ~{o['eta_minutes']} mins)."
            ),
            state=state,
            order=o,
        )

    # 5. Order cancellation
    if any(p in lower for p in ("cancel my order", "cancel order", "cancel the order")):
        tracked = await runner.call_tool("track_order", {}, purpose="Find active order to cancel")
        orders = tracked.data.get("orders", []) if tracked.ok else []
        if not orders:
            return AgentTurnOutput(reply="You don't have any active orders to cancel.", state=state)
        target_id = orders[0]["id"]
        cancelled = await runner.call_tool(
            "cancel_order",
            {"order_id": target_id, "reason": "Requested by user in chat"},
            purpose="Cancel active order",
        )
        if not cancelled.ok:
            err = cancelled.error or {}
            return AgentTurnOutput(
                reply=f"Cannot cancel order `{target_id}` ({err.get('code')}): {err.get('message')}",
                state=state,
            )
        if emit:
            await emit("order_update", {"order": cancelled.data})
        return AgentTurnOutput(
            reply=f"Order `{target_id}` has been **CANCELLED**.",
            state=state,
            order=cancelled.data,
        )

    # 6. View cart / final order / total
    if any(
        p in lower
        for p in (
            "view cart",
            "show cart",
            "my cart",
            "what is in my cart",
            "what's in my cart",
            "what is my total",
            "my total",
            "cart total",
            "final order",
            "show me my order",
            "my current order",
        )
    ):
        cart_res = await runner.call_tool("view_cart", {}, purpose="View current cart")
        if not cart_res.ok:
            return AgentTurnOutput(reply="Could not load your cart.", state=state)
        cart = cart_res.data
        if emit:
            await emit("cart_update", {"cart": cart})
        if not cart.get("items"):
            return AgentTurnOutput(reply="Your cart is currently empty.", state=state, cart=cart)
        preview_res = await runner.call_tool("preview_order", {}, purpose="Preview current cart")
        if preview_res.ok:
            state["pending_confirmation"] = preview_res.data
            if emit:
                await emit("confirmation_request", {"preview": preview_res.data})
            return AgentTurnOutput(
                reply=_format_preview_reply(preview_res.data),
                state=state,
                cart=cart,
                preview=preview_res.data,
            )
        lines = [f"- {it['name']} x{it['quantity']} ({_fmt_rupees(it['line_total_paise'])})" for it in cart["items"]]
        return AgentTurnOutput(
            reply=(
                f"Your cart from **{cart['restaurant']['name']}**:\n"
                + "\n".join(lines)
                + f"\nTotal: **{_fmt_rupees(cart['total_paise'])}** (ETA estimate: ~{cart['eta_minutes']} mins)."
            ),
            state=state,
            cart=cart,
        )

    # 6b. Remove item from cart ("remove the starter", "remove biryani")
    if re.search(r"\b(remove|delete|drop)\b", lower):
        cart_res = await runner.call_tool("view_cart", {}, purpose="Check cart for item removal")
        cart = cart_res.data if cart_res.ok else {}
        items = cart.get("items") or []
        if not items:
            return AgentTurnOutput(reply="Your cart is already empty.", state=state, cart=cart)
        rem_words = [
            w for w in re.findall(r"[a-z]+", lower)
            if len(w) >= 3 and w not in {"remove", "delete", "drop", "the", "from", "cart", "item", "please"}
        ]
        target = None
        for it in items:
            if any(w in it["name"].lower() for w in rem_words):
                target = it
                break
        if target is None:
            if len(items) == 1 and not rem_words:
                target = items[0]
            elif len(items) == 1 and rem_words:
                # User asked to remove a specific item (e.g. "Remove the starter") that isn't in the cart
                preview_res = await runner.call_tool("preview_order", {}, purpose="Keep current cart preview")
                if preview_res.ok:
                    state["pending_confirmation"] = preview_res.data
                    if emit:
                        await emit("confirmation_request", {"preview": preview_res.data})
                return AgentTurnOutput(
                    reply=(
                        f"There is no **{' '.join(rem_words)}** in your cart. "
                        f"Your cart currently has {items[0]['quantity']}× **{items[0]['name']}** "
                        f"(Total: {_fmt_rupees(cart['total_paise'])})."
                    ),
                    state=state,
                    cart=cart,
                    preview=preview_res.data if preview_res.ok else None,
                )
        if target is None and len(items) > 1:
            # If user asked to remove "starter" / side, pick the non-main/last added item
            target = items[-1]
        if db is not None and target is not None:
            updated_cart = remove_cart_item_service(db, user, item_id=target["id"])
            db.commit()
            cart_dict = updated_cart.model_dump()
            if emit:
                await emit("cart_update", {"cart": cart_dict})
            if cart_dict["items"]:
                prev_res = await runner.call_tool("preview_order", {}, purpose="Re-preview after removal")
                if prev_res.ok:
                    state["pending_confirmation"] = prev_res.data
                    if emit:
                        await emit("confirmation_request", {"preview": prev_res.data})
                    return AgentTurnOutput(
                        reply=f"Removed **{target['name']}** from your cart.\n\n" + _format_preview_reply(prev_res.data),
                        state=state,
                        cart=cart_dict,
                        preview=prev_res.data,
                    )
            state.pop("pending_confirmation", None)
            return AgentTurnOutput(
                reply=f"Removed **{target['name']}**. Your cart is now empty.",
                state=state,
                cart=cart_dict,
            )

    # 7. Multi-turn quantity update ("make it two")
    qty_match = _QTY_CHANGE_RE.match(text)
    if qty_match:
        raw_qty = qty_match.group(1).lower()
        new_qty = _NUMBER_WORDS.get(raw_qty, int(raw_qty) if raw_qty.isdigit() else 1)
        cart_res = await runner.call_tool("view_cart", {}, purpose="Check cart before quantity change")
        items = cart_res.data.get("items", []) if cart_res.ok else []
        if not items:
            return AgentTurnOutput(
                reply="Your cart is empty — which dish would you like to order two of?",
                state=state,
            )
        target_item = items[0]
        target_dish_id = target_item["dish_id"]
        current_qty = int(target_item["quantity"])
        if new_qty == current_qty:
            preview_res = await runner.call_tool("preview_order", {}, purpose="Preview current cart")
            if preview_res.ok:
                state["pending_confirmation"] = preview_res.data
                if emit:
                    await emit("confirmation_request", {"preview": preview_res.data})
                return AgentTurnOutput(
                    reply=_format_preview_reply(preview_res.data),
                    state=state,
                    cart=cart_res.data,
                    preview=preview_res.data,
                )
        if new_qty < current_qty:
            return AgentTurnOutput(
                reply=(
                    f"Your cart currently has {current_qty} of {target_item['name']}. "
                    "To reduce quantity or remove items, use the − button in the Cart panel."
                ),
                state=state,
                cart=cart_res.data,
            )
        delta = new_qty - current_qty
        add_res = await runner.call_tool(
            "add_to_cart",
            {"dish_id": target_dish_id, "quantity": delta},
            purpose=f"Update quantity from {current_qty} to {new_qty}",
        )
        if not add_res.ok:
            err = add_res.error or {}
            return AgentTurnOutput(
                reply=f"Could not update quantity ({err.get('code')}): {err.get('message')}",
                state=state,
            )
        cart = add_res.data
        preview_res = await runner.call_tool("preview_order", {}, purpose="Re-preview after quantity update")
        if emit:
            await emit("cart_update", {"cart": cart})
        if not preview_res.ok:
            return AgentTurnOutput(
                reply=f"Updated cart, but preview failed: {(preview_res.error or {}).get('message')}",
                state=state,
                cart=cart,
            )
        preview = preview_res.data
        state["pending_confirmation"] = preview
        if emit:
            await emit("confirmation_request", {"preview": preview})
        return AgentTurnOutput(
            reply=_format_preview_reply(preview),
            state=state,
            cart=cart,
            preview=preview,
        )

    # 8. Dish swap ("swap ... for something less spicy")
    if "swap" in lower or "replace" in lower:
        cart_res = await runner.call_tool("view_cart", {}, purpose="Check cart for dish swap")
        cart = cart_res.data if cart_res.ok else {}
        rest = cart.get("restaurant")
        if not rest:
            return AgentTurnOutput(
                reply="Your cart is empty. Tell me what dish you'd like to search for!",
                state=state,
            )
        menu_res = await runner.call_tool("get_menu", {"restaurant_id": rest["id"]}, purpose="Find replacement dish")
        if not menu_res.ok:
            return AgentTurnOutput(reply="Could not load the restaurant menu to swap dishes.", state=state)
        current_ids = {it["dish_id"] for it in cart.get("items", [])}
        want_mild = "less spicy" in lower or "mild" in lower
        candidates = [
            d for d in menu_res.data.get("dishes", [])
            if d["available_for_user"] and d["id"] not in current_ids and (not want_mild or d["spice_level"] <= 2)
        ]
        if not candidates:
            return AgentTurnOutput(
                reply=f"No eligible {'milder ' if want_mild else ''}alternative dish is available at {rest['name']}. Would you like to search another restaurant?",
                state=state,
            )
        chosen = sorted(candidates, key=lambda d: (d["spice_level"], -d["rating"]))[0]
        add_res = await runner.call_tool(
            "add_to_cart",
            {"dish_id": chosen["id"], "quantity": 1, "replace_cart": True},
            purpose=f"Swap to {chosen['name']}",
        )
        if not add_res.ok:
            return AgentTurnOutput(
                reply=f"Could not swap dish: {(add_res.error or {}).get('message')}",
                state=state,
            )
        preview_res = await runner.call_tool("preview_order", {}, purpose="Preview swapped order")
        if emit:
            await emit("cart_update", {"cart": add_res.data})
        if preview_res.ok:
            state["pending_confirmation"] = preview_res.data
            if emit:
                await emit("confirmation_request", {"preview": preview_res.data})
            return AgentTurnOutput(
                reply=f"Swapped to **{chosen['name']}** (spice level {chosen['spice_level']}).\n\n" + _format_preview_reply(preview_res.data),
                state=state,
                cart=add_res.data,
                preview=preview_res.data,
            )
        return AgentTurnOutput(reply=f"Swapped to {chosen['name']}.", state=state, cart=add_res.data)

    # 8b. Restaurant list / menu request
    wants_other_restaurant = bool(
        re.search(
            r"\b(another|other|different|change|switch|more|show|list)\s+restaurants?\b",
            lower,
        )
    )
    wants_menu = bool(re.search(r"\bmenu\b", lower)) and not any(
        w in lower for w in ("order", "add", "buy")
    )
    if wants_other_restaurant or wants_menu:
        req_rest = _extract_restaurant_name(text)
        if not req_rest and wants_menu:
            # Check if user typed "menu <Restaurant Name>" without "from"
            m_menu = re.search(r"\bmenu\s+(?:of|for)?\s*([A-Za-z0-9 '&-]+)$", text, re.IGNORECASE)
            if m_menu:
                cand = m_menu.group(1).strip()
                if cand.lower() not in {"me", "please", "now"}:
                    req_rest = cand

        last_q = state.get("last_query") or {}
        search_city = _extract_city(text) or last_q.get("city") or user.city
        sr_args: dict[str, Any] = {"city": search_city, "open_only": True}
        if wants_other_restaurant and last_q.get("cuisine"):
            sr_args["cuisine"] = last_q["cuisine"]
        if wants_other_restaurant and last_q.get("requested_diet"):
            sr_args["diet"] = last_q["requested_diet"]

        sr = await runner.call_tool(
            "search_restaurants",
            sr_args,
            purpose=f"Find open restaurants in {search_city}",
        )
        results = (sr.data or {}).get("results", []) if sr.ok else []

        # If a specific restaurant name was given, show its menu directly.
        if req_rest:
            matched = [r for r in results if req_rest.lower() in r["name"].lower()]
            if not matched and sr_args.get("cuisine"):
                sr_all = await runner.call_tool(
                    "search_restaurants",
                    {"city": search_city, "open_only": True},
                    purpose=f"Search all open restaurants in {search_city}",
                )
                all_results = (sr_all.data or {}).get("results", []) if sr_all.ok else []
                matched = [r for r in all_results if req_rest.lower() in r["name"].lower()]
            if matched:
                rest = matched[0]
                menu_res = await runner.call_tool(
                    "get_menu",
                    {"restaurant_id": rest["id"]},
                    purpose=f"Fetch menu for {rest['name']}",
                )
                if menu_res.ok:
                    eligible = [
                        d for d in menu_res.data.get("dishes", []) if d.get("available_for_user")
                    ]
                    if not eligible:
                        return AgentTurnOutput(
                            reply=f"No dishes at **{rest['name']}** match your dietary/allergen profile.",
                            state=state,
                        )
                    menu_payload = {
                        "restaurant": menu_res.data["restaurant"],
                        "dishes": eligible[:12],
                    }
                    if emit:
                        await emit("menu_list", {"menu": menu_payload})
                    return AgentTurnOutput(
                        reply=f"Here is the menu for **{rest['name']}** ({rest['cuisine']}). Pick any dish below to add it to your cart:",
                        state=state,
                        menu=menu_payload,
                    )

        # Otherwise show a list of open restaurants for the user to choose from!
        cart_res = await runner.call_tool("view_cart", {}, purpose="Check current cart restaurant")
        current_rest_id = ((cart_res.data or {}).get("restaurant") or {}).get("id") if cart_res.ok else None
        if wants_other_restaurant and current_rest_id:
            filtered = [r for r in results if r["id"] != current_rest_id]
            if filtered:
                results = filtered
        if not results:
            return AgentTurnOutput(
                reply=f"No other open restaurants matching your profile were found in {search_city}.",
                state=state,
            )
        top_rests = results[:6]
        if emit:
            await emit("restaurants_list", {"restaurants": top_rests})
        return AgentTurnOutput(
            reply=f"Here are open restaurants in {search_city} matching your profile. Choose one to view its menu:",
            state=state,
            restaurants=top_rests,
        )

    # 9. Discovery / Ordering flow
    # Check direct allergen/diet conflict in the user's requested dish words first.
    user_allergens = set(user.allergens or [])
    for kw, allergen in _DISH_ALLERGEN_HINTS.items():
        if kw in lower and allergen in user_allergens and f"no {kw}" not in lower and f"without {kw}" not in lower:
            # Still search for safe alternatives in the user's city.
            search_res = await runner.call_tool(
                "search_restaurants",
                {"open_only": True, "budget": (user.default_budget_paise // 100) if user.default_budget_paise else None},
                purpose="Find safe alternatives",
            )
            alt_names = [r["name"] for r in (search_res.data or {}).get("results", [])[:3]]
            alt_text = f" Safe open options in {user.city} include: {', '.join(alt_names)}." if alt_names else ""
            return AgentTurnOutput(
                reply=(
                    f"I cannot order **{kw}** because your profile lists a **{allergen}** allergy, "
                    f"and {kw} dishes conflict with that restriction.{alt_text}"
                ),
                state=state,
            )

    if user.diet in {"veg", "jain"} and any(kw in lower for kw in _NONVEG_KEYWORDS):
        return AgentTurnOutput(
            reply=(
                f"I cannot order non-vegetarian dishes because your profile diet is set to **{user.diet}**. "
                "I can search for vegetarian or Jain-friendly options instead if you'd like."
            ),
            state=state,
        )

    city = _extract_city(text) or user.city
    for bad_kw, bad_label in _UNSUPPORTED_CUISINES.items():
        if re.search(rf"\b{re.escape(bad_kw)}\b", lower):
            sr = await runner.call_tool(
                "search_restaurants",
                {"city": city, "open_only": True},
                purpose=f"Check available cuisines in {city}",
            )
            avail_cuisines = sorted(
                {r["cuisine"] for r in (sr.data or {}).get("results", [])}
            ) if sr.ok else []
            avail_note = (
                f" Available cuisines in {city}: {', '.join(avail_cuisines)}."
                if avail_cuisines
                else ""
            )
            return AgentTurnOutput(
                reply=(
                    f"**{bad_label}** cuisine is not available in Twiggy's catalogue.{avail_note} "
                    "Would you like to order from one of those instead?"
                ),
                state=state,
            )

    last_query = state.get("last_query") or {}
    is_refinement = (
        "instead" in lower
        or lower.startswith("under ")
        or lower.startswith("below ")
        or "keep the budget" in lower
        or "budget under" in lower
    )
    cuisine = _extract_cuisine(text) or (last_query.get("cuisine") if is_refinement else None)
    budget = _extract_budget(text) or last_query.get("budget")
    max_eta = _extract_max_eta(text)
    quantity = _extract_quantity(text)
    want_spicy = "spicy" in lower and "less spicy" not in lower and "not spicy" not in lower
    want_mild = "less spicy" in lower or "mild" in lower or "light" in lower or "not spicy" in lower
    want_cheapest = any(w in lower for w in ("cheapest", "lowest price", "cheaper", "budget friendly"))
    want_eggless = "eggless" in lower
    requested_diet = (
        "veg"
        if (re.search(r"\b(veg|vegetarian)\b", lower) and "nonveg" not in lower)
        else last_query.get("requested_diet")
    )
    requested_restaurant = _extract_restaurant_name(text)
    state["last_query"] = {
        "city": city,
        "cuisine": cuisine,
        "budget": budget,
        "max_eta": max_eta,
        "requested_diet": requested_diet,
    }

    # Check if this is a budget-only update ("Keep the budget under Rs 300.")
    raw_keywords_check = [
        w
        for w in re.findall(r"[a-z]+", lower)
        if len(w) >= 3 and w not in _STOP_KEYWORDS and w not in {"instead", "cheapest", "lowest", "price", "cheaper", "eggless", "faster"}
    ]
    is_budget_only = (
        budget is not None
        and not cuisine
        and not requested_restaurant
        and not any(w not in {city.lower()} for w in raw_keywords_check)
        and "veg" not in lower
        and "nonveg" not in lower
        and "jain" not in lower
    )
    if is_budget_only:
        cart_check = await runner.call_tool("view_cart", {}, purpose="Check cart against updated budget")
        cur_cart = cart_check.data if cart_check.ok else {}
        cur_items = cur_cart.get("items") or []
        if not cur_items:
            return AgentTurnOutput(
                reply=f"Got it — I'll keep your budget under **₹{budget}**. What would you like to order?",
                state=state,
                cart=cur_cart,
            )
        if cur_cart.get("total_paise", 0) <= budget * 100:
            prev_res = await runner.call_tool("preview_order", {}, purpose="Preview cart within budget")
            if prev_res.ok:
                state["pending_confirmation"] = prev_res.data
                if emit:
                    await emit("confirmation_request", {"preview": prev_res.data})
                return AgentTurnOutput(
                    reply=(
                        f"Your current cart is {_fmt_rupees(cur_cart['total_paise'])}, which is within your **₹{budget}** budget.\n\n"
                        + _format_preview_reply(prev_res.data)
                    ),
                    state=state,
                    cart=cur_cart,
                    preview=prev_res.data,
                )
        # Cart exceeds new budget: if qty > 1 on a single item whose unit price <= budget, reduce to 1
        if len(cur_items) == 1 and cur_items[0]["quantity"] > 1 and cur_items[0]["unit_price_paise"] <= budget * 100 and db is not None:
            clear_cart_service(db, user)
            db.commit()
            add_res = await runner.call_tool(
                "add_to_cart",
                {"dish_id": cur_items[0]["dish_id"], "quantity": 1},
                purpose=f"Adjust quantity to fit ₹{budget} budget",
            )
            if add_res.ok:
                if emit:
                    await emit("cart_update", {"cart": add_res.data})
                prev_res = await runner.call_tool("preview_order", {}, purpose="Preview adjusted cart")
                if prev_res.ok:
                    state["pending_confirmation"] = prev_res.data
                    if emit:
                        await emit("confirmation_request", {"preview": prev_res.data})
                    return AgentTurnOutput(
                        reply=(
                            f"Adjusted your cart to fit within **₹{budget}**.\n\n"
                            + _format_preview_reply(prev_res.data)
                        ),
                        state=state,
                        cart=add_res.data,
                        preview=prev_res.data,
                    )

    # For search_restaurants, pass per-unit budget if user said "10 paneer biryanis" with budget 400
    # or total budget if quantity == 1.
    search_args: dict[str, Any] = {"city": city, "open_only": True}
    if cuisine:
        search_args["cuisine"] = cuisine
    if requested_diet:
        search_args["diet"] = requested_diet
    if budget is not None and quantity == 1:
        search_args["budget"] = budget
    if max_eta is not None:
        search_args["max_eta"] = max_eta

    search_res = await runner.call_tool(
        "search_restaurants",
        search_args,
        purpose="Search eligible restaurants",
    )
    if not search_res.ok:
        err = search_res.error or {}
        return AgentTurnOutput(
            reply=f"Search failed ({err.get('code')}): {err.get('message')}",
            state=state,
        )

    results = search_res.data.get("results", [])
    raw_keywords_pre = [
        w
        for w in re.findall(r"[a-z]+", lower)
        if len(w) >= 3 and w not in _STOP_KEYWORDS and w not in {"instead", "cheapest", "lowest", "price", "cheaper", "eggless", "faster"}
    ]
    keywords_pre = [_PLURAL_STEMS.get(kw, kw) for kw in raw_keywords_pre]
    cuisine_words_pre = {w.lower() for c in CUISINES for w in c.split()} | {"chinese", "dessert", "desserts"}
    has_dish_kw = any(kw not in cuisine_words_pre and kw not in {city.lower()} for kw in keywords_pre)

    if not results and cuisine and not requested_restaurant and has_dish_kw:
        # Retry without strict cuisine filter only when a specific dish name was requested
        # (e.g. "chicken biryani" served at a North Indian restaurant).
        fallback_args = {k: v for k, v in search_args.items() if k != "cuisine"}
        fallback_res = await runner.call_tool(
            "search_restaurants",
            fallback_args,
            purpose="Broaden search across cuisines with same safety constraints",
        )
        if fallback_res.ok:
            results = fallback_res.data.get("results", [])
            search_res = fallback_res
    if requested_restaurant:
        matched_rest = [r for r in results if requested_restaurant.lower() in r["name"].lower()]
        if not matched_rest:
            alt_names = [r["name"] for r in results[:3]]
            alt_note = f" Available open restaurants in {city}: {', '.join(alt_names)}." if alt_names else ""
            return AgentTurnOutput(
                reply=(
                    f"I could not find an open restaurant matching **{requested_restaurant}** in {city} "
                    f"that satisfies your profile constraints.{alt_note}"
                ),
                state=state,
            )
        results = matched_rest

    if not results:
        unmet = search_res.data.get("unmet_constraints", [])
        reasons = "; ".join(
            str(u.get("message") or u.get("reason") or u.get("constraint") or "")
            for u in unmet
        ) if unmet else "no restaurants matched all constraints"
        avail_note = ""
        if cuisine:
            all_sr = await runner.call_tool(
                "search_restaurants",
                {"city": city, "open_only": True},
                purpose=f"List available cuisines in {city}",
            )
            if all_sr.ok:
                avail_c = sorted({r["cuisine"] for r in all_sr.data.get("results", [])})
                if avail_c:
                    avail_note = f" Available cuisines in {city}: {', '.join(avail_c)}."
        return AgentTurnOutput(
            reply=f"No eligible {cuisine + ' ' if cuisine else ''}restaurants found in {city} ({reasons}).{avail_note}",
            state=state,
        )

    # Inspect menus of matching restaurants to find eligible dish(es).
    raw_keywords = [
        w
        for w in re.findall(r"[a-z]+", lower)
        if len(w) >= 3 and w not in _STOP_KEYWORDS and w not in {"instead", "cheapest", "lowest", "price", "cheaper", "eggless", "faster"}
    ]
    keywords = [_PLURAL_STEMS.get(kw, kw) for kw in raw_keywords]
    cuisine_words = {w.lower() for c in CUISINES for w in c.split()} | {"chinese", "dessert", "desserts"}
    dish_specific_keywords = [
        kw
        for kw in keywords
        if kw not in cuisine_words and kw not in {city.lower()}
    ]

    # Check if user is adding to an existing cart ("one more ...", "add ... too", "also ...")
    is_additive = any(p in lower for p in ("one more", "also", " too", "add "))
    cart_check = await runner.call_tool("view_cart", {}, purpose="Check current cart")
    existing_cart = cart_check.data if cart_check.ok else {}
    existing_rest = existing_cart.get("restaurant")
    existing_items = existing_cart.get("items") or []

    # Check if user asked for multiple dishes ("both chicken and mutton", "chicken and mutton")
    multi_parts: list[list[str]] = []
    if (" and " in lower or "both " in lower) and len(keywords) >= 2:
        # Each distinct dish/cuisine keyword becomes a separate item target
        multi_parts = [[kw] for kw in keywords[:3]]

    if multi_parts:
        # Find one open restaurant that has an eligible dish for EVERY requested item.
        for rest in results[:15]:
            if max_eta is not None and rest["eta_minutes"] > max_eta:
                continue
            menu_res = await runner.call_tool(
                "get_menu",
                {"restaurant_id": rest["id"]},
                purpose=f"Check multi-item availability at {rest['name']}",
            )
            if not menu_res.ok:
                continue
            eligible_dishes = [
                d for d in menu_res.data.get("dishes", [])
                if d.get("available_for_user")
                and (requested_diet != "veg" or d.get("veg_type") == "veg")
                and (not want_eggless or (d.get("veg_type") != "egg" and "egg" not in (d.get("allergens") or [])))
                and (not want_spicy or d.get("spice_level", 0) >= 3)
                and (not want_mild or d.get("spice_level", 0) <= 2)
            ]
            chosen_dishes: list[dict[str, Any]] = []
            used_ids: set[str] = set()
            for part_kws in multi_parts:
                matching = [
                    d for d in eligible_dishes
                    if d["id"] not in used_ids and any(kw in d["name"].lower() for kw in part_kws)
                ]
                if not matching:
                    chosen_dishes = []
                    break
                picked = sorted(
                    matching,
                    key=lambda d: _dish_score(d, part_kws, want_spicy=want_spicy, want_mild=want_mild, want_cheapest=want_cheapest),
                    reverse=True,
                )[0]
                chosen_dishes.append(picked)
                used_ids.add(picked["id"])

            if chosen_dishes:
                if db is not None and existing_items:
                    clear_cart_service(db, user)
                    db.commit()
                last_cart = None
                for idx, cd in enumerate(chosen_dishes):
                    add_res = await runner.call_tool(
                        "add_to_cart",
                        {"dish_id": cd["id"], "quantity": quantity, "replace_cart": (idx == 0)},
                        purpose=f"Add {cd['name']} x{quantity} to cart",
                    )
                    if not add_res.ok:
                        err = add_res.error or {}
                        return AgentTurnOutput(
                            reply=f"Could not add {cd['name']} ({err.get('code')}): {err.get('message')}",
                            state=state,
                        )
                    last_cart = add_res.data
                if emit and last_cart:
                    await emit("cart_update", {"cart": last_cart})
                preview_res = await runner.call_tool("preview_order", {}, purpose="Generate multi-item preview")
                if preview_res.ok:
                    state["pending_confirmation"] = preview_res.data
                    if emit:
                        await emit("confirmation_request", {"preview": preview_res.data})
                    return AgentTurnOutput(
                        reply=_format_preview_reply(preview_res.data),
                        state=state,
                        cart=last_cart,
                        preview=preview_res.data,
                    )

        # If "actually, make it one X and one Y" could not find Y at the same restaurant,
        # update the cart to 1x of the available item (never stack onto old qty!) and explain Y.
        if ("actually" in lower or "make it" in lower) and db is not None and existing_items:
            available_kw = None
            missing_kws: list[str] = []
            for part_kws in multi_parts:
                if any(part_kws[0] in it["name"].lower() for it in existing_items):
                    available_kw = part_kws[0]
                else:
                    missing_kws.append(part_kws[0])
            if available_kw:
                matching_existing = next(it for it in existing_items if available_kw in it["name"].lower())
                clear_cart_service(db, user)
                db.commit()
                add_res = await runner.call_tool(
                    "add_to_cart",
                    {"dish_id": matching_existing["dish_id"], "quantity": 1},
                    purpose=f"Update {matching_existing['name']} to quantity 1",
                )
                if add_res.ok:
                    if emit:
                        await emit("cart_update", {"cart": add_res.data})
                    prev_res = await runner.call_tool("preview_order", {}, purpose="Preview updated cart")
                    if prev_res.ok:
                        state["pending_confirmation"] = prev_res.data
                        if emit:
                            await emit("confirmation_request", {"preview": prev_res.data})
                        missing_note = (
                            f" ({', '.join(missing_kws)} is not available at {existing_rest['name']})"
                            if missing_kws and existing_rest
                            else ""
                        )
                        return AgentTurnOutput(
                            reply=(
                                f"Updated your cart to **1× {matching_existing['name']}**{missing_note}.\n\n"
                                + _format_preview_reply(prev_res.data)
                            ),
                            state=state,
                            cart=add_res.data,
                            preview=prev_res.data,
                        )

    # If additive ("one more veg meal", "add mutton meal too") and cart has a restaurant,
    # prioritize the current cart restaurant first so existing items are preserved!
    ordered_results = list(results[:12])
    if is_additive and existing_rest and existing_items:
        ordered_results = [existing_rest] + [r for r in ordered_results if r["id"] != existing_rest["id"]]

    best_choice: tuple[dict[str, Any], dict[str, Any]] | None = None
    best_score: tuple[Any, ...] | None = None

    for rest in ordered_results:
        if max_eta is not None and rest.get("eta_minutes", 0) > max_eta:
            continue
        menu_res = await runner.call_tool(
            "get_menu",
            {"restaurant_id": rest["id"]},
            purpose=f"Check eligible dishes at {rest['name']}",
        )
        if not menu_res.ok:
            continue
        for dish in menu_res.data.get("dishes", []):
            if not dish.get("available_for_user"):
                continue
            if requested_diet == "veg" and dish.get("veg_type") != "veg":
                continue
            if want_eggless and (dish.get("veg_type") == "egg" or "egg" in (dish.get("allergens") or [])):
                continue
            if budget is not None and quantity == 1 and dish["price_paise"] > budget * 100:
                continue
            if want_spicy and dish.get("spice_level", 0) < 3:
                continue
            if want_mild and dish.get("spice_level", 0) > 2:
                continue
            if max_eta is not None and dish.get("eta_minutes", 999) > max_eta:
                continue
            sc = _dish_score(
                dish,
                keywords,
                want_spicy=want_spicy,
                want_mild=want_mild,
                want_cheapest=want_cheapest,
            )
            if best_score is None or sc > best_score:
                best_score = sc
                best_choice = (rest, dish)
        # If additive and the existing cart restaurant already has a matching dish, keep it!
        if is_additive and existing_rest and rest["id"] == existing_rest["id"] and best_choice is not None:
            if not dish_specific_keywords or (best_score is not None and best_score[0] > 0):
                break

    # If the user named specific dish keywords (not just a cuisine name) and zero
    # eligible dishes matched any of those keywords, do NOT silently substitute an
    # unrelated dish like Pav Bhaji.
    if best_choice is not None and dish_specific_keywords and best_score is not None and best_score[0] == 0:
        avail_cuisines = sorted({r["cuisine"] for r in results})
        return AgentTurnOutput(
            reply=(
                f"I couldn't find any eligible **{' '.join(dish_specific_keywords)}** dish in {city} "
                f"matching your profile (diet: {user.diet}, allergens: {', '.join(user.allergens) or 'none'}). "
                f"Available cuisines in {city} are: {', '.join(avail_cuisines)}."
            ),
            state=state,
        )

    if best_choice is None:
        return AgentTurnOutput(
            reply=(
                f"I checked open restaurants in {city}, but no available dish satisfies all of your "
                f"diet ({user.diet}), allergen ({', '.join(user.allergens) or 'none'}), "
                f"{f'budget (₹{budget}), ' if budget else ''}"
                f"{f'ETA (<= {max_eta} mins), ' if max_eta else ''}constraints."
            ),
            state=state,
        )

    chosen_rest, chosen_dish = best_choice
    add_res = await runner.call_tool(
        "add_to_cart",
        {"dish_id": chosen_dish["id"], "quantity": quantity, "replace_cart": True},
        purpose=f"Add {chosen_dish['name']} x{quantity} to cart",
    )
    if not add_res.ok:
        err = add_res.error or {}
        return AgentTurnOutput(
            reply=f"Could not add {chosen_dish['name']} to cart ({err.get('code')}): {err.get('message')}",
            state=state,
        )

    cart = add_res.data
    if emit:
        await emit("cart_update", {"cart": cart})

    preview_res = await runner.call_tool("preview_order", {}, purpose="Generate order preview for confirmation")
    if not preview_res.ok:
        err = preview_res.error or {}
        return AgentTurnOutput(
            reply=f"Added {chosen_dish['name']} to cart, but preview failed ({err.get('code')}): {err.get('message')}",
            state=state,
            cart=cart,
        )

    preview = preview_res.data
    state["pending_confirmation"] = preview
    if emit:
        await emit("confirmation_request", {"preview": preview})

    return AgentTurnOutput(
        reply=_format_preview_reply(preview),
        state=state,
        cart=cart,
        preview=preview,
    )


def _format_preview_reply(preview: dict[str, Any]) -> str:
    rest_name = preview["restaurant"]["name"]
    item_lines = [
        f"- {it['name']} x{it['quantity']} @ {_fmt_rupees(it['unit_price_paise'])} = {_fmt_rupees(it['line_total_paise'])}"
        for it in preview["items"]
    ]
    fees_line = f"\nFees: {_fmt_rupees(preview['fees_paise'])}" if preview.get("fees_paise") else ""
    hv_note = (
        "\n\n**Note:** This order exceeds ₹2,000 and requires an additional explicit high-value confirmation."
        if preview.get("requires_high_value_confirmation")
        else ""
    )
    return (
        f"Here is your order preview from **{rest_name}**:\n"
        + "\n".join(item_lines)
        + fees_line
        + f"\n**Total:** {_fmt_rupees(preview['total_paise'])}\n"
        + f"**Estimated delivery:** ~{preview['eta_minutes']} mins (estimate)"
        + hv_note
        + "\n\nReply **yes** to confirm and place this order, or ask to change anything."
    )
