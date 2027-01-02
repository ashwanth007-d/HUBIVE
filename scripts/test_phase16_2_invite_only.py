"""Phase 16.2 tests: Invite-only registration gate, atomic single-use invites & RBAC.

Runs strictly under the DEFAULT `REGISTRATION_MODE=invite_only` using an isolated
temporary SQLite database. NEVER touches live hubive_local.db, videos, backups, or APIs.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="hubive_p16_2_"))
_DB_PATH = _TMP_DIR / "test_invites.db"

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["JWT_SECRET"] = "phase16-2-test-jwt-secret-key-at-least-32-chars"
os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
os.environ["EMBEDDED_WORKER"] = "false"
os.environ["STORAGE_BACKEND"] = "local"
os.environ["HUBIVE_OUTPUT_DIR"] = str(_TMP_DIR / "out")
os.environ["REGISTER_RATE_LIMIT_MAX"] = "100"
os.environ["REGISTER_RATE_LIMIT_WINDOW_SECONDS"] = "3600"
# Deliberately do NOT set REGISTRATION_MODE — verify default is "invite_only"!
os.environ.pop("REGISTRATION_MODE", None)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.auth import create_access_token, hash_invite_token, hash_password  # noqa: E402
from backend.config import settings  # noqa: E402
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import RegistrationInvite, User, UserProfile, utc_now  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _make_factory(db_path: Path):
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.close()

    run_migrations(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


def main() -> None:
    eng, fac = _make_factory(_DB_PATH)
    passed = 0
    failed = 0

    def run_test(name: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1

    try:
        with fac() as db:
            admin = User(email="admin@hubive.test", password_hash=hash_password("AdminPass123!"), is_admin=True)
            admin.profile = UserProfile(display_name="Admin")
            existing = User(email="existing@hubive.test", password_hash=hash_password("ExistingPass123!"), is_admin=False)
            existing.profile = UserProfile(display_name="Existing")
            db.add_all([admin, existing])
            db.commit()
            admin_token, _ = create_access_token(admin)
            user_token, _ = create_access_token(existing)
            admin_hdrs = {"Authorization": f"Bearer {admin_token}"}
            user_hdrs = {"Authorization": f"Bearer {user_token}"}

        app = create_local_app(session_factory=fac, start_embedded_worker=False)
        state: dict = {}

        with TestClient(app) as client:
            # 1. Default registration mode is invite_only & exposed safely via /providers
            def t1_default_mode():
                _assert(settings.registration_mode == "invite_only", f"default mode must be invite_only, got {settings.registration_mode}")
                r = client.get("/api/auth/providers")
                _assert(r.status_code == 200 and r.json().get("registration_mode") == "invite_only", f"bad providers: {r.text}")

            run_test("1. Default REGISTRATION_MODE is invite_only", t1_default_mode)

            # 2. Public registration without invitation is rejected (403)
            def t2_no_invite_rejected():
                r = client.post("/api/auth/register", json={"email": "anon@hubive.test", "password": "StrongPassword123!"})
                _assert(r.status_code == 403, f"expected 403 without invite, got {r.status_code}: {r.text}")

            run_test("2. Public registration without invitation rejected (403)", t2_no_invite_rejected)

            # 3. Invalid invitation is rejected (403)
            def t3_invalid_invite():
                r = client.post("/api/auth/register", json={"email": "badinv@hubive.test", "password": "StrongPassword123!", "invite_code": "totally-invalid-code"})
                _assert(r.status_code == 403, f"expected 403 for invalid invite, got {r.status_code}: {r.text}")

            run_test("3. Invalid invitation code rejected (403)", t3_invalid_invite)

            # 4. Non-admin cannot create, list, or revoke invitations (401/403)
            def t4_non_admin_blocked():
                _assert(client.post("/api/admin/invites", json={}).status_code == 401, "unauth create must be 401")
                _assert(client.post("/api/admin/invites", json={}, headers=user_hdrs).status_code == 403, "non-admin create must be 403")
                _assert(client.get("/api/admin/invites", headers=user_hdrs).status_code == 403, "non-admin list must be 403")
                _assert(client.delete("/api/admin/invites/00000000-0000-0000-0000-000000000000", headers=user_hdrs).status_code == 403, "non-admin revoke must be 403")

            run_test("4. Non-admin blocked from creating/listing/revoking invitations", t4_non_admin_blocked)

            # 5. Admin can create invite; raw token NEVER stored in SQLite or returned in list
            def t5_admin_create_hashed():
                r = client.post("/api/admin/invites", json={"expires_in_hours": 48, "note": "beta tester"}, headers=admin_hdrs)
                _assert(r.status_code == 201, f"admin create failed: {r.status_code} {r.text}")
                raw_code = r.json()["invite_code"]
                inv_id = r.json()["invite"]["id"]
                _assert(len(raw_code) >= 24, "invite code too short")
                conn = sqlite3.connect(f"file:{_DB_PATH.as_posix()}?mode=ro", uri=True)
                try:
                    stored_hash = conn.execute("SELECT token_hash FROM registration_invites WHERE id = ?", (inv_id,)).fetchone()[0]
                    _assert(stored_hash != raw_code and stored_hash == hash_invite_token(raw_code), "raw invite token stored instead of SHA-256 hash!")
                finally:
                    conn.close()
                listed = client.get("/api/admin/invites", headers=admin_hdrs)
                _assert(listed.status_code == 200 and raw_code not in listed.text and "token_hash" not in listed.text, "list leaked token or hash!")
                state["valid_code"] = raw_code
                state["valid_id"] = inv_id

            run_test("5. Admin creates invite; only SHA-256 hash stored & list omits tokens", t5_admin_create_hashed)

            # 6. Admin can revoke unused invite; revoked invite rejected
            def t6_admin_revoke():
                r = client.post("/api/admin/invites", json={"expires_in_hours": 24, "note": "to revoke"}, headers=admin_hdrs)
                code = r.json()["invite_code"]
                inv_id = r.json()["invite"]["id"]
                rev = client.delete(f"/api/admin/invites/{inv_id}", headers=admin_hdrs)
                _assert(rev.status_code == 200 and rev.json()["invite"]["status"] == "revoked", f"revoke failed: {rev.text}")
                reg = client.post("/api/auth/register", json={"email": "revoked@hubive.test", "password": "StrongPassword123!", "invite_code": code})
                _assert(reg.status_code == 403, f"revoked invite should return 403, got {reg.status_code}")

            run_test("6. Admin revokes unused invite; revoked invite rejected (403)", t6_admin_revoke)

            # 7. Expired invitation rejected (403)
            def t7_expired_invite():
                r = client.post("/api/admin/invites", json={"expires_in_hours": 24}, headers=admin_hdrs)
                code = r.json()["invite_code"]
                inv_id = r.json()["invite"]["id"]
                with fac() as db:
                    inv = db.get(RegistrationInvite, inv_id)
                    inv.expires_at = utc_now() - timedelta(minutes=5)
                    db.commit()
                reg = client.post("/api/auth/register", json={"email": "expired@hubive.test", "password": "StrongPassword123!", "invite_code": code})
                _assert(reg.status_code == 403, f"expired invite should return 403, got {reg.status_code}")

            run_test("7. Expired invitation rejected (403)", t7_expired_invite)

            # 8. Valid invitation permits registration; duplicate reuse rejected (403)
            def t8_valid_then_reuse():
                r = client.post("/api/auth/register", json={"email": "invited@hubive.test", "password": "StrongPassword123!", "invite_code": state["valid_code"]})
                _assert(r.status_code == 201 and "access_token" in r.json(), f"valid invite registration failed: {r.status_code} {r.text}")
                reuse = client.post("/api/auth/register", json={"email": "reuser@hubive.test", "password": "StrongPassword123!", "invite_code": state["valid_code"]})
                _assert(reuse.status_code == 403, f"used invite reuse must return 403, got {reuse.status_code}")
                # Admin cannot revoke an already-used invite
                rev_used = client.delete(f"/api/admin/invites/{state['valid_id']}", headers=admin_hdrs)
                _assert(rev_used.status_code == 409, f"expected 409 revoking used invite, got {rev_used.status_code}")

            run_test("8. Valid invite permits registration & cannot be reused (403)", t8_valid_then_reuse)

            # 9. Concurrent requests cannot reuse a single invitation
            def t9_concurrent_reuse():
                r = client.post("/api/admin/invites", json={"expires_in_hours": 24, "note": "race test"}, headers=admin_hdrs)
                race_code = r.json()["invite_code"]

                def _attempt(idx: int) -> int:
                    with TestClient(app) as c:
                        res = c.post(
                            "/api/auth/register",
                            json={"email": f"race_{idx}@hubive.test", "password": "StrongPassword123!", "invite_code": race_code},
                        )
                        return res.status_code

                with ThreadPoolExecutor(max_workers=5) as ex:
                    statuses = list(ex.map(_attempt, range(5)))
                created = statuses.count(201)
                _assert(created == 1, f"race condition! expected exactly 1 created user, got {created} (statuses={statuses})")

            run_test("9. Concurrent requests cannot reuse one invitation atomically", t9_concurrent_reuse)

            # 10. Existing user login, refresh rotation & logout still work cleanly
            def t10_existing_user_login():
                lr = client.post("/api/auth/login", json={"email": "existing@hubive.test", "password": "ExistingPass123!"})
                _assert(lr.status_code == 200 and "access_token" in lr.json(), f"existing login failed: {lr.text}")
                me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {lr.json()['access_token']}"})
                _assert(me.status_code == 200, "existing user /me failed")
                rf = client.post("/api/auth/refresh", json={"refresh_token": lr.json()["refresh_token"]})
                _assert(rf.status_code == 200 and rf.json()["refresh_token"] != lr.json()["refresh_token"], "refresh rotation failed")
                lo = client.post("/api/auth/logout", json={"refresh_token": rf.json()["refresh_token"]})
                _assert(lo.status_code == 200, "logout failed")

            run_test("10. Existing user login, /me, refresh rotation & logout intact", t10_existing_user_login)

            # 11. Existing admin access remains functional
            def t11_admin_access():
                ov = client.get("/api/admin/overview", headers=admin_hdrs)
                _assert(ov.status_code == 200, f"admin overview failed: {ov.status_code}")

            run_test("11. Existing admin access remains functional", t11_admin_access)

            # 12. SQLite integrity, FK check & migrations [1,2,3,4,5]
            def t12_db_integrity():
                conn = sqlite3.connect(f"file:{_DB_PATH.as_posix()}?mode=ro", uri=True)
                try:
                    integ = conn.execute("PRAGMA integrity_check;").fetchall()
                    fk = conn.execute("PRAGMA foreign_key_check;").fetchall()
                    migs = [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
                    _assert(integ == [("ok",)] and fk == [], f"integrity/FK failed: {integ} {fk}")
                    _assert(migs == [1, 2, 3, 4, 5], f"unexpected migrations: {migs}")
                finally:
                    conn.close()

            run_test("12. SQLite integrity ok, FK violations 0, migrations [1,2,3,4,5]", t12_db_integrity)
    finally:
        eng.dispose()
        shutil.rmtree(_TMP_DIR, ignore_errors=True)

    print(f"\nPhase 16.2 tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
