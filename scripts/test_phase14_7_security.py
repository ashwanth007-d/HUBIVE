"""Phase 14.7 tests: Production Security Middleware, Host Validation, HSTS, HTTPS & RBAC.

Uses isolated temporary SQLite databases and TestClient. NEVER touches live DB,
videos, backups, secrets, or external APIs.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.auth import create_access_token, hash_password  # noqa: E402
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import User, UserProfile  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _make_session_factory(db_path: Path):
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
        cur.close()

    run_migrations(eng)
    return eng, sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p14_7_"))
    eng, fac = _make_session_factory(tmp / "sec_test.db")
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
            u = User(
                email="sec_user@hubive.test",
                password_hash=hash_password("StrongPass123!"),
                is_admin=False,
            )
            u.profile = UserProfile(display_name="Sec User")
            db.add(u)
            db.commit()
            user_token, _ = create_access_token(u)

        # 1. Default localhost security headers (no HSTS, no HTTPS redirect)
        def t1_default_headers():
            app = create_local_app(
                session_factory=fac,
                start_embedded_worker=False,
                security_headers_enabled=True,
                hsts_enabled=False,
                https_redirect_enabled=False,
                trusted_hosts=[],
            )
            with TestClient(app) as client:
                r = client.get("/api/health")
                _assert(r.status_code == 200, f"expected 200, got {r.status_code}")
                _assert(r.headers.get("x-content-type-options") == "nosniff", "missing nosniff")
                _assert(r.headers.get("x-frame-options") == "DENY", "missing X-Frame-Options DENY")
                _assert(r.headers.get("referrer-policy") == "strict-origin-when-cross-origin", "missing Referrer-Policy")
                _assert("default-src 'none'" in (r.headers.get("content-security-policy") or ""), "missing CSP")
                _assert("strict-transport-security" not in {k.lower() for k in r.headers.keys()}, "HSTS must be off by default on localhost")

        run_test("1. Default security headers set safely without localhost HSTS/redirect", t1_default_headers)

        # 2. Production HSTS emitted when enabled
        def t2_hsts():
            app = create_local_app(
                session_factory=fac,
                start_embedded_worker=False,
                security_headers_enabled=True,
                hsts_enabled=True,
            )
            with TestClient(app) as client:
                r = client.get("/api/health")
                _assert(r.status_code == 200, f"expected 200, got {r.status_code}")
                hsts = r.headers.get("strict-transport-security", "")
                _assert("max-age=31536000" in hsts and "includeSubDomains" in hsts, f"bad HSTS: {hsts}")

        run_test("2. Strict-Transport-Security emitted when HSTS_ENABLED=true", t2_hsts)

        # 3. TrustedHostMiddleware allows explicit host, rejects unknown host, ignores '*'
        def t3_trusted_hosts():
            app = create_local_app(
                session_factory=fac,
                start_embedded_worker=False,
                trusted_hosts=["api.example.com", "*"],
            )
            with TestClient(app, base_url="http://api.example.com") as client:
                ok = client.get("/api/health")
                _assert(ok.status_code == 200, f"allowed host failed: {ok.status_code}")
                bad = client.get("/api/health", headers={"Host": "evil.example.net"})
                _assert(bad.status_code == 400, f"expected 400 for untrusted host, got {bad.status_code}")

        run_test("3. TrustedHostMiddleware enforces explicit hosts and ignores wildcard", t3_trusted_hosts)

        # 4. HTTPSRedirectMiddleware redirects HTTP -> HTTPS when enabled
        def t4_https_redirect():
            app = create_local_app(
                session_factory=fac,
                start_embedded_worker=False,
                https_redirect_enabled=True,
                trusted_hosts=["api.example.com"],
            )
            with TestClient(app, base_url="http://api.example.com", follow_redirects=False) as client:
                r = client.get("/api/health")
                _assert(r.status_code in (301, 307), f"expected redirect, got {r.status_code}")
                _assert((r.headers.get("location") or "").startswith("https://api.example.com/"), f"bad redirect: {r.headers.get('location')}")

        run_test("4. HTTPSRedirectMiddleware redirects HTTP to HTTPS when enabled", t4_https_redirect)

        # 5. CORS preserves localhost allowlist and rejects unknown origin
        def t5_cors():
            app = create_local_app(session_factory=fac, start_embedded_worker=False)
            with TestClient(app) as client:
                ok = client.get("/api/auth/providers", headers={"Origin": "http://localhost:5175"})
                _assert(ok.headers.get("access-control-allow-origin") == "http://localhost:5175", "localhost:5175 blocked")
                bad = client.get("/api/auth/providers", headers={"Origin": "https://evil.example.net"})
                _assert(bad.headers.get("access-control-allow-origin") is None, "unknown origin allowed!")

        run_test("5. CORS allows localhost:5175 and blocks unknown origin", t5_cors)

        # 6. Admin endpoints enforce 401/403 and unconfigured billing returns clean 503
        def t6_admin_and_billing():
            app = create_local_app(session_factory=fac, start_embedded_worker=False)
            with TestClient(app) as client:
                for path in ("/api/metrics", "/api/admin/overview", "/api/admin/users"):
                    r401 = client.get(path)
                    _assert(r401.status_code == 401, f"{path} expected 401, got {r401.status_code}")
                    r403 = client.get(path, headers={"Authorization": f"Bearer {user_token}"})
                    _assert(r403.status_code == 403, f"{path} expected 403, got {r403.status_code}")
                r_bill = client.post("/api/billing/checkout", headers={"Authorization": f"Bearer {user_token}"}, json={"plan_id": "1_month"})
                _assert(r_bill.status_code == 503, f"expected 503 for unconfigured billing, got {r_bill.status_code}")
                _assert("traceback" not in r_bill.text.lower() and "secret" not in r_bill.text.lower(), "sensitive text leaked")

        run_test("6. Admin RBAC enforces 401/403 and unconfigured billing returns clean 503", t6_admin_and_billing)

    finally:
        eng.dispose()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 14.7 tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
