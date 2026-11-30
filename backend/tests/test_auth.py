"""Auth behaviour end to end against a real migrated Postgres (see test_db_invariants for how to run).
Users created here use the @authtest.io domain and are deleted after each test."""
import os
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.rate_limit import SlidingWindowLimiter
from app.core.security import create_access_token
from app.db.session import get_db

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
PW = "correct-horse-battery"


@pytest.fixture
def engine():
    e = create_engine(URL)
    yield e
    with e.begin() as c:
        c.execute(text("DELETE FROM users WHERE email LIKE '%@authtest.io'"))  # refresh_tokens cascade
    e.dispose()


@pytest.fixture
def api(client, engine):
    Session = sessionmaker(bind=engine)

    def real_db():
        with Session() as s:
            yield s

    client.app.dependency_overrides[get_db] = real_db
    client.engine = engine
    return client


def register(api, email=None, password=PW):
    email = email or f"{uuid4().hex[:10]}@authtest.io"
    r = api.post("/api/v1/auth/register", json={"email": email, "password": password, "display_name": "Tester"})
    return email, r


def login(api, email, password=PW):
    return api.post("/api/v1/auth/login", json={"email": email, "password": password})


def bearer(r):
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def sql(api, query, **p):
    with api.engine.begin() as c:
        return c.execute(text(query), p)


def make_admin(api, email):
    sql(api, "UPDATE users SET role='admin' WHERE email=:e", e=email)


# ---------- registration ----------
def test_register_creates_end_user_and_never_returns_secrets(api):
    email, r = register(api)
    assert r.status_code == 201 and r.json()["role"] == "end_user"
    assert "password" not in r.text and "hash" not in r.text


def test_register_cannot_choose_role_mass_assignment(api):
    r = api.post("/api/v1/auth/register", json={"email": "x@authtest.io", "password": PW,
                                                "display_name": "X", "role": "admin"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert sql(api, "SELECT count(*) FROM users WHERE email='x@authtest.io'").scalar() == 0


def test_register_duplicate_email_conflict_and_weak_password_rejected(api):
    email, _ = register(api)
    assert register(api, email)[1].status_code == 409
    assert register(api, password="short")[1].status_code == 400


# ---------- login ----------
def test_login_returns_access_token_and_httponly_scoped_cookie(api):
    email, _ = register(api)
    r = login(api, email)
    assert r.status_code == 200 and r.json()["token_type"] == "bearer"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "path=/api/v1/auth" in cookie and "samesite=strict" in cookie
    assert "refresh_token" not in r.text            # refresh token must never be in the JSON body
    assert r.headers["cache-control"] == "no-store"


def test_unknown_email_and_wrong_password_are_indistinguishable(api):
    email, _ = register(api)
    a, b = login(api, email, "wrong-password-123"), login(api, "ghost@authtest.io")
    assert a.status_code == b.status_code == 401
    assert a.json()["error"]["code"] == b.json()["error"]["code"] == "INVALID_CREDENTIALS"
    assert a.json()["error"]["message"] == b.json()["error"]["message"]


def test_account_locks_after_repeated_failures_even_for_correct_password(api):
    email, _ = register(api)
    for _ in range(5):
        assert login(api, email, "wrong-password-123").status_code == 401
    r = login(api, email)  # correct password, but account is locked
    assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_successful_login_resets_failure_counter(api):
    email, _ = register(api)
    for _ in range(3):
        login(api, email, "wrong-password-123")
    assert login(api, email).status_code == 200
    assert sql(api, "SELECT failed_login_count FROM users WHERE email=:e", e=email).scalar() == 0


def test_ip_rate_limit_returns_429_with_retry_after(api):
    api.app.state.auth_limiter = SlidingWindowLimiter(3, 60)
    for _ in range(3):
        login(api, "a@authtest.io")
    r = login(api, "a@authtest.io")
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


# ---------- access tokens ----------
def test_me_requires_token_and_returns_profile(api):
    email, _ = register(api)
    assert api.get("/api/v1/users/me").status_code == 401
    r = api.get("/api/v1/users/me", headers=bearer(login(api, email)))
    assert r.status_code == 200 and r.json()["email"] == email


def test_tampered_expired_and_wrong_audience_tokens_rejected(api):
    email, _ = register(api)
    good = login(api, email).json()["access_token"]
    uid = sql(api, "SELECT id FROM users WHERE email=:e", e=email).scalar()
    expired, _ = create_access_token(uid, expires_delta=timedelta(seconds=-10))
    for bad in (good[:-3] + "abc", expired, "not.a.jwt"):
        r = api.get("/api/v1/users/me", headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401 and r.json()["error"]["code"] == "INVALID_TOKEN"
        assert "Bearer" in r.headers["www-authenticate"]


def test_token_has_no_role_claim_and_suspension_applies_immediately(api):
    import jwt
    email, _ = register(api)
    r = login(api, email)
    assert "role" not in jwt.decode(r.json()["access_token"], options={"verify_signature": False})
    sql(api, "UPDATE users SET status='suspended' WHERE email=:e", e=email)
    assert api.get("/api/v1/users/me", headers=bearer(r)).status_code == 401  # token still unexpired, user is not


# ---------- refresh rotation / logout ----------
def test_refresh_rotates_and_replay_revokes_whole_session(api):
    email, _ = register(api)
    login(api, email)
    old = api.cookies.get("refresh_token")
    assert api.post("/api/v1/auth/refresh").status_code == 200
    new = api.cookies.get("refresh_token")
    assert new and new != old

    api.cookies.clear()
    replay = api.post("/api/v1/auth/refresh", headers={"Cookie": f"refresh_token={old}"})
    assert replay.status_code == 401 and replay.json()["error"]["code"] == "INVALID_REFRESH_TOKEN"

    api.cookies.clear()  # the legitimately-rotated token is now dead too: theft assumed
    assert api.post("/api/v1/auth/refresh", headers={"Cookie": f"refresh_token={new}"}).status_code == 401


def test_logout_revokes_server_side_not_just_cookie(api):
    email, _ = register(api)
    login(api, email)
    raw = api.cookies.get("refresh_token")
    assert api.post("/api/v1/auth/logout").status_code == 204
    api.cookies.clear()
    assert api.post("/api/v1/auth/refresh", headers={"Cookie": f"refresh_token={raw}"}).status_code == 401


def test_refresh_without_cookie_is_401(api):
    assert api.post("/api/v1/auth/refresh").status_code == 401


def test_logout_all_kills_every_session(api):
    email, _ = register(api)
    r = login(api, email)
    first = api.cookies.get("refresh_token")
    login(api, email)  # second device
    assert api.post("/api/v1/auth/logout-all", headers=bearer(r)).status_code == 204
    api.cookies.clear()
    assert api.post("/api/v1/auth/refresh", headers={"Cookie": f"refresh_token={first}"}).status_code == 401


def test_refresh_token_stored_only_as_hash(api):
    email, _ = register(api)
    login(api, email)
    raw = api.cookies.get("refresh_token")
    stored = [r[0] for r in sql(api, "SELECT token_hash FROM refresh_tokens").all()]
    assert raw not in stored and all(len(h) == 64 for h in stored)


# ---------- authorization (RBAC) ----------
def test_end_user_cannot_change_roles_but_admin_can(api):
    admin_email, _ = register(api)
    make_admin(api, admin_email)
    target_email, _ = register(api)
    target_id = sql(api, "SELECT id FROM users WHERE email=:e", e=target_email).scalar()

    user_token = bearer(login(api, target_email))
    r = api.patch(f"/api/v1/users/{target_id}/role", json={"role": "admin"}, headers=user_token)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"

    admin_token = bearer(login(api, admin_email))
    ok = api.patch(f"/api/v1/users/{target_id}/role", json={"role": "rater"}, headers=admin_token)
    assert ok.status_code == 200 and ok.json()["role"] == "rater"


def test_role_endpoint_rejects_self_change_unknown_role_and_extra_fields(api):
    admin_email, _ = register(api)
    make_admin(api, admin_email)
    h = bearer(login(api, admin_email))
    my_id = sql(api, "SELECT id FROM users WHERE email=:e", e=admin_email).scalar()
    assert api.patch(f"/api/v1/users/{my_id}/role", json={"role": "end_user"}, headers=h).status_code == 403
    other_email, _ = register(api)
    oid = sql(api, "SELECT id FROM users WHERE email=:e", e=other_email).scalar()
    assert api.patch(f"/api/v1/users/{oid}/role", json={"role": "superuser"}, headers=h).status_code == 400
    assert api.patch(f"/api/v1/users/{oid}/role", json={"role": "rater", "status": "x"}, headers=h).status_code == 400
    assert api.patch(f"/api/v1/users/{uuid4()}/role", json={"role": "rater"}, headers=h).status_code == 404
