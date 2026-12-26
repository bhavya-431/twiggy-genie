"""User-scoped cart operations (PRD FR-CART-01..05, FR-SAFE-01..03).

Rules enforced here, not in the client/agent:
- Every cart/item lookup is scoped to the authenticated user's active cart.
- Every mutation (add, update quantity, remove, clear) validates the affected
  dish against availability, restaurant-open state, user diet, and allergens.
- Prices and totals are computed from current DB dish prices in integer paise.
- Cart ETA = max dish prep time + travel time from restaurant to user city.
- Any successful mutation increments the cart version and invalidates pending
  order confirmations for that cart.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..domain.eligibility import (
    allergen_safe,
    diet_compatible,
    normalize_dish_allergens,
    normalize_user_allergens,
)
from ..domain.eta import travel_minutes
from ..errors import ApiError
from ..models import Cart, CartItem, Dish, OrderConfirmation, Restaurant, User
from ..schemas import (
    CartItemOut,
    CartOut,
    CartRestaurantOut,
    OrderItemOut,
)
from ..timeutil import utcnow

MAX_ITEM_QUANTITY = 20


def _restaurant_out(restaurant: Restaurant) -> CartRestaurantOut:
    return CartRestaurantOut(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        is_open=bool(restaurant.is_open),
        open_hours=restaurant.open_hours,
    )


def _validate_dish_for_user(dish: Dish, restaurant: Restaurant | None, user: User) -> None:
    if not dish.is_available:
        raise ApiError(
            409,
            "DISH_UNAVAILABLE",
            f"'{dish.name}' is currently unavailable.",
            {"dish_id": dish.id},
        )
    if restaurant is None or not restaurant.is_open:
        raise ApiError(
            409,
            "RESTAURANT_CLOSED",
            (
                f"'{restaurant.name if restaurant else dish.restaurant_id}' is "
                "currently closed and cannot accept orders."
            ),
            {"restaurant_id": dish.restaurant_id},
        )
    if not diet_compatible(user.diet, dish.veg_type, bool(dish.jain_friendly)):
        raise ApiError(
            409,
            "DIET_RESTRICTION",
            f"'{dish.name}' is not compatible with your {user.diet} diet.",
            {
                "dish_id": dish.id,
                "user_diet": user.diet,
                "veg_type": dish.veg_type,
                "jain_friendly": bool(dish.jain_friendly),
            },
        )
    user_allergens = normalize_user_allergens(user.allergens)
    if user_allergens:
        dish_allergens = normalize_dish_allergens(dish.allergens)
        if not allergen_safe(user.allergens, dish.allergens):
            if dish_allergens is None:
                raise ApiError(
                    409,
                    "ALLERGEN_RESTRICTION",
                    (
                        f"Allergen safety for '{dish.name}' could not be verified "
                        "against your declared allergies."
                    ),
                    {"dish_id": dish.id, "metadata_missing": True},
                )
            matched = sorted(user_allergens & dish_allergens)
            raise ApiError(
                409,
                "ALLERGEN_RESTRICTION",
                f"'{dish.name}' contains allergens you declared: {', '.join(matched)}.",
                {"dish_id": dish.id, "matched_allergens": matched},
            )


def ensure_active_cart(db: Session, user: User) -> Cart:
    cart = db.scalars(
        select(Cart)
        .where(Cart.user_id == user.id, Cart.status == "active")
        .order_by(Cart.created_at.desc())
        .limit(1)
    ).first()
    if cart is None:
        cart = Cart(user_id=user.id, status="active", version=0)
        db.add(cart)
        db.flush()
    return cart


def invalidate_pending_confirmations(
    db: Session, cart_id: str, reason: str = "CART_CHANGED"
) -> None:
    db.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.cart_id == cart_id,
            OrderConfirmation.used_at.is_(None),
            OrderConfirmation.invalidated_at.is_(None),
        )
        .values(invalidated_at=utcnow(), invalidated_reason=reason)
    )


def _cart_items(db: Session, cart_id: str) -> list[CartItem]:
    return list(
        db.scalars(
            select(CartItem)
            .where(CartItem.cart_id == cart_id)
            .order_by(CartItem.created_at, CartItem.id)
        ).all()
    )


def build_cart_view(
    db: Session, user: User, cart: Cart, settings: Settings | None = None
) -> CartOut:
    cfg = settings or get_settings()
    items = _cart_items(db, cart.id)
    dishes = {
        d.id: d
        for d in db.scalars(
            select(Dish).where(Dish.id.in_([i.dish_id for i in items]))
        ).all()
    } if items else {}

    restaurant = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    if items and restaurant is None:
        restaurant = db.get(Restaurant, dishes[items[0].dish_id].restaurant_id)

    item_outs: list[CartItemOut] = []
    subtotal_paise = 0
    max_prep = 0
    for item in items:
        dish = dishes.get(item.dish_id)
        if dish is None:
            continue
        line_total = dish.price_paise * item.quantity
        subtotal_paise += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        item_outs.append(
            CartItemOut(
                id=item.id,
                dish_id=dish.id,
                name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=bool(dish.jain_friendly),
                allergens=list(dish.allergens or []),
                spice_level=dish.spice_level,
                quantity=item.quantity,
                unit_price_paise=dish.price_paise,
                unit_price=dish.price_paise // 100,
                line_total_paise=line_total,
                line_total=line_total // 100,
                prep_minutes=dish.prep_minutes,
                is_available=bool(dish.is_available),
            )
        )

    fees_paise = int(cfg.order_fee_paise) if item_outs else 0
    total_paise = subtotal_paise + fees_paise

    eta_minutes: int | None = None
    if item_outs and restaurant is not None:
        eta_minutes = max_prep + travel_minutes(
            restaurant_lat=restaurant.lat,
            restaurant_lng=restaurant.lng,
            city=user.city,
            settings=cfg,
        )

    budget = user.default_budget_paise
    return CartOut(
        id=cart.id,
        restaurant=_restaurant_out(restaurant) if restaurant and item_outs else None,
        items=item_outs,
        subtotal_paise=subtotal_paise,
        subtotal=subtotal_paise // 100,
        fees_paise=fees_paise,
        fees=fees_paise // 100,
        total_paise=total_paise,
        total=total_paise // 100,
        eta_minutes=eta_minutes,
        eta_is_estimate=True,
        version=cart.version,
        is_open=bool(restaurant.is_open) if restaurant and item_outs else None,
        profile_budget_paise=budget,
        profile_budget_exceeded=bool(budget is not None and item_outs and total_paise > budget),
    )


def get_cart_service(db: Session, user: User) -> CartOut:
    cart = ensure_active_cart(db, user)
    db.commit()
    return build_cart_view(db, user, cart)


def _commit(db: Session) -> None:
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise


def add_cart_item_service(
    db: Session,
    user: User,
    *,
    dish_id: str,
    quantity: int,
    replace_cart: bool = False,
    settings: Settings | None = None,
) -> CartOut:
    if quantity < 1 or quantity > MAX_ITEM_QUANTITY:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.",
            {"field": "quantity"},
        )
    try:
        dish = db.get(Dish, dish_id)
        if dish is None:
            raise ApiError(404, "NOT_FOUND", "Dish not found.", {"dish_id": dish_id})
        restaurant = db.get(Restaurant, dish.restaurant_id)
        _validate_dish_for_user(dish, restaurant, user)

        cart = ensure_active_cart(db, user)
        existing_items = _cart_items(db, cart.id)

        if (
            existing_items
            and cart.restaurant_id is not None
            and cart.restaurant_id != dish.restaurant_id
        ):
            if not replace_cart:
                current = db.get(Restaurant, cart.restaurant_id)
                raise ApiError(
                    409,
                    "CART_RESTAURANT_MISMATCH",
                    (
                        "Your cart contains items from "
                        f"'{current.name if current else cart.restaurant_id}'. "
                        "Clear the cart or confirm switching restaurants."
                    ),
                    {
                        "cart_restaurant_id": cart.restaurant_id,
                        "cart_restaurant_name": current.name if current else None,
                        "requested_restaurant_id": dish.restaurant_id,
                        "requested_restaurant_name": restaurant.name if restaurant else None,
                    },
                )
            db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
            existing_items = []
            cart.restaurant_id = dish.restaurant_id

        if cart.restaurant_id is None:
            cart.restaurant_id = dish.restaurant_id

        existing = next((i for i in existing_items if i.dish_id == dish.id), None)
        if existing is not None:
            new_quantity = existing.quantity + quantity
            if new_quantity > MAX_ITEM_QUANTITY:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    f"Total quantity for a dish cannot exceed {MAX_ITEM_QUANTITY}.",
                    {"field": "quantity", "max_quantity": MAX_ITEM_QUANTITY},
                )
            existing.quantity = new_quantity
            existing.unit_price_paise = dish.price_paise
        else:
            db.add(
                CartItem(
                    cart_id=cart.id,
                    dish_id=dish.id,
                    quantity=quantity,
                    unit_price_paise=dish.price_paise,
                )
            )

        cart.version = (cart.version or 0) + 1
        cart.updated_at = utcnow()
        invalidate_pending_confirmations(db, cart.id)
        db.flush()
        view = build_cart_view(db, user, cart, settings=settings or get_settings())
        _commit(db)
        return view
    except ApiError:
        db.rollback()
        raise


def _owned_active_item(db: Session, user: User, item_id: str) -> CartItem:
    item = db.scalars(
        select(CartItem)
        .join(Cart, Cart.id == CartItem.cart_id)
        .where(
            CartItem.id == item_id,
            Cart.user_id == user.id,
            Cart.status == "active",
        )
    ).first()
    if item is None:
        raise ApiError(404, "NOT_FOUND", "Cart item not found.", {"item_id": item_id})
    return item


def update_cart_item_service(
    db: Session,
    user: User,
    *,
    item_id: str,
    quantity: int,
    settings: Settings | None = None,
) -> CartOut:
    if quantity < 1 or quantity > MAX_ITEM_QUANTITY:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.",
            {"field": "quantity"},
        )
    try:
        item = _owned_active_item(db, user, item_id)
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            raise ApiError(404, "NOT_FOUND", "Dish not found.", {"dish_id": item.dish_id})
        restaurant = db.get(Restaurant, dish.restaurant_id)
        # Re-check hard constraints on every mutation.
        _validate_dish_for_user(dish, restaurant, user)

        cart = db.get(Cart, item.cart_id)
        if cart is None:
            raise ApiError(404, "NOT_FOUND", "Cart not found.")
        item.quantity = quantity
        item.unit_price_paise = dish.price_paise
        cart.version = (cart.version or 0) + 1
        cart.updated_at = utcnow()
        invalidate_pending_confirmations(db, cart.id)
        db.flush()
        view = build_cart_view(db, user, cart, settings=settings or get_settings())
        _commit(db)
        return view
    except ApiError:
        db.rollback()
        raise


def remove_cart_item_service(
    db: Session, user: User, *, item_id: str, settings: Settings | None = None
) -> CartOut:
    try:
        item = _owned_active_item(db, user, item_id)
        cart = db.get(Cart, item.cart_id)
        if cart is None:
            raise ApiError(404, "NOT_FOUND", "Cart not found.")
        db.delete(item)
        db.flush()
        remaining = db.scalars(
            select(CartItem.id).where(CartItem.cart_id == cart.id)
        ).all()
        if not remaining:
            cart.restaurant_id = None
        cart.version = (cart.version or 0) + 1
        cart.updated_at = utcnow()
        invalidate_pending_confirmations(db, cart.id)
        db.flush()
        view = build_cart_view(db, user, cart, settings=settings or get_settings())
        _commit(db)
        return view
    except ApiError:
        db.rollback()
        raise


def clear_cart_service(
    db: Session, user: User, settings: Settings | None = None
) -> CartOut:
    try:
        cart = ensure_active_cart(db, user)
        db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
        cart.restaurant_id = None
        cart.version = (cart.version or 0) + 1
        cart.updated_at = utcnow()
        invalidate_pending_confirmations(db, cart.id)
        db.flush()
        view = build_cart_view(db, user, cart, settings=settings or get_settings())
        _commit(db)
        return view
    except ApiError:
        db.rollback()
        raise


def validate_and_price_cart(
    db: Session, user: User, cart: Cart, settings: Settings | None = None
) -> dict[str, Any]:
    """Authoritative validation + pricing used by preview and place_order."""
    cfg = settings or get_settings()
    items = _cart_items(db, cart.id)
    if not items or cart.restaurant_id is None:
        raise ApiError(400, "VALIDATION_ERROR", "Cart is empty.", {"field": "cart"})

    restaurant = db.get(Restaurant, cart.restaurant_id)
    if restaurant is None:
        raise ApiError(
            409,
            "RESTAURANT_CLOSED",
            "The restaurant for this cart is no longer available.",
            {"restaurant_id": cart.restaurant_id},
        )
    if not restaurant.is_open:
        raise ApiError(
            409,
            "RESTAURANT_CLOSED",
            f"'{restaurant.name}' is currently closed and cannot accept orders.",
            {"restaurant_id": restaurant.id},
        )

    snapshot_items: list[dict[str, Any]] = []
    subtotal_paise = 0
    max_prep = 0
    for item in items:
        dish = db.get(Dish, item.dish_id)
        if dish is None:
            raise ApiError(
                409,
                "DISH_UNAVAILABLE",
                "A dish in your cart is no longer available.",
                {"dish_id": item.dish_id},
            )
        _validate_dish_for_user(dish, restaurant, user)
        if dish.restaurant_id != restaurant.id:
            raise ApiError(
                409,
                "VALIDATION_ERROR",
                "Cart contains dishes from multiple restaurants.",
            )
        line_total = dish.price_paise * item.quantity
        subtotal_paise += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        snapshot_items.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "quantity": item.quantity,
                "unit_price_paise": dish.price_paise,
                "line_total_paise": line_total,
                "prep_minutes": dish.prep_minutes,
                "veg_type": dish.veg_type,
                "jain_friendly": bool(dish.jain_friendly),
                "allergens": list(dish.allergens or []),
            }
        )

    fees_paise = int(cfg.order_fee_paise)
    total_paise = subtotal_paise + fees_paise
    eta_minutes = max_prep + travel_minutes(
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        city=user.city,
        settings=cfg,
    )
    return {
        "restaurant": restaurant,
        "items": snapshot_items,
        "subtotal_paise": subtotal_paise,
        "fees_paise": fees_paise,
        "total_paise": total_paise,
        "eta_minutes": eta_minutes,
        "cart_version": cart.version,
    }


def order_items_out(items_snapshot: list[dict[str, Any]]) -> list[OrderItemOut]:
    out: list[OrderItemOut] = []
    for item in items_snapshot:
        unit = int(item["unit_price_paise"])
        quantity = int(item["quantity"])
        line = int(item.get("line_total_paise", unit * quantity))
        out.append(
            OrderItemOut(
                dish_id=item["dish_id"],
                name=item["name"],
                quantity=quantity,
                unit_price_paise=unit,
                unit_price=unit // 100,
                line_total_paise=line,
                line_total=line // 100,
                prep_minutes=int(item.get("prep_minutes", 0)),
                veg_type=item.get("veg_type", "veg"),
                jain_friendly=bool(item.get("jain_friendly", False)),
                allergens=list(item.get("allergens", [])),
            )
        )
    return out
