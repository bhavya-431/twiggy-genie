from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..db import get_db
from ..deps import get_current_user, rate_limit
from ..errors import ApiError
from ..models import User
from ..schemas import (
    AuthResponse,
    LoginRequest,
    OkResponse,
    SignupRequest,
    user_to_out,
)
from ..security import (
    create_access_token,
    hash_password,
    revoke_token,
    verify_password,
)

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post(
    "/signup",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("signup"))],
)
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> AuthResponse:
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing:
        raise ApiError(
            409,
            "VALIDATION_ERROR",
            "An account with this email already exists.",
            {"field": "email"},
        )
    budget = payload.budget if payload.budget is not None else payload.default_budget
    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name or payload.email.split("@")[0][:120],
        address=payload.address,
        city=payload.city,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget_paise=budget * 100 if budget is not None else None,
        is_eval_user=False,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ApiError(
            409,
            "VALIDATION_ERROR",
            "An account with this email already exists.",
            {"field": "email"},
        ) from None
    db.refresh(user)
    return AuthResponse(token=create_access_token(user), user=user_to_out(user))


@router.post("/login", dependencies=[Depends(rate_limit("login"))])
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> AuthResponse:
    user = db.scalar(select(User).where(User.email == payload.email))
    if not user or not verify_password(user.password_hash, payload.password):
        raise ApiError(401, "UNAUTHENTICATED", "Invalid email or password.")
    return AuthResponse(token=create_access_token(user), user=user_to_out(user))


@router.post("/logout", response_model=OkResponse)
def logout(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> OkResponse:
    payload = getattr(request.state, "token_payload", None)
    if not payload:
        raise ApiError(401, "UNAUTHENTICATED", "Missing or invalid bearer token.")
    revoke_token(db, payload)
    return OkResponse()
