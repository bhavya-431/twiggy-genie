"""Preview confirmation and order operations (PRD FR-ORDER-01..08).

- preview_order creates a short-lived, user-bound, single-use confirmation token
  stored only as a SHA-256 hash alongside an exact cart snapshot.
- place_order requires a valid confirmation and re-validates every hard
  constraint against current DB state before consuming the confirmation
  atomically and inserting the order in one transaction.
- Confirmation consumption is a conditional UPDATE (used_at IS NULL), and
  orders.confirmation_id is UNIQUE, so duplicate placement cannot create
  duplicate orders even under concurrent retries.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..constants import HIGH_VALUE_THRESHOLD_PAISE
from ..domain.lifecycle import advance_order, can_cancel
from ..errors import ApiError
from ..models import (
    Cart,
    Order,
    OrderConfirmation,
    OrderStatusHistory,
    Restaurant,
    User,
)
from ..schemas import (
    CartRestaurantOut,
    OrderListResponse,
    OrderOut,
    OrderStatusHistoryOut,
    PreviewOrderResponse,
)
from ..timeutil import ensure_utc, utcnow
from .cart import (
    ensure_active_cart,
    invalidate_pending_confirmations,
    order_items_out,
    validate_and_price_cart,
)


def hash_confirmation_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _restaurant_out(restaurant: Restaurant) -> CartRestaurantOut:
    return CartRestaurantOut(
        id=restaurant.id,
        name=restaurant.name,
        city=restaurant.city,
        cuisine=restaurant.cuisine,
        is_open=bool(restaurant.is_open),
        open_hours=restaurant.open_hours,
    )


def _clean_notes(notes: str | None) -> str | None:
    if notes is None:
        return None
    cleaned = notes.strip()
    return cleaned or None


def preview_order_service(
    db: Session,
    user: User,
    *,
    notes: str | None = None,
    settings: Settings | None = None,
) -> PreviewOrderResponse:
    cfg = settings or get_settings()
    try:
        cart = ensure_active_cart(db, user)
        priced = validate_and_price_cart(db, user, cart, settings=cfg)
        restaurant: Restaurant = priced["restaurant"]
        clean_notes = _clean_notes(notes)

        # Only the newest preview for a cart remains usable.
        invalidate_pending_confirmations(db, cart.id, reason="SUPERSEDED")

        token = secrets.token_urlsafe(32)
        token_hash = hash_confirmation_token(token)
        now = utcnow()
        expires_at = now + timedelta(minutes=max(1, int(cfg.confirmation_ttl_minutes)))
        requires_high_value = priced["total_paise"] > HIGH_VALUE_THRESHOLD_PAISE

        snapshot: dict[str, Any] = {
            "restaurant_id": restaurant.id,
            "restaurant_name": restaurant.name,
            "cart_version": priced["cart_version"],
            "items": priced["items"],
            "subtotal_paise": priced["subtotal_paise"],
            "fees_paise": priced["fees_paise"],
            "total_paise": priced["total_paise"],
            "eta_minutes": priced["eta_minutes"],
            "notes": clean_notes,
        }
        confirmation = OrderConfirmation(
            token_hash=token_hash,
            user_id=user.id,
            cart_id=cart.id,
            cart_version=cart.version,
            cart_snapshot=snapshot,
            total_paise=priced["total_paise"],
            requires_high_value_confirmation=requires_high_value,
            restaurant_open=True,
            expires_at=expires_at,
        )
        db.add(confirmation)
        db.commit()

        return PreviewOrderResponse(
            confirmation_id=token,
            expires_at=ensure_utc(expires_at),
            restaurant=_restaurant_out(restaurant),
            items=order_items_out(priced["items"]),
            subtotal_paise=priced["subtotal_paise"],
            subtotal=priced["subtotal_paise"] // 100,
            fees_paise=priced["fees_paise"],
            fees=priced["fees_paise"] // 100,
            total_paise=priced["total_paise"],
            total=priced["total_paise"] // 100,
            eta_minutes=priced["eta_minutes"],
            eta_is_estimate=True,
            notes=clean_notes,
            requires_high_value_confirmation=requires_high_value,
            high_value_threshold_paise=HIGH_VALUE_THRESHOLD_PAISE,
        )
    except ApiError:
        db.rollback()
        raise


def _snapshot_matches_confirmation(
    priced: dict[str, Any], confirmation: OrderConfirmation
) -> bool:
    snap = confirmation.cart_snapshot or {}
    if snap.get("restaurant_id") != priced["restaurant"].id:
        return False
    if int(snap.get("subtotal_paise", -1)) != priced["subtotal_paise"]:
        return False
    if int(snap.get("fees_paise", -1)) != priced["fees_paise"]:
        return False
    if int(snap.get("total_paise", -1)) != priced["total_paise"]:
        return False
    expected_items = [
        (i["dish_id"], int(i["quantity"]), int(i["unit_price_paise"]))
        for i in snap.get("items", [])
    ]
    actual_items = [
        (i["dish_id"], int(i["quantity"]), int(i["unit_price_paise"]))
        for i in priced["items"]
    ]
    return expected_items == actual_items


def place_order_service(
    db: Session,
    user: User,
    *,
    confirmation_id: str,
    high_value_confirmed: bool = False,
    settings: Settings | None = None,
) -> OrderOut:
    cfg = settings or get_settings()
    now = utcnow()
    token_hash = hash_confirmation_token(confirmation_id)
    try:
        confirmation = db.scalars(
            select(OrderConfirmation)
            .where(OrderConfirmation.token_hash == token_hash)
            .with_for_update()
        ).first()
        if confirmation is None or confirmation.user_id != user.id:
            raise ApiError(
                400,
                "INVALID_CONFIRMATION",
                "Confirmation is invalid. Request a new order preview.",
            )
        if confirmation.used_at is not None:
            raise ApiError(
                409,
                "CONFIRMATION_ALREADY_USED",
                "This confirmation was already used to place an order.",
            )
        if confirmation.invalidated_at is not None:
            if confirmation.invalidated_reason == "CART_CHANGED":
                raise ApiError(
                    409,
                    "CART_CHANGED",
                    "Your cart changed after preview. Request a new preview.",
                )
            raise ApiError(
                400,
                "INVALID_CONFIRMATION",
                "Confirmation was superseded by a newer preview.",
            )
        if ensure_utc(confirmation.expires_at) <= now:
            raise ApiError(
                400,
                "CONFIRMATION_EXPIRED",
                "Confirmation has expired. Request a new order preview.",
            )

        cart = db.get(Cart, confirmation.cart_id)
        if (
            cart is None
            or cart.user_id != user.id
            or cart.status != "active"
            or cart.version != confirmation.cart_version
        ):
            raise ApiError(
                409,
                "CART_CHANGED",
                "Your cart changed after preview. Request a new preview.",
            )

        priced = validate_and_price_cart(db, user, cart, settings=cfg)
        if not _snapshot_matches_confirmation(priced, confirmation):
            raise ApiError(
                409,
                "CART_CHANGED",
                "Your cart no longer matches the preview. Request a new preview.",
            )

        requires_high_value = (
            bool(confirmation.requires_high_value_confirmation)
            or priced["total_paise"] > HIGH_VALUE_THRESHOLD_PAISE
        )
        if requires_high_value and not high_value_confirmed:
            raise ApiError(
                400,
                "HIGH_VALUE_CONFIRMATION_REQUIRED",
                (
                    f"Order total exceeds Rs {HIGH_VALUE_THRESHOLD_PAISE // 100}. "
                    "Explicit high-value confirmation is required before placing."
                ),
                {
                    "total_paise": priced["total_paise"],
                    "threshold_paise": HIGH_VALUE_THRESHOLD_PAISE,
                },
            )

        # Atomically consume the confirmation. Only one request can flip
        # used_at from NULL to a timestamp.
        consume = db.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.id == confirmation.id,
                OrderConfirmation.used_at.is_(None),
                OrderConfirmation.invalidated_at.is_(None),
            )
            .values(used_at=now)
        )
        if consume.rowcount != 1:
            db.rollback()
            raise ApiError(
                409,
                "CONFIRMATION_ALREADY_USED",
                "This confirmation is no longer valid or was already used.",
            )

        snap = confirmation.cart_snapshot or {}
        order = Order(
            user_id=user.id,
            restaurant_id=priced["restaurant"].id,
            confirmation_id=confirmation.id,
            status="PLACED",
            items_snapshot=priced["items"],
            subtotal_paise=priced["subtotal_paise"],
            fees_paise=priced["fees_paise"],
            total_paise=priced["total_paise"],
            delivery_address_snapshot=user.address,
            notes=snap.get("notes"),
            eta_minutes=priced["eta_minutes"],
            high_value_confirmed=bool(high_value_confirmed),
            placed_at=now,
            updated_at=now,
        )
        db.add(order)
        db.flush()
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                status="PLACED",
                changed_at=now,
                source="system",
            )
        )
        # Retire the cart so subsequent views start a fresh empty cart.
        cart.status = "checked_out"
        cart.updated_at = now
        db.commit()
        return _order_out(db, order, priced["restaurant"])
    except ApiError:
        db.rollback()
        raise
    except IntegrityError:
        # Unique orders.confirmation_id protects against duplicate orders.
        db.rollback()
        raise ApiError(
            409,
            "CONFIRMATION_ALREADY_USED",
            "This confirmation was already used to place an order.",
        )


def _order_out(db: Session, order: Order, restaurant: Restaurant | None = None) -> OrderOut:
    restaurant = restaurant or db.get(Restaurant, order.restaurant_id)
    if restaurant is None:
        raise ApiError(404, "NOT_FOUND", "Restaurant for this order was not found.")
    history = list(
        db.scalars(
            select(OrderStatusHistory)
            .where(OrderStatusHistory.order_id == order.id)
            .order_by(OrderStatusHistory.changed_at, OrderStatusHistory.id)
        ).all()
    )
    placed_at = ensure_utc(order.placed_at)
    return OrderOut(
        id=order.id,
        restaurant=_restaurant_out(restaurant),
        status=order.status,
        items=order_items_out(order.items_snapshot),
        subtotal_paise=order.subtotal_paise,
        subtotal=order.subtotal_paise // 100,
        fees_paise=order.fees_paise,
        fees=order.fees_paise // 100,
        total_paise=order.total_paise,
        total=order.total_paise // 100,
        delivery_address=order.delivery_address_snapshot,
        notes=order.notes,
        eta_minutes=order.eta_minutes,
        eta_is_estimate=True,
        estimated_delivery_at=placed_at + timedelta(minutes=order.eta_minutes),
        high_value_confirmed=bool(order.high_value_confirmed),
        placed_at=placed_at,
        updated_at=ensure_utc(order.updated_at),
        cancelled_at=ensure_utc(order.cancelled_at) if order.cancelled_at else None,
        delivered_at=ensure_utc(order.delivered_at) if order.delivered_at else None,
        cancel_reason=order.cancel_reason,
        history=[
            OrderStatusHistoryOut(
                status=h.status,
                changed_at=ensure_utc(h.changed_at),
                source=h.source,
            )
            for h in history
        ],
    )


def _owned_order(db: Session, user: User, order_id: str) -> Order:
    order = db.scalars(
        select(Order).where(Order.id == order_id, Order.user_id == user.id)
    ).first()
    if order is None:
        # Do not reveal whether another user's order id exists.
        raise ApiError(404, "NOT_FOUND", "Order not found.", {"order_id": order_id})
    return order


def _advance_and_commit(
    db: Session, order: Order, settings: Settings | None = None
) -> None:
    if advance_order(db, order, settings=settings):
        db.commit()


def track_order_service(
    db: Session,
    user: User,
    *,
    order_id: str,
    settings: Settings | None = None,
) -> OrderOut:
    try:
        order = _owned_order(db, user, order_id)
        _advance_and_commit(db, order, settings=settings)
        return _order_out(db, order)
    except ApiError:
        db.rollback()
        raise


def list_orders_service(
    db: Session, user: User, *, settings: Settings | None = None
) -> OrderListResponse:
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == user.id)
            .order_by(Order.placed_at.desc(), Order.id.desc())
        ).all()
    )
    changed = False
    for order in orders:
        if advance_order(db, order, settings=settings):
            changed = True
    if changed:
        db.commit()
    return OrderListResponse(orders=[_order_out(db, o) for o in orders])


def cancel_order_service(
    db: Session,
    user: User,
    *,
    order_id: str,
    reason: str | None = None,
    settings: Settings | None = None,
) -> OrderOut:
    try:
        order = _owned_order(db, user, order_id)
        # Bring status up to date first so the cancellation cutoff is honest.
        if advance_order(db, order, settings=settings):
            db.commit()

        if not can_cancel(order.status):
            raise ApiError(
                409,
                "ORDER_NOT_CANCELLABLE",
                (
                    "Order can no longer be cancelled."
                    if order.status not in {"CANCELLED", "DELIVERED"}
                    else f"Order is already {order.status.lower()}."
                ),
                {
                    "status": order.status,
                    "cancellable_statuses": ["PLACED", "ACCEPTED"],
                },
            )

        now = utcnow()
        order.status = "CANCELLED"
        order.cancelled_at = now
        order.updated_at = now
        order.cancel_reason = _clean_notes(reason)
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                status="CANCELLED",
                changed_at=now,
                source="system",
            )
        )
        db.commit()
        return _order_out(db, order)
    except ApiError:
        db.rollback()
        raise

