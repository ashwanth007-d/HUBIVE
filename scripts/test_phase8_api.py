"""Phase 8 API integration tests for HUBIVE local FastAPI + SQLite architecture.

Uses an isolated temporary SQLite database and temporary output directory.
Zero external network calls (no Redis, Supabase, OpenRouter, or S3 calls).
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Configure isolated test environment BEFORE importing backend modules
_TMP_DIR = tempfile.mkdtemp(prefix="hubive_phase8_")
_DB_PATH = Path(_TMP_DIR) / "test_phase8.db"
_OUT_DIR = Path(_TMP_DIR) / "output"
_OUT_DIR.mkdir(parents=True, exist_ok=True)

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["JWT_SECRET"] = "phase8-test-jwt-secret-key-at-least-32-chars-long"
os.environ["ADMIN_EMAILS"] = "rootadmin@hubive.test"
os.environ["HUBIVE_OUTPUT_DIR"] = str(_OUT_DIR)
os.environ["STORAGE_BACKEND"] = "local"
os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
os.environ["EMBEDDED_WORKER"] = "false"
os.environ["REGISTRATION_MODE"] = "open"

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.config import settings  # noqa: E402
from backend.local_app import create_local_app  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import Job, utc_now  # noqa: E402


def _make_test_env():
    engine = create_engine(
        f"sqlite:///{_DB_PATH.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.close()

    run_migrations(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    app = create_local_app(
        session_factory=factory,
        start_embedded_worker=False,
        cors_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    )
    return engine, factory, app


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def main() -> None:
    passed = 0
    failed = 0
    engine, factory, app = _make_test_env()

    def run_test(name: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1

    state: dict = {}

    with TestClient(app) as client:
        # 1. Health & templates & providers
        def test_health_and_public():
            r = client.get("/api/health")
            _assert(r.status_code == 200, f"health status={r.status_code}")
            body = r.json()
            _assert(body["status"] == "alive", f"health body={body}")
            _assert(body["mode"] == "local_sqlite", f"mode={body.get('mode')}")

            rp = client.get("/api/auth/providers")
            _assert(rp.status_code == 200 and rp.json()["local"] is True, f"providers={rp.text}")

            for niche in ("money", "healthy_foods", "creepy_story_telling", "custom", "general_shorts"):
                rt = client.get(f"/api/templates/{niche}")
                _assert(rt.status_code == 200 and len(rt.json().get("templates", [])) > 0, f"templates {niche}: {rt.text}")

        run_test("1. Health, auth providers & all 4+ niche templates", test_health_and_public)

        # 2. CORS preflight headers
        def test_cors():
            for origin in ("http://localhost:5173", "http://127.0.0.1:5173"):
                r = client.options(
                    "/api/health",
                    headers={
                        "Origin": origin,
                        "Access-Control-Request-Method": "GET",
                    },
                )
                _assert(r.status_code == 200, f"cors {origin} status={r.status_code}")
                _assert(
                    r.headers.get("access-control-allow-origin") == origin,
                    f"cors origin header={r.headers.get('access-control-allow-origin')}",
                )
            r_bad = client.options(
                "/api/health",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "GET",
                },
            )
            _assert(
                r_bad.headers.get("access-control-allow-origin") is None,
                "evil origin should not be allowed",
            )

        run_test("2. CORS allowed localhost origins & blocks unknown origin", test_cors)

        # 3. Auth lifecycle (register, duplicate, login, /me, refresh rotation, logout)
        def test_auth_flow():
            # Register regular user A
            r = client.post("/api/auth/register", json={"email": "usera@hubive.test", "password": "Password123!"})
            _assert(r.status_code == 201, f"register A={r.status_code} {r.text}")
            data_a = r.json()
            _assert(data_a["user"]["is_admin"] is False, "user A must not be admin")
            _assert("password_hash" not in data_a["user"], "password_hash leaked")
            state["user_a"] = data_a

            # Duplicate rejected
            rd = client.post("/api/auth/register", json={"email": "usera@hubive.test", "password": "Password123!"})
            _assert(rd.status_code == 409, f"duplicate status={rd.status_code}")

            # Client-supplied is_admin rejected
            re_ = client.post(
                "/api/auth/register",
                json={"email": "hack@hubive.test", "password": "Password123!", "is_admin": True},
            )
            _assert(re_.status_code == 422, f"extra is_admin status={re_.status_code}")

            # Register regular user B
            rb = client.post("/api/auth/register", json={"email": "userb@hubive.test", "password": "Password123!"})
            _assert(rb.status_code == 201, f"register B={rb.status_code}")
            state["user_b"] = rb.json()

            # Register root admin (email in ADMIN_EMAILS)
            ra = client.post("/api/auth/register", json={"email": "rootadmin@hubive.test", "password": "AdminPassword123!"})
            _assert(ra.status_code == 201, f"register admin={ra.status_code}")
            _assert(ra.json()["user"]["is_admin"] is True, "rootadmin should be admin")
            state["admin"] = ra.json()

            # /me works
            rm = client.get("/api/auth/me", headers={"Authorization": f"Bearer {data_a['access_token']}"})
            _assert(rm.status_code == 200 and rm.json()["user"]["email"] == "usera@hubive.test", f"me={rm.text}")

            # Refresh rotates token
            rr = client.post("/api/auth/refresh", json={"refresh_token": data_a["refresh_token"]})
            _assert(rr.status_code == 200, f"refresh={rr.status_code} {rr.text}")
            new_tokens = rr.json()
            _assert(new_tokens["refresh_token"] != data_a["refresh_token"], "refresh token not rotated")
            state["user_a"] = new_tokens

            # Logout revokes refresh token
            temp_login = client.post("/api/auth/login", json={"email": "usera@hubive.test", "password": "Password123!"})
            _assert(temp_login.status_code == 200, f"login={temp_login.status_code}")
            rtok = temp_login.json()["refresh_token"]
            lo = client.post("/api/auth/logout", json={"refresh_token": rtok})
            _assert(lo.status_code == 200, f"logout={lo.status_code}")
            reuse = client.post("/api/auth/refresh", json={"refresh_token": rtok})
            _assert(reuse.status_code == 401, f"revoked refresh reused={reuse.status_code}")

        run_test("3. Auth register/login/me/refresh/logout & privilege protection", test_auth_flow)

        def hdr(who: str) -> dict[str, str]:
            return {"Authorization": f"Bearer {state[who]['access_token']}"}

        # 4. Profile, billing plans, usage, free-trial
        def test_profile_and_billing():
            ru = client.get("/api/profile")
            _assert(ru.status_code == 401, "unauth profile should be 401")

            rp = client.get("/api/profile", headers=hdr("user_a"))
            _assert(rp.status_code == 200 and rp.json()["trial_status"]["trial_remaining"] == settings.free_trial_limit, f"profile={rp.text}")

            rup = client.put("/api/profile", json={"display_name": "Creator A"}, headers=hdr("user_a"))
            _assert(rup.status_code == 200 and rup.json()["display_name"] == "Creator A", f"update profile={rup.text}")

            rplans = client.get("/api/billing/plans", headers=hdr("user_a"))
            _assert(rplans.status_code == 200 and len(rplans.json()["plans"]) == 4, f"plans={rplans.text}")
            _assert(rplans.json()["razorpay_configured"] is False, "razorpay should report false locally")

            rc = client.post("/api/billing/checkout", json={"plan_id": "1_month"}, headers=hdr("user_a"))
            _assert(rc.status_code == 503, f"checkout unconfigured={rc.status_code}")

            rus = client.get("/api/usage/today", headers=hdr("user_a"))
            _assert(rus.status_code == 200 and rus.json()["used"] == 0, f"usage={rus.text}")

        run_test("4. Profile update, billing plans, Razorpay 503 & usage", test_profile_and_billing)

        # 5. Generate jobs (all 4 niches via admin + credit deduction/idempotency for user_a)
        def test_generate_and_cancel():
            # Unauth rejected
            ru = client.post("/api/generate", json={"niche": "money", "template": "Test"})
            _assert(ru.status_code == 401, "unauth generate should be 401")

            # Admin can enqueue all 4 niches cleanly
            for niche, custom_name in (
                ("money", None),
                ("healthy_foods", None),
                ("creepy_story_telling", None),
                ("custom", "General Shorts"),
            ):
                rg = client.post(
                    "/api/generate",
                    json={"niche": niche, "template": f"Topic {niche}", "language": "en", "custom_niche_name": custom_name},
                    headers=hdr("admin"),
                )
                _assert(rg.status_code == 200 and rg.json().get("job_id"), f"admin gen {niche}={rg.status_code} {rg.text}")

            # User A enqueues with idempotency key (deducts 1 trial credit)
            idem = f"idem-{uuid.uuid4().hex}"
            r1 = client.post(
                "/api/generate",
                json={"niche": "money", "template": "Idem Topic", "language": "en", "idempotency_key": idem},
                headers=hdr("user_a"),
            )
            _assert(r1.status_code == 200, f"gen user_a={r1.status_code} {r1.text}")
            job_id = r1.json()["job_id"]
            state["job_a"] = job_id

            r2 = client.post(
                "/api/generate",
                json={"niche": "money", "template": "Idem Topic", "language": "en", "idempotency_key": idem},
                headers=hdr("user_a"),
            )
            _assert(r2.status_code == 200 and r2.json()["job_id"] == job_id, "idempotency returned different job")

            ft_after = client.get("/api/free-trial/status", headers=hdr("user_a")).json()
            _assert(ft_after["trial_used"] == 1, f"expected trial_used=1, got {ft_after}")

            # Ownership on status
            _assert(client.get(f"/api/status/job/{job_id}").status_code == 401, "unauth status must be 401")
            _assert(client.get(f"/api/status/job/{job_id}", headers=hdr("user_a")).status_code == 200, "owner status must be 200")
            _assert(client.get(f"/api/status/job/{job_id}", headers=hdr("user_b")).status_code == 404, "other user status must be 404")
            _assert(client.get(f"/api/status/job/{job_id}", headers=hdr("admin")).status_code == 200, "admin status must be 200")

            # Other user cannot cancel
            _assert(client.post(f"/api/cancel/job/{job_id}", headers=hdr("user_b")).status_code == 403, "other user cancel must be 403")

            # Owner cancels -> refunds trial credit idempotently
            rc = client.post(f"/api/cancel/job/{job_id}", headers=hdr("user_a"))
            _assert(rc.status_code == 200 and rc.json()["status"] == "cancelled", f"cancel={rc.text}")
            ft_refund = client.get("/api/free-trial/status", headers=hdr("user_a")).json()
            _assert(ft_refund["trial_used"] == 0, f"expected refunded trial_used=0, got {ft_refund}")

        run_test("5. Generate (all 4 niches), idempotency, ownership & cancel refund", test_generate_and_cancel)

        # 6. Video preview, signed media streaming & path traversal protection
        def test_media_streaming_and_traversal():
            niche_dir = _OUT_DIR / "money"
            niche_dir.mkdir(parents=True, exist_ok=True)
            fake_name = "sample_video.mp4"
            fake_bytes = b"\x00\x00\x00\x18ftypmp42PHASE8_MEDIA_TEST"
            (niche_dir / fake_name).write_bytes(fake_bytes)

            done_job_id = str(uuid.uuid4())
            with factory() as db:
                db.add(
                    Job(
                        id=done_job_id,
                        user_id=state["user_a"]["user"]["id"],
                        niche="money",
                        template="Completed Test Video",
                        title="Completed Test Video",
                        language="en",
                        script_language="English",
                        status="done",
                        progress=100,
                        storage_backend="local",
                        storage_path=f"money/{fake_name}",
                        completed_at=utc_now(),
                    )
                )
                db.commit()

            # History lists video
            hist = client.get("/api/my-videos", headers=hdr("user_a"))
            _assert(hist.status_code == 200 and any(v["id"] == done_job_id for v in hist.json()["videos"]), f"history={hist.text}")

            # Other user cannot get video URL
            _assert(client.get(f"/api/video/{done_job_id}", headers=hdr("user_b")).status_code == 403, "other user video URL must be 403")

            # Owner gets signed media URL (no local disk path exposed)
            rv = client.get(f"/api/video/{done_job_id}", headers=hdr("user_a"))
            _assert(rv.status_code == 200, f"video url={rv.status_code} {rv.text}")
            signed_url = rv.json()["url"]
            _assert(str(_OUT_DIR) not in signed_url, "disk path leaked in signed URL")
            _assert("/api/media/" in signed_url and "token=" in signed_url, f"unexpected url={signed_url}")

            # Stream via signed URL (no Authorization header — mimics <video src> / fetch)
            path_q = signed_url.split("/api/media/", 1)[1]
            rm = client.get(f"/api/media/{path_q}")
            _assert(rm.status_code == 200 and rm.content == fake_bytes, f"media stream={rm.status_code}")

            # Invalid token rejected
            _assert(client.get(f"/api/media/{done_job_id}?token=invalid.token.value").status_code == 401, "invalid token must be 401")

            # Token for job A rejected on job B
            tok = path_q.split("token=", 1)[1].split("&", 1)[0]
            _assert(client.get(f"/api/media/{state['job_a']}?token={tok}").status_code == 403, "wrong-job token must be 403")

            # Direct local_download ownership + traversal checks
            dl_ok = client.get(f"/api/local_download/money/{fake_name}", headers=hdr("user_a"))
            _assert(dl_ok.status_code == 200 and dl_ok.content == fake_bytes, f"local_download ok={dl_ok.status_code}")
            _assert(client.get(f"/api/local_download/money/{fake_name}", headers=hdr("user_b")).status_code == 403, "other user local_download must be 403")
            # Encoded slash traversal is blocked at routing layer (404) or handler (400)
            trav_slash = client.get("/api/local_download/money/..%2F..%2Fsecret.mp4", headers=hdr("admin")).status_code
            _assert(trav_slash in (400, 404), f"encoded slash traversal must be 400/404, got {trav_slash}")
            _assert(client.get("/api/local_download/money/..secret.mp4", headers=hdr("admin")).status_code == 400, "double-dot traversal must be 400")
            _assert(client.get("/api/local_download/money/..%5Csecret.mp4", headers=hdr("admin")).status_code == 400, "backslash traversal must be 400")
            _assert(client.get("/api/local_download/..money/sample_video.mp4", headers=hdr("admin")).status_code == 400, "niche traversal must be 400")
            _assert(client.get("/api/local_download/money/evil.txt", headers=hdr("admin")).status_code == 400, "bad ext must be 400")

        run_test("6. Video history, signed media streaming & path traversal", test_media_streaming_and_traversal)

        # 7. Admin RBAC & management endpoints
        def test_admin_endpoints():
            # Unauth 401, non-admin 403
            for ep in ("/api/metrics", "/api/admin/overview", "/api/admin/users", "/api/admin/jobs"):
                _assert(client.get(ep).status_code == 401, f"unauth {ep} must be 401")
                _assert(client.get(ep, headers=hdr("user_a")).status_code == 403, f"non-admin {ep} must be 403")

            ov = client.get("/api/admin/overview", headers=hdr("admin"))
            _assert(ov.status_code == 200 and len(ov.json()["users"]) >= 3, f"overview={ov.status_code}")

            mt = client.get("/api/metrics", headers=hdr("admin"))
            _assert(mt.status_code == 200 and "queue_depth" in mt.json(), f"metrics={mt.text}")

            # Assign plan (matches AdminDashboard payload incl. duration_days + expected keys)
            ap = client.post(
                "/api/admin/assign-plan",
                json={"user_id": state["user_a"]["user"]["id"], "plan_id": "1_month", "duration_days": 14},
                headers=hdr("admin"),
            )
            _assert(ap.status_code == 200, f"assign-plan={ap.status_code} {ap.text}")
            ap_data = ap.json()
            _assert(ap_data["plan"] == "Monthly" and ap_data["user_email"] == "usera@hubive.test" and ap_data["expires_at"], f"ap_data={ap_data}")

            # Grant & revoke admin
            ub_id = state["user_b"]["user"]["id"]
            _assert(client.post("/api/admin/add-admin", json={"email": "userb@hubive.test"}, headers=hdr("admin")).status_code == 200, "add-admin failed")
            _assert(client.get("/api/admin/users", headers=hdr("user_b")).status_code == 200, "promoted user_b should access admin")
            _assert(client.delete(f"/api/admin/remove-admin/{ub_id}", headers=hdr("admin")).status_code == 200, "remove-admin failed")
            _assert(client.get("/api/admin/users", headers=hdr("user_b")).status_code == 403, "revoked user_b must lose admin")

            # Ban & unban IP
            _assert(client.post("/api/admin/ban-ip", json={"ip": "203.0.113.5", "reason": "abuse"}, headers=hdr("admin")).status_code == 200, "ban-ip failed")
            b_list = client.get("/api/admin/banned-ips", headers=hdr("admin")).json()["banned_ips"]
            _assert(any(b["ip"] == "203.0.113.5" for b in b_list), "banned ip missing")
            _assert(client.delete("/api/admin/ban-ip/203.0.113.5", headers=hdr("admin")).status_code == 200, "unban-ip failed")

            # Templates CRUD
            tc = client.post(
                "/api/admin/templates",
                json={"niche": "tech_news", "display_name": "Tech News", "segments": 5},
                headers=hdr("admin"),
            )
            _assert(tc.status_code == 201, f"create template={tc.status_code} {tc.text}")
            tl = client.get("/api/admin/templates", headers=hdr("admin"))
            _assert(tl.status_code == 200 and any(t["niche"] == "tech_news" for t in tl.json()), "template missing")
            _assert(client.delete("/api/admin/templates/tech_news", headers=hdr("admin")).status_code == 200, "delete template failed")

        run_test("7. Admin RBAC, assign-plan, promote/revoke, IP ban & templates CRUD", test_admin_endpoints)

        # 8. server.py mode gate imports local app without connecting to Redis/Supabase
        def test_server_mode_gate():
            import importlib
            os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
            srv = importlib.import_module("server")
            _assert(srv.redis_client is None, "server.py must not connect to Redis in sqlite mode")
            _assert(srv.app.title == "HUBIVE Local API", f"unexpected server.app={srv.app.title}")

        run_test("8. server.py sqlite mode gate skips Redis/Supabase/Mangum", test_server_mode_gate)

    engine.dispose()
    shutil.rmtree(_TMP_DIR, ignore_errors=True)
    print(f"\nPhase 8 API tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
