from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import User
from ..schemas import (
    CancelOrderRequest,
    OrderListResponse,
    OrderOut,
    PlaceOrderRequest,
    PreviewOrderRequest,
    PreviewOrderResponse,
)
from ..services.orders import (
    cancel_order_service,
    list_orders_service,
    place_order_service,
    preview_order_service,
    track_order_service,
)

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=PreviewOrderResponse)
def preview_order(
    payload: PreviewOrderRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PreviewOrderResponse:
    notes = payload.notes if payload else None
    return preview_order_service(db, user, notes=notes)


@router.post("", response_model=OrderOut)
def place_order(
    payload: PlaceOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    return place_order_service(
        db,
        user,
        confirmation_id=payload.confirmation_id,
        high_value_confirmed=payload.high_value_confirmed,
    )


@router.get("", response_model=OrderListResponse)
def list_orders(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderListResponse:
    return list_orders_service(db, user)


@router.get("/{order_id}", response_model=OrderOut)
def track_order(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    return track_order_service(db, user, order_id=order_id)


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_order(
    order_id: str,
    payload: CancelOrderRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OrderOut:
    reason = payload.reason if payload else None
    return cancel_order_service(db, user, order_id=order_id, reason=reason)
