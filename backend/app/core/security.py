"""Cryptographic & cookie security primitives for RepoMind.

Implements:
- Argon2id password hashing (via argon2-cffi)
- Short-lived HS256 JWT access tokens
- High-entropy opaque refresh tokens hashed with SHA-256 before DB persistence
- Double-Submit CSRF tokens compared in constant time
- Secure HttpOnly cookie management (HTTP-safe in local dev, Secure-enforced in prod)
- Fernet authenticated encryption for optional user GitHub PATs
"""

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet
from fastapi import Response

from app.core.config import Settings, get_settings

ACCESS_COOKIE_NAME = "repomind_access_token"
REFRESH_COOKIE_NAME = "repomind_refresh_token"
CSRF_COOKIE_NAME = "repomind_csrf_token"
CSRF_HEADER_NAME = "X-CSRF-Token"

_password_hasher = PasswordHasher(
    time_cost=2,
    memory_cost=65536,  # 64 MiB — strong OWASP Argon2id profile that stays laptop-friendly
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Precomputed dummy Argon2id hash used to equalize timing when an email does not exist
DUMMY_PASSWORD_HASH = _password_hasher.hash("RepoMind!TimingSafeDummy#2026")


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return bool(_password_hasher.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Check whether an existing Argon2id hash should be upgraded to current parameters."""
    return _password_hasher.check_needs_rehash(password_hash)


def generate_refresh_token() -> str:
    """Generate a cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(48)


def generate_csrf_token() -> str:
    """Generate a cryptographically random CSRF token for Double-Submit validation."""
    return secrets.token_urlsafe(32)


def hash_token(raw_token: str) -> str:
    """Return a SHA-256 hex digest so plaintext refresh tokens are never stored in DB."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def verify_csrf_tokens(cookie_token: str | None, header_token: str | None) -> bool:
    """Constant-time verification of CSRF cookie vs X-CSRF-Token header."""
    if not cookie_token or not header_token:
        return False
    return hmac.compare_digest(cookie_token, header_token)


def create_access_token(
    *,
    user_id: UUID,
    session_id: UUID,
    settings: Settings | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a short-lived signed JWT access token bound to a refresh session."""
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    exp = now + (expires_delta or timedelta(minutes=cfg.access_token_expire_minutes))
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    return jwt.encode(
        payload,
        cfg.jwt_secret_key.get_secret_value(),
        algorithm="HS256",
    )


def decode_access_token(
    token: str,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Decode and validate a signed JWT access token. Raises jwt.PyJWTError on failure."""
    cfg = settings or get_settings()
    payload = jwt.decode(
        token,
        cfg.jwt_secret_key.get_secret_value(),
        algorithms=["HS256"],
        options={"require": ["sub", "sid", "exp", "iat", "type"]},
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Unexpected token type.")
    return payload


def set_csrf_cookie(
    response: Response,
    csrf_token: str,
    *,
    settings: Settings | None = None,
) -> None:
    """Set readable CSRF cookie paired with X-CSRF-Token header on state changes."""
    cfg = settings or get_settings()
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=csrf_token,
        max_age=cfg.refresh_token_remember_days * 86400,
        httponly=False,  # Intentionally readable by frontend JS for Double-Submit header
        secure=cfg.effective_cookie_secure,
        samesite=cfg.cookie_samesite,
        domain=cfg.effective_cookie_domain,
        path="/",
    )


def set_auth_cookies(
    response: Response,
    *,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
    refresh_max_age_seconds: int,
    settings: Settings | None = None,
) -> None:
    """Set HttpOnly access & refresh cookies plus paired CSRF cookie."""
    cfg = settings or get_settings()
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=access_token,
        max_age=cfg.access_token_expire_minutes * 60,
        httponly=True,
        secure=cfg.effective_cookie_secure,
        samesite=cfg.cookie_samesite,
        domain=cfg.effective_cookie_domain,
        path="/api/v1",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=refresh_token,
        max_age=refresh_max_age_seconds,
        httponly=True,
        secure=cfg.effective_cookie_secure,
        samesite=cfg.cookie_samesite,
        domain=cfg.effective_cookie_domain,
        path="/api/v1/auth",
    )
    set_csrf_cookie(response, csrf_token, settings=cfg)


def clear_auth_cookies(
    response: Response,
    *,
    settings: Settings | None = None,
) -> None:
    """Expire HttpOnly authentication cookies immediately on logout or reuse detection."""
    cfg = settings or get_settings()
    response.delete_cookie(
        key=ACCESS_COOKIE_NAME,
        domain=cfg.effective_cookie_domain,
        path="/api/v1",
        httponly=True,
        secure=cfg.effective_cookie_secure,
        samesite=cfg.cookie_samesite,
    )
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        domain=cfg.effective_cookie_domain,
        path="/api/v1/auth",
        httponly=True,
        secure=cfg.effective_cookie_secure,
        samesite=cfg.cookie_samesite,
    )


def _get_fernet(settings: Settings | None = None) -> Fernet:
    cfg = settings or get_settings()
    if cfg.encryption_key is not None and cfg.encryption_key.get_secret_value():
        return Fernet(cfg.encryption_key.get_secret_value().encode("utf-8"))
    if cfg.app_env == "production":
        raise RuntimeError("ENCRYPTION_KEY must be configured in production.")
    # Deterministic dev/test fallback derived from JWT secret so local dev works out of the box
    derived = hashlib.sha256(
        f"repomind-dev-fernet:{cfg.jwt_secret_key.get_secret_value()}".encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_secret(plaintext: str, *, settings: Settings | None = None) -> str:
    """Encrypt sensitive user credentials (e.g., GitHub PAT) at rest."""
    return _get_fernet(settings).encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_secret(ciphertext: str, *, settings: Settings | None = None) -> str:
    """Decrypt encrypted credentials strictly server-side."""
    return _get_fernet(settings).decrypt(ciphertext.encode("utf-8")).decode("utf-8")
