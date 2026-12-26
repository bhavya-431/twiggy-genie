"""Backend-owned diet and allergen safety rules.

Rules are derived from the dataset vocabularies and PRD FR-SAFE-01/02:
- veg: only veg_type == "veg"
- nonveg: any veg_type
- eggetarian: veg_type in {"veg", "egg"} (dataset uses "egg")
- jain: veg_type == "veg" AND jain_friendly indicator is true (never inferred)
- allergen safety: dish structured allergens must not intersect stored allergens;
  if a user has declared allergies and dish allergen metadata is missing or
  malformed, fail closed (dish is not safe).
"""

from typing import Any, Iterable

from ..constants import ALLERGENS, DIETS


def normalize_user_allergens(allergens: Iterable[str] | None) -> set[str]:
    if not allergens:
        return set()
    return {
        str(a).strip().lower()
        for a in allergens
        if isinstance(a, str) and str(a).strip()
    }


def normalize_dish_allergens(allergens: Any) -> set[str] | None:
    """Return normalized allergen set, or None when metadata is missing/ambiguous."""
    if not isinstance(allergens, list):
        return None
    out: set[str] = set()
    for item in allergens:
        if not isinstance(item, str):
            return None
        norm = item.strip().lower()
        if norm not in ALLERGENS:
            # Unknown allergen token means metadata cannot establish safety.
            return None
        out.add(norm)
    return out


def diet_compatible(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    diet = (diet or "").strip().lower()
    if diet not in DIETS:
        return False
    if diet == "nonveg":
        return veg_type in {"veg", "egg", "nonveg"}
    if diet == "eggetarian":
        return veg_type in {"veg", "egg"}
    if diet == "veg":
        return veg_type == "veg"
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return False


def allergen_safe(user_allergens: Any, dish_allergens: Any) -> bool:
    """True only when the dish is established safe for the user's allergens."""
    user_set = normalize_user_allergens(user_allergens if isinstance(user_allergens, list) else [])
    dish_set = normalize_dish_allergens(dish_allergens)
    if not user_set:
        # No declared allergies: no exclusion required. Missing metadata is
        # still not represented as "allergen-safe" by callers that care.
        return True
    if dish_set is None:
        return False
    return user_set.isdisjoint(dish_set)


def dish_allergen_metadata_known(dish_allergens: Any) -> bool:
    return normalize_dish_allergens(dish_allergens) is not None


def dish_diet_allergen_ok(
    *,
    user_diet: str,
    user_allergens: Any,
    dish_veg_type: str,
    dish_jain_friendly: bool,
    dish_allergens: Any,
    requested_diet: str | None = None,
) -> bool:
    if not diet_compatible(user_diet, dish_veg_type, dish_jain_friendly):
        return False
    if requested_diet is not None and not diet_compatible(
        requested_diet, dish_veg_type, dish_jain_friendly
    ):
        return False
    if isinstance(user_allergens, list) and user_allergens:
        if not allergen_safe(user_allergens, dish_allergens):
            return False
    return True
