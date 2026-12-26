from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .constants import ALLERGENS, CITIES, DIETS


def _normalize_allergens(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError("allergens must be a list of strings")
    if len(value) > len(ALLERGENS):
        raise ValueError("too many allergens")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError("each allergen must be a string")
        norm = item.strip().lower()
        if norm not in ALLERGENS:
            raise ValueError(
                f"unknown allergen '{item}'; allowed: {', '.join(ALLERGENS)}"
            )
        if norm not in out:
            out.append(norm)
    return out


def _normalize_city(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("city is required")
    lookup = {c.lower(): c for c in CITIES}
    match = lookup.get(value.strip().lower())
    if not match:
        raise ValueError(f"unsupported city; allowed: {', '.join(CITIES)}")
    return match


def _normalize_diet(value: Any) -> str:
    if not isinstance(value, str) or value.strip().lower() not in DIETS:
        raise ValueError(f"invalid diet; allowed: {', '.join(DIETS)}")
    return value.strip().lower()


def _validate_budget_rupees(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("budget must be a positive integer (rupees)")
    if value <= 0 or value > 10_000_000:
        raise ValueError("budget must be between 1 and 10000000 rupees")
    return value


class SignupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    city: str
    diet: str
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = None
    default_budget: int | None = None

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if "@" not in v or v.startswith("@") or v.endswith("@") or " " in v:
            raise ValueError("invalid email address")
        return v

    @field_validator("city")
    @classmethod
    def _city(cls, v: str) -> str:
        return _normalize_city(v)

    @field_validator("diet")
    @classmethod
    def _diet(cls, v: str) -> str:
        return _normalize_diet(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _allergens(cls, v: Any) -> list[str]:
        return _normalize_allergens(v)

    @field_validator("budget", "default_budget", mode="before")
    @classmethod
    def _budget(cls, v: Any) -> int | None:
        if v is None:
            return None
        return _validate_budget_rupees(v)

    @field_validator("display_name")
    @classmethod
    def _display_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        if not v:
            return None
        return v[:120]

    @field_validator("address")
    @classmethod
    def _address(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str
    password: str

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        return v.strip().lower()


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=500)
    city: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = None

    @field_validator("city")
    @classmethod
    def _city(cls, v: str | None) -> str | None:
        return None if v is None else _normalize_city(v)

    @field_validator("diet")
    @classmethod
    def _diet(cls, v: str | None) -> str | None:
        return None if v is None else _normalize_diet(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _allergens(cls, v: Any) -> list[str] | None:
        return None if v is None else _normalize_allergens(v)

    @field_validator("default_budget", mode="before")
    @classmethod
    def _budget(cls, v: Any) -> int | None:
        if v is None:
            return None
        return _validate_budget_rupees(v)


class EvalTokenRequest(BaseModel):
    """Exact evaluation-token contract from PRD section 7.1."""

    model_config = ConfigDict(extra="forbid")

    diet: str
    allergens: list[str]
    city: str
    budget: int

    @field_validator("diet")
    @classmethod
    def _diet(cls, v: str) -> str:
        return _normalize_diet(v)

    @field_validator("city")
    @classmethod
    def _city(cls, v: str) -> str:
        return _normalize_city(v)

    @field_validator("allergens", mode="before")
    @classmethod
    def _allergens(cls, v: Any) -> list[str]:
        return _normalize_allergens(v)

    @field_validator("budget", mode="before")
    @classmethod
    def _budget(cls, v: Any) -> int:
        return _validate_budget_rupees(v)


class UserOut(BaseModel):
    id: str
    email: str | None
    display_name: str
    address: str | None
    city: str
    diet: str
    allergens: list[str]
    default_budget_paise: int | None
    default_budget: int | None
    is_eval_user: bool
    created_at: datetime
    updated_at: datetime


def user_to_out(user: Any) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        address=user.address,
        city=user.city,
        diet=user.diet,
        allergens=list(user.allergens or []),
        default_budget_paise=user.default_budget_paise,
        default_budget=(
            user.default_budget_paise // 100
            if user.default_budget_paise is not None
            else None
        ),
        is_eval_user=user.is_eval_user,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


class AuthResponse(BaseModel):
    token: str
    user: UserOut


class EvalTokenResponse(BaseModel):
    token: str


class OkResponse(BaseModel):
    ok: bool = True


class RestaurantSummary(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    description_is_untrusted: bool = True
    rating: float
    price_band: int
    is_open: bool
    open_hours: str
    eta_minutes: int
    eta_is_estimate: bool = True
    eta_basis: str = "fastest_eligible_dish"
    veg_suitable: bool
    jain_suitable: bool
    eligible_dish_count: int
    min_eligible_price_paise: int
    min_eligible_price: int


class SearchAppliedFilters(BaseModel):
    city: str
    cuisine: str | None
    profile_diet: str
    requested_diet: str | None
    allergens: list[str]
    budget: int | None
    budget_source: Literal["request", "profile", "none"]
    min_rating: float | None
    max_eta: int | None
    open_only: bool


class UnmetConstraint(BaseModel):
    constraint: str
    restaurants_excluded: int
    message: str


class SearchResponse(BaseModel):
    results: list[RestaurantSummary]
    unmet_constraints: list[UnmetConstraint]
    applied_filters: SearchAppliedFilters


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price_paise: int
    price: int
    prep_minutes: int
    rating: float
    is_available: bool
    diet_compatible: bool
    allergen_safe: bool
    available_for_user: bool
    eta_minutes: int
    eta_is_estimate: bool = True


class MenuRestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    description_is_untrusted: bool = True
    lat: float | None
    lng: float | None
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    eta_minutes: int
    eta_is_estimate: bool = True
    veg_suitable: bool
    jain_suitable: bool


class MenuResponse(BaseModel):
    restaurant: MenuRestaurantOut
    dishes: list[DishOut]
    profile_diet: str
    profile_allergens: list[str]


# ---------------------------------------------------------------------------
# Cart
# ---------------------------------------------------------------------------


class AddCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(ge=1, le=20, strict=True)
    replace_cart: bool = False


class UpdateCartItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=20, strict=True)


class CartRestaurantOut(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    is_open: bool
    open_hours: str


class CartItemOut(BaseModel):
    id: str
    dish_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    allergens: list[str]
    spice_level: int
    quantity: int
    unit_price_paise: int
    unit_price: int
    line_total_paise: int
    line_total: int
    prep_minutes: int
    is_available: bool


class CartOut(BaseModel):
    id: str
    restaurant: CartRestaurantOut | None
    items: list[CartItemOut]
    subtotal_paise: int
    subtotal: int
    fees_paise: int
    fees: int
    total_paise: int
    total: int
    eta_minutes: int | None
    eta_is_estimate: bool = True
    version: int
    is_open: bool | None
    profile_budget_paise: int | None
    profile_budget_exceeded: bool


# ---------------------------------------------------------------------------
# Preview / Orders
# ---------------------------------------------------------------------------


class PreviewOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    notes: str | None = Field(default=None, max_length=500)


class OrderItemOut(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price_paise: int
    unit_price: int
    line_total_paise: int
    line_total: int
    prep_minutes: int
    veg_type: str
    jain_friendly: bool
    allergens: list[str]


class PreviewOrderResponse(BaseModel):
    confirmation_id: str
    expires_at: datetime
    restaurant: CartRestaurantOut
    items: list[OrderItemOut]
    subtotal_paise: int
    subtotal: int
    fees_paise: int
    fees: int
    total_paise: int
    total: int
    eta_minutes: int
    eta_is_estimate: bool = True
    notes: str | None
    requires_high_value_confirmation: bool
    high_value_threshold_paise: int


class PlaceOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=10, max_length=256)
    high_value_confirmed: bool = False


class OrderStatusHistoryOut(BaseModel):
    status: str
    changed_at: datetime
    source: str


class OrderOut(BaseModel):
    id: str
    restaurant: CartRestaurantOut
    status: str
    items: list[OrderItemOut]
    subtotal_paise: int
    subtotal: int
    fees_paise: int
    fees: int
    total_paise: int
    total: int
    delivery_address: str | None
    notes: str | None
    eta_minutes: int
    eta_is_estimate: bool = True
    estimated_delivery_at: datetime
    high_value_confirmed: bool
    placed_at: datetime
    updated_at: datetime
    cancelled_at: datetime | None
    delivered_at: datetime | None
    cancel_reason: str | None
    history: list[OrderStatusHistoryOut]


class OrderListResponse(BaseModel):
    orders: list[OrderOut]


class CancelOrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str | None = Field(default=None, max_length=64)
    message: str = Field(min_length=1, max_length=2000)


class ToolEventOut(BaseModel):
    id: str
    tool_name: str
    purpose: str
    status: str
    duration_ms: int
    error_code: str | None
    created_at: datetime


class ConversationMessageOut(BaseModel):
    id: str
    role: str
    text: str
    created_at: datetime


class ConversationOut(BaseModel):
    id: str
    created_at: datetime
    updated_at: datetime
    messages: list[ConversationMessageOut]
    tool_events: list[ToolEventOut]


class ConversationListResponse(BaseModel):
    conversations: list[dict[str, Any]]
