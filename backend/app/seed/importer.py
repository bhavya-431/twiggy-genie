"""Validate and idempotently import the supplied Twiggy dataset.

README is the source of truth for fields and enum values. JSON is primary;
CSV is parsed and cross-checked so divergent files fail before any DB write.
Source identifiers are preserved as primary keys (R001..R120, D0001..D3000)
so imported rows are traceable to the dataset.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..constants import ALLERGENS, CITIES, CUISINES, VEG_TYPES
from ..models import Dish, Restaurant

RESTAURANT_FIELDS = (
    "id",
    "name",
    "city",
    "cuisine",
    "description",
    "lat",
    "lng",
    "rating",
    "open_hours",
    "is_open",
    "price_band",
)
DISH_FIELDS = (
    "id",
    "restaurant_id",
    "name",
    "veg_type",
    "jain_friendly",
    "spice_level",
    "allergens",
    "price",
    "prep_minutes",
    "rating",
)
_OPEN_HOURS_RE = re.compile(r"^\d{2}:\d{2}-\d{2}:\d{2}$")
_R_ID_RE = re.compile(r"^R\d{3}$")
_D_ID_RE = re.compile(r"^D\d{4}$")


class DatasetValidationError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        self.errors = errors
        super().__init__("Dataset validation failed: " + "; ".join(errors[:10]))


@dataclass
class SeedResult:
    restaurants_total: int
    dishes_total: int
    restaurants_created: int
    restaurants_updated: int
    dishes_created: int
    dishes_updated: int

    def as_dict(self) -> dict[str, int]:
        return {
            "restaurants_total": self.restaurants_total,
            "dishes_total": self.dishes_total,
            "restaurants_created": self.restaurants_created,
            "restaurants_updated": self.restaurants_updated,
            "dishes_created": self.dishes_created,
            "dishes_updated": self.dishes_updated,
        }


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _load_json_list(path: Path, errors: list[str]) -> list[Any]:
    if not path.exists():
        errors.append(f"missing file: {path.name}")
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        errors.append(f"invalid JSON in {path.name}: {exc}")
        return []
    if not isinstance(data, list):
        errors.append(f"{path.name} must contain a JSON list")
        return []
    return data


def _parse_csv_bool(value: str) -> bool:
    if value.strip().lower() == "true":
        return True
    if value.strip().lower() == "false":
        return False
    raise ValueError(f"invalid boolean '{value}'")


def _cross_check_csv(
    path: Path,
    expected: list[dict[str, Any]],
    fields: tuple[str, ...],
    *,
    is_dish: bool,
    errors: list[str],
) -> None:
    if not path.exists():
        errors.append(f"missing file: {path.name}")
        return
    try:
        with path.open("r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except OSError as exc:
        errors.append(f"cannot read {path.name}: {exc}")
        return
    if len(rows) != len(expected):
        errors.append(
            f"{path.name} has {len(rows)} rows but JSON has {len(expected)} records"
        )
        return
    if rows and set(rows[0].keys()) != set(fields):
        errors.append(f"{path.name} columns differ from expected fields")
        return
    by_id = {str(item.get("id")): item for item in expected}
    for row in rows:
        rid = row.get("id", "")
        item = by_id.get(rid)
        if item is None:
            errors.append(f"{path.name} contains unknown id {rid!r}")
            continue
        try:
            if is_dish:
                csv_vals: dict[str, Any] = {
                    "restaurant_id": row["restaurant_id"],
                    "name": row["name"],
                    "veg_type": row["veg_type"],
                    "jain_friendly": _parse_csv_bool(row["jain_friendly"]),
                    "spice_level": int(row["spice_level"]),
                    "allergens": [
                        a.strip() for a in row["allergens"].split(";") if a.strip()
                    ],
                    "price": int(row["price"]),
                    "prep_minutes": int(row["prep_minutes"]),
                    "rating": float(row["rating"]),
                }
            else:
                csv_vals = {
                    "name": row["name"],
                    "city": row["city"],
                    "cuisine": row["cuisine"],
                    "description": row["description"],
                    "lat": float(row["lat"]),
                    "lng": float(row["lng"]),
                    "rating": float(row["rating"]),
                    "open_hours": row["open_hours"],
                    "is_open": _parse_csv_bool(row["is_open"]),
                    "price_band": int(row["price_band"]),
                }
        except (KeyError, ValueError) as exc:
            errors.append(f"{path.name} row {rid!r} malformed: {exc}")
            continue
        for key, val in csv_vals.items():
            if item.get(key) != val:
                errors.append(
                    f"{path.name} row {rid!r} field {key!r} differs from JSON"
                )


def load_and_validate_dataset(data_dir: str | Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate JSON+CSV and return normalized restaurant and dish records."""
    base = Path(data_dir)
    errors: list[str] = []
    restaurants_raw = _load_json_list(base / "restaurants.json", errors)
    dishes_raw = _load_json_list(base / "dishes.json", errors)
    if errors:
        raise DatasetValidationError(errors)

    restaurants: list[dict[str, Any]] = []
    seen_r: set[str] = set()
    for idx, raw in enumerate(restaurants_raw):
        if not isinstance(raw, dict):
            errors.append(f"restaurants.json[{idx}] must be an object")
            continue
        missing = [f for f in RESTAURANT_FIELDS if f not in raw]
        if missing:
            errors.append(f"restaurant[{idx}] missing fields: {missing}")
            continue
        rid = raw["id"]
        if not isinstance(rid, str) or not _R_ID_RE.match(rid):
            errors.append(f"restaurant[{idx}] invalid id {rid!r}")
            continue
        if rid in seen_r:
            errors.append(f"duplicate restaurant id {rid}")
            continue
        seen_r.add(rid)
        if not isinstance(raw["name"], str) or not raw["name"].strip():
            errors.append(f"{rid}: invalid name")
        if raw["city"] not in CITIES:
            errors.append(f"{rid}: untracked city {raw['city']!r}")
        if raw["cuisine"] not in CUISINES:
            errors.append(f"{rid}: untracked cuisine {raw['cuisine']!r}")
        if not isinstance(raw["description"], str):
            errors.append(f"{rid}: description must be a string")
        if not _is_number(raw["lat"]) or not _is_number(raw["lng"]):
            errors.append(f"{rid}: lat/lng must be numeric")
        if not _is_number(raw["rating"]) or not (0 <= float(raw["rating"]) <= 5):
            errors.append(f"{rid}: rating out of range")
        if not isinstance(raw["open_hours"], str) or not _OPEN_HOURS_RE.match(raw["open_hours"]):
            errors.append(f"{rid}: invalid open_hours {raw['open_hours']!r}")
        if not isinstance(raw["is_open"], bool):
            errors.append(f"{rid}: is_open must be boolean")
        if not _is_int(raw["price_band"]) or not (1 <= raw["price_band"] <= 4):
            errors.append(f"{rid}: price_band out of range")
        restaurants.append(
            {
                "id": rid,
                "name": raw["name"],
                "city": raw["city"],
                "cuisine": raw["cuisine"],
                "description": raw["description"],
                "lat": float(raw["lat"]),
                "lng": float(raw["lng"]),
                "rating": float(raw["rating"]),
                "open_hours": raw["open_hours"],
                "is_open": raw["is_open"],
                "price_band": raw["price_band"],
            }
        )

    dishes: list[dict[str, Any]] = []
    seen_d: set[str] = set()
    for idx, raw in enumerate(dishes_raw):
        if not isinstance(raw, dict):
            errors.append(f"dishes.json[{idx}] must be an object")
            continue
        missing = [f for f in DISH_FIELDS if f not in raw]
        if missing:
            errors.append(f"dish[{idx}] missing fields: {missing}")
            continue
        did = raw["id"]
        if not isinstance(did, str) or not _D_ID_RE.match(did):
            errors.append(f"dish[{idx}] invalid id {did!r}")
            continue
        if did in seen_d:
            errors.append(f"duplicate dish id {did}")
            continue
        seen_d.add(did)
        if raw["restaurant_id"] not in seen_r:
            errors.append(f"{did}: unknown restaurant_id {raw['restaurant_id']!r}")
        if not isinstance(raw["name"], str) or not raw["name"].strip():
            errors.append(f"{did}: invalid name")
        if raw["veg_type"] not in VEG_TYPES:
            errors.append(f"{did}: invalid veg_type {raw['veg_type']!r}")
        if not isinstance(raw["jain_friendly"], bool):
            errors.append(f"{did}: jain_friendly must be boolean")
        if not _is_int(raw["spice_level"]) or not (0 <= raw["spice_level"] <= 5):
            errors.append(f"{did}: spice_level out of range")
        allergens = raw["allergens"]
        if not isinstance(allergens, list) or any(
            not isinstance(a, str) or a not in ALLERGENS for a in allergens
        ):
            errors.append(f"{did}: invalid allergens {allergens!r}")
        if not _is_int(raw["price"]) or raw["price"] <= 0:
            errors.append(f"{did}: price must be a positive integer")
        if not _is_int(raw["prep_minutes"]) or raw["prep_minutes"] <= 0:
            errors.append(f"{did}: prep_minutes must be a positive integer")
        if not _is_number(raw["rating"]) or not (0 <= float(raw["rating"]) <= 5):
            errors.append(f"{did}: rating out of range")
        dishes.append(
            {
                "id": did,
                "restaurant_id": raw["restaurant_id"],
                "name": raw["name"],
                "veg_type": raw["veg_type"],
                "jain_friendly": raw["jain_friendly"],
                "spice_level": raw["spice_level"],
                "allergens": list(allergens) if isinstance(allergens, list) else [],
                "price": raw["price"],
                "prep_minutes": raw["prep_minutes"],
                "rating": float(raw["rating"]),
            }
        )

    # CSV files must agree with JSON before any database write.
    if not errors:
        _cross_check_csv(
            base / "restaurants.csv", restaurants, RESTAURANT_FIELDS, is_dish=False, errors=errors
        )
        _cross_check_csv(
            base / "dishes.csv", dishes, DISH_FIELDS, is_dish=True, errors=errors
        )
    if errors:
        raise DatasetValidationError(errors)
    return restaurants, dishes


def seed_database(session: Session, data_dir: str | Path) -> SeedResult:
    """Idempotently upsert dataset rows by source id. Caller controls commit."""
    restaurants, dishes = load_and_validate_dataset(data_dir)
    r_created = r_updated = d_created = d_updated = 0

    for rec in restaurants:
        existing = session.get(Restaurant, rec["id"])
        if existing is None:
            session.add(
                Restaurant(
                    id=rec["id"],
                    name=rec["name"],
                    city=rec["city"],
                    cuisine=rec["cuisine"],
                    description=rec["description"],
                    lat=rec["lat"],
                    lng=rec["lng"],
                    rating=rec["rating"],
                    open_hours=rec["open_hours"],
                    is_open=rec["is_open"],
                    price_band=rec["price_band"],
                )
            )
            r_created += 1
        else:
            existing.name = rec["name"]
            existing.city = rec["city"]
            existing.cuisine = rec["cuisine"]
            existing.description = rec["description"]
            existing.lat = rec["lat"]
            existing.lng = rec["lng"]
            existing.rating = rec["rating"]
            existing.open_hours = rec["open_hours"]
            existing.is_open = rec["is_open"]
            existing.price_band = rec["price_band"]
            r_updated += 1

    # Flush restaurants before dishes to satisfy FK ordering.
    session.flush()

    for rec in dishes:
        existing = session.get(Dish, rec["id"])
        price_paise = int(rec["price"]) * 100
        if existing is None:
            session.add(
                Dish(
                    id=rec["id"],
                    restaurant_id=rec["restaurant_id"],
                    name=rec["name"],
                    veg_type=rec["veg_type"],
                    jain_friendly=rec["jain_friendly"],
                    spice_level=rec["spice_level"],
                    allergens=rec["allergens"],
                    price_paise=price_paise,
                    prep_minutes=rec["prep_minutes"],
                    rating=rec["rating"],
                    is_available=True,
                )
            )
            d_created += 1
        else:
            existing.restaurant_id = rec["restaurant_id"]
            existing.name = rec["name"]
            existing.veg_type = rec["veg_type"]
            existing.jain_friendly = rec["jain_friendly"]
            existing.spice_level = rec["spice_level"]
            existing.allergens = rec["allergens"]
            existing.price_paise = price_paise
            existing.prep_minutes = rec["prep_minutes"]
            existing.rating = rec["rating"]
            d_updated += 1

    session.flush()
    return SeedResult(
        restaurants_total=len(restaurants),
        dishes_total=len(dishes),
        restaurants_created=r_created,
        restaurants_updated=r_updated,
        dishes_created=d_created,
        dishes_updated=d_updated,
    )
