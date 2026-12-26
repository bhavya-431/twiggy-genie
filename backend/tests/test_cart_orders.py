from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select, update

from app.config import Settings
from app.db import SessionLocal
from app.domain.eta import travel_minutes
from app.domain.lifecycle import advance_all_orders, advance_order, cumulative_thresholds_seconds
from app.models import (
    Cart,
    Dish,
    Order,
    OrderConfirmation,
    OrderStatusHistory,
    Restaurant,
    User,
)
from app.services.cart import add_cart_item_service
from app.services.orders import hash_confirmation_token
from app.timeutil import ensure_utc, utcnow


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


def _find_dish(predicate, *, city: str = "Bengaluru", open_only: bool = True):
    """Return (dish_id, restaurant_id, price_paise, prep_minutes, name)."""
    db = SessionLocal()
    try:
        restaurants = db.scalars(select(Restaurant).where(Restaurant.city == city)).all()
        for r in restaurants:
            if open_only and not r.is_open:
                continue
            for d in r.dishes:
                if d.is_available and predicate(d):
                    return (d.id, r.id, d.price_paise, d.prep_minutes, d.name)
        raise AssertionError("No matching dish found in seeded dataset")
    finally:
        db.close()


def _veg_dish() -> tuple[str, str, int, int, str]:
    return _find_dish(lambda d: d.veg_type == "veg" and not d.allergens)


def _other_veg_dish(restaurant_id: str) -> tuple[str, str, int, int, str]:
    return _find_dish(
        lambda d: d.veg_type == "veg"
        and not d.allergens
        and d.restaurant_id != restaurant_id
    )


def _add(client, token: str, dish_id: str, quantity: int = 1, **extra):
    return client.post(
        "/api/cart/items",
        headers=_auth(token),
        json={"dish_id": dish_id, "quantity": quantity, **extra},
    )


def _preview(client, token: str, notes: str | None = None):
    body = {} if notes is None else {"notes": notes}
    return client.post("/api/orders/preview", headers=_auth(token), json=body)


def _place(client, token: str, confirmation_id: str, high_value_confirmed: bool = False):
    return client.post(
        "/api/orders",
        headers=_auth(token),
        json={
            "confirmation_id": confirmation_id,
            "high_value_confirmed": high_value_confirmed,
        },
    )


def _place_order(client, token: str, dish_id: str | None = None, quantity: int = 1, **extra):
    if dish_id is None:
        dish_id = _veg_dish()[0]
    res = _add(client, token, dish_id, quantity, **extra)
    assert res.status_code == 200, res.text
    prev = _preview(client, token)
    assert prev.status_code == 200, prev.text
    res = _place(client, token, prev.json()["confirmation_id"])
    assert res.status_code == 200, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Cart operations
# ---------------------------------------------------------------------------


def test_cart_requires_auth(client, seeded):
    assert client.get("/api/cart").status_code == 401
    assert client.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}).status_code == 401
    assert client.get("/api/orders").status_code == 401
    assert client.post("/api/orders/preview", json={}).status_code == 401


def test_empty_cart_view(client, seeded):
    token, _ = _eval_user(client)
    res = client.get("/api/cart", headers=_auth(token))
    assert res.status_code == 200
    body = res.json()
    assert body["items"] == []
    assert body["restaurant"] is None
    assert body["subtotal_paise"] == 0
    assert body["total_paise"] == 0
    assert body["eta_minutes"] is None
    assert body["eta_is_estimate"] is True


def test_add_update_remove_clear_cart_and_totals_eta(client, seeded):
    token, _ = _eval_user(client)
    dish_id, restaurant_id, price, prep, _ = _veg_dish()

    res = _add(client, token, dish_id, 2)
    assert res.status_code == 200, res.text
    cart = res.json()
    assert cart["restaurant"]["id"] == restaurant_id
    assert len(cart["items"]) == 1
    item = cart["items"][0]
    assert item["dish_id"] == dish_id
    assert item["quantity"] == 2
    assert item["unit_price_paise"] == price
    assert item["line_total_paise"] == price * 2
    assert item["unit_price"] == price // 100
    assert cart["subtotal_paise"] == price * 2
    assert cart["subtotal"] == (price * 2) // 100
    assert cart["fees_paise"] == 0
    assert cart["total_paise"] == price * 2
    assert cart["version"] == 1

    db = SessionLocal()
    try:
        r = db.get(Restaurant, restaurant_id)
        expected_eta = prep + travel_minutes(
            restaurant_lat=r.lat, restaurant_lng=r.lng, city="Bengaluru"
        )
    finally:
        db.close()
    assert cart["eta_minutes"] == expected_eta
    assert cart["eta_is_estimate"] is True

    # Adding same dish accumulates quantity and increments version.
    res = _add(client, token, dish_id, 1)
    assert res.status_code == 200
    cart = res.json()
    assert cart["items"][0]["quantity"] == 3
    assert cart["version"] == 2

    item_id = cart["items"][0]["id"]
    res = client.patch(
        f"/api/cart/items/{item_id}", headers=_auth(token), json={"quantity": 4}
    )
    assert res.status_code == 200, res.text
    cart = res.json()
    assert cart["items"][0]["quantity"] == 4
    assert cart["total_paise"] == price * 4
    assert cart["version"] == 3

    # Quantity over cap rejected without changing cart.
    res = client.patch(
        f"/api/cart/items/{item_id}", headers=_auth(token), json={"quantity": 21}
    )
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.get("/api/cart", headers=_auth(token)).json()["items"][0]["quantity"] == 4

    res = client.delete(f"/api/cart/items/{item_id}", headers=_auth(token))
    assert res.status_code == 200
    cart = res.json()
    assert cart["items"] == []
    assert cart["restaurant"] is None
    assert cart["total_paise"] == 0
    assert cart["eta_minutes"] is None
    assert cart["version"] == 4

    # Clear cart endpoint removes all items.
    assert _add(client, token, dish_id, 1).status_code == 200
    res = client.delete("/api/cart", headers=_auth(token))
    assert res.status_code == 200
    cart = res.json()
    assert cart["items"] == []
    assert cart["restaurant"] is None
    assert cart["version"] == 6


def test_cart_eta_uses_max_prep_time_of_cart_items(client, seeded):
    token, _ = _eval_user(client, allergens=[])
    # Pick two compatible dishes from the same open restaurant with distinct prep.
    db = SessionLocal()
    try:
        chosen = None
        for r in db.scalars(select(Restaurant).where(Restaurant.is_open.is_(True))).all():
            candidates = [
                d for d in r.dishes if d.is_available and d.veg_type == "veg" and not d.allergens
            ]
            preps = {d.prep_minutes for d in candidates}
            if len(preps) >= 2:
                chosen = (r.id, r.lat, r.lng, candidates)
                break
        assert chosen is not None
        restaurant_id, lat, lng, candidates = chosen
        d1 = min(candidates, key=lambda d: d.prep_minutes)
        d2 = max(candidates, key=lambda d: d.prep_minutes)
        d1_id, d2_id, max_prep = d1.id, d2.id, d2.prep_minutes
        expected_eta = max_prep + travel_minutes(
            restaurant_lat=lat, restaurant_lng=lng, city="Bengaluru"
        )
    finally:
        db.close()

    assert _add(client, token, d1_id, 1).status_code == 200
    res = _add(client, token, d2_id, 1)
    assert res.status_code == 200, res.text
    assert res.json()["eta_minutes"] == expected_eta


def test_configured_fee_is_included_in_cart_totals(client, seeded):
    token, profile = _eval_user(client)
    dish_id, _, price, _, _ = _veg_dish()
    settings = Settings(order_fee_paise=1500)
    db = SessionLocal()
    try:
        user = db.get(User, profile["id"])
        view = add_cart_item_service(
            db, user, dish_id=dish_id, quantity=1, settings=settings
        )
        assert view.subtotal_paise == price
        assert view.fees_paise == 1500
        assert view.total_paise == price + 1500
        assert view.profile_budget_paise == 50000
    finally:
        db.close()


def test_cart_item_quantity_validation(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, _, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 0).status_code == 422
    assert _add(client, token, dish_id, 21).status_code == 422
    assert _add(client, token, dish_id, -1).status_code == 422
    res = client.post(
        "/api/cart/items",
        headers=_auth(token),
        json={"dish_id": dish_id, "quantity": True},
    )
    assert res.status_code == 422
    res = _add(client, token, "D9999", 1)
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "NOT_FOUND"


def test_add_accumulation_cannot_exceed_cap(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, _, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 15).status_code == 200
    res = _add(client, token, dish_id, 10)
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"
    cart = client.get("/api/cart", headers=_auth(token)).json()
    assert cart["items"][0]["quantity"] == 15


# ---------------------------------------------------------------------------
# Hard constraints on every mutation
# ---------------------------------------------------------------------------


def test_diet_restrictions_enforced_on_add(client, seeded):
    nonveg = _find_dish(lambda d: d.veg_type == "nonveg" and not d.allergens)
    veg_only = _find_dish(lambda d: d.veg_type == "veg" and not d.allergens)
    egg = _find_dish(lambda d: d.veg_type == "egg", city="Delhi")
    jain_ok = _find_dish(
        lambda d: d.veg_type == "veg" and d.jain_friendly and not d.allergens
    )
    jain_bad = _find_dish(
        lambda d: d.veg_type == "veg" and not d.jain_friendly and not d.allergens
    )

    veg_token, _ = _eval_user(client, diet="veg")
    res = _add(client, veg_token, nonveg[0], 1)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "DIET_RESTRICTION"
    res = _add(client, veg_token, egg[0], 1)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "DIET_RESTRICTION"
    assert _add(client, veg_token, veg_only[0], 1).status_code == 200

    nonveg_token, _ = _eval_user(client, diet="nonveg")
    assert _add(client, nonveg_token, nonveg[0], 1).status_code == 200
    assert _add(client, nonveg_token, egg[0], 1).status_code in (200, 409)
    # Different restaurant mismatch may apply; use fresh user for egg check if needed.
    egg_token, _ = _eval_user(client, diet="eggetarian")
    assert _add(client, egg_token, egg[0], 1).status_code == 200
    assert _add(client, egg_token, nonveg[0], 1).status_code == 409

    jain_token, _ = _eval_user(client, diet="jain")
    res = _add(client, jain_token, jain_bad[0], 1)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "DIET_RESTRICTION"
    assert _add(client, jain_token, jain_ok[0], 1).status_code == 200


def test_allergen_restriction_enforced_on_add(client, seeded):
    peanut_dish = _find_dish(lambda d: "peanut" in (d.allergens or []))
    token, _ = _eval_user(client, allergens=["peanut"])
    res = _add(client, token, peanut_dish[0], 1)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "ALLERGEN_RESTRICTION"
    assert "peanut" in res.json()["error"]["details"]["matched_allergens"]

    safe_dish = _find_dish(lambda d: d.veg_type == "veg" and not d.allergens)
    assert _add(client, token, safe_dish[0], 1).status_code == 200


def test_unavailable_dish_rejected_on_add_and_update(client, seeded):
    token, _ = _eval_user(client)
    dish_id, restaurant_id, _, _, _ = _veg_dish()

    db = SessionLocal()
    try:
        dish = db.get(Dish, dish_id)
        dish.is_available = False
        db.commit()
    finally:
        db.close()
    try:
        res = _add(client, token, dish_id, 1)
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "DISH_UNAVAILABLE"
    finally:
        db = SessionLocal()
        try:
            db.get(Dish, dish_id).is_available = True
            db.commit()
        finally:
            db.close()

    res = _add(client, token, dish_id, 1)
    assert res.status_code == 200
    item_id = res.json()["items"][0]["id"]

    db = SessionLocal()
    try:
        db.get(Dish, dish_id).is_available = False
        db.commit()
    finally:
        db.close()
    try:
        res = client.patch(
            f"/api/cart/items/{item_id}", headers=_auth(token), json={"quantity": 2}
        )
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "DISH_UNAVAILABLE"
    finally:
        db = SessionLocal()
        try:
            db.get(Dish, dish_id).is_available = True
            db.commit()
        finally:
            db.close()


def test_closed_restaurant_rejected_on_add_and_update(client, seeded):
    token, _ = _eval_user(client)
    dish_id, restaurant_id, _, _, _ = _veg_dish()

    db = SessionLocal()
    try:
        db.get(Restaurant, restaurant_id).is_open = False
        db.commit()
    finally:
        db.close()
    try:
        res = _add(client, token, dish_id, 1)
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "RESTAURANT_CLOSED"
    finally:
        db = SessionLocal()
        try:
            db.get(Restaurant, restaurant_id).is_open = True
            db.commit()
        finally:
            db.close()

    res = _add(client, token, dish_id, 1)
    assert res.status_code == 200
    item_id = res.json()["items"][0]["id"]

    db = SessionLocal()
    try:
        db.get(Restaurant, restaurant_id).is_open = False
        db.commit()
    finally:
        db.close()
    try:
        res = client.patch(
            f"/api/cart/items/{item_id}", headers=_auth(token), json={"quantity": 2}
        )
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "RESTAURANT_CLOSED"
    finally:
        db = SessionLocal()
        try:
            db.get(Restaurant, restaurant_id).is_open = True
            db.commit()
        finally:
            db.close()


def test_profile_change_is_enforced_on_next_mutation(client, seeded):
    token, _ = _eval_user(client, diet="veg", allergens=[])

    # Add ok, then switch diet to jain -> update must fail.
    non_jain = _find_dish(
        lambda d: d.veg_type == "veg" and not d.jain_friendly and not d.allergens
    )
    res = _add(client, token, non_jain[0], 1)
    assert res.status_code == 200
    item_id = res.json()["items"][0]["id"]
    prof = client.patch("/api/profile", headers=_auth(token), json={"diet": "jain"})
    assert prof.status_code == 200
    res = client.patch(
        f"/api/cart/items/{item_id}", headers=_auth(token), json={"quantity": 2}
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "DIET_RESTRICTION"

    # Fresh user with no allergies adds a dairy dish, then declares dairy allergy.
    token2, _ = _eval_user(client, diet="veg", allergens=[])
    dairy = _find_dish(lambda d: "dairy" in (d.allergens or []))
    res = _add(client, token2, dairy[0], 1)
    assert res.status_code == 200
    item_id2 = res.json()["items"][0]["id"]
    prof = client.patch("/api/profile", headers=_auth(token2), json={"allergens": ["dairy"]})
    assert prof.status_code == 200
    res = client.patch(
        f"/api/cart/items/{item_id2}", headers=_auth(token2), json={"quantity": 2}
    )
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "ALLERGEN_RESTRICTION"


def test_restaurant_mismatch_rejected_and_replace_cart_switches(client, seeded):
    token, _ = _eval_user(client)
    d1 = _veg_dish()
    d2 = _other_veg_dish(d1[1])
    assert d2[1] != d1[1]

    res = _add(client, token, d1[0], 1)
    assert res.status_code == 200
    res = _add(client, token, d2[0], 1)
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "CART_RESTAURANT_MISMATCH"
    assert err["details"]["cart_restaurant_id"] == d1[1]
    assert err["details"]["requested_restaurant_id"] == d2[1]
    # Cart unchanged, no mixed items.
    cart = client.get("/api/cart", headers=_auth(token)).json()
    assert cart["restaurant"]["id"] == d1[1]
    assert [i["dish_id"] for i in cart["items"]] == [d1[0]]

    res = _add(client, token, d2[0], 1, replace_cart=True)
    assert res.status_code == 200, res.text
    cart = res.json()
    assert cart["restaurant"]["id"] == d2[1]
    assert [(i["dish_id"], i["quantity"]) for i in cart["items"]] == [(d2[0], 1)]


def test_cart_is_user_scoped(client, seeded):
    token_a, _ = _eval_user(client)
    token_b, _ = _eval_user(client)
    dish_id, _, price, _, _ = _veg_dish()
    res = _add(client, token_a, dish_id, 1)
    assert res.status_code == 200
    item_id = res.json()["items"][0]["id"]

    # B cannot mutate A's item.
    res = client.patch(
        f"/api/cart/items/{item_id}", headers=_auth(token_b), json={"quantity": 2}
    )
    assert res.status_code == 404
    assert res.json()["error"]["code"] == "NOT_FOUND"
    assert client.delete(f"/api/cart/items/{item_id}", headers=_auth(token_b)).status_code == 404

    # B's cart is untouched and A's item remains.
    assert client.get("/api/cart", headers=_auth(token_b)).json()["items"] == []
    cart_a = client.get("/api/cart", headers=_auth(token_a)).json()
    assert cart_a["items"][0]["id"] == item_id
    assert cart_a["items"][0]["quantity"] == 1
    assert cart_a["total_paise"] == price


# ---------------------------------------------------------------------------
# Preview + confirmation
# ---------------------------------------------------------------------------


def test_preview_empty_cart_rejected(client, seeded):
    token, _ = _eval_user(client)
    res = _preview(client, token)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_preview_creates_hashed_expiring_confirmation(client, seeded):
    token, _ = _eval_user(client)
    dish_id, restaurant_id, price, prep, _ = _veg_dish()
    assert _add(client, token, dish_id, 2).status_code == 200

    res = _preview(client, token, notes="Ring the bell")
    assert res.status_code == 200, res.text
    body = res.json()
    assert len(body["confirmation_id"]) >= 32
    assert body["restaurant"]["id"] == restaurant_id
    assert body["items"][0]["dish_id"] == dish_id
    assert body["items"][0]["quantity"] == 2
    assert body["items"][0]["unit_price_paise"] == price
    assert body["subtotal_paise"] == price * 2
    assert body["fees_paise"] == 0
    assert body["total_paise"] == price * 2
    assert body["eta_minutes"] == client.get("/api/cart", headers=_auth(token)).json()["eta_minutes"]
    assert body["notes"] == "Ring the bell"
    assert body["requires_high_value_confirmation"] is False
    assert body["high_value_threshold_paise"] == 200000

    db = SessionLocal()
    try:
        confs = db.scalars(select(OrderConfirmation)).all()
        matching = [c for c in confs if c.token_hash == hash_confirmation_token(body["confirmation_id"])]
        assert len(matching) == 1
        conf = matching[0]
        assert conf.token_hash != body["confirmation_id"]
        assert conf.user_id == client.get("/api/profile", headers=_auth(token)).json()["id"]
        assert ensure_utc(conf.expires_at) > utcnow()
        assert conf.total_paise == price * 2
        assert conf.cart_snapshot["notes"] == "Ring the bell"
        assert conf.used_at is None and conf.invalidated_at is None
    finally:
        db.close()


def test_place_order_requires_valid_confirmation(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, price, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 1).status_code == 200

    # Without an order preview, random/forged tokens fail and no order is created.
    for forged in ("not-a-real-confirmation-token", "x" * 64):
        res = _place(client, token, forged)
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "INVALID_CONFIRMATION"
    orders = client.get("/api/orders", headers=_auth(token)).json()["orders"]
    assert orders == []


def test_cart_change_invalidates_confirmation(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, price, _, _ = _veg_dish()
    res = _add(client, token, dish_id, 1)
    item_id = res.json()["items"][0]["id"]
    conf = _preview(client, token).json()["confirmation_id"]

    # Quantity change invalidates.
    res = client.patch(
        f"/api/cart/items/{item_id}", headers=_auth(token), json={"quantity": 2}
    )
    assert res.status_code == 200
    res = _place(client, token, conf)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "CART_CHANGED"
    assert client.get("/api/orders", headers=_auth(token)).json()["orders"] == []

    # Adding an item invalidates.
    conf2 = _preview(client, token).json()["confirmation_id"]
    assert _add(client, token, dish_id, 1).status_code == 200
    res = _place(client, token, conf2)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "CART_CHANGED"

    # Removing an item invalidates.
    cart = client.get("/api/cart", headers=_auth(token)).json()
    conf3 = _preview(client, token).json()["confirmation_id"]
    assert client.delete(
        f"/api/cart/items/{cart['items'][0]['id']}", headers=_auth(token)
    ).status_code == 200
    res = _place(client, token, conf3)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "CART_CHANGED"

    # Clear invalidates.
    assert _add(client, token, dish_id, 1).status_code == 200
    conf4 = _preview(client, token).json()["confirmation_id"]
    assert client.delete("/api/cart", headers=_auth(token)).status_code == 200
    res = _place(client, token, conf4)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "CART_CHANGED"


def test_superseded_confirmation_is_invalid(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, price, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 1).status_code == 200
    first = _preview(client, token).json()["confirmation_id"]
    second_res = _preview(client, token)
    assert second_res.status_code == 200
    second = second_res.json()["confirmation_id"]
    assert first != second

    res = _place(client, token, first)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_CONFIRMATION"

    res = _place(client, token, second)
    assert res.status_code == 200, res.text


def test_expired_confirmation_rejected(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, _, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 1).status_code == 200
    conf = _preview(client, token).json()["confirmation_id"]

    db = SessionLocal()
    try:
        db.execute(
            update(OrderConfirmation)
            .where(OrderConfirmation.token_hash == hash_confirmation_token(conf))
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
        db.commit()
    finally:
        db.close()

    res = _place(client, token, conf)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "CONFIRMATION_EXPIRED"
    assert client.get("/api/orders", headers=_auth(token)).json()["orders"] == []


def test_confirmation_is_user_bound(client, seeded):
    token_a, _ = _eval_user(client)
    token_b, _ = _eval_user(client)
    dish_id, _, price, _, _ = _veg_dish()
    assert _add(client, token_a, dish_id, 1).status_code == 200
    conf = _preview(client, token_a).json()["confirmation_id"]

    # B preparing their own cart cannot use A's confirmation.
    assert _add(client, token_b, dish_id, 2).status_code == 200
    res = _place(client, token_b, conf)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "INVALID_CONFIRMATION"
    assert client.get("/api/orders", headers=_auth(token_b)).json()["orders"] == []

    # B's attempt did not consume or invalidate A's confirmation.
    res = _place(client, token_a, conf)
    assert res.status_code == 200, res.text
    assert res.json()["total_paise"] == price


# ---------------------------------------------------------------------------
# place_order validation, atomicity, duplicate prevention
# ---------------------------------------------------------------------------


def test_place_order_success_persists_snapshot_and_history(client, seeded):
    token, profile = _eval_user(client)
    dish_id, restaurant_id, price, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 2).status_code == 200
    prev = _preview(client, token, notes="No cutlery").json()
    conf = prev["confirmation_id"]

    res = _place(client, token, conf)
    assert res.status_code == 200, res.text
    order = res.json()
    assert order["status"] == "PLACED"
    assert order["restaurant"]["id"] == restaurant_id
    assert order["items"][0]["dish_id"] == dish_id
    assert order["items"][0]["quantity"] == 2
    assert order["subtotal_paise"] == price * 2
    assert order["total_paise"] == price * 2
    assert order["notes"] == "No cutlery"
    assert order["delivery_address"] == profile["address"]
    assert order["eta_minutes"] == prev["eta_minutes"]
    assert order["eta_is_estimate"] is True
    assert order["high_value_confirmed"] is False
    assert [h["status"] for h in order["history"]] == ["PLACED"]
    assert order["placed_at"] and order["updated_at"]
    assert order["cancelled_at"] is None and order["delivered_at"] is None
    estimated = ensure_utc(
        __import__("datetime").datetime.fromisoformat(order["estimated_delivery_at"])
    )
    assert estimated == ensure_utc(__import__("datetime").datetime.fromisoformat(order["placed_at"])) + timedelta(minutes=order["eta_minutes"])

    # Cart is retired; fetching cart yields a fresh empty active cart.
    cart = client.get("/api/cart", headers=_auth(token)).json()
    assert cart["items"] == []
    assert cart["total_paise"] == 0

    # Confirmation is marked used and bound to exactly one order.
    db = SessionLocal()
    try:
        conf_row = db.scalars(
            select(OrderConfirmation).where(
                OrderConfirmation.token_hash == hash_confirmation_token(conf)
            )
        ).one()
        assert conf_row.used_at is not None
        order_rows = db.scalars(
            select(Order).where(Order.user_id == profile["id"])
        ).all()
        assert len(order_rows) == 1
        assert order_rows[0].confirmation_id == conf_row.id
        hist = db.scalars(
            select(OrderStatusHistory).where(OrderStatusHistory.order_id == order_rows[0].id)
        ).all()
        assert [h.status for h in hist] == ["PLACED"]
    finally:
        db.close()


def test_confirmation_single_use_prevents_duplicate_orders(client, seeded):
    token, _ = _eval_user(client)
    dish_id, _, _, _, _ = _veg_dish()
    assert _add(client, token, dish_id, 1).status_code == 200
    conf = _preview(client, token).json()["confirmation_id"]

    first = _place(client, token, conf)
    assert first.status_code == 200
    second = _place(client, token, conf)
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "CONFIRMATION_ALREADY_USED"
    orders = client.get("/api/orders", headers=_auth(token)).json()["orders"]
    assert len(orders) == 1


def test_restaurant_closed_or_dish_unavailable_after_preview_blocks_place(client, seeded):
    token, _ = _eval_user(client)
    dish_id, restaurant_id, _, _, _ = _veg_dish()

    # Restaurant closes after preview.
    assert _add(client, token, dish_id, 1).status_code == 200
    conf = _preview(client, token).json()["confirmation_id"]
    db = SessionLocal()
    try:
        db.get(Restaurant, restaurant_id).is_open = False
        db.commit()
    finally:
        db.close()
    try:
        res = _place(client, token, conf)
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "RESTAURANT_CLOSED"
    finally:
        db = SessionLocal()
        try:
            db.get(Restaurant, restaurant_id).is_open = True
            db.commit()
        finally:
            db.close()
    # Confirmation was not consumed by the rejected attempt.
    res = _place(client, token, conf)
    assert res.status_code == 200, res.text

    # Dish becomes unavailable after preview (fresh user/cart).
    token2, _ = _eval_user(client)
    assert _add(client, token2, dish_id, 1).status_code == 200
    conf2 = _preview(client, token2).json()["confirmation_id"]
    db = SessionLocal()
    try:
        db.get(Dish, dish_id).is_available = False
        db.commit()
    finally:
        db.close()
    try:
        res = _place(client, token2, conf2)
        assert res.status_code == 409
        assert res.json()["error"]["code"] == "DISH_UNAVAILABLE"
    finally:
        db = SessionLocal()
        try:
            db.get(Dish, dish_id).is_available = True
            db.commit()
        finally:
            db.close()


def test_diet_change_after_preview_blocks_place(client, seeded):
    token, _ = _eval_user(client, diet="veg", allergens=[])
    non_jain = _find_dish(
        lambda d: d.veg_type == "veg" and not d.jain_friendly and not d.allergens
    )
    assert _add(client, token, non_jain[0], 1).status_code == 200
    conf = _preview(client, token).json()["confirmation_id"]
    assert client.patch("/api/profile", headers=_auth(token), json={"diet": "jain"}).status_code == 200
    res = _place(client, token, conf)
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "DIET_RESTRICTION"
    assert client.get("/api/orders", headers=_auth(token)).json()["orders"] == []


def test_high_value_order_requires_extra_confirmation(client, seeded):
    token, _ = _eval_user(client, diet="nonveg", allergens=[])
    expensive = _find_dish(lambda d: d.price_paise >= 70000, city="Mumbai")
    assert expensive[2] * 3 > 200000
    res = _add(client, token, expensive[0], 3)
    assert res.status_code == 200, res.text
    prev = _preview(client, token).json()
    assert prev["total_paise"] > 200000
    assert prev["requires_high_value_confirmation"] is True
    conf = prev["confirmation_id"]

    res = _place(client, token, conf)
    assert res.status_code == 400
    err = res.json()["error"]
    assert err["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"
    assert err["details"]["total_paise"] == prev["total_paise"]
    assert err["details"]["threshold_paise"] == 200000
    assert client.get("/api/orders", headers=_auth(token)).json()["orders"] == []

    # Same still-valid confirmation succeeds with explicit high-value approval.
    res = _place(client, token, conf, high_value_confirmed=True)
    assert res.status_code == 200, res.text
    order = res.json()
    assert order["total_paise"] == prev["total_paise"]
    assert order["high_value_confirmed"] is True


def test_orders_are_user_scoped_and_listing(client, seeded):
    token_a, _ = _eval_user(client)
    token_b, _ = _eval_user(client)
    order = _place_order(client, token_a)

    own = client.get(f"/api/orders/{order['id']}", headers=_auth(token_a))
    assert own.status_code == 200
    assert own.json()["id"] == order["id"]

    # Another user's order id is indistinguishable from a missing id.
    other = client.get(f"/api/orders/{order['id']}", headers=_auth(token_b))
    assert other.status_code == 404
    assert other.json()["error"]["code"] == "NOT_FOUND"
    other_cancel = client.post(
        f"/api/orders/{order['id']}/cancel", headers=_auth(token_b), json={}
    )
    assert other_cancel.status_code == 404
    assert client.get("/api/orders", headers=_auth(token_b)).json()["orders"] == []

    listed = client.get("/api/orders", headers=_auth(token_a)).json()["orders"]
    assert [o["id"] for o in listed] == [order["id"]]


# ---------------------------------------------------------------------------
# Lifecycle simulator, tracking, cancellation
# ---------------------------------------------------------------------------


def test_simulator_thresholds_are_configurable():
    cfg = Settings(
        simulator_placed_seconds=10,
        simulator_accepted_seconds=20,
        simulator_preparing_seconds=30,
        simulator_out_for_delivery_seconds=40,
    )
    assert cumulative_thresholds_seconds(cfg) == [10, 30, 60, 100]


def _backdate_order(order_id: str, seconds: int) -> None:
    placed_at = utcnow() - timedelta(seconds=seconds)
    db = SessionLocal()
    try:
        order = db.get(Order, order_id)
        delta = placed_at - ensure_utc(order.placed_at)
        order.placed_at = placed_at
        # Shift existing history timestamps by the same delta to keep the
        # simulated clock internally consistent.
        for h in db.scalars(
            select(OrderStatusHistory).where(OrderStatusHistory.order_id == order_id)
        ).all():
            h.changed_at = ensure_utc(h.changed_at) + delta
        db.commit()
    finally:
        db.close()


def test_lifecycle_progression_tracking_and_terminal_delivery(client, seeded):
    token, _ = _eval_user(client)
    order = _place_order(client, token)
    order_id = order["id"]

    # 65s elapsed -> ACCEPTED (threshold 60), deterministic history.
    _backdate_order(order_id, 65)
    body = client.get(f"/api/orders/{order_id}", headers=_auth(token)).json()
    assert body["status"] == "ACCEPTED"
    assert [h["status"] for h in body["history"]] == ["PLACED", "ACCEPTED"]
    assert body["history"][1]["source"] == "simulator"

    # Tracking again does not duplicate history.
    body_again = client.get(f"/api/orders/{order_id}", headers=_auth(token)).json()
    assert [h["status"] for h in body_again["history"]] == ["PLACED", "ACCEPTED"]

    # 200s -> PREPARING (threshold 180).
    _backdate_order(order_id, 200)
    body = client.get(f"/api/orders/{order_id}", headers=_auth(token)).json()
    assert body["status"] == "PREPARING"
    assert [h["status"] for h in body["history"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
    ]

    # 400s -> OUT_FOR_DELIVERY (threshold 360).
    _backdate_order(order_id, 400)
    body = client.get(f"/api/orders/{order_id}", headers=_auth(token)).json()
    assert body["status"] == "OUT_FOR_DELIVERY"

    # 700s -> DELIVERED (threshold 660), delivered_at recorded, terminal.
    _backdate_order(order_id, 700)
    body = client.get(f"/api/orders/{order_id}", headers=_auth(token)).json()
    assert body["status"] == "DELIVERED"
    assert body["delivered_at"] is not None
    assert [h["status"] for h in body["history"]] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    statuses = [h["status"] for h in body["history"]]
    timestamps = [h["changed_at"] for h in body["history"]]
    assert timestamps == sorted(timestamps)

    # Delivered orders cannot be cancelled.
    res = client.post(f"/api/orders/{order_id}/cancel", headers=_auth(token), json={})
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "ORDER_NOT_CANCELLABLE"
    assert client.get(f"/api/orders/{order_id}", headers=_auth(token)).json()["status"] == "DELIVERED"


def test_cancel_allowed_placed_and_accepted_only(client, seeded):
    token, _ = _eval_user(client)

    # Cancel while PLACED.
    placed = _place_order(client, token)
    res = client.post(
        f"/api/orders/{placed['id']}/cancel",
        headers=_auth(token),
        json={"reason": "Changed my mind"},
    )
    assert res.status_code == 200, res.text
    cancelled = res.json()
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["cancelled_at"] is not None
    assert cancelled["cancel_reason"] == "Changed my mind"
    assert cancelled["history"][-1]["status"] == "CANCELLED"

    # Second cancel is rejected.
    res = client.post(f"/api/orders/{placed['id']}/cancel", headers=_auth(token), json={})
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "ORDER_NOT_CANCELLABLE"

    # Cancelled orders never advance under the simulator.
    _backdate_order(placed["id"], 10000)
    body = client.get(f"/api/orders/{placed['id']}", headers=_auth(token)).json()
    assert body["status"] == "CANCELLED"
    assert body["delivered_at"] is None
    assert [h["status"] for h in body["history"]].count("CANCELLED") == 1

    # Cancel while ACCEPTED succeeds.
    accepted = _place_order(client, token)
    _backdate_order(accepted["id"], 65)
    body = client.get(f"/api/orders/{accepted['id']}", headers=_auth(token)).json()
    assert body["status"] == "ACCEPTED"
    res = client.post(
        f"/api/orders/{accepted['id']}/cancel", headers=_auth(token), json={}
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "CANCELLED"

    # Once PREPARING, cancellation is rejected and status stays PREPARING.
    preparing = _place_order(client, token)
    _backdate_order(preparing["id"], 200)
    res = client.post(
        f"/api/orders/{preparing['id']}/cancel", headers=_auth(token), json={}
    )
    assert res.status_code == 409
    err = res.json()["error"]
    assert err["code"] == "ORDER_NOT_CANCELLABLE"
    assert err["details"]["status"] == "PREPARING"
    assert client.get(f"/api/orders/{preparing['id']}", headers=_auth(token)).json()["status"] == "PREPARING"


def test_advance_all_orders_and_determinism(client, seeded):
    token, profile = _eval_user(client)
    order = _place_order(client, token)
    later = utcnow() + timedelta(seconds=10000)
    db = SessionLocal()
    try:
        changed = advance_all_orders(db, now=later)
        assert changed >= 1
        changed_again = advance_all_orders(db, now=later)
        assert changed_again == 0
    finally:
        db.close()
    body = client.get(f"/api/orders/{order['id']}", headers=_auth(token)).json()
    assert body["status"] == "DELIVERED"
    assert [h["status"] for h in body["history"]].count("DELIVERED") == 1
