"""Deterministic order lifecycle simulator (PRD FR-ORDER-06..08).

Status order:
    PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED

- Progression is driven only by elapsed wall-clock time from placed_at and
  configurable per-transition durations.
- CANCELLED and DELIVERED are terminal and never advance.
- Cancellation is allowed only in PLACED or ACCEPTED (before the kitchen has
  started PREPARING).
- Each transition appends an order_status_history row with source="simulator".
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings, get_settings
from ..models import Order, OrderStatusHistory
from ..timeutil import ensure_utc, utcnow

STATUS_ORDER = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
TERMINAL_STATUSES = {"CANCELLED", "DELIVERED"}
CANCELLABLE_STATUSES = {"PLACED", "ACCEPTED"}


def transition_durations_seconds(settings: Settings | None = None) -> list[int]:
    cfg = settings or get_settings()
    return [
        max(0, int(cfg.simulator_placed_seconds)),
        max(0, int(cfg.simulator_accepted_seconds)),
        max(0, int(cfg.simulator_preparing_seconds)),
        max(0, int(cfg.simulator_out_for_delivery_seconds)),
    ]


def cumulative_thresholds_seconds(settings: Settings | None = None) -> list[int]:
    thresholds: list[int] = []
    total = 0
    for duration in transition_durations_seconds(settings):
        total += duration
        thresholds.append(total)
    return thresholds


def can_cancel(status: str) -> bool:
    return status in CANCELLABLE_STATUSES


def advance_order(
    db: Session,
    order: Order,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> bool:
    """Advance one order to the status dictated by elapsed time.

    Returns True if the order status changed. Caller is responsible for commit.
    """
    if order.status in TERMINAL_STATUSES:
        return False
    if order.status not in STATUS_ORDER:
        return False

    current_time = ensure_utc(now) if now is not None else utcnow()
    placed_at = ensure_utc(order.placed_at)
    elapsed = (current_time - placed_at).total_seconds()
    thresholds = cumulative_thresholds_seconds(settings)

    target_index = 0
    for idx, threshold in enumerate(thresholds):
        if elapsed >= threshold:
            target_index = idx + 1

    current_index = STATUS_ORDER.index(order.status)
    if target_index <= current_index:
        return False

    changed = False
    for idx in range(current_index + 1, target_index + 1):
        status = STATUS_ORDER[idx]
        changed_at = placed_at + timedelta(seconds=thresholds[idx - 1])
        order.status = status
        order.updated_at = changed_at
        if status == "DELIVERED":
            order.delivered_at = changed_at
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                status=status,
                changed_at=changed_at,
                source="simulator",
            )
        )
        changed = True
    return changed


def advance_all_orders(
    db: Session,
    *,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> int:
    """Advance every non-terminal order; commits. Returns number changed."""
    current_time = ensure_utc(now) if now is not None else utcnow()
    orders = list(
        db.scalars(
            select(Order).where(
                Order.status.in_(["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"])
            )
        ).all()
    )
    changed = 0
    for order in orders:
        if advance_order(db, order, now=current_time, settings=settings):
            changed += 1
    if changed:
        db.commit()
    return changed
