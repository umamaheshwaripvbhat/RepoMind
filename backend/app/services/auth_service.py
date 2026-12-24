"""Authentication, session rotation, reuse detection, and account security service."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.exceptions import APIError
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    encrypt_secret,
    generate_csrf_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    verify_password,
)
from app.models.auth_session import AuthenticationAuditEvent, RefreshSession
from app.models.user import GitHubConnectionStatus, User
from app.schemas.auth import (
    AuditEventItem,
    RefreshSessionItem,
    UserProfile,
)
from app.services.workspace_service import create_personal_workspace


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _trim_user_agent(user_agent: str | None) -> str | None:
    if not user_agent:
        return None
    return user_agent[:255]


@dataclass(slots=True)
class IssuedSessionBundle:
    user: User
    session: RefreshSession
    access_token: str
    refresh_token: str
    csrf_token: str
    refresh_max_age_seconds: int


def to_user_profile(user: User) -> UserProfile:
    raw_status = user.github_connection_status
    if not user.github_pat_encrypted and raw_status == GitHubConnectionStatus.CONNECTED.value:
        resolved_status = GitHubConnectionStatus.NOT_CONNECTED
    else:
        resolved_status = GitHubConnectionStatus(raw_status)
    return UserProfile(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        github_connection_status=resolved_status,
        is_active=user.is_active,
        terms_accepted_at=_ensure_utc(user.terms_accepted_at),
        created_at=_ensure_utc(user.created_at),
    )


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    user_id: UUID | None = None,
    email: str | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(
        AuthenticationAuditEvent(
            user_id=user_id,
            email=email,
            event_type=event_type,
            ip_address=ip_address,
            user_agent=_trim_user_agent(user_agent),
            details=details or {},
        )
    )


def count_active_sessions(db: Session, user_id: UUID) -> int:
    now = _utcnow()
    count = db.scalar(
        select(func.count(RefreshSession.id)).where(
            RefreshSession.user_id == user_id,
            RefreshSession.revoked_at.is_(None),
            RefreshSession.expires_at > now,
        )
    )
    return int(count or 0)


def _issue_session(
    db: Session,
    *,
    user: User,
    remember_me: bool,
    token_family_id: UUID | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    settings: Settings | None = None,
) -> IssuedSessionBundle:
    cfg = settings or get_settings()
    now = _utcnow()
    refresh_ttl = (
        timedelta(days=cfg.refresh_token_remember_days)
        if remember_me
        else timedelta(hours=cfg.refresh_token_expire_hours)
    )
    raw_refresh = generate_refresh_token()
    session = RefreshSession(
        user_id=user.id,
        token_family_id=token_family_id or uuid4(),
        token_hash=hash_token(raw_refresh),
        remember_me=remember_me,
        ip_address=ip_address,
        user_agent=_trim_user_agent(user_agent),
        expires_at=now + refresh_ttl,
        last_used_at=now,
    )
    db.add(session)
    db.flush()

    access_token = create_access_token(user_id=user.id, session_id=session.id, settings=cfg)
    csrf_token = generate_csrf_token()
    return IssuedSessionBundle(
        user=user,
        session=session,
        access_token=access_token,
        refresh_token=raw_refresh,
        csrf_token=csrf_token,
        refresh_max_age_seconds=int(refresh_ttl.total_seconds()),
    )


def register_user(
    db: Session,
    *,
    full_name: str,
    email: str,
    password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
    settings: Settings | None = None,
) -> IssuedSessionBundle:
    """Register a user with Argon2id, create their personal workspace, and open a session."""
    normalized_email = email.strip().lower()
    existing = db.scalar(select(User.id).where(User.email == normalized_email))
    if existing is not None:
        raise APIError(
            status_code=status.HTTP_409_CONFLICT,
            code="EMAIL_ALREADY_REGISTERED",
            message="An account with this email address already exists.",
        )

    now = _utcnow()
    user = User(
        email=normalized_email,
        full_name=full_name,
        password_hash=hash_password(password),
        terms_accepted_at=now,
        is_active=True,
    )
    db.add(user)
    db.flush()

    personal_workspace = create_personal_workspace(db, user)
    bundle = _issue_session(
        db,
        user=user,
        remember_me=False,
        ip_address=ip_address,
        user_agent=user_agent,
        settings=settings,
    )
    record_audit_event(
        db,
        event_type="register",
        user_id=user.id,
        email=user.email,
        ip_address=ip_address,
        user_agent=user_agent,
        details={"personal_workspace_id": str(personal_workspace.id)},
    )
    db.commit()
    db.refresh(user)
    return bundle


def login_user(
    db: Session,
    *,
    email: str,
    password: str,
    remember_me: bool,
    ip_address: str | None = None,
    user_agent: str | None = None,
    settings: Settings | None = None,
) -> IssuedSessionBundle:
    """Authenticate credentials against Argon2id hash and create a refresh session."""
    normalized_email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))

    if user is None:
        # Run dummy verification so response timing does not leak account existence
        verify_password(password, DUMMY_PASSWORD_HASH)
        record_audit_event(
            db,
            event_type="login_failed",
            email=normalized_email,
            ip_address=ip_address,
            user_agent=user_agent,
            details={"reason": "invalid_credentials"},
        )
        db.commit()
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    if not verify_password(password, user.password_hash):
        record_audit_event(
            db,
            event_type="login_failed",
            user_id=user.id,
            email=user.email,
            ip_address=ip_address,
            user_agent=user_agent,
            details={"reason": "invalid_credentials"},
        )
        db.commit()
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_CREDENTIALS",
            message="Invalid email or password.",
        )

    if not user.is_active:
        record_audit_event(
            db,
            event_type="login_failed",
            user_id=user.id,
            email=user.email,
            ip_address=ip_address,
            user_agent=user_agent,
            details={"reason": "account_inactive"},
        )
        db.commit()
        raise APIError(
            status_code=status.HTTP_403_FORBIDDEN,
            code="ACCOUNT_INACTIVE",
            message="This account is inactive.",
        )

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    bundle = _issue_session(
        db,
        user=user,
        remember_me=remember_me,
        ip_address=ip_address,
        user_agent=user_agent,
        settings=settings,
    )
    record_audit_event(
        db,
        event_type="login_success",
        user_id=user.id,
        email=user.email,
        ip_address=ip_address,
        user_agent=user_agent,
        details={"session_id": str(bundle.session.id), "remember_me": remember_me},
    )
    db.commit()
    return bundle


def rotate_refresh_session(
    db: Session,
    *,
    raw_refresh_token: str | None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    settings: Settings | None = None,
) -> IssuedSessionBundle:
    """Rotate refresh token and detect token reuse across the token family."""
    if not raw_refresh_token:
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="REFRESH_TOKEN_MISSING",
            message="No refresh session cookie was provided.",
        )

    token_digest = hash_token(raw_refresh_token)
    existing = db.scalar(select(RefreshSession).where(RefreshSession.token_hash == token_digest))

    if existing is None:
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="INVALID_REFRESH_TOKEN",
            message="Refresh session is invalid. Please sign in again.",
        )

    now = _utcnow()

    # Reuse detection: an already-revoked token from this family was replayed!
    if existing.revoked_at is not None:
        family_sessions = db.scalars(
            select(RefreshSession).where(
                RefreshSession.token_family_id == existing.token_family_id,
                RefreshSession.revoked_at.is_(None),
            )
        ).all()
        for active_session in family_sessions:
            active_session.revoked_at = now
            active_session.revoked_reason = "reuse_detected"

        record_audit_event(
            db,
            event_type="token_reuse_detected",
            user_id=existing.user_id,
            ip_address=ip_address,
            user_agent=user_agent,
            details={
                "token_family_id": str(existing.token_family_id),
                "replayed_session_id": str(existing.id),
                "revoked_count": len(family_sessions),
            },
        )
        db.commit()
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="REFRESH_TOKEN_REUSE_DETECTED",
            message=(
                "A revoked refresh token was reused. All sessions in this login family "
                "have been revoked for your security. Please sign in again."
            ),
        )

    if _ensure_utc(existing.expires_at) <= now:
        existing.revoked_at = now
        existing.revoked_reason = "expired"
        db.commit()
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="REFRESH_TOKEN_EXPIRED",
            message="Your session has expired. Please sign in again.",
        )

    user = db.get(User, existing.user_id)
    if user is None or not user.is_active:
        existing.revoked_at = now
        existing.revoked_reason = "account_inactive"
        db.commit()
        raise APIError(
            status_code=status.HTTP_401_UNAUTHORIZED,
            code="ACCOUNT_INACTIVE",
            message="Account is no longer active.",
        )

    # Rotate: issue replacement session in the same token_family_id & revoke old token
    bundle = _issue_session(
        db,
        user=user,
        remember_me=existing.remember_me,
        token_family_id=existing.token_family_id,
        ip_address=ip_address,
        user_agent=user_agent,
        settings=settings,
    )
    existing.revoked_at = now
    existing.revoked_reason = "rotated"
    existing.replaced_by_session_id = bundle.session.id
    existing.last_used_at = now

    record_audit_event(
        db,
        event_type="token_refresh",
        user_id=user.id,
        email=user.email,
        ip_address=ip_address,
        user_agent=user_agent,
        details={
            "previous_session_id": str(existing.id),
            "new_session_id": str(bundle.session.id),
        },
    )
    db.commit()
    return bundle


def logout_current_session(
    db: Session,
    *,
    user: User | None,
    session_id: UUID | None,
    raw_refresh_token: str | None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> None:
    """Revoke the current refresh session (via session_id or refresh cookie)."""
    now = _utcnow()
    session: RefreshSession | None = None

    if session_id is not None:
        session = db.get(RefreshSession, session_id)
    if session is None and raw_refresh_token:
        session = db.scalar(
            select(RefreshSession).where(RefreshSession.token_hash == hash_token(raw_refresh_token))
        )

    if session is not None and session.revoked_at is None:
        session.revoked_at = now
        session.revoked_reason = "logout"
        record_audit_event(
            db,
            event_type="logout",
            user_id=user.id if user else session.user_id,
            email=user.email if user else None,
            ip_address=ip_address,
            user_agent=user_agent,
            details={"session_id": str(session.id)},
        )
        db.commit()


def logout_all_sessions(
    db: Session,
    *,
    user: User,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> int:
    """Revoke every active refresh session belonging to the user."""
    now = _utcnow()
    active_sessions = db.scalars(
        select(RefreshSession).where(
            RefreshSession.user_id == user.id,
            RefreshSession.revoked_at.is_(None),
        )
    ).all()

    for session in active_sessions:
        session.revoked_at = now
        session.revoked_reason = "logout_all"

    record_audit_event(
        db,
        event_type="logout_all",
        user_id=user.id,
        email=user.email,
        ip_address=ip_address,
        user_agent=user_agent,
        details={"revoked_sessions_count": len(active_sessions)},
    )
    db.commit()
    return len(active_sessions)


def update_user_profile(
    db: Session,
    *,
    user: User,
    full_name: str | None,
    github_pat: str | None,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> UserProfile:
    """Update account profile name and/or encrypted GitHub PAT."""
    changed: list[str] = []
    if full_name is not None and full_name != user.full_name:
        user.full_name = full_name
        changed.append("full_name")

    if github_pat is not None:
        stripped = github_pat.strip()
        if stripped == "":
            user.github_pat_encrypted = None
            user.github_connection_status = GitHubConnectionStatus.NOT_CONNECTED.value
            changed.append("github_connection_disconnected")
        else:
            user.github_pat_encrypted = encrypt_secret(stripped)
            user.github_connection_status = GitHubConnectionStatus.CONNECTED.value
            changed.append("github_connection_updated")

    if changed:
        record_audit_event(
            db,
            event_type="profile_updated",
            user_id=user.id,
            email=user.email,
            ip_address=ip_address,
            user_agent=user_agent,
            details={"fields": changed},
        )
        db.commit()
        db.refresh(user)

    return to_user_profile(user)


def change_user_password(
    db: Session,
    *,
    user: User,
    current_session_id: UUID,
    current_password: str,
    new_password: str,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> int:
    """Verify current password, update Argon2id hash, and revoke all other sessions."""
    if not verify_password(current_password, user.password_hash):
        raise APIError(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="CURRENT_PASSWORD_INCORRECT",
            message="Current password is incorrect.",
        )

    now = _utcnow()
    user.password_hash = hash_password(new_password)

    other_sessions = db.scalars(
        select(RefreshSession).where(
            RefreshSession.user_id == user.id,
            RefreshSession.id != current_session_id,
            RefreshSession.revoked_at.is_(None),
        )
    ).all()
    for session in other_sessions:
        session.revoked_at = now
        session.revoked_reason = "password_change"

    record_audit_event(
        db,
        event_type="password_changed",
        user_id=user.id,
        email=user.email,
        ip_address=ip_address,
        user_agent=user_agent,
        details={"revoked_other_sessions": len(other_sessions)},
    )
    db.commit()
    return len(other_sessions)


def list_active_sessions(
    db: Session, *, user_id: UUID, current_session_id: UUID
) -> list[RefreshSessionItem]:
    now = _utcnow()
    sessions = db.scalars(
        select(RefreshSession)
        .where(
            RefreshSession.user_id == user_id,
            RefreshSession.revoked_at.is_(None),
            RefreshSession.expires_at > now,
        )
        .order_by(RefreshSession.created_at.desc())
    ).all()

    return [
        RefreshSessionItem(
            id=item.id,
            remember_me=item.remember_me,
            ip_address=item.ip_address,
            user_agent=item.user_agent,
            is_current=item.id == current_session_id,
            expires_at=_ensure_utc(item.expires_at),
            last_used_at=_ensure_utc(item.last_used_at) if item.last_used_at else None,
            created_at=_ensure_utc(item.created_at),
        )
        for item in sessions
    ]


def list_recent_audit_events(
    db: Session, *, user_id: UUID, limit: int = 20
) -> list[AuditEventItem]:
    events = db.scalars(
        select(AuthenticationAuditEvent)
        .where(AuthenticationAuditEvent.user_id == user_id)
        .order_by(AuthenticationAuditEvent.created_at.desc())
        .limit(limit)
    ).all()

    return [
        AuditEventItem(
            id=event.id,
            event_type=event.event_type,
            ip_address=event.ip_address,
            user_agent=event.user_agent,
            details=event.details or {},
            created_at=_ensure_utc(event.created_at),
        )
        for event in events
    ]
