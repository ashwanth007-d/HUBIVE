#!/usr/bin/env python3
import json
import os
import time
from typing import Any, Tuple

import requests

BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8001").rstrip("/")
USER_TOKEN = os.getenv("API_USER_TOKEN", "")
ADMIN_TOKEN = os.getenv("API_ADMIN_TOKEN", "")
TEST_EMAIL = os.getenv("API_TEST_EMAIL", "")
TEST_PASSWORD = os.getenv("API_TEST_PASSWORD", "")
TEST_OTP = os.getenv("API_TEST_OTP", "")
TEST_NICHE = os.getenv("API_TEST_NICHE", "money")
TEST_TEMPLATE = os.getenv("API_TEST_TEMPLATE", "API smoke test")
TEST_JOB_ID = os.getenv("API_TEST_JOB_ID", "")
YOUTUBE_JOB_ID = os.getenv("API_YOUTUBE_JOB_ID", "")
YOUTUBE_TEST_UPLOAD = os.getenv("API_YOUTUBE_TEST_UPLOAD", "0") == "1"
SAFE_MODE = os.getenv("API_SAFE_MODE", "1") == "1"
SKIP_GENERATION = os.getenv("API_SKIP_GENERATION", "0") == "1"
TIMEOUT = int(os.getenv("API_TIMEOUT_SECONDS", "20"))


def _truncate(text: str, limit: int = 1200) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "... (truncated)"


def _pretty(payload: Any) -> str:
    try:
        return json.dumps(payload, indent=2, ensure_ascii=True)
    except Exception:
        return str(payload)


def _request(method: str, path: str, headers: dict | None = None, **kwargs) -> Tuple[requests.Response | None, Any]:
    url = f"{BASE_URL}{path}"
    print(f"\n[Request] {method} {url}")
    if headers and headers.get("Authorization"):
        print("[Request] auth=present")
    if "json" in kwargs:
        print(f"[Request] payload={_truncate(_pretty(kwargs['json']))}")
    start = time.time()
    try:
        res = requests.request(method, url, headers=headers, timeout=TIMEOUT, **kwargs)
    except Exception as exc:
        print(f"[Error] request failed: {exc}")
        return None, None

    elapsed = time.time() - start
    print(f"[Response] status={res.status_code} time={elapsed:.2f}s")
    try:
        payload = res.json()
    except Exception:
        payload = res.text
    print(f"[Response] body={_truncate(_pretty(payload))}")
    return res, payload


def _user_headers() -> dict:
    return {"Authorization": f"Bearer {USER_TOKEN}"} if USER_TOKEN else {}


def _admin_headers() -> dict:
    return {"Authorization": f"Bearer {ADMIN_TOKEN}"} if ADMIN_TOKEN else {}


def test_health() -> None:
    _request("GET", "/api/health")


def test_templates() -> None:
    _request("GET", f"/api/templates/{TEST_NICHE}")


def test_auth_send_otp() -> None:
    if not TEST_EMAIL or not TEST_PASSWORD:
        print("[Skip] auth/send-otp missing API_TEST_EMAIL or API_TEST_PASSWORD")
        return
    _request("POST", "/api/auth/send-otp", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})


def test_auth_verify_otp() -> None:
    if not TEST_EMAIL or not TEST_OTP:
        print("[Skip] auth/verify-otp missing API_TEST_EMAIL or API_TEST_OTP")
        return
    _request("POST", "/api/auth/verify-otp", json={"email": TEST_EMAIL, "otp": TEST_OTP})


def test_auth_signup() -> None:
    if not TEST_EMAIL or not TEST_PASSWORD:
        print("[Skip] auth/signup missing API_TEST_EMAIL or API_TEST_PASSWORD")
        return
    _request("POST", "/api/auth/signup", json={"email": TEST_EMAIL, "password": TEST_PASSWORD})


def test_free_trial_status() -> None:
    if not USER_TOKEN:
        print("[Skip] free-trial/status missing API_USER_TOKEN")
        return
    _request("GET", "/api/free-trial/status", headers=_user_headers())


def test_billing_plans() -> None:
    if not USER_TOKEN:
        print("[Skip] billing/plans missing API_USER_TOKEN")
        return
    _request("GET", "/api/billing/plans", headers=_user_headers())


def test_billing_request_plan() -> None:
    if not USER_TOKEN:
        print("[Skip] billing/request-plan missing API_USER_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] billing/request-plan blocked by API_SAFE_MODE=1")
        return
    _request("POST", "/api/billing/request-plan", headers=_user_headers(), json={"plan_id": "1_week"})


def test_billing_checkout() -> None:
    if not USER_TOKEN:
        print("[Skip] billing/checkout missing API_USER_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] billing/checkout blocked by API_SAFE_MODE=1")
        return
    _request("POST", "/api/billing/checkout", headers=_user_headers(), json={"plan_id": "1_week"})


def test_billing_confirm() -> None:
    if not USER_TOKEN:
        print("[Skip] billing/confirm missing API_USER_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] billing/confirm blocked by API_SAFE_MODE=1")
        return
    payload = {
        "plan_id": "1_week",
        "razorpay_order_id": "order_dummy",
        "razorpay_payment_id": "pay_dummy",
        "razorpay_signature": "sig_dummy",
    }
    _request("POST", "/api/billing/confirm", headers=_user_headers(), json=payload)


def test_generate_and_cancel() -> None:
    if not USER_TOKEN:
        print("[Skip] generate/cancel missing API_USER_TOKEN")
        return
    if SKIP_GENERATION:
        print("[Skip] generate blocked by API_SKIP_GENERATION=1")
        return
    if SAFE_MODE:
        print("[Skip] generate blocked by API_SAFE_MODE=1")
        return

    res, payload = _request(
        "POST",
        "/api/generate",
        headers=_user_headers(),
        json={"niche": TEST_NICHE, "template": TEST_TEMPLATE, "language": "en"},
    )
    job_id = payload.get("job_id") if isinstance(payload, dict) else None
    if not job_id:
        print("[Warn] generate did not return job_id; skipping status and cancel tests")
        return

    print(f"[Info] job_id={job_id}")
    _request("GET", f"/api/status/job/{job_id}", headers=_user_headers())

    cancel_res, _ = _request("POST", f"/api/cancel/job/{job_id}", headers=_user_headers(), json={})
    if cancel_res is None:
        return

    _request("GET", f"/api/status/job/{job_id}", headers=_user_headers())


def test_cancel_existing_job() -> None:
    if not USER_TOKEN or not TEST_JOB_ID:
        print("[Skip] cancel existing job missing API_USER_TOKEN or API_TEST_JOB_ID")
        return
    _request("POST", f"/api/cancel/job/{TEST_JOB_ID}", headers=_user_headers(), json={})


def test_status_niche() -> None:
    if not USER_TOKEN:
        print("[Skip] status/niche missing API_USER_TOKEN")
        return
    _request("GET", f"/api/status/{TEST_NICHE}", headers=_user_headers())


def test_usage_today() -> None:
    if not USER_TOKEN:
        print("[Skip] usage/today missing API_USER_TOKEN")
        return
    _request("GET", "/api/usage/today", headers=_user_headers())


def test_download_latest() -> None:
    if not USER_TOKEN:
        print("[Skip] download/niche missing API_USER_TOKEN")
        return
    _request("GET", f"/api/download/{TEST_NICHE}", headers=_user_headers(), allow_redirects=False)


def test_local_download() -> None:
    _request("GET", f"/api/local_download/{TEST_NICHE}/missing.mp4", allow_redirects=False)


def test_my_videos() -> None:
    if not USER_TOKEN:
        print("[Skip] my-videos missing API_USER_TOKEN")
        return
    _request("GET", "/api/my-videos", headers=_user_headers())


def test_metrics() -> None:
    _request("GET", "/api/metrics")


def test_youtube_connect_status() -> None:
    if not USER_TOKEN:
        print("[Skip] youtube/connect/status missing API_USER_TOKEN")
        return
    _request("GET", "/api/youtube/connect/status", headers=_user_headers())


def test_youtube_metadata() -> None:
    if not USER_TOKEN or not YOUTUBE_JOB_ID:
        print("[Skip] youtube/metadata missing API_USER_TOKEN or API_YOUTUBE_JOB_ID")
        return
    _request("POST", f"/api/youtube/metadata/{YOUTUBE_JOB_ID}", headers=_user_headers())


def test_youtube_status() -> None:
    if not USER_TOKEN or not YOUTUBE_JOB_ID:
        print("[Skip] youtube/status missing API_USER_TOKEN or API_YOUTUBE_JOB_ID")
        return
    _request("GET", f"/api/youtube/status/{YOUTUBE_JOB_ID}", headers=_user_headers())


def test_youtube_upload() -> None:
    if not USER_TOKEN or not YOUTUBE_JOB_ID:
        print("[Skip] youtube/upload missing API_USER_TOKEN or API_YOUTUBE_JOB_ID")
        return
    if not YOUTUBE_TEST_UPLOAD:
        print("[Skip] youtube/upload blocked by API_YOUTUBE_TEST_UPLOAD=0")
        return
    _request("POST", f"/api/youtube/upload/{YOUTUBE_JOB_ID}", headers=_user_headers())


def test_admin_overview() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/overview missing API_ADMIN_TOKEN")
        return
    _request("GET", "/api/admin/overview", headers=_admin_headers())


def test_admin_banned_ips() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/banned-ips missing API_ADMIN_TOKEN")
        return
    _request("GET", "/api/admin/banned-ips", headers=_admin_headers())


def test_admin_ban_ip() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/ban-ip missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/ban-ip blocked by API_SAFE_MODE=1")
        return
    _request("POST", "/api/admin/ban-ip", headers=_admin_headers(), json={"ip": "203.0.113.10", "reason": "test"})


def test_admin_unban_ip() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/unban-ip missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/unban-ip blocked by API_SAFE_MODE=1")
        return
    _request("DELETE", "/api/admin/ban-ip/203.0.113.10", headers=_admin_headers())


def test_admin_assign_plan() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/assign-plan missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/assign-plan blocked by API_SAFE_MODE=1")
        return
    payload = {"user_id": "user_dummy", "plan_id": "1_week", "extra_days": 7}
    _request("POST", "/api/admin/assign-plan", headers=_admin_headers(), json=payload)


def test_admin_add_admin() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/add-admin missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/add-admin blocked by API_SAFE_MODE=1")
        return
    _request("POST", "/api/admin/add-admin", headers=_admin_headers(), json={"email": "admin@example.com"})


def test_admin_remove_admin() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/remove-admin missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/remove-admin blocked by API_SAFE_MODE=1")
        return
    _request("DELETE", "/api/admin/remove-admin/user_dummy", headers=_admin_headers())


def test_admin_templates() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/templates missing API_ADMIN_TOKEN")
        return
    _request("GET", "/api/admin/templates", headers=_admin_headers())


def test_admin_templates_update() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/templates update missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/templates update blocked by API_SAFE_MODE=1")
        return
    payload = {"niche": "money", "templates": ["Admin test topic"]}
    _request("POST", "/api/admin/templates", headers=_admin_headers(), json=payload)


def test_admin_templates_delete() -> None:
    if not ADMIN_TOKEN:
        print("[Skip] admin/templates delete missing API_ADMIN_TOKEN")
        return
    if SAFE_MODE:
        print("[Skip] admin/templates delete blocked by API_SAFE_MODE=1")
        return
    _request("DELETE", "/api/admin/templates/money", headers=_admin_headers())


def main() -> None:
    print("=== API Endpoint Smoke Tests ===")
    print(f"BASE_URL={BASE_URL}")
    print(f"SAFE_MODE={'1' if SAFE_MODE else '0'} SKIP_GENERATION={'1' if SKIP_GENERATION else '0'}")

    test_health()
    test_templates()

    test_auth_send_otp()
    test_auth_verify_otp()
    test_auth_signup()

    test_free_trial_status()
    test_billing_plans()
    test_billing_request_plan()
    test_billing_checkout()
    test_billing_confirm()

    test_generate_and_cancel()
    test_cancel_existing_job()

    test_usage_today()
    test_status_niche()
    test_download_latest()
    test_local_download()
    test_my_videos()
    test_metrics()

    test_youtube_connect_status()
    test_youtube_metadata()
    test_youtube_status()
    test_youtube_upload()

    test_admin_overview()
    test_admin_banned_ips()
    test_admin_ban_ip()
    test_admin_unban_ip()
    test_admin_assign_plan()
    test_admin_add_admin()
    test_admin_remove_admin()
    test_admin_templates()
    test_admin_templates_update()
    test_admin_templates_delete()

    print("=== Done ===")


if __name__ == "__main__":
    main()
