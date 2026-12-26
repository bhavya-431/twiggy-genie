from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import User
from ..schemas import AddCartItemRequest, CartOut, UpdateCartItemRequest
from ..services.cart import (
    add_cart_item_service,
    clear_cart_service,
    get_cart_service,
    remove_cart_item_service,
    update_cart_item_service,
)

router = APIRouter(prefix="/api/cart", tags=["cart"])


@router.get("", response_model=CartOut)
def get_cart(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    return get_cart_service(db, user)


@router.post("/items", response_model=CartOut)
def add_cart_item(
    payload: AddCartItemRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    return add_cart_item_service(
        db,
        user,
        dish_id=payload.dish_id,
        quantity=payload.quantity,
        replace_cart=payload.replace_cart,
    )


@router.patch("/items/{item_id}", response_model=CartOut)
def update_cart_item(
    item_id: str,
    payload: UpdateCartItemRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    return update_cart_item_service(
        db, user, item_id=item_id, quantity=payload.quantity
    )


@router.delete("/items/{item_id}", response_model=CartOut)
def remove_cart_item(
    item_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    return remove_cart_item_service(db, user, item_id=item_id)


@router.delete("", response_model=CartOut)
def clear_cart(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CartOut:
    return clear_cart_service(db, user)
