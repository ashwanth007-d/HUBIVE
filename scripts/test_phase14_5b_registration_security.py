"""Phase 14.5B tests: Persistent SQLite Registration Abuse Protection.

Uses strictly isolated temporary SQLite databases. Never modifies real
hubive_local.db, existing users, credits, videos, or live external services.
"""

from __future__ import annotations

import io
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="hubive_p14_5b_"))
_DB_PATH = _TMP_DIR / "test_reg_sec.db"

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["JWT_SECRET"] = "phase14-5b-test-jwt-secret-key-at-least-32-chars"
os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
os.environ["EMBEDDED_WORKER"] = "false"
os.environ["STORAGE_BACKEND"] = "local"
os.environ["HUBIVE_OUTPUT_DIR"] = str(_TMP_DIR / "out")
os.environ["REGISTRATION_MODE"] = "open"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.auth import check_and_record_registration_attempt  # noqa: E402
from backend.config import load_settings  # noqa: E402
from backend.job_queue import get_trial_credit_balance  # noqa: E402
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import CreditLedger, RegistrationAttempt  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _make_db(path: Path):
    eng = create_engine(
        f"sqlite:///{path.as_posix()}",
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
    fac = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    return eng, fac


def main() -> None:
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

    eng, fac = _make_db(_DB_PATH)
    app = create_local_app(session_factory=fac, start_embedded_worker=False)

    try:
        with TestClient(app) as client:
            state: dict = {}

            # 1. Normal registration succeeds & credits unaffected (3 remaining)
            def test_normal_register():
                buf = io.StringIO()
                pw = "SuperSecret!Pass123"
                with redirect_stdout(buf):
                    r = client.post("/api/auth/register", json={"email": "u1@hubive.test", "password": pw})
                _assert(r.status_code == 201, f"expected 201, got {r.status_code} {r.text}")
                _assert(pw not in buf.getvalue(), "password leaked to stdout!")
                state["u1"] = r.json()
                with fac() as db:
                    bal = get_trial_credit_balance(db, r.json()["user"]["id"])
                    _assert(bal["remaining"] == 3 and bal["used"] == 0, f"unexpected credit balance: {bal}")
                    # Verify raw IP is NOT stored in registration_attempts
                    row = db.scalar(select(RegistrationAttempt).limit(1))
                    _assert(row is not None and len(row.client_hash) == 64 and "testclient" not in row.client_hash, "raw client IP leaked into DB!")

            run_test("1. Normal registration succeeds, credits intact, no raw IP/password stored", test_normal_register)

            # 2. Existing user login, JWT /me, refresh rotation, and logout still work
            def test_existing_auth_intact():
                rl = client.post("/api/auth/login", json={"email": "u1@hubive.test", "password": "SuperSecret!Pass123"})
                _assert(rl.status_code == 200, f"login failed: {rl.status_code}")
                tok = rl.json()["access_token"]
                rm = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})
                _assert(rm.status_code == 200, f"/me failed: {rm.status_code}")
                rr = client.post("/api/auth/refresh", json={"refresh_token": rl.json()["refresh_token"]})
                _assert(rr.status_code == 200, f"refresh failed: {rr.status_code}")
                lo = client.post("/api/auth/logout", json={"refresh_token": rr.json()["refresh_token"]})
                _assert(lo.status_code == 200, f"logout failed: {lo.status_code}")

            run_test("2. Existing login, JWT /me, refresh rotation, and logout remain intact", test_existing_auth_intact)

            # 3. Duplicate email registration returns 409 safely & credits untouched
            def test_duplicate_email():
                rd = client.post("/api/auth/register", json={"email": "u1@hubive.test", "password": "AnotherPassword!1"})
                _assert(rd.status_code == 409, f"expected 409 duplicate, got {rd.status_code}")
                with fac() as db:
                    rows = db.scalars(select(CreditLedger).where(CreditLedger.user_id == state["u1"]["user"]["id"])).all()
                    _assert(len(rows) == 0, "duplicate register must not touch credit ledger")

            run_test("3. Duplicate email registration rejected (409) without affecting credits", test_duplicate_email)

            # 4. Repeated registration attempts hit HTTP 429 with Retry-After header
            def test_rate_limit_triggers_429():
                # Attempts used so far in default limit=5: u1 (1), duplicate u1 (2) -> 3 more allowed
                for i in (2, 3, 4):
                    ri = client.post("/api/auth/register", json={"email": f"u{i}@hubive.test", "password": "StrongPassword!123"})
                    _assert(ri.status_code == 201, f"attempt u{i} expected 201, got {ri.status_code} {ri.text}")
                # 6th attempt MUST be 429 with Retry-After header
                blocked = client.post("/api/auth/register", json={"email": "u5@hubive.test", "password": "StrongPassword!123"})
                _assert(blocked.status_code == 429, f"expected 429 on 6th attempt, got {blocked.status_code}")
                retry_after = blocked.headers.get("Retry-After")
                _assert(retry_after is not None and int(retry_after) >= 1, f"missing/invalid Retry-After header: {retry_after}")

            run_test("4. Repeated registration triggers HTTP 429 with valid Retry-After", test_rate_limit_triggers_429)

            # 5. Spoofed X-Forwarded-For does NOT bypass rate limit when TRUST_PROXY_HEADERS=False
            def test_spoofed_xff_blocked():
                spoof = client.post(
                    "/api/auth/register",
                    json={"email": "spoof@hubive.test", "password": "StrongPassword!123"},
                    headers={"X-Forwarded-For": "203.0.113.99"},
                )
                _assert(spoof.status_code == 429, f"spoofed X-Forwarded-For bypassed limit! status={spoof.status_code}")

            run_test("5. Spoofed X-Forwarded-For rejected when TRUST_PROXY_HEADERS=False", test_spoofed_xff_blocked)

            # 6. Rate limit persists across app restart (new FastAPI instance sharing same SQLite DB)
            def test_persistence_across_restart():
                app2 = create_local_app(session_factory=fac, start_embedded_worker=False)
                with TestClient(app2) as c2:
                    r = c2.post("/api/auth/register", json={"email": "after_restart@hubive.test", "password": "StrongPassword!123"})
                    _assert(r.status_code == 429, f"rate limit did not persist across restart! got {r.status_code}")

            run_test("6. Rate limit persists in SQLite across application restarts", test_persistence_across_restart)

            # 7. Rate limit resets cleanly after configured window expires
            def test_window_reset():
                db_file = _TMP_DIR / "test_window.db"
                w_eng, w_fac = _make_db(db_file)
                try:
                    with w_fac() as db:
                        ok1, _ = check_and_record_registration_attempt(db, "10.0.0.1", max_attempts=2, window_seconds=1)
                        ok2, _ = check_and_record_registration_attempt(db, "10.0.0.1", max_attempts=2, window_seconds=1)
                        ok3, ra3 = check_and_record_registration_attempt(db, "10.0.0.1", max_attempts=2, window_seconds=1)
                        _assert(ok1 and ok2 and (not ok3) and ra3 >= 1, f"expected allow,allow,block: {(ok1, ok2, ok3, ra3)}")
                        # Different client identity is independently allowed
                        ok_other, _ = check_and_record_registration_attempt(db, "10.0.0.2", max_attempts=2, window_seconds=1)
                        _assert(ok_other, "different client IP should be allowed")
                    time.sleep(1.15)
                    with w_fac() as db:
                        ok_after, _ = check_and_record_registration_attempt(db, "10.0.0.1", max_attempts=2, window_seconds=1)
                        _assert(ok_after, "rate limit should reset after window expiry")
                finally:
                    w_eng.dispose()

            run_test("7. Window reset & distinct client identity isolation work accurately", test_window_reset)

            # 8. Concurrent attempts cannot bypass SQLite BEGIN IMMEDIATE limit
            def test_concurrent_enforcement():
                db_file = _TMP_DIR / "test_conc.db"
                c_eng, c_fac = _make_db(db_file)
                try:
                    def _worker(_idx: int) -> bool:
                        with c_fac() as db:
                            allowed, _ = check_and_record_registration_attempt(
                                db, "198.51.100.7", max_attempts=3, window_seconds=60
                            )
                            return allowed

                    with ThreadPoolExecutor(max_workers=10) as ex:
                        results = list(ex.map(_worker, range(10)))
                    allowed_count = sum(1 for r in results if r)
                    _assert(allowed_count == 3, f"expected EXACTLY 3 allowed out of 10 concurrent attempts, got {allowed_count}")
                finally:
                    c_eng.dispose()

            run_test("8. Concurrent registration attempts strictly enforce limit via BEGIN IMMEDIATE", test_concurrent_enforcement)

            # 9. Existing user token still works even after IP hits registration 429
            def test_token_valid_while_reg_limited():
                tok = state["u1"]["access_token"]
                rm = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})
                _assert(rm.status_code == 200, "existing user JWT should keep working when reg is rate limited")

            run_test("9. Existing JWT tokens remain valid even while registration is rate-limited", test_token_valid_while_reg_limited)

            # 10. Database integrity check passes & migrations [1, 2, 3, 4, 5] applied
            def test_db_integrity():
                conn = sqlite3.connect(str(_DB_PATH))
                try:
                    integ = conn.execute("PRAGMA integrity_check;").fetchall()
                    fks = conn.execute("PRAGMA foreign_key_check;").fetchall()
                    migs = conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()
                    _assert(integ == [("ok",)] and fks == [], f"DB integrity issue: {integ}, {fks}")
                    _assert([r[0] for r in migs] == [1, 2, 3, 4, 5], f"unexpected migrations: {migs}")
                finally:
                    conn.close()

            run_test("10. SQLite PRAGMA integrity_check, FK check, and migrations [1,2,3,4,5] pass", test_db_integrity)

            # 11. Configurable limits via env vars
            def test_env_configuration():
                with patch.dict(os.environ, {"REGISTER_RATE_LIMIT_MAX": "7", "REGISTER_RATE_LIMIT_WINDOW_SECONDS": "600", "TRUST_PROXY_HEADERS": "true"}):
                    cfg = load_settings()
                    _assert(cfg.register_rate_limit_max == 7 and cfg.register_rate_limit_window_seconds == 600 and cfg.trust_proxy_headers is True, f"env cfg mismatch: {cfg.safe_summary()}")

            run_test("11. Limits and TRUST_PROXY_HEADERS configurable via environment variables", test_env_configuration)

    finally:
        eng.dispose()
        shutil.rmtree(_TMP_DIR, ignore_errors=True)

    print(f"\nPhase 14.5B tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
