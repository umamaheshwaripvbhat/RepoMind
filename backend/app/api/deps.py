"""FastAPI dependencies for authentication, CSRF protection, rate limiting, and RBAC."""

from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse
from uuid import UUID

import jwt
from fastapi import Depends, Request, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import APIError
from app.core.rate_limit import RateLimiter, default_rate_limiter
from app.core.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    decode_access_token,
    verify_csrf_tokens,
)
from app.models.auth_session import RefreshSession
from app.models.user import User


@dataclass(slots=True)
class AuthContext:
    user: User
    session_id: UUID


def get_rate_limiter() -> RateLimiter:
    """Injectable rate limiter dependency (uses Redis 7 in production/dev)."""
    return default_rate_limiter


def _extract_origin(url_value: str) -> str | None:
    parsed = urlparse(url_value)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def enforce_csrf(request: Request) -> None:
    """Validate Double-Submit CSRF token + Origin/Referer on all mutating requests.

    Why both checks?
    - CORS alone does NOT protect against simple cross-site form POSTs or cookie-attached
      requests. Requiring a secret CSRF token in a custom header that matches the CSRF
      cookie (plus verifying Origin/Referer when supplied) defeats cross-site request forgery.
    """
    settings = get_settings()
    allowed_origins = set(settings.cors_origins_list)

    origin = request.headers.get("Origin")
    if origin and origin not in allowed_origins:
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="CSRF_ORIGIN_MISMATCH",
            message="Request origin is not permitted.",
        )

    if not origin:
        referer = request.headers.get("Referer")
        if referer:
            referer_origin = _extract_origin(referer)
            if referer_origin and referer_origin not in allowed_origins:
                raise APIError(
                    status_code=status.HTTP_403_FORBIDDEN,
                    code="CSRF_REFERER_MISMATCH",
                    message="Request referer is not permitted.",
                )

    cookie_token = request.cookies.get(CSRF_COOKIE_NAME)
    header_token = request.headers.get(CSRF_HEADER_NAME)
    if not verify_csrf_tokens(cookie_token, header_token):
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="CSRF_TOKEN_INVALID",
            message="Missing or invalid CSRF token.",
        )


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def get_auth_context(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthContext:
    """Authenticate caller from the HttpOnly access cookie and verify live session state."""
    raw_access = request.cookies.get(ACCESS_COOKIE_NAME)
    if not raw_access:
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="AUTHENTICATION_REQUIRED",
            message="Authentication is required to access this resource.",
        )

    try:
        payload = decode_access_token(raw_access)
        user_id = UUID(str(payload["sub"]))
        session_id = UUID(str(payload["sid"]))
    except jwt.ExpiredSignatureError as exc:
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="ACCESS_TOKEN_EXPIRED",
            message="Access token has expired.",
        ) from exc
    except (jwt.PyJWTError, ValueError) as exc:
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_ACCESS_TOKEN",
            message="Access token is invalid.",
        ) from exc

    session = db.get(RefreshSession, session_id)
    now = datetime.now(UTC)
    if (
        session is None
        or session.user_id != user_id
        or session.revoked_at is not None
        or _ensure_utc(session.expires_at) <= now
    ):
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="SESSION_REVOKED",
            message="Your session is no longer active. Please sign in again.",
        )

    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="ACCOUNT_INACTIVE",
            message="Account is inactive or no longer exists.",
        )

    return AuthContext(user=user, session_id=session_id)


def get_optional_auth_context(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthContext | None:
    """Best-effort auth extraction used by /logout so expired tokens can still clear cookies."""
    try:
        return get_auth_context(request=request, db=db)
    except APIError:
        return None
