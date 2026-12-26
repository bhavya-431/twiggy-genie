from uuid import uuid4

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..deps import rate_limit
from ..errors import ApiError
from ..models import User
from ..schemas import EvalTokenRequest, EvalTokenResponse
from ..security import create_access_token

router = APIRouter(prefix="/api/eval", tags=["eval"])


@router.post(
    "/token",
    response_model=EvalTokenResponse,
    dependencies=[Depends(rate_limit("eval_token"))],
)
def create_eval_token(
    payload: EvalTokenRequest, db: Session = Depends(get_db)
) -> EvalTokenResponse:
    """Create a fresh evaluation user and return a bearer token.

    Disabled by default when APP_ENV=production unless ENABLE_EVAL_TOKEN=true.
    """
    if not get_settings().eval_token_enabled:
        raise ApiError(
            403,
            "FORBIDDEN",
            "Evaluation token endpoint is disabled in production.",
        )
    user = User(
        email=f"eval+{uuid4().hex}@eval.twiggy.local",
        password_hash=None,
        display_name="Eval User",
        address=None,
        city=payload.city,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget_paise=payload.budget * 100,
        is_eval_user=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return EvalTokenResponse(token=create_access_token(user))
