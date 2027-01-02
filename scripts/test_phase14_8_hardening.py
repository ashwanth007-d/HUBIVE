"""Phase 14.8 tests: Docker hardening, billing safety, persistent login rate limiting, and admin config validation.

Strictly isolated using temporary SQLite DBs and TestClient. NEVER touches live DB,
videos, backups, secrets, or external APIs.
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.auth import hash_password, login_rate_limiter  # noqa: E402
from backend.config import parse_admin_emails  # noqa: E402
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import LoginAttempt, SchemaMigration, User, UserProfile  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _open_engine(db_path: Path):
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
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p14_8_"))
    db_path = tmp / "p14_8_test.db"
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
        # 1. Docker & .dockerignore / .gitignore configuration validation
        def t1_docker_config():
            dockerfile = (PROJECT_ROOT / "Dockerfile.render").read_text(encoding="utf-8")
            dockerignore = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
            gitignore = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")

            _assert("useradd" in dockerfile and "USER hubive" in dockerfile, "missing non-root hubive user")
            _assert("backend/ ./backend/" in dockerfile, "missing COPY backend/ ./backend/")
            _assert("HEALTHCHECK" in dockerfile and "/api/health" in dockerfile, "missing HEALTHCHECK")
            _assert("!audio_sample/*.mp3" in dockerignore, "missing !audio_sample/*.mp3 exception")
            for pattern in (".env.*", "*.db", "*.db-wal", "*.db-shm", "backups/", "video_backups/"):
                _assert(pattern in dockerignore, f"missing {pattern} in .dockerignore")
            _assert(".env.*" in gitignore and "!.env.example" in gitignore, "missing .env.* rule in .gitignore")
            _assert((PROJECT_ROOT / "audio_sample").is_dir(), "audio_sample dir missing")

        run_test("1. Docker hardening, .dockerignore, and .gitignore validation", t1_docker_config)

        # 2. Admin email parsing & safety validation
        def t2_admin_config():
            _assert(parse_admin_emails("") == (), "empty ADMIN_EMAILS must grant zero access")
            _assert(parse_admin_emails("   ,  ") == (), "whitespace ADMIN_EMAILS must grant zero access")
            _assert(parse_admin_emails("Admin@Example.com, ops@example.com, admin@example.com") == ("admin@example.com", "ops@example.com"), "normalization/dedup failed")
            _assert(parse_admin_emails("not-an-email, bad@, valid@example.org, evil;drop") == ("valid@example.org",), "invalid emails must be rejected safely")

        run_test("2. Admin email validation rejects malformed entries & defaults empty", t2_admin_config)

        # 3. Billing unconfigured safety
        def t3_billing_safety():
            eng, fac = _open_engine(db_path)
            try:
                with fac() as db:
                    u = User(email="bill@hubive.test", password_hash=hash_password("StrongPass123!"), is_admin=False)
                    u.profile = UserProfile(display_name="Bill Tester")
                    db.add(u)
                    db.commit()
                app = create_local_app(session_factory=fac, start_embedded_worker=False)
                with TestClient(app) as client:
                    login_res = client.post("/api/auth/login", json={"email": "bill@hubive.test", "password": "StrongPass123!"})
                    _assert(login_res.status_code == 200, login_res.text)
                    token = login_res.json()["access_token"]
                    hdrs = {"Authorization": f"Bearer {token}"}
                    plans = client.get("/api/billing/plans", headers=hdrs)
                    _assert(plans.status_code == 200 and plans.json()["razorpay_configured"] is False, "razorpay_configured must be False")
                    for ep in ("/api/billing/checkout", "/api/billing/confirm", "/api/billing/request-plan"):
                        r = client.post(ep, headers=hdrs, json={"plan_id": "1_month"})
                        _assert(r.status_code == 503, f"{ep} expected 503, got {r.status_code}")
                billing_jsx = (PROJECT_ROOT / "frontend" / "src" / "pages" / "BillingPage.jsx").read_text(encoding="utf-8")
                _assert("Online payments are currently unavailable" in billing_jsx, "missing unavailable banner in BillingPage.jsx")
                _assert("Payments Unavailable" in billing_jsx, "missing disabled button label in BillingPage.jsx")
                _assert("if (paymentsAvailable) loadRazorpayScript()" in billing_jsx, "Razorpay script should not load when unconfigured")
            finally:
                eng.dispose()

        run_test("3. Billing unconfigured returns 503 & disables checkout UI", t3_billing_safety)

        # 4. Persistent SQLite login rate limiting survives simulated backend restart
        def t4_persistent_login_rl():
            orig_max = login_rate_limiter._max_attempts
            login_rate_limiter._max_attempts = 3
            try:
                # Instance 1 records 3 failed login attempts
                eng1, fac1 = _open_engine(db_path)
                try:
                    with fac1() as db:
                        migs = db.scalars(select(SchemaMigration.version)).all()
                        _assert(migs == [1, 2, 3, 4, 5], f"expected migrations [1,2,3,4,5], got {migs}")
                    app1 = create_local_app(session_factory=fac1, start_embedded_worker=False)
                    with TestClient(app1) as c1:
                        for _ in range(3):
                            r = c1.post("/api/auth/login", json={"email": "bill@hubive.test", "password": "WrongPassword!"})
                            _assert(r.status_code == 401, f"expected 401, got {r.status_code}")
                        r4 = c1.post("/api/auth/login", json={"email": "bill@hubive.test", "password": "WrongPassword!"})
                        _assert(r4.status_code == 429 and "Retry-After" in r4.headers, f"expected 429+Retry-After, got {r4.status_code}")
                finally:
                    eng1.dispose()

                # Simulate complete backend restart: clear in-memory limiter & open fresh engine/app
                login_rate_limiter.clear()
                eng2, fac2 = _open_engine(db_path)
                try:
                    app2 = create_local_app(session_factory=fac2, start_embedded_worker=False)
                    with TestClient(app2) as c2:
                        still_limited = c2.post("/api/auth/login", json={"email": "bill@hubive.test", "password": "StrongPass123!"})
                        _assert(still_limited.status_code == 429, f"limit did not persist across restart! got {still_limited.status_code}")

                    # Confirm no raw password, email, or IP stored in login_attempts
                    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
                    try:
                        rows = conn.execute("SELECT key_hash FROM login_attempts").fetchall()
                        _assert(len(rows) == 3, f"expected 3 rows, got {len(rows)}")
                        for (kh,) in rows:
                            _assert(len(kh) == 64 and "bill" not in kh and "Wrong" not in kh and "testclient" not in kh, f"unsafe key_hash: {kh}")
                        integ = conn.execute("PRAGMA integrity_check").fetchall()
                        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
                        _assert(integ == [("ok",)] and fk == [], f"DB integrity/FK failed: {integ} {fk}")
                    finally:
                        conn.close()

                    # Simulate window expiry by clearing rows, verify normal login succeeds & resets cleanly
                    with fac2() as db:
                        db.query(LoginAttempt).delete()
                        db.commit()
                    with TestClient(app2) as c2:
                        ok = c2.post("/api/auth/login", json={"email": "bill@hubive.test", "password": "StrongPass123!"})
                        _assert(ok.status_code == 200, f"expected 200 after expiry, got {ok.status_code}")
                finally:
                    eng2.dispose()
            finally:
                login_rate_limiter._max_attempts = orig_max
                login_rate_limiter.clear()

        run_test("4. Persistent SQLite login rate limit survives simulated restart & hashes keys", t4_persistent_login_rl)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 14.8 tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
