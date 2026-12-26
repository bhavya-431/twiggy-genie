"""Deterministic ETA model (PRD FR-ETA-01..05).

ETA = preparation time + travel time.

Travel time:
- distance = haversine between restaurant lat/lng and customer location.
- Customer location uses city centroid fallback because dataset/profiles have
  no user coordinates (address is free text). Centroids are computed from the
  supplied dataset's restaurant coordinates (see constants.CITY_CENTROIDS).
- travel_minutes = ceil(distance_km / TRAVEL_SPEED_KMH * 60)
                   + TRAVEL_OVERHEAD_MINUTES
- If restaurant coordinates are missing: FALLBACK_TRAVEL_MINUTES.
All knobs are environment-configurable via Settings.
ETA is always reported as an estimate, never a guarantee.
"""

import math
from typing import Any

from ..config import Settings, get_settings
from ..constants import CITY_CENTROIDS


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * radius_km * math.asin(math.sqrt(a))


def user_location_for_city(city: str) -> tuple[float, float] | None:
    return CITY_CENTROIDS.get(city)


def travel_minutes(
    *,
    restaurant_lat: float | None,
    restaurant_lng: float | None,
    city: str,
    settings: Settings | None = None,
) -> int:
    cfg = settings or get_settings()
    user_loc = user_location_for_city(city)
    if (
        restaurant_lat is None
        or restaurant_lng is None
        or user_loc is None
    ):
        return int(cfg.fallback_travel_minutes)
    distance_km = haversine_km(
        float(restaurant_lat), float(restaurant_lng), user_loc[0], user_loc[1]
    )
    driving = math.ceil(distance_km / max(cfg.travel_speed_kmh, 0.1) * 60)
    return max(0, driving + int(cfg.travel_overhead_minutes))


def estimate_eta_minutes(
    *,
    prep_minutes: int,
    restaurant_lat: float | None,
    restaurant_lng: float | None,
    city: str,
    settings: Settings | None = None,
) -> int:
    return max(0, int(prep_minutes)) + travel_minutes(
        restaurant_lat=restaurant_lat,
        restaurant_lng=restaurant_lng,
        city=city,
        settings=settings,
    )
