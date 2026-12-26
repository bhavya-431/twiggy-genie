from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..constants import CITIES, DIETS
from ..db import get_db
from ..deps import get_current_user
from ..errors import ApiError
from ..models import User
from ..schemas import MenuResponse, SearchResponse
from ..services.catalogue import get_menu_service, search_restaurants_service

router = APIRouter(prefix="/api/restaurants", tags=["catalogue"])


@router.get("", response_model=SearchResponse)
def search_restaurants(
    city: str | None = Query(default=None),
    cuisine: str | None = Query(default=None, max_length=64),
    diet: str | None = Query(default=None),
    budget: int | None = Query(default=None, ge=1, le=10_000_000),
    max_price: int | None = Query(default=None, ge=1, le=10_000_000),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta: int | None = Query(default=None, ge=1, le=600),
    open_only: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SearchResponse:
    if budget is not None and max_price is not None and budget != max_price:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "Provide only one of budget or max_price.",
        )
    budget_rupees = budget if budget is not None else max_price

    if city is not None:
        lookup = {c.lower(): c for c in CITIES}
        canonical = lookup.get(city.strip().lower())
        if not canonical:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                f"Unsupported city; allowed: {', '.join(CITIES)}",
                {"field": "city"},
            )
        search_city = canonical
    else:
        search_city = user.city

    if diet is not None:
        diet_norm = diet.strip().lower()
        if diet_norm not in DIETS:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                f"Invalid diet; allowed: {', '.join(DIETS)}",
                {"field": "diet"},
            )
        diet = diet_norm

    return search_restaurants_service(
        db,
        user=user,
        city=search_city,
        cuisine=cuisine,
        diet=diet,
        budget_rupees=budget_rupees,
        min_rating=min_rating,
        max_eta=max_eta,
        open_only=open_only,
    )


@router.get("/{restaurant_id}/menu", response_model=MenuResponse)
def get_menu(
    restaurant_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MenuResponse:
    return get_menu_service(db, user=user, restaurant_id=restaurant_id)
