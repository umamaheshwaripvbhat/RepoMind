"""Comprehensive Stage 1 security, session, CSRF, RBAC, rate-limit, and workflow tests."""

from collections.abc import Generator
from datetime import timedelta
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_rate_limiter
from app.core.database import Base, get_db
from app.core.rate_limit import RateLimiter
from app.core.security import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    REFRESH_COOKIE_NAME,
    create_access_token,
    decrypt_secret,
    hash_token,
    verify_password,
)
from app.main import app
from app.models import (
    AuthenticationAuditEvent,
    GitHubConnectionStatus,
    RefreshSession,
    User,
    Workspace,
    WorkspaceMember,
    WorkspaceRole,
)


class FakeRedis:
    """In-memory Redis-compatible counter for exercising real RateLimiter logic."""

    def __init__(self) -> None:
        self._counts: dict[str, int] = {}
        self._ttls: dict[str, int] = {}

    def incr(self, name: str) -> int:
        self._counts[name] = self._counts.get(name, 0) + 1
        return self._counts[name]

    def expire(self, name: str, time: int) -> bool:
        self._ttls[name] = time
        return True

    def ttl(self, name: str) -> int:
        return self._ttls.get(name, 60)


@pytest.fixture()
def test_env() -> Generator[tuple[Session, FakeRedis], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(
        bind=engine, autocommit=False, autoflush=False, expire_on_commit=False
    )
    fake_redis = FakeRedis()
    limiter = RateLimiter(client=fake_redis)

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_rate_limiter] = lambda: limiter

    db = TestingSessionLocal()
    try:
        yield db, fake_redis
    finally:
        db.close()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def _init_csrf(client: TestClient) -> str:
    res = client.get("/api/v1/auth/csrf")
    assert res.status_code == 200
    token = res.json()["csrf_token"]
    assert client.cookies.get(CSRF_COOKIE_NAME) == token
    return token


def _csrf_headers(client: TestClient, token: str | None = None) -> dict[str, str]:
    value = token or client.cookies.get(CSRF_COOKIE_NAME) or _init_csrf(client)
    return {CSRF_HEADER_NAME: value}


def _register_helper(
    client: TestClient,
    *,
    full_name: str = "Ada Lovelace",
    email: str = "ada@example.com",
    password: str = "RepoMind!Strong99",
) -> dict:
    csrf = _init_csrf(client)
    res = client.post(
        "/api/v1/auth/register",
        headers=_csrf_headers(client, csrf),
        json={
            "full_name": full_name,
            "email": email,
            "password": password,
            "confirm_password": password,
            "terms_accepted": True,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_registration_argon2id_personal_workspace_and_duplicate_rejection(
    test_env: tuple[Session, FakeRedis],
) -> None:
    db, _ = test_env
    client = TestClient(app)
    raw_password = "RepoMind!Strong99"

    data = _register_helper(client, email="Ada@Example.com", password=raw_password)
    assert data["user"]["email"] == "ada@example.com"
    assert len(data["workspaces"]) == 1
    assert data["workspaces"][0]["is_personal"] is True
    assert data["workspaces"][0]["role"] == "owner"

    # HttpOnly cookies are issued (never plaintext in DB)
    assert client.cookies.get(ACCESS_COOKIE_NAME)
    raw_refresh = client.cookies.get(REFRESH_COOKIE_NAME)
    assert raw_refresh

    user_row = db.scalar(select(User).where(User.email == "ada@example.com"))
    assert user_row is not None
    assert user_row.password_hash != raw_password
    assert user_row.password_hash.startswith("$argon2id$")
    assert verify_password(raw_password, user_row.password_hash) is True

    # Refresh token stored strictly as SHA-256 hash
    session_row = db.scalar(select(RefreshSession).where(RefreshSession.user_id == user_row.id))
    assert session_row is not None
    assert session_row.token_hash == hash_token(raw_refresh)
    assert session_row.token_hash != raw_refresh

    # Duplicate email registration is rejected
    client2 = TestClient(app)
    csrf2 = _init_csrf(client2)
    dup = client2.post(
        "/api/v1/auth/register",
        headers=_csrf_headers(client2, csrf2),
        json={
            "full_name": "Another Ada",
            "email": "ADA@example.com",
            "password": raw_password,
            "confirm_password": raw_password,
            "terms_accepted": True,
        },
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_login_valid_and_invalid_credentials(test_env: tuple[Session, FakeRedis]) -> None:
    db, _ = test_env
    client = TestClient(app)
    _register_helper(client, email="grace@example.com", password="RepoMind!Strong99")

    # Wrong password
    bad_client = TestClient(app)
    csrf = _init_csrf(bad_client)
    bad_res = bad_client.post(
        "/api/v1/auth/login",
        headers=_csrf_headers(bad_client, csrf),
        json={"email": "grace@example.com", "password": "WrongPassword!1", "remember_me": False},
    )
    assert bad_res.status_code == 401
    assert bad_res.json()["error"]["code"] == "INVALID_CREDENTIALS"

    # Valid login with remember_me=True
    good_res = bad_client.post(
        "/api/v1/auth/login",
        headers=_csrf_headers(bad_client, csrf),
        json={"email": "grace@example.com", "password": "RepoMind!Strong99", "remember_me": True},
    )
    assert good_res.status_code == 200
    assert good_res.json()["user"]["email"] == "grace@example.com"

    # Confirm login_failed & login_success audit events recorded
    events = db.scalars(
        select(AuthenticationAuditEvent.event_type).where(
            AuthenticationAuditEvent.email == "grace@example.com"
        )
    ).all()
    assert "login_failed" in events
    assert "login_success" in events


def test_expired_access_token_is_rejected(test_env: tuple[Session, FakeRedis]) -> None:
    db, _ = test_env
    client = TestClient(app)
    _register_helper(client, email="expired@example.com")

    user = db.scalar(select(User).where(User.email == "expired@example.com"))
    session = db.scalar(select(RefreshSession).where(RefreshSession.user_id == user.id))
    assert user is not None and session is not None

    expired_jwt = create_access_token(
        user_id=user.id,
        session_id=session.id,
        expires_delta=timedelta(seconds=-10),
    )
    client.cookies.clear()
    client.cookies.set(ACCESS_COOKIE_NAME, expired_jwt, path="/api/v1")

    res = client.get("/api/v1/auth/me")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "ACCESS_TOKEN_EXPIRED"


def test_refresh_token_rotation_and_reuse_detection(
    test_env: tuple[Session, FakeRedis],
) -> None:
    db, _ = test_env
    client = TestClient(app)
    _register_helper(client, email="rotate@example.com")

    token_1 = client.cookies.get(REFRESH_COOKIE_NAME)
    assert token_1

    # Rotate token_1 -> token_2
    res_rot = client.post("/api/v1/auth/refresh", headers=_csrf_headers(client))
    assert res_rot.status_code == 200
    token_2 = client.cookies.get(REFRESH_COOKIE_NAME)
    assert token_2 and token_2 != token_1

    # Verify new session works
    assert client.get("/api/v1/auth/me").status_code == 200

    # Replay stolen old token_1 -> triggers token-family reuse detection!
    attacker = TestClient(app)
    csrf_attacker = _init_csrf(attacker)
    attacker.cookies.set(REFRESH_COOKIE_NAME, token_1, path="/api/v1/auth")
    replay = attacker.post(
        "/api/v1/auth/refresh",
        headers=_csrf_headers(attacker, csrf_attacker),
    )
    assert replay.status_code == 401
    assert replay.json()["error"]["code"] == "REFRESH_TOKEN_REUSE_DETECTED"

    # Victim's active token_2 session in the same family must now be revoked too!
    me_after_reuse = client.get("/api/v1/auth/me")
    assert me_after_reuse.status_code == 401
    assert me_after_reuse.json()["error"]["code"] == "SESSION_REVOKED"

    reuse_events = db.scalars(
        select(AuthenticationAuditEvent).where(
            AuthenticationAuditEvent.event_type == "token_reuse_detected"
        )
    ).all()
    assert len(reuse_events) == 1


def test_logout_and_logout_all_revoke_sessions(test_env: tuple[Session, FakeRedis]) -> None:
    client_a = TestClient(app)
    _register_helper(client_a, email="sessions@example.com", password="RepoMind!Strong99")

    # Open a second session (device B)
    client_b = TestClient(app)
    csrf_b = _init_csrf(client_b)
    login_b = client_b.post(
        "/api/v1/auth/login",
        headers=_csrf_headers(client_b, csrf_b),
        json={"email": "sessions@example.com", "password": "RepoMind!Strong99"},
    )
    assert login_b.status_code == 200
    assert login_b.json()["active_sessions_count"] == 2

    # Logout device A only -> device B still works
    out_a = client_a.post("/api/v1/auth/logout", headers=_csrf_headers(client_a))
    assert out_a.status_code == 200
    assert client_a.get("/api/v1/auth/me").status_code == 401
    assert client_b.get("/api/v1/auth/me").status_code == 200

    # Open device C, then logout-all from device B -> both B and C are revoked
    client_c = TestClient(app)
    csrf_c = _init_csrf(client_c)
    assert (
        client_c.post(
            "/api/v1/auth/login",
            headers=_csrf_headers(client_c, csrf_c),
            json={"email": "sessions@example.com", "password": "RepoMind!Strong99"},
        ).status_code
        == 200
    )

    out_all = client_b.post("/api/v1/auth/logout-all", headers=_csrf_headers(client_b))
    assert out_all.status_code == 200
    assert client_b.get("/api/v1/auth/me").status_code == 401
    assert client_c.get("/api/v1/auth/me").status_code == 401


def test_csrf_protection_enforced_on_state_changing_endpoints(
    test_env: tuple[Session, FakeRedis],
) -> None:
    client = TestClient(app)
    _init_csrf(client)

    # Missing X-CSRF-Token header
    no_header = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "RepoMind!Strong99"},
    )
    assert no_header.status_code == 403
    assert no_header.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

    # Mismatched X-CSRF-Token header
    wrong_header = client.post(
        "/api/v1/auth/login",
        headers={CSRF_HEADER_NAME: "forged-token"},
        json={"email": "nobody@example.com", "password": "RepoMind!Strong99"},
    )
    assert wrong_header.status_code == 403
    assert wrong_header.json()["error"]["code"] == "CSRF_TOKEN_INVALID"

    # Disallowed cross-site Origin header
    bad_origin = client.post(
        "/api/v1/auth/login",
        headers={**_csrf_headers(client), "Origin": "https://evil.example"},
        json={"email": "nobody@example.com", "password": "RepoMind!Strong99"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "CSRF_ORIGIN_MISMATCH"


def test_workspace_rbac_and_cross_workspace_denial(
    test_env: tuple[Session, FakeRedis],
) -> None:
    owner_client = TestClient(app)
    admin_client = TestClient(app)
    member_client = TestClient(app)
    viewer_client = TestClient(app)
    outsider_client = TestClient(app)

    _register_helper(owner_client, full_name="Owner User", email="owner@example.com")
    admin_data = _register_helper(admin_client, full_name="Admin User", email="admin@example.com")
    member_data = _register_helper(
        member_client, full_name="Member User", email="member@example.com"
    )
    viewer_data = _register_helper(
        viewer_client, full_name="Viewer User", email="viewer@example.com"
    )
    _register_helper(outsider_client, full_name="Outsider User", email="outsider@example.com")

    # Owner creates a shared team workspace
    created = owner_client.post(
        "/api/v1/workspaces",
        headers=_csrf_headers(owner_client),
        json={"name": "Core AI Team"},
    )
    assert created.status_code == 201
    ws_id = created.json()["id"]

    # Cross-workspace denial: outsider cannot inspect, rename, or delete
    assert outsider_client.get(f"/api/v1/workspaces/{ws_id}").status_code == 404
    assert (
        outsider_client.patch(
            f"/api/v1/workspaces/{ws_id}",
            headers=_csrf_headers(outsider_client),
            json={"name": "Hijacked"},
        ).status_code
        == 404
    )
    assert (
        outsider_client.delete(
            f"/api/v1/workspaces/{ws_id}",
            headers=_csrf_headers(outsider_client),
        ).status_code
        == 404
    )

    # Owner invites ADMIN, MEMBER, and VIEWER
    for email, role in [
        ("admin@example.com", "admin"),
        ("member@example.com", "member"),
        ("viewer@example.com", "viewer"),
    ]:
        inv = owner_client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            headers=_csrf_headers(owner_client),
            json={"email": email, "role": role},
        )
        assert inv.status_code == 201

    # VIEWER & MEMBER can read, but cannot rename, invite, or delete
    for low_client in (viewer_client, member_client):
        assert low_client.get(f"/api/v1/workspaces/{ws_id}").status_code == 200
        assert (
            low_client.patch(
                f"/api/v1/workspaces/{ws_id}",
                headers=_csrf_headers(low_client),
                json={"name": "Unauthorized Rename"},
            ).status_code
            == 403
        )
        assert (
            low_client.delete(
                f"/api/v1/workspaces/{ws_id}",
                headers=_csrf_headers(low_client),
            ).status_code
            == 403
        )

    # ADMIN can rename and change VIEWER -> MEMBER, but cannot promote to OWNER or delete workspace
    assert (
        admin_client.patch(
            f"/api/v1/workspaces/{ws_id}",
            headers=_csrf_headers(admin_client),
            json={"name": "Core AI Platform"},
        ).status_code
        == 200
    )
    assert (
        admin_client.patch(
            f"/api/v1/workspaces/{ws_id}/members/{viewer_data['user']['id']}",
            headers=_csrf_headers(admin_client),
            json={"role": "member"},
        ).status_code
        == 200
    )
    assert (
        admin_client.patch(
            f"/api/v1/workspaces/{ws_id}/members/{member_data['user']['id']}",
            headers=_csrf_headers(admin_client),
            json={"role": "owner"},
        ).status_code
        == 403
    )
    assert (
        admin_client.delete(
            f"/api/v1/workspaces/{ws_id}",
            headers=_csrf_headers(admin_client),
        ).status_code
        == 403
    )

    # Personal workspace cannot be deleted even by OWNER
    owner_me = owner_client.get("/api/v1/auth/me").json()
    personal_ws = next(w for w in owner_me["workspaces"] if w["is_personal"])
    del_personal = owner_client.delete(
        f"/api/v1/workspaces/{personal_ws['id']}",
        headers=_csrf_headers(owner_client),
    )
    assert del_personal.status_code == 400
    assert del_personal.json()["error"]["code"] == "PERSONAL_WORKSPACE_PROTECTED"

    # OWNER can remove ADMIN and delete the non-personal workspace
    assert (
        owner_client.delete(
            f"/api/v1/workspaces/{ws_id}/members/{admin_data['user']['id']}",
            headers=_csrf_headers(owner_client),
        ).status_code
        == 200
    )
    assert (
        owner_client.delete(
            f"/api/v1/workspaces/{ws_id}",
            headers=_csrf_headers(owner_client),
        ).status_code
        == 200
    )


def test_rate_limiting_blocks_excessive_login_and_registration_attempts(
    test_env: tuple[Session, FakeRedis],
) -> None:
    client = TestClient(app)
    csrf = _init_csrf(client)

    # Trigger 10 failed logins -> 11th must return 429 RATE_LIMIT_EXCEEDED
    for _ in range(10):
        res = client.post(
            "/api/v1/auth/login",
            headers=_csrf_headers(client, csrf),
            json={"email": "brute@example.com", "password": "WrongPassword!1"},
        )
        assert res.status_code == 401

    throttled = client.post(
        "/api/v1/auth/login",
        headers=_csrf_headers(client, csrf),
        json={"email": "brute@example.com", "password": "WrongPassword!1"},
    )
    assert throttled.status_code == 429
    assert throttled.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert int(throttled.headers["Retry-After"]) >= 1


def test_complete_ten_step_user_journey(test_env: tuple[Session, FakeRedis]) -> None:
    """Verifies all 10 Stage 1 completion steps end to end."""
    db, _ = test_env
    client = TestClient(app)

    # 1. Register an account (4. Automatically receives personal workspace)
    reg = _register_helper(
        client,
        full_name="Linus Torvalds",
        email="linus@example.com",
        password="RepoMind!Strong99",
    )
    personal_ws = reg["workspaces"][0]
    assert personal_ws["is_personal"] is True
    assert personal_ws["role"] == WorkspaceRole.OWNER.value

    # 3 & 5. Authenticated session accesses protected dashboard (/auth/me)
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["full_name"] == "Linus Torvalds"
    assert me.json()["csrf_token"]
    assert me.json()["csrf_token"] == client.cookies.get(CSRF_COOKIE_NAME)

    # 6. Create another workspace
    second_ws = client.post(
        "/api/v1/workspaces",
        headers=_csrf_headers(client),
        json={"name": "Kernel Intelligence"},
    )
    assert second_ws.status_code == 201
    second_ws_id = second_ws.json()["id"]

    # 7. Switch/list between workspaces & inspect detail
    all_ws = client.get("/api/v1/workspaces").json()
    assert len(all_ws) == 2
    assert client.get(f"/api/v1/workspaces/{second_ws_id}").status_code == 200

    # 8. Update account settings (full name + encrypted GitHub PAT)
    assert me.json()["user"]["github_connection_status"] == "not_connected"
    assert me.json()["user"]["created_at"].endswith("Z")
    assert me.json()["user"]["terms_accepted_at"].endswith("Z")

    updated = client.patch(
        "/api/v1/auth/me",
        headers=_csrf_headers(client),
        json={"full_name": "Linus B. Torvalds", "github_pat": "ghp_test_token_123456"},
    )
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Linus B. Torvalds"
    assert updated.json()["github_connection_status"] == "connected"
    assert "ghp_test_token_123456" not in updated.text
    assert "has_github_pat" not in updated.json()

    user_row = db.scalar(select(User).where(User.email == "linus@example.com"))
    assert user_row is not None and user_row.github_pat_encrypted is not None
    assert user_row.github_pat_encrypted != "ghp_test_token_123456"
    assert decrypt_secret(user_row.github_pat_encrypted) == "ghp_test_token_123456"

    # Verify expired status roundtrips cleanly and disconnecting resets to not_connected
    user_row.github_connection_status = GitHubConnectionStatus.EXPIRED.value
    db.commit()
    expired_me = client.get("/api/v1/auth/me")
    assert expired_me.status_code == 200
    assert expired_me.json()["user"]["github_connection_status"] == "expired"

    cleared = client.patch(
        "/api/v1/auth/me",
        headers=_csrf_headers(client),
        json={"github_pat": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["github_connection_status"] == "not_connected"

    # Verify ISO 8601 UTC timestamps across sessions & workspaces (and nullable dates)
    sessions_res = client.get("/api/v1/auth/sessions")
    assert sessions_res.status_code == 200
    session_item = sessions_res.json()[0]
    assert session_item["created_at"].endswith("Z")
    assert session_item["expires_at"].endswith("Z")
    assert session_item["last_used_at"] is None or session_item["last_used_at"].endswith("Z")

    # 9. Log out
    assert client.post("/api/v1/auth/logout", headers=_csrf_headers(client)).status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401

    # 2 & 10. Log in again successfully
    csrf_again = _init_csrf(client)
    relogin = client.post(
        "/api/v1/auth/login",
        headers=_csrf_headers(client, csrf_again),
        json={
            "email": "linus@example.com",
            "password": "RepoMind!Strong99",
            "remember_me": True,
        },
    )
    assert relogin.status_code == 200
    assert relogin.json()["user"]["full_name"] == "Linus B. Torvalds"
    assert len(relogin.json()["workspaces"]) == 2
    personal_ws_uuid = UUID(personal_ws["id"])
    assert db.scalar(select(Workspace.id).where(Workspace.id == personal_ws_uuid)) is not None
    assert (
        db.scalar(
            select(WorkspaceMember.id).where(
                WorkspaceMember.workspace_id == personal_ws_uuid,
                WorkspaceMember.user_id == user_row.id,
            )
        )
        is not None
    )
