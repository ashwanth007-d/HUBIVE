"""Isolated Phase 4 verification tests for local email/password auth & JWTs.

Uses a temporary SQLite database and an isolated FastAPI TestClient.
Does NOT touch Supabase, Redis, S3, OpenRouter, or the production database.
"""

from __future__ import annotations

import os
import secrets
import sys
import tempfile
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import backend.auth as auth_mod
import backend.auth_routes as auth_routes_mod
import backend.config as config_mod
from backend.auth import (
    create_access_token,
    get_admin_user,
    hash_refresh_token,
    login_rate_limiter,
)
from backend.auth_routes import router as auth_router
from backend.db import build_engine, get_db, init_db
from backend.models import LoginAttempt, RefreshToken, SchemaMigration, User


def main() -> None:
    test_secret = secrets.token_urlsafe(32)
    admin_email = "boss@example.com"

    # Patch settings cleanly for isolated test run (never modifies .env).
    orig_auth_settings = auth_mod.settings
    orig_routes_settings = auth_routes_mod.settings
    patched_settings = replace(
        config_mod.settings,
        jwt_secret=test_secret,
        jwt_expire_minutes=60,
        jwt_refresh_expire_days=30,
        admin_emails=(admin_email,),
        login_rate_limit_max=3,
        login_rate_limit_window_seconds=60,
        registration_mode="open",
    )
    auth_mod.settings = patched_settings
    auth_routes_mod.settings = patched_settings
    login_rate_limiter.clear()

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test_auth.db"
        eng = build_engine(f"sqlite:///{db_path.resolve().as_posix()}")
        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

        try:
            # Verify migrations v001 and v002 apply cleanly & idempotently
            first = init_db(eng)
            second = init_db(eng)
            assert first == [1, 2, 3, 4, 5], first
            assert second == [], second
            with factory() as s:
                assert s.scalars(select(SchemaMigration.version)).all() == [1, 2, 3, 4, 5]
            print("TEST_1_MIGRATIONS_V1_V2=PASS")

            app = FastAPI()
            app.include_router(auth_router)

            @app.get("/api/test-admin-only")
            def admin_only(admin: User = Depends(get_admin_user)) -> dict:
                return {"ok": True, "admin_email": admin.email}

            def override_get_db():
                db = factory()
                try:
                    yield db
                finally:
                    db.close()

            app.dependency_overrides[get_db] = override_get_db
            client = TestClient(app)

            # 2. Successful registration (regular user) + verify no password_hash leaked
            reg = client.post(
                "/api/auth/register",
                json={"email": "Alice@Example.com", "password": "StrongPassword!1", "display_name": "Alice"},
            )
            assert reg.status_code == 201, reg.text
            reg_data = reg.json()
            assert "password_hash" not in reg.text
            assert "StrongPassword!1" not in reg.text
            assert reg_data["user"]["email"] == "alice@example.com"
            assert reg_data["user"]["is_admin"] is False
            assert reg_data["token_type"] == "bearer"
            assert reg_data["access_token"] and reg_data["refresh_token"]
            print("TEST_2_REGISTER_SUCCESS_NO_HASH_LEAK=PASS")

            # 3. Client-supplied is_admin privilege escalation rejected (extra="forbid")
            esc = client.post(
                "/api/auth/register",
                json={"email": "evil@example.com", "password": "StrongPassword!1", "is_admin": True},
            )
            assert esc.status_code == 422, esc.text
            print("TEST_3_CLIENT_IS_ADMIN_REJECTED=PASS")

            # 4. Duplicate registration rejected (case-insensitive)
            dup = client.post(
                "/api/auth/register",
                json={"email": "alice@example.com", "password": "AnotherPassword!2"},
            )
            assert dup.status_code == 409, dup.text
            print("TEST_4_DUPLICATE_EMAIL_REJECTED=PASS")

            # 5. Input validation (bad email & short password)
            bad_email = client.post("/api/auth/register", json={"email": "not-an-email", "password": "StrongPassword!1"})
            bad_pw = client.post("/api/auth/register", json={"email": "bob@example.com", "password": "short"})
            assert bad_email.status_code == 400 and bad_pw.status_code == 400
            print("TEST_5_INPUT_VALIDATION=PASS")

            # 6. Raw refresh token is NOT stored in DB (only SHA-256 hash)
            raw_ref_1 = reg_data["refresh_token"]
            with factory() as s:
                rows = s.scalars(select(RefreshToken)).all()
                assert len(rows) == 1
                assert rows[0].token_hash != raw_ref_1
                assert rows[0].token_hash == hash_refresh_token(raw_ref_1)
            print("TEST_6_REFRESH_TOKEN_HASHED_IN_DB=PASS")

            # 7. Incorrect password & nonexistent email return identical generic 401
            bad_login_pw = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "WrongPassword!"})
            bad_login_email = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "WrongPassword!"})
            assert bad_login_pw.status_code == 401 and bad_login_email.status_code == 401
            assert bad_login_pw.json()["detail"] == bad_login_email.json()["detail"]
            print("TEST_7_GENERIC_LOGIN_FAILURE=PASS")

            # 8. Login rate limiting triggers 429 after max failed attempts (max=3)
            client.post("/api/auth/login", json={"email": "alice@example.com", "password": "WrongPassword!2"})
            client.post("/api/auth/login", json={"email": "alice@example.com", "password": "WrongPassword!3"})
            limited = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "WrongPassword!4"})
            assert limited.status_code == 429, limited.text
            assert "Retry-After" in limited.headers
            login_rate_limiter.clear()
            with factory() as s:
                s.query(LoginAttempt).delete()
                s.commit()
            print("TEST_8_LOGIN_RATE_LIMIT=PASS")

            # 9. Successful login & /api/auth/me
            login_res = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "StrongPassword!1"})
            assert login_res.status_code == 200, login_res.text
            login_data = login_res.json()
            assert "password_hash" not in login_res.text
            alice_access = login_data["access_token"]
            alice_refresh = login_data["refresh_token"]

            me_ok = client.get("/api/auth/me", headers={"Authorization": f"Bearer {alice_access}"})
            assert me_ok.status_code == 200
            assert me_ok.json()["user"]["email"] == "alice@example.com"
            assert "password_hash" not in me_ok.text

            me_unauth = client.get("/api/auth/me")
            assert me_unauth.status_code == 401
            print("TEST_9_LOGIN_AND_ME=PASS")

            # 10. Expired access token rejected
            with factory() as s:
                alice_user = s.get(User, login_data["user"]["id"])
                expired_tok, _ = create_access_token(alice_user, expires_delta=timedelta(seconds=-5))
            me_exp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_tok}"})
            assert me_exp.status_code == 401
            assert "expired" in me_exp.json()["detail"].lower()
            print("TEST_10_EXPIRED_ACCESS_TOKEN_REJECTED=PASS")

            # 11. Refresh token rotation
            ref1 = client.post("/api/auth/refresh", json={"refresh_token": alice_refresh})
            assert ref1.status_code == 200, ref1.text
            ref1_data = ref1.json()
            alice_refresh_2 = ref1_data["refresh_token"]
            assert alice_refresh_2 != alice_refresh
            print("TEST_11_REFRESH_ROTATION=PASS")

            # 12. Replaying rotated old refresh token revokes entire family (blocks new token too!)
            replay = client.post("/api/auth/refresh", json={"refresh_token": alice_refresh})
            assert replay.status_code == 401
            after_replay = client.post("/api/auth/refresh", json={"refresh_token": alice_refresh_2})
            assert after_replay.status_code == 401
            print("TEST_12_REFRESH_REPLAY_REVOKES_FAMILY=PASS")

            # 13. Logout revokes refresh token
            login2 = client.post("/api/auth/login", json={"email": "alice@example.com", "password": "StrongPassword!1"}).json()
            lo = client.post("/api/auth/logout", json={"refresh_token": login2["refresh_token"]})
            assert lo.status_code == 200
            after_logout = client.post("/api/auth/refresh", json={"refresh_token": login2["refresh_token"]})
            assert after_logout.status_code == 401
            print("TEST_13_LOGOUT_REVOCATION=PASS")

            # 14. Admin bootstrap via ADMIN_EMAILS & admin/non-admin authorization
            adm_reg = client.post(
                "/api/auth/register",
                json={"email": admin_email, "password": "AdminPassword!99"},
            )
            assert adm_reg.status_code == 201, adm_reg.text
            adm_token = adm_reg.json()["access_token"]
            assert adm_reg.json()["user"]["is_admin"] is True

            assert client.get("/api/test-admin-only").status_code == 401
            assert client.get("/api/test-admin-only", headers={"Authorization": f"Bearer {alice_access}"}).status_code == 403
            adm_ok = client.get("/api/test-admin-only", headers={"Authorization": f"Bearer {adm_token}"})
            assert adm_ok.status_code == 200 and adm_ok.json()["ok"] is True
            print("TEST_14_ADMIN_BOOTSTRAP_AND_RBAC=PASS")

            print("ALL_PHASE4_AUTH_TESTS=PASS")
        finally:
            auth_mod.settings = orig_auth_settings
            auth_routes_mod.settings = orig_routes_settings
            login_rate_limiter.clear()
            eng.dispose()


if __name__ == "__main__":
    main()
