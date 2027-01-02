"""Phase 16.2A tests: Email-bound admin bootstrap invitation & v005 compatibility.

Runs strictly against isolated temporary SQLite databases (including a read-only
clone of the live v004 DB for migration compatibility testing).
NEVER modifies live hubive_local.db, videos, backups, secrets, or running services.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="hubive_p16_2a_"))
_DB_PATH = _TMP_DIR / "test_bootstrap.db"
_ADMIN_EMAIL = "owner-admin@hubive.test"
_OTHER_EMAIL = "other-user@hubive.test"

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["JWT_SECRET"] = "phase16-2a-test-jwt-secret-at-least-32-chars"
os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
os.environ["EMBEDDED_WORKER"] = "false"
os.environ["STORAGE_BACKEND"] = "local"
os.environ["HUBIVE_OUTPUT_DIR"] = str(_TMP_DIR / "out")
os.environ["REGISTER_RATE_LIMIT_MAX"] = "100"
os.environ["REGISTER_RATE_LIMIT_WINDOW_SECONDS"] = "3600"
os.environ["ADMIN_EMAILS"] = _ADMIN_EMAIL
os.environ.pop("REGISTRATION_MODE", None)

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import backend.auth as auth_mod  # noqa: E402
import backend.auth_routes as auth_routes_mod  # noqa: E402
import backend.config as config_mod  # noqa: E402
from backend.auth import (  # noqa: E402
    create_registration_invite,
    hash_invite_email,
    hash_invite_token,
    hash_password,
    serialize_invite,
)
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import RegistrationInvite, User, UserProfile, utc_now  # noqa: E402
from scripts.bootstrap_admin_invite import issue_bootstrap_invite  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _make_factory(db_path: Path):
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_conn, _conn_record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA busy_timeout=30000;")
        cur.close()

    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


def main() -> int:
    passed = 0
    failed = 0

    def run_test(name: str, fn):
        nonlocal passed, failed
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1

    orig_auth_settings = auth_mod.settings
    orig_routes_settings = auth_routes_mod.settings
    patched_settings = replace(
        config_mod.settings,
        admin_emails=(_ADMIN_EMAIL,),
        registration_mode="invite_only",
        register_rate_limit_max=100,
        register_rate_limit_window_seconds=3600,
    )
    auth_mod.settings = patched_settings
    auth_routes_mod.settings = patched_settings

    # Pre-v005 DB for refusal test
    pre_db = _TMP_DIR / "pre_v005.db"
    pre_eng, pre_fac = _make_factory(pre_db)

    # Main test DB with migrations applied
    eng, fac = _make_factory(_DB_PATH)
    run_migrations(eng)

    # Seed one non-admin existing user
    with fac() as db:
        u = User(
            email="existing@hubive.test",
            password_hash=hash_password("ExistingPass123!"),
            auth_provider="local",
            is_active=True,
            is_admin=False,
            email_verified=True,
        )
        u.profile = UserProfile(display_name="Existing")
        db.add(u)
        db.commit()

    app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
    created_state: dict[str, str] = {}

    try:
        # 1. Refuses cleanly if v005 not yet applied (does not auto-migrate)
        def t1_refuses_without_v005():
            with pre_fac() as db:
                try:
                    issue_bootstrap_invite(
                        db,
                        admin_email=_ADMIN_EMAIL,
                        allowed_admin_emails=(_ADMIN_EMAIL,),
                    )
                    raise AssertionError("Expected RuntimeError when v005 missing")
                except RuntimeError as exc:
                    _assert("v005" in str(exc), f"unexpected error: {exc}")
            # Confirm table was NOT created
            conn = sqlite3.connect(pre_db)
            row = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='registration_invites'"
            ).fetchone()
            conn.close()
            _assert(row is None, "registration_invites must not be created automatically")

        # 2. Rejects empty ADMIN_EMAILS, wrong email, and invalid TTL
        def t2_validates_admin_and_ttl():
            with fac() as db:
                for label, kwargs in (
                    ("empty_admin_cfg", {"admin_email": _ADMIN_EMAIL, "allowed_admin_emails": ()}),
                    ("wrong_email", {"admin_email": _OTHER_EMAIL, "allowed_admin_emails": (_ADMIN_EMAIL,)}),
                    ("ttl_zero", {"admin_email": _ADMIN_EMAIL, "allowed_admin_emails": (_ADMIN_EMAIL,), "expires_in_hours": 0}),
                    ("ttl_too_high", {"admin_email": _ADMIN_EMAIL, "allowed_admin_emails": (_ADMIN_EMAIL,), "expires_in_hours": 73}),
                ):
                    try:
                        issue_bootstrap_invite(db, **kwargs)
                        raise AssertionError(f"{label} should have refused")
                    except RuntimeError as exc:
                        _assert(_ADMIN_EMAIL not in str(exc), "error message must not leak email")
                        _assert(_OTHER_EMAIL not in str(exc), "error message must not leak email")

        # 3. Dry-run performs checks without writing any invite
        def t3_dry_run_no_write():
            with fac() as db:
                raw, meta = issue_bootstrap_invite(
                    db,
                    admin_email=_ADMIN_EMAIL,
                    allowed_admin_emails=(_ADMIN_EMAIL,),
                    dry_run=True,
                )
                _assert(raw is None, "dry-run must not return a token")
                _assert(meta is not None and meta["eligible"] is True, f"unexpected meta: {meta}")
                count = len(db.scalars(select(RegistrationInvite)).all())
                _assert(count == 0, f"dry-run must not insert rows, found {count}")

        # 4. Concurrent calls mint strictly ONE invite; only hashes stored
        def t4_concurrent_single_mint():
            def worker(_i: int) -> tuple[bool, str | None]:
                with fac() as db:
                    try:
                        tok, _meta = issue_bootstrap_invite(
                            db,
                            admin_email=_ADMIN_EMAIL,
                            expires_in_hours=24,
                            allowed_admin_emails=(_ADMIN_EMAIL,),
                        )
                        return True, tok
                    except RuntimeError:
                        return False, None

            with ThreadPoolExecutor(max_workers=5) as ex:
                results = list(ex.map(worker, range(5)))

            successes = [tok for ok, tok in results if ok and tok]
            _assert(len(successes) == 1, f"expected exactly 1 minted invite, got {len(successes)}")
            raw_token = successes[0]
            created_state["token"] = raw_token

            with fac() as db:
                rows = db.scalars(select(RegistrationInvite)).all()
                _assert(len(rows) == 1, f"expected 1 DB row, got {len(rows)}")
                row = rows[0]
                _assert(row.token_hash == hash_invite_token(raw_token), "token_hash mismatch")
                _assert(row.token_hash != raw_token, "raw token must not be stored")
                _assert(row.allowed_email_hash == hash_invite_email(_ADMIN_EMAIL), "email hash mismatch")
                _assert(row.allowed_email_hash != _ADMIN_EMAIL, "raw email must not be stored")
                ser = serialize_invite(row)
                _assert(ser["email_restricted"] is True, "email_restricted must be True")
                _assert("token_hash" not in ser and "allowed_email_hash" not in ser, "hashes must not be serialized")
                _assert(raw_token not in str(ser) and _ADMIN_EMAIL not in str(ser), "PII/token leaked in serialize_invite")

        # 5. Refuses second bootstrap invite while active invite exists
        def t5_refuses_duplicate_while_active():
            with fac() as db:
                try:
                    issue_bootstrap_invite(
                        db,
                        admin_email=_ADMIN_EMAIL,
                        allowed_admin_emails=(_ADMIN_EMAIL,),
                    )
                    raise AssertionError("Expected refusal while active bootstrap invite exists")
                except RuntimeError:
                    pass

        # 6. Wrong email cannot redeem bootstrap invite; invite stays unused
        def t6_wrong_email_rejected_invite_preserved():
            with TestClient(app) as client:
                r = client.post(
                    "/api/auth/register",
                    json={
                        "email": _OTHER_EMAIL,
                        "password": "StrongPassword123!",
                        "invite_code": created_state["token"],
                    },
                )
                _assert(r.status_code == 403, f"expected 403 for wrong email, got {r.status_code}: {r.text}")
                # No bypass without invite either
                r2 = client.post(
                    "/api/auth/register",
                    json={"email": _ADMIN_EMAIL, "password": "StrongPassword123!"},
                )
                _assert(r2.status_code == 403, f"expected 403 without invite, got {r2.status_code}")

            with fac() as db:
                row = db.scalar(select(RegistrationInvite))
                _assert(row is not None and row.used_at is None, "invite must remain unused after wrong email")
                other = db.scalar(select(User).where(User.email == _OTHER_EMAIL))
                _assert(other is None, "wrong email account must not be created")

        # 7. Configured admin email redeems invite normally and gets admin privileges
        def t7_admin_registers_and_invite_consumed():
            with TestClient(app) as client:
                r = client.post(
                    "/api/auth/register",
                    json={
                        "email": _ADMIN_EMAIL.upper(),
                        "password": "StrongAdminPassword123!",
                        "invite_code": created_state["token"],
                    },
                )
                _assert(r.status_code == 201, f"expected 201, got {r.status_code}: {r.text}")
                data = r.json()
                _assert(data["user"]["is_admin"] is True, "configured admin email must receive is_admin=True")
                # Invite cannot be reused
                r_reuse = client.post(
                    "/api/auth/register",
                    json={
                        "email": "second@hubive.test",
                        "password": "StrongPassword123!",
                        "invite_code": created_state["token"],
                    },
                )
                _assert(r_reuse.status_code == 403, f"reuse expected 403, got {r_reuse.status_code}")
                # Existing non-admin user still logs in and stays non-admin
                r_login = client.post(
                    "/api/auth/login",
                    json={"email": "existing@hubive.test", "password": "ExistingPass123!"},
                )
                _assert(r_login.status_code == 200, f"existing user login failed: {r_login.status_code}")
                _assert(r_login.json()["user"]["is_admin"] is False, "existing user must remain non-admin")

        # 8. Refuses new bootstrap invite once admin account exists
        def t8_refuses_after_admin_exists():
            with fac() as db:
                try:
                    issue_bootstrap_invite(
                        db,
                        admin_email=_ADMIN_EMAIL,
                        allowed_admin_emails=(_ADMIN_EMAIL,),
                    )
                    raise AssertionError("Expected refusal once admin account already exists")
                except RuntimeError:
                    pass

        # 9. Expired/revoked bootstrap invite allows replacement; normal invite stays unrestricted
        def t9_replacement_and_normal_invite():
            rep_db = _TMP_DIR / "replacement.db"
            rep_eng, rep_fac = _make_factory(rep_db)
            run_migrations(rep_eng)
            try:
                with rep_fac() as db:
                    tok1, meta1 = issue_bootstrap_invite(
                        db,
                        admin_email=_ADMIN_EMAIL,
                        allowed_admin_emails=(_ADMIN_EMAIL,),
                    )
                    row1 = db.get(RegistrationInvite, meta1["invite_id"])
                    row1.expires_at = utc_now() - timedelta(minutes=5)
                    db.commit()
                    tok2, meta2 = issue_bootstrap_invite(
                        db,
                        admin_email=_ADMIN_EMAIL,
                        allowed_admin_emails=(_ADMIN_EMAIL,),
                    )
                    _assert(tok2 and tok2 != tok1, "expected fresh replacement token after expiration")
                    row2 = db.get(RegistrationInvite, meta2["invite_id"])
                    row2.revoked_at = utc_now()
                    db.commit()
                    tok3, _meta3 = issue_bootstrap_invite(
                        db,
                        admin_email=_ADMIN_EMAIL,
                        allowed_admin_emails=(_ADMIN_EMAIL,),
                    )
                    _assert(tok3 and tok3 != tok2, "expected fresh replacement token after revocation")
                    # Normal invite (allowed_email=None) works for any email
                    norm_tok, norm_row = create_registration_invite(
                        db,
                        created_by_user_id=None,
                        expires_in_hours=24,
                        note="normal",
                    )
                    _assert(norm_row.allowed_email_hash is None, "normal invite should be unrestricted")
                    _assert(serialize_invite(norm_row)["email_restricted"] is False, "email_restricted should be False")
                rep_app = create_local_app(session_factory=rep_fac, start_embedded_worker=False, api_docs_enabled=False)
                with TestClient(rep_app) as client:
                    r = client.post(
                        "/api/auth/register",
                        json={"email": "guest@hubive.test", "password": "StrongGuestPassword123!", "invite_code": norm_tok},
                    )
                    _assert(r.status_code == 201, f"normal invite failed: {r.status_code}")
                    _assert(r.json()["user"]["is_admin"] is False, "guest must not receive admin")
            finally:
                rep_eng.dispose()

        # 10. Live v004 DB clone migration compatibility (read-only source!)
        def t10_live_v004_clone_migration_compat():
            live_db = PROJECT_ROOT / "hubive_local.db"
            _assert(live_db.exists(), "hubive_local.db not found")
            clone_db = _TMP_DIR / "live_clone.db"
            src = sqlite3.connect(f"file:{live_db.as_posix()}?mode=ro", uri=True)
            dst = sqlite3.connect(clone_db)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()

            clone_eng, clone_fac = _make_factory(clone_db)
            try:
                applied = run_migrations(clone_eng)
                _assert(applied == [5], f"expected only [5] applied on v004 clone, got {applied}")
                applied_again = run_migrations(clone_eng)
                _assert(applied_again == [], f"re-running migrations should apply [], got {applied_again}")

                conn = sqlite3.connect(clone_db)
                try:
                    integ = conn.execute("PRAGMA integrity_check;").fetchall()
                    fks = conn.execute("PRAGMA foreign_key_check;").fetchall()
                    cols = [r[1] for r in conn.execute("PRAGMA table_info(registration_invites);").fetchall()]
                    users = conn.execute("SELECT is_admin FROM users;").fetchall()
                finally:
                    conn.close()

                _assert(integ == [("ok",)], f"integrity check failed: {integ}")
                _assert(fks == [], f"foreign key violations: {fks}")
                _assert("allowed_email_hash" in cols and "token_hash" in cols, f"missing expected columns: {cols}")
                _assert(len(users) == 2 and all(u[0] == 0 for u in users), "existing 2 users must stay untouched and non-admin")

                # Verify real configured ADMIN_EMAILS dry-run eligibility on the clone (no invite printed or created)
                with clone_fac() as db:
                    real_admin = orig_auth_settings.admin_emails[0]
                    raw, meta = issue_bootstrap_invite(
                        db,
                        admin_email=real_admin,
                        allowed_admin_emails=orig_auth_settings.admin_emails,
                        dry_run=True,
                    )
                    _assert(raw is None and meta["eligible"] is True, "real admin dry-run should be eligible on migrated clone")
            finally:
                clone_eng.dispose()

        run_test("1. Refuses without v005 (does not auto-migrate)", t1_refuses_without_v005)
        run_test("2. Validates ADMIN_EMAILS and TTL without leaking email", t2_validates_admin_and_ttl)
        run_test("3. Dry-run succeeds with zero DB writes", t3_dry_run_no_write)
        run_test("4. Concurrent bootstrap mints strictly 1 invite (hashes only)", t4_concurrent_single_mint)
        run_test("5. Refuses duplicate bootstrap invite while active exists", t5_refuses_duplicate_while_active)
        run_test("6. Wrong email rejected (403) & invite stays unused; no bypass", t6_wrong_email_rejected_invite_preserved)
        run_test("7. Admin email redeems once (is_admin=True); existing user stays non-admin", t7_admin_registers_and_invite_consumed)
        run_test("8. Refuses new bootstrap invite once admin account exists", t8_refuses_after_admin_exists)
        run_test("9. Expired/revoked replacement & normal unrestricted invite", t9_replacement_and_normal_invite)
        run_test("10. Live v004 DB clone upgrades cleanly with v005 & dry-run passes", t10_live_v004_clone_migration_compat)
    finally:
        auth_mod.settings = orig_auth_settings
        auth_routes_mod.settings = orig_routes_settings
        pre_eng.dispose()
        eng.dispose()
        shutil.rmtree(_TMP_DIR, ignore_errors=True)

    print(f"Phase 16.2A tests: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
