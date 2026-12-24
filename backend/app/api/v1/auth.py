"""Authentication, secure cookie session, CSRF, and account security endpoints."""

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.orm import Session

from app.api.deps import (
    AuthContext,
    enforce_csrf,
    get_auth_context,
    get_optional_auth_context,
    get_rate_limiter,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import APIError
from app.core.rate_limit import RateLimiter, get_client_ip
from app.core.security import (
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    clear_auth_cookies,
    generate_csrf_token,
    set_auth_cookies,
    set_csrf_cookie,
)
from app.schemas.auth import (
    AuditEventItem,
    AuthSessionResponse,
    ChangePasswordRequest,
    CSRFResponse,
    ForgotPasswordRequest,
    LoginRequest,
    MeResponse,
    MessageResponse,
    RefreshSessionItem,
    RegisterRequest,
    UpdateProfileRequest,
    UserProfile,
)
from app.services.auth_service import (
    change_user_password,
    count_active_sessions,
    list_active_sessions,
    list_recent_audit_events,
    login_user,
    logout_all_sessions,
    logout_current_session,
    record_audit_event,
    register_user,
    rotate_refresh_session,
    to_user_profile,
    update_user_profile,
)
from app.services.workspace_service import list_user_workspaces

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.get("/csrf", response_model=CSRFResponse, summary="Issue or fetch CSRF token cookie")
def get_csrf_token(request: Request, response: Response) -> CSRFResponse:
    """Issue a Double-Submit CSRF cookie if absent and return its value for SPA headers."""
    existing = request.cookies.get(CSRF_COOKIE_NAME)
    token = existing or generate_csrf_token()
    set_csrf_cookie(response, token)
    return CSRFResponse(csrf_token=token)


@router.post(
    "/register",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_csrf)],
    summary="Register a new user and create their personal workspace",
)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
) -> AuthSessionResponse:
    settings = get_settings()
    client_ip = get_client_ip(request)
    rate_limiter.check(
        bucket="auth_register",
        identifier=client_ip,
        limit=settings.rate_limit_register_per_minute,
        window_seconds=60,
    )

    bundle = register_user(
        db,
        full_name=payload.full_name,
        email=str(payload.email),
        password=payload.password,
        ip_address=client_ip,
        user_agent=request.headers.get("User-Agent"),
        settings=settings,
    )
    set_auth_cookies(
        response,
        access_token=bundle.access_token,
        refresh_token=bundle.refresh_token,
        csrf_token=bundle.csrf_token,
        refresh_max_age_seconds=bundle.refresh_max_age_seconds,
        settings=settings,
    )

    return AuthSessionResponse(
        user=to_user_profile(bundle.user),
        workspaces=list_user_workspaces(db, bundle.user.id),
        active_sessions_count=count_active_sessions(db, bundle.user.id),
        csrf_token=bundle.csrf_token,
        message="Account created and personal workspace initialized.",
    )


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Authenticate user and issue HttpOnly session cookies",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
) -> AuthSessionResponse:
    settings = get_settings()
    client_ip = get_client_ip(request)
    rate_limiter.check(
        bucket="auth_login",
        identifier=f"{client_ip}:{str(payload.email).lower()}",
        limit=settings.rate_limit_login_per_minute,
        window_seconds=60,
    )

    bundle = login_user(
        db,
        email=str(payload.email),
        password=payload.password,
        remember_me=payload.remember_me,
        ip_address=client_ip,
        user_agent=request.headers.get("User-Agent"),
        settings=settings,
    )
    set_auth_cookies(
        response,
        access_token=bundle.access_token,
        refresh_token=bundle.refresh_token,
        csrf_token=bundle.csrf_token,
        refresh_max_age_seconds=bundle.refresh_max_age_seconds,
        settings=settings,
    )

    return AuthSessionResponse(
        user=to_user_profile(bundle.user),
        workspaces=list_user_workspaces(db, bundle.user.id),
        active_sessions_count=count_active_sessions(db, bundle.user.id),
        csrf_token=bundle.csrf_token,
        message="Signed in successfully.",
    )


@router.post(
    "/refresh",
    response_model=AuthSessionResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Rotate refresh token cookie and issue a fresh access token",
)
def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthSessionResponse:
    settings = get_settings()
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    try:
        bundle = rotate_refresh_session(
            db,
            raw_refresh_token=raw_refresh,
            ip_address=get_client_ip(request),
            user_agent=request.headers.get("User-Agent"),
            settings=settings,
        )
    except APIError:
        clear_auth_cookies(response, settings=settings)
        raise

    set_auth_cookies(
        response,
        access_token=bundle.access_token,
        refresh_token=bundle.refresh_token,
        csrf_token=bundle.csrf_token,
        refresh_max_age_seconds=bundle.refresh_max_age_seconds,
        settings=settings,
    )
    return AuthSessionResponse(
        user=to_user_profile(bundle.user),
        workspaces=list_user_workspaces(db, bundle.user.id),
        active_sessions_count=count_active_sessions(db, bundle.user.id),
        csrf_token=bundle.csrf_token,
        message="Session refreshed.",
    )


@router.post(
    "/logout",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Revoke current session and clear HttpOnly cookies",
)
def logout(
    request: Request,
    response: Response,
    auth: AuthContext | None = Depends(get_optional_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    logout_current_session(
        db,
        user=auth.user if auth else None,
        session_id=auth.session_id if auth else None,
        raw_refresh_token=request.cookies.get(REFRESH_COOKIE_NAME),
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    clear_auth_cookies(response)
    return MessageResponse(status="ok", message="Signed out from current session.")


@router.post(
    "/logout-all",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Revoke all active sessions for the current user",
)
def logout_all(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    revoked_count = logout_all_sessions(
        db,
        user=auth.user,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    clear_auth_cookies(response)
    return MessageResponse(
        status="ok",
        message=f"Signed out from all {revoked_count} active session(s).",
    )


@router.get("/me", response_model=MeResponse, summary="Get authenticated user and workspaces")
def get_me(
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MeResponse:
    csrf_token = request.cookies.get(CSRF_COOKIE_NAME) or generate_csrf_token()
    set_csrf_cookie(response, csrf_token)
    return MeResponse(
        user=to_user_profile(auth.user),
        workspaces=list_user_workspaces(db, auth.user.id),
        active_sessions_count=count_active_sessions(db, auth.user.id),
        current_session_id=auth.session_id,
        csrf_token=csrf_token,
    )


@router.patch(
    "/me",
    response_model=UserProfile,
    dependencies=[Depends(enforce_csrf)],
    summary="Update current user profile or encrypted GitHub PAT",
)
def patch_me(
    payload: UpdateProfileRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> UserProfile:
    return update_user_profile(
        db,
        user=auth.user,
        full_name=payload.full_name,
        github_pat=payload.github_pat,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )


@router.post(
    "/change-password",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Change account password and revoke other active sessions",
)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> MessageResponse:
    revoked = change_user_password(
        db,
        user=auth.user,
        current_session_id=auth.session_id,
        current_password=payload.current_password,
        new_password=payload.new_password,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("User-Agent"),
    )
    return MessageResponse(
        status="ok",
        message=f"Password updated. Revoked {revoked} other active session(s).",
    )


@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    dependencies=[Depends(enforce_csrf)],
    summary="Non-enumerating password reset request entry point",
)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
    rate_limiter: RateLimiter = Depends(get_rate_limiter),
) -> MessageResponse:
    client_ip = get_client_ip(request)
    rate_limiter.check(
        bucket="auth_forgot_password",
        identifier=client_ip,
        limit=5,
        window_seconds=60,
    )
    record_audit_event(
        db,
        event_type="password_reset_requested",
        email=str(payload.email),
        ip_address=client_ip,
        user_agent=request.headers.get("User-Agent"),
        details={"email_delivery_configured": False},
    )
    db.commit()
    return MessageResponse(
        status="accepted",
        message=(
            "If an account exists for that email, recovery instructions have been queued. "
            "Note: SMTP email delivery is not configured in local development."
        ),
    )


@router.get(
    "/sessions",
    response_model=list[RefreshSessionItem],
    summary="List active refresh sessions for the current user",
)
def get_sessions(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[RefreshSessionItem]:
    return list_active_sessions(db, user_id=auth.user.id, current_session_id=auth.session_id)


@router.get(
    "/audit-events",
    response_model=list[AuditEventItem],
    summary="List recent authentication security audit events",
)
def get_audit_events(
    auth: AuthContext = Depends(get_auth_context),
    db: Session = Depends(get_db),
) -> list[AuditEventItem]:
    return list_recent_audit_events(db, user_id=auth.user.id)
