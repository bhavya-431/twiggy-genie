from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user
from ..models import User, utcnow
from ..schemas import ProfileUpdateRequest, UserOut, user_to_out

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("", response_model=UserOut)
def read_profile(user: User = Depends(get_current_user)) -> UserOut:
    return user_to_out(user)


@router.patch("", response_model=UserOut)
def update_profile(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserOut:
    data = payload.model_dump(exclude_unset=True)

    if "display_name" in data:
        name = (data["display_name"] or "").strip()
        user.display_name = name[:120] if name else user.display_name
    if "address" in data:
        addr = data["address"]
        user.address = addr.strip() if isinstance(addr, str) and addr.strip() else None
    if "city" in data and data["city"] is not None:
        user.city = data["city"]
    if "diet" in data and data["diet"] is not None:
        user.diet = data["diet"]
    if "allergens" in data and data["allergens"] is not None:
        user.allergens = data["allergens"]
    if "default_budget" in data:
        budget = data["default_budget"]
        user.default_budget_paise = budget * 100 if budget is not None else None

    user.updated_at = utcnow()
    db.add(user)
    db.commit()
    db.refresh(user)
    return user_to_out(user)
