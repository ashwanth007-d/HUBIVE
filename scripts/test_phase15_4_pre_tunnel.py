"""Phase 15.4 tests: Pre-tunnel API docs gating, Cloudflare client IP validation & rate-limit isolation.

All tests run strictly on isolated temporary SQLite databases and TestClient.
NEVER touches live DB, videos, backups, secrets, or external services.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

import backend.auth as auth_mod  # noqa: E402
import backend.auth_routes as auth_routes_mod  # noqa: E402
from backend.auth import (  # noqa: E402
    create_access_token,
    get_client_ip,
    hash_password,
    login_rate_limiter,
)
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import Job, User, UserProfile  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _fake_request(headers: dict[str, str], socket_host: str = "127.0.0.1"):
    lower_headers = {k.lower(): v for k, v in headers.items()}
    return SimpleNamespace(headers=lower_headers, client=SimpleNamespace(host=socket_host))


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
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p15_4_"))
    eng, fac = _make_factory(tmp / "p15_4.db")
    orig_settings = auth_mod.settings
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
            u1 = User(email="owner@hubive.test", password_hash=hash_password("StrongPass123!"), is_admin=False)
            u1.profile = UserProfile(display_name="Owner")
            u2 = User(email="other@hubive.test", password_hash=hash_password("StrongPass123!"), is_admin=False)
            u2.profile = UserProfile(display_name="Other")
            db.add_all([u1, u2])
            db.flush()
            j1 = Job(
                user_id=u1.id,
                niche="money",
                template="Test Job",
                language="en",
                script_language="English",
                status="done",
                progress=100,
                storage_backend="local",
                storage_path="money/sample_1234.mp4",
            )
            db.add(j1)
            db.commit()
            tok2, _ = create_access_token(u2)
            job1_id = j1.id

        # 1. API docs disabled -> 404
        def t1_docs_disabled():
            app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
            with TestClient(app) as client:
                for path in ("/docs", "/redoc", "/openapi.json"):
                    r = client.get(path)
                    _assert(r.status_code == 404, f"{path} expected 404 when disabled, got {r.status_code}")

        run_test("1. API docs disabled returns HTTP 404 (/docs, /redoc, /openapi.json)", t1_docs_disabled)

        # 2. API docs enabled -> 200
        def t2_docs_enabled():
            app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=True)
            with TestClient(app) as client:
                for path in ("/docs", "/redoc", "/openapi.json"):
                    r = client.get(path)
                    _assert(r.status_code == 200, f"{path} expected 200 when enabled, got {r.status_code}")

        run_test("2. API docs enabled returns HTTP 200 in local development", t2_docs_enabled)

        # 3. Trusted Cloudflare header -> validated client IP (IPv4 & IPv6)
        def t3_trusted_cf():
            auth_mod.settings = replace(orig_settings, trust_cloudflare_proxy=True, trust_proxy_headers=False)
            try:
                _assert(get_client_ip(_fake_request({"CF-Connecting-IP": "203.0.113.10"})) == "203.0.113.10", "IPv4 CF header failed")
                _assert(get_client_ip(_fake_request({"CF-Connecting-IP": "2001:0db8::1"})) == "2001:db8::1", "IPv6 CF normalization failed")
            finally:
                auth_mod.settings = orig_settings

        run_test("3. Trusted Cloudflare header returns validated IP", t3_trusted_cf)

        # 4. Untrusted Cloudflare header -> ignored
        def t4_untrusted_cf():
            auth_mod.settings = replace(orig_settings, trust_cloudflare_proxy=False, trust_proxy_headers=False)
            try:
                ip = get_client_ip(_fake_request({"CF-Connecting-IP": "203.0.113.99"}, socket_host="127.0.0.1"))
                _assert(ip == "127.0.0.1", f"expected socket IP 127.0.0.1, got {ip}")
            finally:
                auth_mod.settings = orig_settings

        run_test("4. Untrusted Cloudflare header is ignored", t4_untrusted_cf)

        # 5. Spoofed X-Forwarded-For -> cannot bypass rate limits
        def t5_spoofed_xff():
            orig_routes_settings = auth_routes_mod.settings
            auth_mod.settings = replace(orig_settings, trust_cloudflare_proxy=False, trust_proxy_headers=False)
            auth_routes_mod.settings = replace(orig_routes_settings, registration_mode="open")
            try:
                app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
                with TestClient(app) as client:
                    for i in range(5):
                        r = client.post(
                            "/api/auth/register",
                            json={"email": f"spoof_{i}@hubive.test", "password": "StrongPassword123!"},
                            headers={"X-Forwarded-For": f"198.51.100.{i + 1}", "CF-Connecting-IP": f"203.0.113.{i + 1}"},
                        )
                        _assert(r.status_code == 201, f"attempt {i} expected 201, got {r.status_code}")
                    r6 = client.post(
                        "/api/auth/register",
                        json={"email": "spoof_6@hubive.test", "password": "StrongPassword123!"},
                        headers={"X-Forwarded-For": "198.51.100.250", "CF-Connecting-IP": "203.0.113.250"},
                    )
                    _assert(r6.status_code == 429, f"spoofed headers bypassed registration limit! got {r6.status_code}")
            finally:
                auth_mod.settings = orig_settings
                auth_routes_mod.settings = orig_routes_settings

        run_test("5. Spoofed X-Forwarded-For & CF headers cannot bypass rate limits", t5_spoofed_xff)

        # 6. Invalid IP header -> safe fallback to socket address
        def t6_invalid_ip():
            auth_mod.settings = replace(orig_settings, trust_cloudflare_proxy=True, trust_proxy_headers=True)
            try:
                for bad_val in ("not-an-ip", "999.999.999.999", "203.0.113.1, 203.0.113.2", "  "):
                    got = get_client_ip(_fake_request({"CF-Connecting-IP": bad_val, "X-Forwarded-For": bad_val}, socket_host="127.0.0.1"))
                    _assert(got == "127.0.0.1", f"expected fallback 127.0.0.1 for {bad_val!r}, got {got}")
            finally:
                auth_mod.settings = orig_settings

        run_test("6. Invalid IP headers fall back safely to socket address", t6_invalid_ip)

        # 7. Separate real Cloudflare clients -> independent rate-limit buckets
        def t7_separate_clients():
            auth_mod.settings = replace(orig_settings, trust_cloudflare_proxy=True, trust_proxy_headers=False)
            orig_max = login_rate_limiter._max_attempts
            login_rate_limiter._max_attempts = 2
            try:
                app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
                with TestClient(app) as client:
                    # Exhaust login limit for client A
                    client.post("/api/auth/login", json={"email": "owner@hubive.test", "password": "BadPassword!1"}, headers={"CF-Connecting-IP": "198.51.100.10"})
                    client.post("/api/auth/login", json={"email": "owner@hubive.test", "password": "BadPassword!2"}, headers={"CF-Connecting-IP": "198.51.100.10"})
                    blocked_a = client.post("/api/auth/login", json={"email": "owner@hubive.test", "password": "StrongPass123!"}, headers={"CF-Connecting-IP": "198.51.100.10"})
                    _assert(blocked_a.status_code == 429, f"client A should be limited, got {blocked_a.status_code}")

                    # Client B (different real IP) must remain unaffected!
                    ok_b = client.post("/api/auth/login", json={"email": "owner@hubive.test", "password": "StrongPass123!"}, headers={"CF-Connecting-IP": "198.51.100.20"})
                    _assert(ok_b.status_code == 200, f"client B should succeed independently, got {ok_b.status_code}")
            finally:
                login_rate_limiter._max_attempts = orig_max
                auth_mod.settings = orig_settings

        run_test("7. Separate Cloudflare client IPs receive independent rate-limit buckets", t7_separate_clients)

        # 8. Local health endpoint -> 200 with security headers
        def t8_health():
            app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
            with TestClient(app) as client:
                r = client.get("/api/health")
                _assert(r.status_code == 200, f"expected 200, got {r.status_code}")
                _assert(r.headers.get("x-content-type-options") == "nosniff", "missing nosniff header")

        run_test("8. Existing local health endpoint returns HTTP 200", t8_health)

        # 9. Auth & ownership protections unchanged
        def t9_ownership():
            app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
            with TestClient(app) as client:
                _assert(client.get("/api/auth/me").status_code == 401, "me unauth must be 401")
                _assert(client.get(f"/api/status/job/{job1_id}").status_code == 401, "job status unauth must be 401")
                _assert(client.get(f"/api/status/job/{job1_id}", headers={"Authorization": f"Bearer {tok2}"}).status_code == 404, "other user job status must be 404")

        run_test("9. Authentication and ownership protections unchanged", t9_ownership)

        # 10. Video download authorization unchanged
        def t10_download_auth():
            app = create_local_app(session_factory=fac, start_embedded_worker=False, api_docs_enabled=False)
            with TestClient(app) as client:
                _assert(client.get("/api/local_download/money/sample_1234.mp4").status_code == 401, "download unauth must be 401")
                _assert(client.get("/api/local_download/money/sample_1234.mp4", headers={"Authorization": f"Bearer {tok2}"}).status_code == 403, "other user download must be 403")
                _assert(client.get(f"/api/video/{job1_id}", headers={"Authorization": f"Bearer {tok2}"}).status_code == 403, "other user video url must be 403")

        run_test("10. Video download authorization unchanged", t10_download_auth)

    finally:
        auth_mod.settings = orig_settings
        eng.dispose()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 15.4 tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
