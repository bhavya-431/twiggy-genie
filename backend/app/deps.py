import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .errors import ApiError
from .models import User
from .security import decode_access_token, is_token_revoked


def extract_bearer(request: Request) -> str | None:
    header = request.headers.get("authorization") or ""
    parts = header.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        return None
    return parts[1].strip()


def get_current_user(
    request: Request, db: Session = Depends(get_db)
) -> User:
    token = extract_bearer(request)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Missing or invalid bearer token.")
    payload = decode_access_token(token)
    if not payload:
        raise ApiError(401, "UNAUTHENTICATED", "Invalid or expired bearer token.")
    if is_token_revoked(db, str(payload["jti"])):
        raise ApiError(401, "UNAUTHENTICATED", "Token has been revoked.")
    user = db.get(User, str(payload["sub"]))
    if not user:
        raise ApiError(401, "UNAUTHENTICATED", "Token does not resolve to a user.")
    if int(payload.get("tv", 0)) != user.token_version:
        raise ApiError(401, "UNAUTHENTICATED", "Token has been revoked.")
    # Attach verified token payload for logout; identity always comes from token.
    request.state.token_payload = payload
    return user


class SlidingWindowLimiter:
    """Bounded in-process sliding-window limiter for auth/eval/chat endpoints."""

    def __init__(self, max_keys: int = 10_000) -> None:
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._max_keys = max_keys

    def check(self, key: str, limit: int) -> None:
        now = time.monotonic()
        window = 60.0
        with self._lock:
            if key not in self._events and len(self._events) >= self._max_keys:
                # Evict oldest idle keys to bound memory growth.
                stale_keys = [
                    k for k, dq in self._events.items() if not dq or now - dq[-1] > window
                ]
                for k in stale_keys[:1000]:
                    del self._events[k]
                if len(self._events) >= self._max_keys:
                    oldest = next(iter(self._events))
                    del self._events[oldest]
            q = self._events[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                raise ApiError(
                    429,
                    "RATE_LIMITED",
                    "Too many requests. Please try again shortly.",
                    {"retry_after_seconds": int(window - (now - q[0])) + 1},
                )
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


limiter = SlidingWindowLimiter()


def get_client_ip(request: Request) -> str:
    settings = get_settings()
    hops = settings.trusted_proxy_hops
    if hops > 0:
        xff = request.headers.get("x-forwarded-for") or ""
        parts = [p.strip() for p in xff.split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops]
        if parts:
            return parts[0]
    return request.client.host if request.client else "unknown"


def rate_limit(scope: str):
    def _dep(request: Request) -> None:
        settings = get_settings()
        client = get_client_ip(request)
        # Apply a tighter cap on sensitive endpoints than the global limit.
        sensitive = scope in {"signup", "login", "eval_token"}
        limit = max(5, settings.rate_limit_per_minute // (5 if sensitive else 1))
        limiter.check(f"{scope}:{client}", limit)

    return _dep
