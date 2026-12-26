"""Catalogue domain service shared by REST and (later) MCP tools."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from ..config import Settings
from ..domain.eligibility import (
    allergen_safe,
    diet_compatible,
    dish_diet_allergen_ok,
)
from ..domain.eta import travel_minutes
from ..errors import ApiError
from ..models import Dish, Restaurant, User
from ..schemas import (
    DishOut,
    MenuRestaurantOut,
    MenuResponse,
    RestaurantSummary,
    SearchResponse,
    SearchAppliedFilters,
    UnmetConstraint,
)

_STAGE_LABELS = {
    "cuisine": "cuisine",
    "open_only": "open status",
    "min_rating": "minimum rating",
    "diet": "diet compatibility",
    "allergen": "allergen safety",
    "budget": "budget",
    "max_eta": "maximum ETA",
}
_STAGE_ORDER = tuple(_STAGE_LABELS.keys())


def _restaurant_platform_suitability(dishes: list[Dish]) -> tuple[bool, bool]:
    available = [d for d in dishes if d.is_available]
    veg_suitable = any(d.veg_type == "veg" for d in available)
    jain_suitable = any(
        d.veg_type == "veg" and d.jain_friendly for d in available
    )
    return veg_suitable, jain_suitable


def _eligible_dishes_for_user(
    dishes: list[Dish],
    *,
    user: User,
    requested_diet: str | None,
    budget_paise: int | None,
) -> tuple[list[Dish], str | None]:
    """Apply hard filters in order; return (eligible, first_failed_stage)."""
    available = [d for d in dishes if d.is_available]
    diet_ok = [
        d
        for d in available
        if dish_diet_allergen_ok(
            user_diet=user.diet,
            user_allergens=[],  # allergen checked separately for diagnostics
            dish_veg_type=d.veg_type,
            dish_jain_friendly=d.jain_friendly,
            dish_allergens=d.allergens,
            requested_diet=requested_diet,
        )
    ]
    if not diet_ok:
        return [], "diet"
    safe = [d for d in diet_ok if allergen_safe(user.allergens, d.allergens)]
    if not safe:
        return [], "allergen"
    if budget_paise is not None:
        in_budget = [d for d in safe if d.price_paise <= budget_paise]
        if not in_budget:
            return [], "budget"
        return in_budget, None
    return safe, None


def search_restaurants_service(
    db: Session,
    *,
    user: User,
    city: str,
    cuisine: str | None = None,
    diet: str | None = None,
    budget_rupees: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    open_only: bool = False,
    settings: Settings | None = None,
) -> SearchResponse:
    if budget_rupees is not None:
        budget_paise: int | None = budget_rupees * 100
        budget_source = "request"
    elif user.default_budget_paise is not None:
        budget_paise = user.default_budget_paise
        budget_source = "profile"
    else:
        budget_paise = None
        budget_source = "none"

    cuisine_norm = cuisine.strip().lower() if cuisine and cuisine.strip() else None

    rests = list(
        db.scalars(
            select(Restaurant)
            .where(Restaurant.city == city)
            .options(selectinload(Restaurant.dishes))
            .order_by(Restaurant.id)
        ).all()
    )

    failures: dict[str, int] = {k: 0 for k in _STAGE_ORDER}
    results: list[RestaurantSummary] = []

    for r in rests:
        dishes = list(r.dishes)
        stage: str | None = None
        if cuisine_norm and r.cuisine.lower() != cuisine_norm:
            stage = "cuisine"
        elif open_only and not r.is_open:
            stage = "open_only"
        elif min_rating is not None and r.rating < min_rating:
            stage = "min_rating"
        else:
            eligible, dish_stage = _eligible_dishes_for_user(
                dishes,
                user=user,
                requested_diet=diet,
                budget_paise=budget_paise,
            )
            if dish_stage:
                stage = dish_stage
            else:
                travel = travel_minutes(
                    restaurant_lat=r.lat,
                    restaurant_lng=r.lng,
                    city=user.city,
                    settings=settings,
                )
                # Restaurant ETA is the fastest eligible dish ETA
                # (dish prep_minutes + travel); max_eta requires at least one
                # eligible dish whose backend-calculated ETA meets the limit.
                eta = min(d.prep_minutes for d in eligible) + travel
                if max_eta is not None and eta > max_eta:
                    stage = "max_eta"
                else:
                    veg_suitable, jain_suitable = _restaurant_platform_suitability(dishes)
                    min_price = min(d.price_paise for d in eligible)
                    results.append(
                        RestaurantSummary(
                            id=r.id,
                            name=r.name,
                            city=r.city,
                            cuisine=r.cuisine,
                            description=r.description,
                            description_is_untrusted=True,
                            rating=r.rating,
                            price_band=r.price_band,
                            is_open=r.is_open,
                            open_hours=r.open_hours,
                            eta_minutes=eta,
                            eta_is_estimate=True,
                            eta_basis="fastest_eligible_dish",
                            veg_suitable=veg_suitable,
                            jain_suitable=jain_suitable,
                            eligible_dish_count=len(eligible),
                            min_eligible_price_paise=min_price,
                            min_eligible_price=min_price // 100,
                        )
                    )
                    continue
        if stage:
            failures[stage] += 1

    results.sort(
        key=lambda x: (
            not x.is_open,
            -x.rating,
            x.eta_minutes,
            x.min_eligible_price_paise,
            x.id,
        )
    )

    unmet: list[UnmetConstraint] = []
    if not results:
        for stage in _STAGE_ORDER:
            count = failures[stage]
            if count:
                unmet.append(
                    UnmetConstraint(
                        constraint=stage,
                        restaurants_excluded=count,
                        message=(
                            f"{count} restaurant(s) excluded by "
                            f"{_STAGE_LABELS[stage]}."
                        ),
                    )
                )
        if not unmet:
            unmet.append(
                UnmetConstraint(
                    constraint="no_match",
                    restaurants_excluded=0,
                    message="No restaurants matched the requested filters.",
                )
            )

    return SearchResponse(
        results=results,
        unmet_constraints=unmet,
        applied_filters=SearchAppliedFilters(
            city=city,
            cuisine=cuisine_norm,
            profile_diet=user.diet,
            requested_diet=diet,
            allergens=list(user.allergens or []),
            budget=budget_paise // 100 if budget_paise is not None else None,
            budget_source=budget_source,
            min_rating=min_rating,
            max_eta=max_eta,
            open_only=open_only,
        ),
    )


def get_menu_service(
    db: Session,
    *,
    user: User,
    restaurant_id: str,
    settings: Settings | None = None,
) -> MenuResponse:
    restaurant = db.scalar(
        select(Restaurant)
        .where(Restaurant.id == restaurant_id)
        .options(selectinload(Restaurant.dishes))
    )
    if restaurant is None:
        raise ApiError(404, "NOT_FOUND", "Restaurant not found.")

    dishes = sorted(restaurant.dishes, key=lambda d: d.id)
    travel = travel_minutes(
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        city=user.city,
        settings=settings,
    )
    out_dishes: list[DishOut] = []
    eligible_for_eta: list[Dish] = []
    for d in dishes:
        d_diet = diet_compatible(user.diet, d.veg_type, d.jain_friendly)
        d_safe = allergen_safe(user.allergens, d.allergens)
        if d.is_available and d_diet and d_safe:
            eligible_for_eta.append(d)
        out_dishes.append(
            DishOut(
                id=d.id,
                restaurant_id=d.restaurant_id,
                name=d.name,
                veg_type=d.veg_type,
                jain_friendly=d.jain_friendly,
                spice_level=d.spice_level,
                allergens=list(d.allergens or []),
                price_paise=d.price_paise,
                price=d.price_paise // 100,
                prep_minutes=d.prep_minutes,
                rating=d.rating,
                is_available=d.is_available,
                diet_compatible=d_diet,
                allergen_safe=d_safe,
                available_for_user=d.is_available and d_diet and d_safe,
                eta_minutes=max(0, d.prep_minutes) + travel,
                eta_is_estimate=True,
            )
        )

    if eligible_for_eta:
        prep = min(d.prep_minutes for d in eligible_for_eta)
    elif dishes:
        prep = min(d.prep_minutes for d in dishes)
    else:
        prep = 0
    eta = max(0, prep) + travel
    veg_suitable, jain_suitable = _restaurant_platform_suitability(dishes)
    return MenuResponse(
        restaurant=MenuRestaurantOut(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            description=restaurant.description,
            description_is_untrusted=True,
            lat=restaurant.lat,
            lng=restaurant.lng,
            rating=restaurant.rating,
            open_hours=restaurant.open_hours,
            is_open=restaurant.is_open,
            price_band=restaurant.price_band,
            eta_minutes=eta,
            eta_is_estimate=True,
            veg_suitable=veg_suitable,
            jain_suitable=jain_suitable,
        ),
        dishes=out_dishes,
        profile_diet=user.diet,
        profile_allergens=list(user.allergens or []),
    )
