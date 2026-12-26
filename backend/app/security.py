from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .config import get_settings
from .models import RevokedToken, User
from .timeutil import utcnow

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    if not password_hash:
        return False
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(user: User) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": user.id,
        "jti": str(uuid4()),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.token_ttl_minutes)).timestamp()),
        "tv": user.token_version,
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict[str, Any] | None:
    settings = get_settings()
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != "access" or not payload.get("sub") or not payload.get("jti"):
        return None
    return payload


def prune_revoked_tokens(db: Session, *, now: datetime | None = None) -> int:
    """Delete expired rows from revoked_tokens without touching active revocations."""
    cutoff = now or utcnow()
    result = db.execute(
        delete(RevokedToken).where(RevokedToken.expires_at < cutoff)
    )
    db.commit()
    return int(result.rowcount or 0)


def revoke_token(db: Session, payload: dict[str, Any]) -> None:
    jti = str(payload["jti"])
    if db.get(RevokedToken, jti):
        return
    expires = datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc)
    db.add(RevokedToken(jti=jti, expires_at=expires))
    # Opportunistically prune already-expired revocation rows.
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at < utcnow()))
    db.commit()


def is_token_revoked(db: Session, jti: str) -> bool:
    return db.get(RevokedToken, jti) is not None


def resolve_access_token(db: Session, token: str) -> tuple[User, dict[str, Any]] | None:
    """Resolve a bearer token to its active user, enforcing revocation and expiry.

    Shared by the REST auth dependency and the MCP transport/tool layer so both
    interfaces apply the same token rules. Returns ``None`` for any invalid token.
    """
    payload = decode_access_token(token)
    if not payload:
        return None
    if is_token_revoked(db, str(payload["jti"])):
        return None
    user = db.get(User, str(payload["sub"]))
    if not user:
        return None
    if int(payload.get("tv", 0)) != user.token_version:
        return None
    return user, payload
