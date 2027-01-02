import os
import json
import asyncio
import boto3
import tempfile

# If running in AWS Lambda, fetch configuration from AWS Secrets Manager first
if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
    # Monkeypatch imageio_ffmpeg to use the system ffmpeg
    try:
        import imageio_ffmpeg
        imageio_ffmpeg.get_ffmpeg_exe = lambda: "/usr/bin/ffmpeg"
        print("✅ Monkeypatched imageio_ffmpeg to use /usr/bin/ffmpeg")
    except Exception as _me:
        print(f"⚠️ Failed to monkeypatch imageio_ffmpeg: {_me}")

    _secret_name = os.getenv("SETTINGS_SECRET_NAME", "vid-gen-backend-secret")
    _region_name = os.getenv("AWS_REGION", "ap-south-1")
    print(f"🕵️ Lambda environment detected. Loading config from Secrets Manager: {_secret_name} in {_region_name}...")
    try:
        _session = boto3.session.Session()
        _client = _session.client(
            service_name='secretsmanager',
            region_name=_region_name
        )
        _response = _client.get_secret_value(SecretId=_secret_name)
        if 'SecretString' in _response:
            _secrets = json.loads(_response['SecretString'])
            for _key, _value in _secrets.items():
                os.environ[_key] = str(_value)
            print(f"✅ Loaded {len(_secrets)} settings from Secrets Manager.")
        else:
            print("⚠️ Secrets Manager did not return SecretString.")
    except Exception as _e:
        print(f"❌ Failed to load settings from Secrets Manager: {_e}")

import random
import re
import hmac
import hashlib
import time
from datetime import datetime, timezone, timedelta
from typing import Any, Optional
import threading
import httpx
import requests
import redis
from fastapi import FastAPI, BackgroundTasks, Depends, HTTPException, Header, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, JSONResponse
from pydantic import BaseModel
from dotenv import load_dotenv
_ROOT_ENV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(_ROOT_ENV_PATH)
from concurrent.futures import ProcessPoolExecutor
from engines import ShortsProductionEngine, supabase, MoneyEngine, CreepyEngine, HealthEngine, call_groq

AWS_REGION = os.getenv("AWS_REGION", "ap-south-1").strip()
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "hubive-video-storage-2026").strip()

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

def get_s3_client():
    return boto3.client(
        "s3",
        region_name=AWS_REGION,
        endpoint_url=f"https://s3.{AWS_REGION}.amazonaws.com" if AWS_REGION != "us-east-1" else None,
        config=Config(signature_version="s3v4")
    )


def _s3_key_from_presigned_url(url: str, bucket: str) -> str | None:
    """Extract the S3 object key from a presigned URL (path-style or virtual-hosted)."""
    try:
        from urllib.parse import unquote, urlparse
        parsed = urlparse(url)
        path = unquote(parsed.path.lstrip('/'))
        # Path-style: s3.*.amazonaws.com/{bucket}/{key}
        if path.startswith(bucket + '/'):
            return path[len(bucket) + 1:] or None
        # Virtual-hosted: {bucket}.s3*.amazonaws.com/{key}
        if parsed.netloc.startswith(bucket + '.'):
            return path or None
        return None
    except Exception:
        return None

from redis_manager import get_redis_client

WORKER_HEARTBEAT_STALE_SECONDS = int(os.getenv("WORKER_HEARTBEAT_STALE_SECONDS", "900"))
WORKER_LAMBDA_NAME = os.getenv("WORKER_LAMBDA_NAME", "").strip()

_JOB_QUEUE_BACKEND = os.getenv(
    "JOB_QUEUE_BACKEND",
    "redis" if os.getenv("AWS_LAMBDA_FUNCTION_NAME") else "sqlite",
).strip().lower()
redis_client = get_redis_client() if _JOB_QUEUE_BACKEND == "redis" else None
if redis_client and hasattr(redis_client, "client") and redis_client.client:
    try:
        redis_client.config_set("maxmemory-policy", "volatile-lru")
    except Exception:
        pass

if _JOB_QUEUE_BACKEND == "redis" and not redis_client:
    print("⚠️  Redis disabled. Queue and caching features unavailable.")
MAX_QUEUE_SIZE = 50

def _invoke_worker_lambda(job_id: str) -> None:
    if not WORKER_LAMBDA_NAME:
        return
    try:
        lambda_client = boto3.client("lambda", region_name=os.getenv("AWS_REGION", "ap-south-1"))
        payload = {"source": "api", "job_id": job_id}
        response = lambda_client.invoke(
            FunctionName=WORKER_LAMBDA_NAME,
            InvocationType="Event",
            Payload=json.dumps(payload).encode("utf-8"),
        )
        status = int(response.get("StatusCode") or 0)
        if status < 200 or status >= 300:
            print(f"⚠️ Worker Lambda invoke returned StatusCode={status}")
    except Exception as e:
        print(f"⚠️ Worker Lambda invoke failed: {e}")

app = FastAPI()

@app.middleware("http")
async def ip_ban_middleware(request: Request, call_next):
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else "unknown"
    )
    if ip and ip != "unknown" and _is_ip_banned(ip):
        return JSONResponse(status_code=403, content={"detail": "Access denied."})
    return await call_next(request)

_admin_raw = os.getenv("ADMIN_EMAILS") or os.getenv("ADMIN_EMAIL") or ""
ADMIN_EMAILS = {e.strip().lower() for e in _admin_raw.split(",") if e.strip()}
FRONTEND_URL = os.getenv("FRONTEND_URL", "").rstrip("/")

_cors_origins = ["http://localhost:5173"]
if FRONTEND_URL:
    for _origin in FRONTEND_URL.split(","):
        _cleaned = _origin.strip().rstrip("/")
        if _cleaned and _cleaned != "*" and _cleaned not in _cors_origins:
            _cors_origins.append(_cleaned)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "").strip()
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip()
ADMIN_APPROVE_EMAIL = os.getenv("ADMIN_APPROVE_EMAIL", "").strip()
SMTP_EMAIL = os.getenv("SMTP_EMAIL", "").strip()
SMTP_APP_PASSWORD = os.getenv("SMTP_APP_PASSWORD", "").strip()
YOUTUBE_CLIENT_ID = os.getenv("YOUTUBE_CLIENT_ID", "").strip()
YOUTUBE_CLIENT_SECRET = os.getenv("YOUTUBE_CLIENT_SECRET", "").strip()
YOUTUBE_TOKEN_SECRET_PREFIX = os.getenv("YOUTUBE_TOKEN_SECRET_PREFIX", "").strip()
YOUTUBE_TOKEN_STORE = os.getenv("YOUTUBE_TOKEN_STORE", "").strip().lower()
YOUTUBE_DEFAULT_PRIVACY = os.getenv("YOUTUBE_DEFAULT_PRIVACY", "unlisted").strip().lower()

_razorpay_mode = "missing"
if RAZORPAY_KEY_ID:
    _razorpay_mode = "live" if RAZORPAY_KEY_ID.startswith("rzp_live") else "test"
    _key_hint = f"{RAZORPAY_KEY_ID[:8]}...{RAZORPAY_KEY_ID[-4:]}"
    print(f"Razorpay key loaded: mode={_razorpay_mode}, key={_key_hint}")
else:
    print("Razorpay key not set: mode=missing")

# In-memory IP ban store fallback when Redis is unavailable
# { ip: { reason, banned_by, banned_at } }
_banned_ips: dict[str, dict] = {}
# { user_id: ip }
_user_ips: dict[str, str] = {}

BANNED_IPS_KEY = "banned_ips"
BANNED_IP_META_PREFIX = "banned_ip_meta:"
USER_IP_PREFIX = "user_ip:"


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_ip_banned(ip: str) -> bool:
    if redis_client:
        try:
            return bool(redis_client.sismember(BANNED_IPS_KEY, ip))
        except Exception as e:
            print(f"⚠️ Redis connection error in _is_ip_banned: {e}")
    return ip in _banned_ips


def _ban_ip(ip: str, reason: str, banned_by: str):
    meta = {"reason": reason, "banned_by": banned_by, "banned_at": datetime.now(timezone.utc).isoformat()}
    if redis_client:
        redis_client.sadd(BANNED_IPS_KEY, ip)
        redis_client.set(f"{BANNED_IP_META_PREFIX}{ip}", json.dumps(meta))
    else:
        _banned_ips[ip] = meta


def _unban_ip(ip: str):
    if redis_client:
        redis_client.srem(BANNED_IPS_KEY, ip)
        redis_client.delete(f"{BANNED_IP_META_PREFIX}{ip}")
    else:
        _banned_ips.pop(ip, None)


def _get_all_banned_ips() -> list[dict]:
    if redis_client:
        ips = redis_client.smembers(BANNED_IPS_KEY)
        result = []
        for ip in ips:
            raw = redis_client.get(f"{BANNED_IP_META_PREFIX}{ip}")
            meta = json.loads(raw) if raw else {}
            result.append({"ip": ip, **meta})
        return result
    return [{"ip": ip, **meta} for ip, meta in _banned_ips.items()]


def _record_user_ip(user_id: str, ip: str):
    if ip == "unknown":
        return
    if redis_client:
        try:
            redis_client.setex(f"{USER_IP_PREFIX}{user_id}", 86400 * 30, ip)
        except Exception as e:
            print(f"⚠️ Failed to record user IP to Redis: {e}")
    else:
        _user_ips[str(user_id)] = ip


def _get_user_ip(user_id: str) -> str | None:
    if redis_client:
        try:
            return redis_client.get(f"{USER_IP_PREFIX}{user_id}")
        except Exception:
            return None
    return _user_ips.get(str(user_id))


async def _detect_currency(request: Request) -> str:
    """Return 'INR' for Indian IPs, 'USD' for all others. Cached in Redis 24h per IP."""
    ip = _get_client_ip(request)
    if not ip or ip in ("unknown", "127.0.0.1", "::1"):
        return "INR"

    cache_key = f"geo_country:{ip}"
    if redis_client:
        try:
            cached = redis_client.get(cache_key)
            if cached:
                return "INR" if cached == "IN" else "USD"
        except Exception:
            pass

    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                f"https://ipinfo.io/{ip}/json",
                headers={"Accept": "application/json"},
            )
            if resp.status_code == 200:
                country = resp.json().get("country", "")
                if redis_client:
                    try:
                        redis_client.setex(cache_key, 86400, country or "XX")
                    except Exception:
                        pass
                return "INR" if country == "IN" else "USD"
    except Exception:
        pass

    return "INR"


DAILY_VIDEO_LIMIT = 3
FREE_TRIAL_LIMIT = 3
CANCEL_PROGRESS_CUTOFF = 50

PLAN_DEFINITIONS = {
    "1_week": {
        "id": "1_week",
        "name": "Weekly",
        "price_label": "₹899",
        "original_price_label": "₹999",
        "amount": 89900,
        "currency": "INR",
        "price_label_usd": "$10.99",
        "original_price_label_usd": "$12.99",
        "amount_usd": 1099,
        "description": "Trial plan — try the full pipeline for 7 days.",
        "highlight": "Starter",
        "features": [
            "3 videos per day",
            "All 3 niches",
            "7-day access",
            "YouTube-safe output",
        ],
        "duration_days": 7,
    },
    "1_month": {
        "id": "1_month",
        "name": "Monthly",
        "price_label": "₹2,999",
        "original_price_label": "₹3,499",
        "amount": 299900,
        "currency": "INR",
        "price_label_usd": "$34.99",
        "original_price_label_usd": "$39.99",
        "amount_usd": 3499,
        "description": "Best value — full access for 30 days.",
        "highlight": "Most Popular",
        "features": [
            "3 videos per day",
            "All 3 niches",
            "30-day access",
            "YouTube-safe output",
        ],
        "duration_days": 30,
    },
    "3_months": {
        "id": "3_months",
        "name": "3 Months",
        "price_label": "₹7,999",
        "original_price_label": "₹9,999",
        "amount": 799900,
        "currency": "INR",
        "price_label_usd": "$94.99",
        "original_price_label_usd": "$114.99",
        "amount_usd": 9499,
        "description": "Discount + retention — maximum value for serious creators.",
        "highlight": "Best Value",
        "features": [
            "3 videos per day",
            "All 3 niches",
            "90-day access",
            "YouTube-safe output",
        ],
        "duration_days": 90,
    },
    "priority": {
        "id": "priority",
        "name": "Priority",
        "price_label": "₹3,499",
        "original_price_label": "₹4,999",
        "amount": 349900,
        "currency": "INR",
        "price_label_usd": "$41.99",
        "original_price_label_usd": "$59.99",
        "amount_usd": 4199,
        "description": "Faster queue and premium processing for 30 days.",
        "highlight": "Premium",
        "features": [
            "3 videos per day",
            "All 3 niches",
            "30-day access",
            "Priority queue",
            "YouTube-safe output",
        ],
        "duration_days": 30,
    },
}

ACTIVE_BILLING_STATUSES = {"active", "paid", "captured", "authorized"}

YOUTUBE_STATUS_READY = "ready_for_approval"
YOUTUBE_STATUS_APPROVED = "approved"
YOUTUBE_STATUS_UPLOADING = "uploading"
YOUTUBE_STATUS_UPLOADED = "uploaded"
YOUTUBE_STATUS_FAILED = "failed"
YOUTUBE_STATUS_TERMINAL = {YOUTUBE_STATUS_UPLOADED, YOUTUBE_STATUS_FAILED}

YOUTUBE_CATEGORY_IDS = {
    "film_animation": "1",
    "autos_vehicles": "2",
    "music": "10",
    "pets_animals": "15",
    "sports": "17",
    "travel_events": "19",
    "gaming": "20",
    "people_blogs": "22",
    "comedy": "23",
    "entertainment": "24",
    "news_politics": "25",
    "howto_style": "26",
    "education": "27",
    "science_technology": "28",
}

YOUTUBE_DEFAULT_CATEGORY_BY_NICHE = {
    "money": "22",
    "healthy_foods": "26",
    "creepy_story_telling": "24",
}


async def get_current_user(request: Request, authorization: str = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid authorization header",
        )
    token = authorization.split(" ", 1)[1]
    try:
        result = supabase.auth.get_user(token)
        if not result.user:
            raise HTTPException(status_code=401, detail="Invalid token")
        _record_user_ip(str(result.user.id), _get_client_ip(request))
        return result.user
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"Auth error: {str(e)}")


def _is_admin(user) -> bool:
    if (getattr(user, "email", "") or "").lower() in ADMIN_EMAILS:
        return True
    return bool((getattr(user, "app_metadata", None) or {}).get("is_admin"))


async def get_admin_user(current_user=Depends(get_current_user)):
    if not _is_admin(current_user):
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


async def get_optional_user(authorization: str = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        return None
    try:
        token = authorization.split(" ", 1)[1]
        result = supabase.auth.get_user(token)
        return result.user if result.user else None
    except Exception:
        return None


def _check_plan_active(metadata: dict) -> bool:
    status = metadata.get("billing_status") or "inactive"
    if status not in ACTIVE_BILLING_STATUSES:
        return False
    period_end_str = metadata.get("billing_current_period_end")
    if not period_end_str:
        return False
    try:
        period_end = datetime.fromisoformat(period_end_str)
        return datetime.now(timezone.utc) <= period_end
    except Exception:
        return False


LANGUAGE_MAP = {
    "en": "English",
    "ta": "Tamil",
    "hi": "Hindi",
}

class GenerateRequest(BaseModel):
    niche: str
    template: Optional[str] = None
    # custom_niche_name: Optional[str] = None
    idempotency_key: Optional[str] = None
    language: Optional[str] = "en"

# The worker loop has been extracted to a standalone worker.py script.

async def keep_alive_ping():
    backend_url = os.getenv("BACKEND_URL")
    if not backend_url:
        print("⚠️  BACKEND_URL not set — keep-alive ping disabled.")
        return
    print("⏰ Starting Keep-Alive cron job...")
    async with httpx.AsyncClient() as client:
        while True:
            await asyncio.sleep(300)
            try:
                await client.get(f"{backend_url.rstrip('/')}/api/health", timeout=10)
                print("💓 Pinged backend to prevent cold start.")
            except: pass

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(keep_alive_ping())

@app.get("/api/health")
async def health_check():
    return {"status": "alive"}

@app.get("/api/templates/{niche}")
async def get_templates(niche: str):
    n = niche.lower().replace(" ", "_")
    if n == "money":
        return {"templates": MoneyEngine.HOT_IDEAS}
    elif n == "creepy_story_telling" or n == "creepy":
        return {"templates": CreepyEngine.HOT_IDEAS}
    elif n == "healthy_foods" or n == "health":
        return {"templates": HealthEngine.HOT_IDEAS}
    return {"templates": []}


class BillingCheckoutRequest(BaseModel):
    plan_id: str


class BillingConfirmRequest(BaseModel):
    plan_id: str
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat()


def _log_event(event: str, **fields):
    payload = {"event": event, "ts": _utc_now_iso(), **fields}
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[event] {event} {fields}")


def _day_start_utc_from_offset(offset_minutes: int | None) -> str:
    try:
        offset_minutes = int(offset_minutes or 0)
    except Exception:
        offset_minutes = 0
    utc_now = datetime.now(timezone.utc)
    local_now = utc_now + timedelta(minutes=offset_minutes)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    utc_midnight = local_midnight - timedelta(minutes=offset_minutes)
    return utc_midnight.isoformat()


def _coerce_progress(value) -> int:
    try:
        return int(value or 0)
    except Exception:
        return 0


def _razorpay_is_configured():
    return bool(RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET)


def _resolve_frontend_url(request: Request):
    origin = request.headers.get("origin", "").rstrip("/")
    return origin or FRONTEND_URL


def _billing_metadata(user_obj):
    return _billing_summary(
        getattr(user_obj, "email", None),
        getattr(user_obj, "app_metadata", None) or {},
    )


def _billing_summary(email: str | None, metadata: dict[str, Any]):
    plan_id = metadata.get("billing_plan") or "free"
    status = metadata.get("billing_status") or "inactive"
    plan_name = PLAN_DEFINITIONS.get(plan_id, {}).get("name", "Free")

    return {
        "plan_id": plan_id,
        "plan_name": plan_name,
        "status": status,
        "is_active": _check_plan_active(metadata),
        "payment_type": metadata.get("billing_payment_type") or "one_time",
        "order_id": metadata.get("razorpay_order_id"),
        "payment_id": metadata.get("razorpay_payment_id"),
        "current_period_end": metadata.get("billing_current_period_end"),
        "currency": metadata.get("billing_currency"),
        "amount": metadata.get("billing_amount"),
        "billing_email": metadata.get("billing_email") or email,
        "paid_at": metadata.get("billing_paid_at"),
        "updated_at": metadata.get("billing_updated_at"),
    }


def _update_user_billing(user_id: str, current_metadata: dict[str, Any], updates: dict[str, Any]):
    merged_metadata = {**(current_metadata or {}), **updates}
    supabase.auth.admin.update_user_by_id(user_id, {"app_metadata": merged_metadata})
    return merged_metadata


def _refund_free_trial_credit(user_id: str):
    try:
        user_resp = supabase.auth.admin.get_user_by_id(user_id)
        metadata = getattr(user_resp.user, "app_metadata", {}) or {}
        trial_used = int(metadata.get("free_trial_videos_used", 0))
        if trial_used > 0:
            _update_user_billing(user_id, metadata, {"free_trial_videos_used": trial_used - 1})
            print(f"💰 Refunded 1 free trial credit for user {user_id}")
    except Exception as refund_err:
        print(f"❌ Failed to refund free trial credit: {refund_err}")

def _gateway_error_message(response: requests.Response):
    try:
        payload = response.json()
        return (
            payload.get("error", {}).get("description")
            or payload.get("error", {}).get("message")
            or response.text
        )
    except Exception:
        return response.text


def _razorpay_request(method: str, url: str, **kwargs):
    try:
        return requests.request(
            method,
            url,
            auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET),
            timeout=30,
            **kwargs,
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Razorpay request failed: {str(exc)}")


def _youtube_is_configured() -> bool:
    return bool(YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET)


def _use_aws_youtube_store() -> bool:
    return YOUTUBE_TOKEN_STORE == "aws" or bool(YOUTUBE_TOKEN_SECRET_PREFIX)


def _youtube_secret_name(user_id: str) -> str:
    prefix = YOUTUBE_TOKEN_SECRET_PREFIX or "vid-gen-youtube"
    return f"{prefix}/{user_id}"


def _load_youtube_tokens(user_id: str) -> dict | None:
    if _use_aws_youtube_store():
        try:
            client = boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION", "ap-south-1"))
            res = client.get_secret_value(SecretId=_youtube_secret_name(user_id))
            if res and res.get("SecretString"):
                return json.loads(res["SecretString"])
        except Exception as exc:
            if "ResourceNotFound" in str(exc):
                return None
            _log_event("youtube_token_load_failed", user_id=user_id, error=str(exc))
            return None
        return None

    try:
        res = (
            supabase.table("youtube_tokens")
            .select("*")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        if res.data:
            return res.data[0]
    except Exception as exc:
        _log_event("youtube_token_load_failed", user_id=user_id, error=str(exc))
    return None


def _store_youtube_tokens(user_id: str, updates: dict) -> dict:
    existing = _load_youtube_tokens(user_id) or {}
    merged = {**existing, **{k: v for k, v in updates.items() if v is not None}}
    merged["user_id"] = user_id
    merged["updated_at"] = _utc_now_iso()
    merged.setdefault("created_at", _utc_now_iso())

    if _use_aws_youtube_store():
        try:
            client = boto3.client("secretsmanager", region_name=os.getenv("AWS_REGION", "ap-south-1"))
            secret_name = _youtube_secret_name(user_id)
            payload = json.dumps(merged)
            try:
                client.create_secret(Name=secret_name, SecretString=payload)
            except Exception:
                client.put_secret_value(SecretId=secret_name, SecretString=payload)
            return merged
        except Exception as exc:
            _log_event("youtube_token_store_failed", user_id=user_id, error=str(exc))
            raise HTTPException(status_code=500, detail="Failed to store YouTube tokens")

    try:
        supabase.table("youtube_tokens").upsert(merged, on_conflict="user_id").execute()
        return merged
    except Exception as exc:
        _log_event("youtube_token_store_failed", user_id=user_id, error=str(exc))
        raise HTTPException(status_code=500, detail="Failed to store YouTube tokens")


def _refresh_youtube_access_token(refresh_token: str) -> dict:
    resp = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": YOUTUBE_CLIENT_ID,
            "client_secret": YOUTUBE_CLIENT_SECRET,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if resp.status_code >= 400:
        _log_event("youtube_token_refresh_failed", status=resp.status_code, body=resp.text)
        raise HTTPException(status_code=401, detail="YouTube token refresh failed")
    data = resp.json()
    expires_in = int(data.get("expires_in") or 0)
    access_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    return {"access_token": data.get("access_token"), "access_expires_at": access_expires_at}


def _get_youtube_access_token(user_id: str) -> dict:
    tokens = _load_youtube_tokens(user_id) or {}
    refresh_token = tokens.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=401, detail="YouTube account not connected")

    access_token = tokens.get("access_token")
    access_expires_at = tokens.get("access_expires_at")
    if access_token and access_expires_at:
        try:
            expires_at = datetime.fromisoformat(access_expires_at)
            if datetime.now(timezone.utc) < (expires_at - timedelta(minutes=1)):
                return {"access_token": access_token, "channel_id": tokens.get("channel_id")}
        except Exception:
            pass

    refreshed = _refresh_youtube_access_token(refresh_token)
    merged = _store_youtube_tokens(user_id, refreshed)
    return {"access_token": merged.get("access_token"), "channel_id": merged.get("channel_id")}


def _youtube_fetch_channel(access_token: str) -> dict:
    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params={"part": "id,snippet", "mine": "true"},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=20,
    )
    if resp.status_code >= 400:
        _log_event("youtube_channel_fetch_failed", status=resp.status_code, body=resp.text)
        raise HTTPException(status_code=400, detail="Failed to read YouTube channel info")
    data = resp.json()
    items = data.get("items") or []
    if not items:
        raise HTTPException(status_code=400, detail="No YouTube channel found for this account")
    item = items[0]
    return {
        "channel_id": item.get("id"),
        "channel_title": (item.get("snippet") or {}).get("title") or "",
    }


def _sanitize_metadata(raw: dict, fallback_language: str, default_category: str, fallback_title: str) -> dict:
    title = str(raw.get("title") or fallback_title).strip()
    if len(title) > 90:
        title = title[:90].rstrip()

    description = str(raw.get("description") or "").strip()
    if not description:
        description = f"{fallback_title}"

    tags = raw.get("tags") or []
    if not isinstance(tags, list):
        tags = []
    tags = [str(tag).strip() for tag in tags if str(tag).strip()]
    tags = list(dict.fromkeys(tags))

    category_id = str(raw.get("categoryId") or default_category).strip()
    if category_id not in YOUTUBE_CATEGORY_IDS.values():
        category_id = default_category

    language = str(raw.get("language") or fallback_language).strip() or fallback_language
    default_language = str(raw.get("defaultLanguage") or language).strip() or language
    default_audio_language = str(raw.get("defaultAudioLanguage") or language).strip() or language

    return {
        "title": title,
        "description": description,
        "tags": tags,
        "categoryId": category_id,
        "language": language,
        "defaultLanguage": default_language,
        "defaultAudioLanguage": default_audio_language,
    }


def _generate_youtube_metadata(niche: str, topic: str, script: str, language: str) -> dict:
    allowed_categories = ", ".join(sorted(YOUTUBE_CATEGORY_IDS.values()))
    prompt = (
        "You are a YouTube metadata assistant. Return JSON with keys: "
        "title, description, tags, categoryId, language, defaultLanguage, defaultAudioLanguage. "
        f"Use categoryId from this list only: {allowed_categories}. "
        "Title must be <= 90 characters. Description should be 1-2 short paragraphs and include 3-6 hashtags. "
        "Tags must be an array of 10-20 short phrases. "
        "Return JSON only.\n\n"
        f"Niche: {niche}\n"
        f"Topic: {topic}\n"
        f"Language: {language}\n"
        f"Script: {script}\n"
    )
    raw = call_groq(prompt, json_mode=True, system_message="Return valid JSON only.")
    if not raw:
        raise HTTPException(status_code=502, detail="LLM metadata generation failed")
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        _log_event("youtube_metadata_parse_failed", error=str(exc), raw_preview=raw[:200])
        raise HTTPException(status_code=502, detail="LLM metadata response was invalid")

    default_category = YOUTUBE_DEFAULT_CATEGORY_BY_NICHE.get(niche, "22")
    return _sanitize_metadata(parsed, language or "en", default_category, topic)


def _youtube_upload_video(access_token: str, source_url: str, metadata: dict) -> str:
    tmp_path = None
    try:
        resp = requests.get(source_url, stream=True, timeout=30)
        if resp.status_code >= 400:
            _log_event("youtube_source_fetch_failed", status=resp.status_code, url=source_url)
            raise HTTPException(status_code=400, detail="Failed to download source MP4")

        with tempfile.NamedTemporaryFile(delete=False, suffix=".mp4") as tmp_file:
            tmp_path = tmp_file.name
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    tmp_file.write(chunk)

        file_size = os.path.getsize(tmp_path)
        snippet = {
            "title": metadata.get("title"),
            "description": metadata.get("description"),
            "tags": metadata.get("tags") or [],
            "categoryId": metadata.get("categoryId"),
            "defaultLanguage": metadata.get("defaultLanguage"),
            "defaultAudioLanguage": metadata.get("defaultAudioLanguage"),
        }
        privacy = YOUTUBE_DEFAULT_PRIVACY if YOUTUBE_DEFAULT_PRIVACY in {"public", "unlisted", "private"} else "unlisted"
        body = {
            "snippet": snippet,
            "status": {
                "privacyStatus": privacy,
            },
        }

        init_resp = requests.post(
            "https://www.googleapis.com/upload/youtube/v3/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "video/mp4",
                "X-Upload-Content-Length": str(file_size),
            },
            json=body,
            timeout=30,
        )

        if init_resp.status_code >= 400:
            _log_event("youtube_upload_init_failed", status=init_resp.status_code, body=init_resp.text)
            raise HTTPException(status_code=502, detail="Failed to initialize YouTube upload")

        upload_url = init_resp.headers.get("Location")
        if not upload_url:
            raise HTTPException(status_code=502, detail="YouTube upload URL missing")

        with open(tmp_path, "rb") as file_obj:
            put_resp = requests.put(
                upload_url,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "video/mp4",
                    "Content-Length": str(file_size),
                },
                data=file_obj,
                timeout=300,
            )

        if put_resp.status_code >= 400:
            _log_event("youtube_upload_failed", status=put_resp.status_code, body=put_resp.text)
            raise HTTPException(status_code=502, detail="YouTube upload failed")

        payload = put_resp.json()
        video_id = payload.get("id")
        if not video_id:
            raise HTTPException(status_code=502, detail="YouTube upload response missing video id")
        return video_id
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def _fetch_job_for_user(job_id: str, current_user) -> dict:
    try:
        res = supabase.table("jobs").select("*").eq("id", job_id).execute()
    except Exception as exc:
        _log_event("youtube_job_lookup_failed", job_id=job_id, error=str(exc))
        raise HTTPException(status_code=500, detail="Failed to load job")

    if not res.data:
        raise HTTPException(status_code=404, detail="Job not found")

    job = res.data[0]
    job_user_id = str(job.get("user_id") or "")
    if not _is_admin(current_user) and job_user_id and job_user_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="You do not have access to this job")
    return job


def _fetch_video_script(job_id: str, user_id: str | None) -> dict | None:
    try:
        res = (
            supabase.table("videos")
            .select("script, topic, title, description")
            .eq("job_id", job_id)
            .limit(1)
            .execute()
        )
        if res.data:
            return res.data[0]
    except Exception as exc:
        _log_event("youtube_video_lookup_failed", job_id=job_id, error=str(exc))

    if user_id:
        try:
            fallback = (
                supabase.table("videos")
                .select("script, topic, title, description")
                .eq("user_id", user_id)
                .order("created_at", desc=True)
                .limit(1)
                .execute()
            )
            if fallback.data:
                return fallback.data[0]
        except Exception:
            return None
    return None


def _update_job_youtube(job_id: str, updates: dict) -> None:
    try:
        supabase.table("jobs").update(updates).eq("id", job_id).execute()
    except Exception as exc:
        _log_event("youtube_job_update_failed", job_id=job_id, error=str(exc))
        raise HTTPException(status_code=500, detail="Failed to persist YouTube status")


@app.get("/api/free-trial/status")
async def get_free_trial_status(current_user=Depends(get_current_user)):
    metadata = getattr(current_user, "app_metadata", None) or {}
    trial_used = int(metadata.get("free_trial_videos_used") or 0)
    has_active_plan = _check_plan_active(metadata)
    return {
        "trial_used": trial_used,
        "trial_limit": FREE_TRIAL_LIMIT,
        "trial_remaining": max(0, FREE_TRIAL_LIMIT - trial_used),
        "trial_exhausted": trial_used >= FREE_TRIAL_LIMIT,
        "has_active_plan": has_active_plan,
    }


@app.get("/api/billing/plans")
async def get_billing_plans(request: Request, current_user=Depends(get_current_user)):
    currency = await _detect_currency(request)
    use_usd = currency == "USD"
    plans = []
    for plan in PLAN_DEFINITIONS.values():
        plans.append({
            "id": plan["id"],
            "name": plan["name"],
            "price_label": plan.get("price_label_usd") if use_usd else plan["price_label"],
            "original_price_label": plan.get("original_price_label_usd") if use_usd else plan.get("original_price_label"),
            "currency": "USD" if use_usd else "INR",
            "description": plan["description"],
            "highlight": plan["highlight"],
            "features": plan["features"],
            "duration_days": plan.get("duration_days"),
            "configured": _razorpay_is_configured(),
        })

    metadata = getattr(current_user, "app_metadata", None) or {}
    trial_used = int(metadata.get("free_trial_videos_used") or 0)
    ever_purchased = bool(metadata.get("billing_plan") and metadata["billing_plan"] != "free")
    trial_status = {
        "trial_used": trial_used,
        "trial_limit": FREE_TRIAL_LIMIT,
        "trial_remaining": max(0, FREE_TRIAL_LIMIT - trial_used),
        "trial_exhausted": trial_used >= FREE_TRIAL_LIMIT,
        "ever_purchased": ever_purchased,
        "eligible": not ever_purchased and trial_used < FREE_TRIAL_LIMIT,
    }

    return {
        "gateway": "razorpay",
        "razorpay_configured": _razorpay_is_configured(),
        "plans": plans,
        "current_plan": _billing_metadata(current_user),
        "trial_status": trial_status,
        "detected_currency": currency,
    }


class PlanRequestPayload(BaseModel):
    plan_id: str
    note: str = ""


@app.post("/api/billing/request-plan")
async def request_plan(payload: PlanRequestPayload, current_user=Depends(get_current_user)):
    plan = PLAN_DEFINITIONS.get(payload.plan_id)
    if not plan:
        raise HTTPException(status_code=400, detail="Invalid plan selected")

    user_email = getattr(current_user, "email", None) or ""
    if not user_email:
        raise HTTPException(status_code=400, detail="User email not found")

    if not RESEND_API_KEY:
        return {"message": "Request noted. Team will reach out soon."}

    request_date = datetime.now(timezone.utc).strftime("%B %d, %Y")
    duration_label = f"{plan['duration_days']} days" if plan.get("duration_days") else plan["description"]
    note_line = f"<p style=\"color:#111;font-size:14px;margin:0\"><strong>Note:</strong> {payload.note}</p>" if payload.note.strip() else ""

    html = f"""
    <div style="font-family:sans-serif;max-width:520px;margin:0 auto;padding:32px;background:#f6f1e8;border-radius:24px">
      <h2 style="font-size:22px;font-weight:700;color:#111;margin-bottom:4px">Veedo Gen</h2>
      <p style="font-size:11px;color:#9b8f82;letter-spacing:0.2em;text-transform:uppercase;margin-top:0;margin-bottom:28px">Plan Request Confirmation</p>

      <p style="font-size:15px;color:#111;margin-bottom:20px">Hi, thanks for reaching out!</p>
      <p style="font-size:14px;color:#6f665d;margin-bottom:24px">
        We've received your request for the <strong style="color:#111">{plan['name']}</strong> plan.
        Our team will review it and get back to you shortly.
      </p>

      <div style="background:#fff;border:1px solid #e3d7c8;border-radius:16px;padding:20px;margin-bottom:24px">
        <table style="width:100%;border-collapse:collapse;font-size:13px">
          <tr><td style="color:#6f665d;padding:6px 0">Plan</td><td style="color:#111;font-weight:600;text-align:right">{plan['name']}</td></tr>
          <tr><td style="color:#6f665d;padding:6px 0">Price</td><td style="color:#111;font-weight:600;text-align:right">{plan['price_label']}</td></tr>
          <tr><td style="color:#6f665d;padding:6px 0">Duration</td><td style="color:#111;font-weight:600;text-align:right">{duration_label}</td></tr>
          <tr><td style="color:#6f665d;padding:6px 0">Requested on</td><td style="color:#111;font-weight:600;text-align:right">{request_date}</td></tr>
        </table>
      </div>

      {note_line}

      <p style="font-size:13px;color:#9b8f82;margin-top:24px">
        — The Veedo Gen Team will reach out to you soon.
      </p>
    </div>"""

    try:
        async with httpx.AsyncClient() as client:
            await client.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {RESEND_API_KEY}", "Content-Type": "application/json"},
                json={
                    "from": "Veedo Gen <noreply@vidgen.app>",
                    "to": [user_email],
                    "subject": f"Plan Request Received — {plan['name']}",
                    "html": html,
                },
                timeout=10,
            )
    except Exception:
        pass

    return {"message": "Confirmation email sent."}


@app.post("/api/billing/checkout")
async def create_billing_checkout(
    payload: BillingCheckoutRequest,
    request: Request,
    current_user=Depends(get_current_user),
):
    plan = PLAN_DEFINITIONS.get(payload.plan_id)
    if not plan:
        raise HTTPException(status_code=400, detail="Invalid plan selected")

    if not _razorpay_is_configured():
        raise HTTPException(
            status_code=503,
            detail="Razorpay keys are missing. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to enable billing.",
        )

    order_currency = await _detect_currency(request)
    if order_currency == "USD":
        order_amount = plan.get("amount_usd", plan["amount"])
        price_label = plan.get("price_label_usd", plan["price_label"])
    else:
        order_amount = plan["amount"]
        order_currency = plan["currency"]
        price_label = plan["price_label"]

    order_payload = {
        "amount": order_amount,
        "currency": order_currency,
        "receipt": f"{payload.plan_id}_{str(current_user.id)[:18]}_{int(datetime.now(timezone.utc).timestamp())}",
        "notes": {
            "user_id": str(current_user.id),
            "user_email": current_user.email or "",
            "plan_id": payload.plan_id,
            "frontend_url": _resolve_frontend_url(request),
        },
    }

    response = _razorpay_request(
        "POST",
        "https://api.razorpay.com/v1/orders",
        json=order_payload,
    )

    if response.status_code >= 400:
        raise HTTPException(status_code=400, detail=_gateway_error_message(response))

    order_data = response.json()
    return {
        "gateway": "razorpay",
        "key_id": RAZORPAY_KEY_ID,
        "plan": {
            "id": plan["id"],
            "name": plan["name"],
            "price_label": price_label,
        },
        "order": {
            "id": order_data.get("id"),
            "amount": order_data.get("amount"),
            "currency": order_data.get("currency"),
        },
        "prefill": {
            "email": current_user.email,
            "contact": getattr(current_user, "phone", None) or "",
        },
    }


@app.post("/api/billing/confirm")
async def confirm_billing_checkout(
    payload: BillingConfirmRequest,
    current_user=Depends(get_current_user),
):
    if not _razorpay_is_configured():
        raise HTTPException(
            status_code=503,
            detail="Razorpay keys are missing. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to enable billing.",
        )

    plan = PLAN_DEFINITIONS.get(payload.plan_id)
    if not plan:
        raise HTTPException(status_code=400, detail="Invalid plan selected")

    expected_signature = hmac.new(
        RAZORPAY_KEY_SECRET.encode(),
        f"{payload.razorpay_order_id}|{payload.razorpay_payment_id}".encode(),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected_signature, payload.razorpay_signature):
        raise HTTPException(status_code=400, detail="Invalid Razorpay payment signature.")

    order_response = _razorpay_request(
        "GET",
        f"https://api.razorpay.com/v1/orders/{payload.razorpay_order_id}",
    )
    if order_response.status_code >= 400:
        raise HTTPException(status_code=400, detail=_gateway_error_message(order_response))

    payment_response = _razorpay_request(
        "GET",
        f"https://api.razorpay.com/v1/payments/{payload.razorpay_payment_id}",
    )
    if payment_response.status_code >= 400:
        raise HTTPException(status_code=400, detail=_gateway_error_message(payment_response))

    order_data = order_response.json()
    payment_data = payment_response.json()

    order_user_id = (order_data.get("notes") or {}).get("user_id")
    order_plan_id = (order_data.get("notes") or {}).get("plan_id")
    if order_user_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="This Razorpay order does not belong to the current user.")
    if order_plan_id != payload.plan_id:
        raise HTTPException(status_code=400, detail="Plan mismatch for this Razorpay order.")
    if payment_data.get("order_id") != payload.razorpay_order_id:
        raise HTTPException(status_code=400, detail="Payment does not match the Razorpay order.")

    payment_status = payment_data.get("status") or order_data.get("status") or "paid"
    if payment_status not in ACTIVE_BILLING_STATUSES:
        raise HTTPException(status_code=400, detail=f"Payment is not successful yet. Current status: {payment_status}")

    paid_at = payment_data.get("created_at")
    if paid_at:
        paid_at = datetime.fromtimestamp(paid_at, tz=timezone.utc).isoformat()

    current_metadata = getattr(current_user, "app_metadata", None) or {}
    updated_metadata = _update_user_billing(
        str(current_user.id),
        current_metadata,
        {
            "billing_plan": payload.plan_id,
            "billing_status": payment_status,
            "billing_payment_type": "one_time",
            "billing_current_period_end": (
                datetime.now(timezone.utc) + timedelta(days=plan.get("duration_days", 30))
            ).isoformat(),
            "billing_currency": payment_data.get("currency") or plan["currency"],
            "billing_amount": payment_data.get("amount") or plan["amount"],
            "billing_paid_at": paid_at,
            "billing_email": (payment_data.get("email") or current_user.email),
            "billing_updated_at": _utc_now_iso(),
            "razorpay_order_id": payload.razorpay_order_id,
            "razorpay_payment_id": payload.razorpay_payment_id,
        },
    )

    return {
        "message": "Billing plan updated successfully.",
        "current_plan": _billing_summary(current_user.email, updated_metadata),
    }


def run_production(niche: str, user_id: str):
    try:
        engine = ShortsProductionEngine(niche)
        engine.run_n8n_batch(1, user_id=user_id)
    except Exception as e:
        print(f"Server Production Error: {e}")


@app.post("/api/generate")
@app.post("/generate-video")
async def generate_batch(request: Request, body: GenerateRequest, current_user=Depends(get_optional_user)):
    try:
        if not redis_client:
            raise HTTPException(
                status_code=503,
                detail="Redis is not configured. Set REDIS_URL and restart the backend to enable job queuing.",
            )
        user_id = None
        is_free_trial = False

        if current_user:
            user_id = str(current_user.id)
            if not _is_admin(current_user):
                metadata = getattr(current_user, "app_metadata", None) or {}
                if not _check_plan_active(metadata):
                    # Check free trial eligibility — only for users who have never purchased
                    ever_purchased = bool(metadata.get("billing_plan") and metadata["billing_plan"] != "free")
                    if ever_purchased:
                        raise HTTPException(status_code=403, detail="An active plan is required to generate videos. Please subscribe.")
                    trial_used = int(metadata.get("free_trial_videos_used") or 0)
                    if trial_used >= FREE_TRIAL_LIMIT:
                        raise HTTPException(
                            status_code=403,
                            detail=f"Your {FREE_TRIAL_LIMIT} free trial videos have been used. Please subscribe to continue."
                        )
                    # Increment trial counter before generating
                    _update_user_billing(user_id, metadata, {"free_trial_videos_used": trial_used + 1})
                    is_free_trial = True
                else:
                    # Daily limit check for paid users
                    try:
                        today_iso = _day_start_utc_from_offset(request.headers.get("x-timezone-offset"))
                        daily_res = (
                            supabase.table("jobs")
                            .select("id")
                            .eq("user_id", user_id)
                            .gte("created_at", today_iso)
                            .neq("status", "cancelled")
                            .neq("status", "failed")
                            .execute()
                        )
                        daily_count = len(daily_res.data or [])
                        if daily_count >= DAILY_VIDEO_LIMIT:
                            raise HTTPException(
                                status_code=429,
                                detail=f"Daily limit reached. You can create up to {DAILY_VIDEO_LIMIT} videos per day. Come back tomorrow!"
                            )
                    except HTTPException:
                        raise
                    except Exception as e:
                        print(f"⚠️ Daily limit check failed (user_id column may be missing): {e}")
        else:
            raise HTTPException(status_code=401, detail="Authentication required.")

        client_ip = request.client.host if request.client else "unknown"
        user_key = f"lock:user:{user_id or client_ip}"

        if body.idempotency_key:
            idem_key = f"idempotency:{body.idempotency_key}"
            existing_data_str = redis_client.get(idem_key)
            if existing_data_str:
                try:
                    existing_data = json.loads(existing_data_str)
                    print(f"♻️ [API] Idempotency match for {body.idempotency_key} -> returning {existing_data['job_id']}")
                    return {
                        "message": "Job already enqueued.",
                        "job_id": existing_data["job_id"],
                        "status": existing_data["status"]
                    }
                except json.JSONDecodeError:
                    pass

        queue_size = redis_client.llen("queue:video_jobs")
        if queue_size >= 15:
            raise HTTPException(status_code=429, detail="Global queue is currently full. Please try again later.")

        try:
            active_jobs_res = supabase.table("jobs").select("id", count="exact").eq("user_id", user_id).in_("status", ["queued", "processing"]).execute()
            active_jobs_count = active_jobs_res.count if hasattr(active_jobs_res, 'count') and active_jobs_res.count is not None else len(active_jobs_res.data or [])
            if active_jobs_count >= 2 and not _is_admin(current_user):
                raise HTTPException(status_code=429, detail="You already have too many active generation jobs in progress.")
        except HTTPException:
            raise
        except Exception as db_err:
            print(f"⚠️ Active job check failed: {db_err}")
            # If DB check fails, we fallback to a simple lock so the system doesn't break
            if redis_client.get(user_key) and not _is_admin(current_user):
                raise HTTPException(status_code=429, detail="You already have an active generation job in progress.")

        language = (body.language or "en").lower()
        if language not in LANGUAGE_MAP:
            language = "en"
        script_language = LANGUAGE_MAP[language]

        # Deduplication removed: always generate fresh output for requested templates

        job_row = {"niche": body.niche, "template": body.template, "status": "processing", "progress": 0, "language": language}
        if user_id:
            job_row["user_id"] = user_id
        try:
            res = supabase.table("jobs").insert(job_row).execute()
        except Exception as e:
            err_str = str(e)
            if "user_id" in err_str:
                job_row.pop("user_id", None)
                res = supabase.table("jobs").insert(job_row).execute()
            elif "language" in err_str:
                job_row.pop("language", None)
                res = supabase.table("jobs").insert(job_row).execute()
            else:
                raise

        if not res.data:
            raise HTTPException(status_code=500, detail="Failed to create job in Supabase.")

        job_id = res.data[0]["id"]

        job_key = f"job:{job_id}"
        redis_client.hset(job_key, mapping={"status": "pending", "progress": 0, "url": "", "error": "", "version": 1})
        redis_client.expire(job_key, 86400)

        if body.idempotency_key:
            idem_val = json.dumps({"job_id": job_id, "status": "queued"})
            redis_client.setex(f"idempotency:{body.idempotency_key}", 900, idem_val)

        redis_client.setex(user_key, 900, job_id)

        job_payload = {
            "niche": body.niche,
            "job_id": job_id,
            "user_id": user_id,
            "template": getattr(body, 'template', None),
            # "custom_niche_name": getattr(body, 'custom_niche_name', None),
            "user_key": user_key,
            "enqueued_at": time.time(),
            "watermark": is_free_trial,
            "language": language,
            "script_language": script_language,
        }
        redis_client.lpush("queue:video_jobs", json.dumps(job_payload))
        print(f"📥 [API] Job {job_id} queued | niche={body.niche} | language={language} | script_language={script_language}")
        _invoke_worker_lambda(job_id)

        process_times = redis_client.lrange("metrics:jobs:process_times", 0, 99)
        avg_proc = sum(float(t) for t in process_times) / len(process_times) if process_times else 45.0
        estimated_wait = round((queue_size * avg_proc) + avg_proc)

        print(f"📥 [API] Enqueued job {job_id} into Redis (Queue size: {queue_size + 1}, ETA: {estimated_wait}s)")
        return {
            "message": "Job enqueued successfully.",
            "job_id": job_id,
            "status": "queued",
            "estimated_wait_seconds": estimated_wait
        }
    except HTTPException as he:
        # Avoid double-refunding if the HTTPException was thrown before the credit was deducted.
        # Credit deduction happens inside the 'if not _check_plan_active' block, which doesn't throw HTTPExceptions after the deduction.
        raise he
    except Exception as e:
        print(f"❌ API generation initiation failed: {e}")
        if user_id and is_free_trial:
            _refund_free_trial_credit(user_id)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/cancel/job/{job_id}")
async def cancel_job(job_id: str, request: Request, current_user=Depends(get_current_user)):
    if not redis_client:
        raise HTTPException(status_code=503, detail="Redis is not configured.")

    user_id = str(current_user.id)
    client_ip = _get_client_ip(request)
    print(f"[Cancel] Request received job_id={job_id} user_id={user_id} ip={client_ip}")

    try:
        res = supabase.table("jobs").select("id, user_id, status, progress").eq("id", job_id).execute()
    except Exception as db_err:
        print(f"[Cancel] Supabase lookup failed for job {job_id}: {db_err}")
        raise HTTPException(status_code=500, detail="Failed to load job details.")

    if not res.data:
        raise HTTPException(status_code=404, detail="Job not found.")

    job = res.data[0]
    job_user_id = str(job.get("user_id") or "")
    if job_user_id and job_user_id != user_id and not _is_admin(current_user):
        raise HTTPException(status_code=403, detail="You do not have access to cancel this job.")

    job_state = {}
    try:
        job_state = redis_client.hgetall(f"job:{job_id}") or {}
    except Exception as redis_err:
        print(f"[Cancel] Redis read failed for job {job_id}: {redis_err}")

    status_val = str(job_state.get("status") or job.get("status") or "").lower()
    progress_val = _coerce_progress(job_state.get("progress") or job.get("progress"))

    if not _is_admin(current_user):
        if status_val in {"done", "ready"}:
            raise HTTPException(status_code=409, detail="Job is already complete and cannot be cancelled.")
        if status_val in {"failed", "error"}:
            raise HTTPException(status_code=409, detail="Job has already failed and cannot be cancelled.")
    if status_val == "cancelled":
        return {
            "status": "cancelled",
            "progress": progress_val,
            "message": "Video Cancelled in Mid-of-Generation",
        }
    if progress_val > CANCEL_PROGRESS_CUTOFF and not _is_admin(current_user):
        print(f"[Cancel] Rejecting cancellation for job {job_id}: progress={progress_val}")
        raise HTTPException(status_code=409, detail="Cancellation window closed after 50% progress.")

    cancel_reason = "Video Cancelled in Mid-of-Generation"
    try:
        pipe = redis_client.pipeline()
        pipe.hset(
            f"job:{job_id}",
            mapping={
                "status": "cancelled",
                "error": cancel_reason,
                "progress": progress_val,
                "url": "",
                "cancelled_at": time.time(),
            },
        )
        pipe.hincrby(f"job:{job_id}", "version", 1)
        pipe.expire(f"job:{job_id}", 86400)
        pipe.execute()
    except Exception as redis_err:
        print(f"[Cancel] Redis update failed for job {job_id}: {redis_err}")

    try:
        supabase.table("jobs").update({"status": "failed", "error": cancel_reason, "progress": progress_val}).eq("id", job_id).execute()
    except Exception as db_err:
        print(f"[Cancel] Supabase update failed for job {job_id}: {db_err}")

    for queue_name in ["queue:video_jobs", "queue:video_jobs_processing"]:
        try:
            entries = redis_client.lrange(queue_name, 0, -1)
            for entry in entries:
                if f'"job_id":"{job_id}"' in entry or f'"job_id": "{job_id}"' in entry:
                    redis_client.lrem(queue_name, 1, entry)
                    print(f"[Cancel] Removed job {job_id} from {queue_name}")
        except Exception as queue_err:
            print(f"[Cancel] Failed to scan {queue_name} for job {job_id}: {queue_err}")

    if job_user_id:
        user_key = f"lock:user:{job_user_id}"
        redis_client.delete(user_key)

    _status_cache[job_id] = (
        time.time(),
        {
            "status": "cancelled",
            "progress": progress_val,
            "url": "",
            "error": cancel_reason,
            "queue_position": 0,
            "estimated_wait_mins": 0,
            "version": _coerce_progress(job_state.get("version")) + 1,
        },
    )

    print(f"[Cancel] Job {job_id} cancelled successfully at progress={progress_val}")
    return {"status": "cancelled", "progress": progress_val, "message": cancel_reason}

_status_cache = {}
_queue_metrics_cache = {"time": 0, "q_len": 0, "avg_proc": 60.0}

def _authorize_job_status_access(job_id: str, current_user) -> dict:
    try:
        res = (
            supabase.table("jobs")
            .select("id, user_id, status, progress, zip_url, error, title, description")
            .eq("id", job_id)
            .execute()
        )
    except Exception:
        # Fail closed on DB errors — never fall back to Redis or in-memory cache.
        raise HTTPException(status_code=503, detail="Unable to verify job access")

    if not res.data:
        raise HTTPException(status_code=404, detail="Job not found")

    job = res.data[0]
    job_user_id = str(job.get("user_id") or "")
    if job_user_id != str(current_user.id) and not _is_admin(current_user):
        # Consistent 404 avoids revealing whether another user's job exists.
        raise HTTPException(status_code=404, detail="Job not found")
    return job


def _safe_status_url(job_id: str, raw_url: str | None) -> str:
    return f"/api/video/{job_id}" if str(raw_url or "").strip() else ""


def _safe_status_error(raw_error: str | None) -> str:
    msg = str(raw_error or "").strip()
    if not msg:
        return ""
    if "Traceback (most recent call last)" in msg or "\n" in msg or len(msg) > 240:
        return "Video generation failed. Please try again."
    return msg


@app.get("/api/status/job/{job_id}")
async def get_job_status(job_id: str, current_user=Depends(get_current_user)):
    # Always verify ownership against Supabase before reading in-memory cache or Redis.
    db_job = _authorize_job_status_access(job_id, current_user)

    now = time.time()
    cached = _status_cache.get(job_id)
    if cached and (now - cached[0]) < 2.0:
        return cached[1]

    try:
        if not redis_client:
            return {"status": "error", "progress": 0, "error": "Redis is not configured."}
        job_state = redis_client.hgetall(f"job:{job_id}")
        if not job_state:
            status = db_job["status"]
            if status == "done":
                status = "ready"
            error_msg = str(db_job.get("error") or "")
            if status == "failed" and "Cancelled" in error_msg:
                status = "cancelled"
            result = {
                "status": status,
                "progress": db_job.get("progress", 0),
                "url": _safe_status_url(job_id, db_job.get("zip_url")),
                "title": db_job.get("title", ""),
                "description": db_job.get("description", ""),
                "error": _safe_status_error(error_msg),
            }
            _status_cache[job_id] = (now, result)
            return result

        status_val = job_state.get("status", "pending")
        url_val = job_state.get("url", "")

        # Older worker runs marked Redis jobs as ready without persisting the final URL there.
        # If that happens, repair the cached state from the already-authorized DB record.
        if status_val == "ready" and not url_val:
            repaired_url = db_job.get("zip_url") or ""
            repaired_status = "ready" if db_job.get("status") == "done" else (db_job.get("status") or status_val)
            repaired_progress = int(db_job.get("progress") or job_state.get("progress", 0) or 0)
            repaired_error = _safe_status_error(db_job.get("error") or job_state.get("error", ""))
            if repaired_url:
                try:
                    redis_client.hset(
                        f"job:{job_id}",
                        mapping={
                            "status": repaired_status,
                            "progress": repaired_progress,
                            "url": repaired_url,
                            "error": repaired_error,
                            "title": db_job.get("title", ""),
                            "description": db_job.get("description", ""),
                        },
                    )
                except Exception:
                    pass
                job_state.update(
                    {
                        "status": repaired_status,
                        "progress": str(repaired_progress),
                        "url": repaired_url,
                        "error": repaired_error,
                        "title": db_job.get("title", ""),
                        "description": db_job.get("description", ""),
                    }
                )
                status_val = repaired_status
                url_val = repaired_url

            if not url_val:
                result = {
                    "status": "error",
                    "progress": int(job_state.get("progress", 100) or 100),
                    "url": "",
                    "error": "Job completed without an available video URL. Please regenerate this job.",
                    "queue_position": 0,
                    "estimated_wait_mins": 0,
                }
                _status_cache[job_id] = (now, result)
                return result

        # Dead worker detection
        if status_val == "processing":
            heartbeat = job_state.get("heartbeat")
            # Skip checking worker_alive to save a Redis read on every poll
            if heartbeat:
                heartbeat_age = time.time() - float(heartbeat)
                if heartbeat_age > WORKER_HEARTBEAT_STALE_SECONDS:
                    print(f"💀 Dead worker detected for job {job_id}. Marking as failed.")
                    redis_client.hset(
                        f"job:{job_id}",
                        mapping={"status": "error", "error": "Worker instance crashed unexpectedly."},
                    )
                    try:
                        supabase.table("jobs").update({
                            "status": "failed",
                            "error": "Worker instance crashed unexpectedly.",
                            "progress": 0
                        }).eq("id", job_id).execute()
                    except Exception:
                        pass
                    status_val = "error"
                    job_state["error"] = "Worker instance crashed unexpectedly."

        # Calculate queue position if still queued
        estimated_wait = 0
        queue_pos = 0
        if status_val in ["queued", "pending"]:
            now_q = time.time()
            if now_q - _queue_metrics_cache["time"] > 5.0:
                q_len = redis_client.llen("queue:video_jobs")
                process_times = redis_client.lrange("metrics:jobs:process_times", 0, 99)
                avg_proc = sum(float(t) for t in process_times) / len(process_times) if process_times else 60.0
                _queue_metrics_cache.update({"time": now_q, "q_len": q_len, "avg_proc": avg_proc})

            queue_pos = min(_queue_metrics_cache["q_len"], 15)
            estimated_wait = round((queue_pos * _queue_metrics_cache["avg_proc"]) / 60)

        result = {
            "status": status_val,
            "progress": int(job_state.get("progress", 0)),
            "url": _safe_status_url(job_id, url_val or job_state.get("url", "")),
            "title": job_state.get("title", ""),
            "description": job_state.get("description", ""),
            "error": _safe_status_error(job_state.get("error", "")),
            "queue_position": queue_pos,
            "estimated_wait_mins": estimated_wait,
            "version": int(job_state.get("version", 0))
        }

        _status_cache[job_id] = (now, result)

        # Periodic cleanup
        if len(_status_cache) > 1000:
            keys_to_delete = [k for k, v in _status_cache.items() if now - v[0] > 10.0]
            for k in keys_to_delete:
                _status_cache.pop(k, None)

        return result
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve job status")


@app.get("/api/usage/today")
async def get_today_usage(request: Request, current_user=Depends(get_current_user)):
    if _is_admin(current_user):
        return {"used": 0, "limit": 9999, "remaining": 9999, "is_admin": True}
    try:
        today_iso = _day_start_utc_from_offset(request.headers.get("x-timezone-offset"))
        res = (
            supabase.table("jobs")
            .select("id")
            .eq("user_id", str(current_user.id))
            .gte("created_at", today_iso)
            .neq("status", "cancelled")
            .neq("status", "failed")
            .execute()
        )
        used = len(res.data or [])
    except Exception:
        used = 0
    return {"used": used, "limit": DAILY_VIDEO_LIMIT, "remaining": max(0, DAILY_VIDEO_LIMIT - used)}


@app.get("/api/status/{niche}")
async def get_status(niche: str, current_user=Depends(get_current_user)):
    try:
        res = (
            supabase.table("jobs")
            .select("*")
            .eq("niche", niche)
            .eq("user_id", str(current_user.id))
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if res.data:
            job = res.data[0]
            status = "ready" if job["status"] == "done" else job["status"]
            return {
                "status": status,
                "progress": job.get("progress", 0),
                "url": job.get("zip_url"),
            }
    except Exception as e:
        return {"status": f"error: {str(e)}", "progress": 0}

    return {"status": "idle", "progress": 0}


@app.get("/api/download/{niche}")
async def download_latest(niche: str, current_user=Depends(get_current_user)):
    try:
        res = (
            supabase.table("jobs")
            .select("zip_url")
            .eq("niche", niche)
            .eq("user_id", str(current_user.id))
            .eq("status", "done")
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
        if res.data and res.data[0].get("zip_url"):
            raw = res.data[0]["zip_url"]
            # If stored value is an S3 key (or expired presigned URL), generate a fresh link.
            if raw.startswith("http"):
                extracted = _s3_key_from_presigned_url(raw, S3_BUCKET_NAME)
                s3_key_dl = extracted if extracted else None
            else:
                s3_key_dl = raw
            if s3_key_dl:
                try:
                    raw = get_s3_client().generate_presigned_url(
                        "get_object",
                        Params={"Bucket": S3_BUCKET_NAME, "Key": s3_key_dl,
                                "ResponseContentDisposition": f'attachment; filename="veedo_latest_{niche}.mp4"'},
                        ExpiresIn=3600,
                    )
                except (BotoCoreError, ClientError) as err:
                    print(f"❌ Failed to generate presigned URL for latest {niche} video: {err}")
                    raise HTTPException(status_code=500, detail="Failed to generate download URL")
            return RedirectResponse(url=raw)
    except HTTPException:
        raise
    except Exception:
        pass
    return {"error": "Latest production build not found"}


_LOCAL_NICHE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_LOCAL_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_ALLOWED_LOCAL_DOWNLOAD_EXTS = {".mp4", ".zip"}


def _resolve_local_output_root():
    from pathlib import Path

    if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        return Path("/tmp/output").resolve()
    configured = os.getenv("HUBIVE_OUTPUT_DIR", "").strip()
    if configured:
        return Path(configured).resolve()
    return (Path(__file__).resolve().parent / "output").resolve()


def _is_valid_local_download_params(niche: str, filename: str) -> bool:
    from pathlib import Path
    from urllib.parse import unquote

    for raw in (niche, filename):
        if not raw or "\x00" in raw or "\x00" in unquote(raw):
            return False
        decoded = unquote(raw)
        if ".." in raw or ".." in decoded or "/" in raw or "\\" in raw or "/" in decoded or "\\" in decoded or ":" in raw or ":" in decoded:
            return False

    if not _LOCAL_NICHE_RE.fullmatch(niche):
        return False
    if not _LOCAL_FILENAME_RE.fullmatch(filename):
        return False

    file_path = Path(filename)
    if file_path.is_absolute() or file_path.name != filename:
        return False
    if file_path.suffix.lower() not in _ALLOWED_LOCAL_DOWNLOAD_EXTS:
        return False
    return True


def _resolve_contained_local_file(output_root, niche: str, filename: str):
    from pathlib import Path

    root_resolved = Path(output_root).resolve()
    niche_dir = (root_resolved / niche).resolve()
    try:
        niche_dir.relative_to(root_resolved)
    except ValueError:
        return None
    if niche_dir == root_resolved or not niche_dir.is_dir():
        return None

    direct = (niche_dir / filename).resolve()
    try:
        direct.relative_to(niche_dir)
        if direct.is_file():
            return direct
    except ValueError:
        return None

    # Fallback: search timestamped subdirectories strictly inside niche_dir
    for subdir in niche_dir.iterdir():
        if not subdir.is_dir() or subdir.is_symlink():
            continue
        candidate = (subdir / filename).resolve()
        try:
            candidate.relative_to(niche_dir)
        except ValueError:
            continue
        if candidate.is_file():
            return candidate
    return None


def _user_owns_local_file(user_id: str, niche: str, filename: str) -> bool:
    try:
        res = (
            supabase.table("jobs")
            .select("zip_url, niche, status")
            .eq("user_id", user_id)
            .eq("niche", niche)
            .eq("status", "done")
            .limit(200)
            .execute()
        )
        rows = res.data or []
    except Exception:
        return False

    for row in rows:
        raw_url = str(row.get("zip_url") or "")
        if not raw_url:
            continue
        # Match exact basename segment across S3 keys, presigned URLs, or legacy paths
        clean = raw_url.split("?", 1)[0].rstrip("/")
        last_segment = clean.replace("\\", "/").rsplit("/", 1)[-1]
        if last_segment == filename:
            return True
    return False


@app.get("/api/local_download/{niche}/{filename}")
async def serve_local_zip(niche: str, filename: str, current_user=Depends(get_current_user)):
    if not _is_valid_local_download_params(niche, filename):
        raise HTTPException(status_code=400, detail="Invalid download request")

    if not _is_admin(current_user):
        if not _user_owns_local_file(str(current_user.id), niche, filename):
            raise HTTPException(status_code=403, detail="Access denied")

    output_root = _resolve_local_output_root()
    resolved_file = _resolve_contained_local_file(output_root, niche, filename)
    if resolved_file is not None:
        media_type = "video/mp4" if filename.lower().endswith(".mp4") else "application/zip"
        return FileResponse(
            path=str(resolved_file),
            filename=filename,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    worker_url = os.getenv("WORKER_URL", "").rstrip("/")
    worker_download_url = f"{worker_url}/api/local_download/{niche}/{filename}" if worker_url else ""

    # If the backend does not have the file, try the worker instance if configured.
    if worker_download_url:
        return RedirectResponse(url=worker_download_url)

    raise HTTPException(status_code=404, detail="File not found")


@app.get("/api/my-videos")
async def get_my_videos(current_user=Depends(get_current_user)):
    try:
        try:
            res = (
                supabase.table("jobs")
                .select(
                    "id, niche, template, zip_url, created_at, status, "
                    "youtube_status, youtube_url, youtube_error, "
                    "youtube_ready_at, youtube_approved_at, youtube_upload_started_at, "
                    "youtube_uploaded_at, youtube_failed_at, youtube_metadata_updated_at"
                )
                .eq("user_id", str(current_user.id))
                .eq("status", "done")
                .order("created_at", desc=True)
                .limit(50)
                .execute()
            )
        except Exception as schema_err:
            _log_event("youtube_schema_missing", user_id=str(current_user.id), error=str(schema_err))
            res = (
                supabase.table("jobs")
                .select("id, niche, template, zip_url, created_at, status")
                .eq("user_id", str(current_user.id))
                .eq("status", "done")
                .order("created_at", desc=True)
                .limit(50)
                .execute()
            )
        return {"videos": res.data or []}
    except Exception as e:
        print(f"❌ [History] Failed to fetch videos for user {getattr(current_user, 'id', 'unknown')}: {e}")
        return {"videos": [], "error": str(e)}


@app.get("/api/video/{job_id}")
@app.get("/video/{job_id}")
async def get_video_url(job_id: str, download: bool = False, current_user=Depends(get_current_user)):
    res = supabase.table("jobs").select("id, user_id, zip_url, status").eq("id", job_id).single().execute()
    if not res.data:
        raise HTTPException(status_code=404, detail="Job not found")

    job = res.data
    is_admin = _is_admin(current_user)
    if str(job.get("user_id")) != str(current_user.id) and not is_admin:
        raise HTTPException(status_code=403, detail="Access denied")

    s3_key = str(job.get("zip_url") or "")
    if job.get("status") != "done" or not s3_key:
        raise HTTPException(status_code=400, detail="Video not ready")

    if s3_key.startswith("http"):
        # Stored as a presigned URL — extract the S3 object key so we can issue a fresh one.
        extracted = _s3_key_from_presigned_url(s3_key, S3_BUCKET_NAME)
        if extracted:
            s3_key = extracted
        else:
            # Unable to parse the key — return as-is (last-resort legacy fallback).
            return {"url": s3_key, "legacy": True}

    try:
        s3 = get_s3_client()
        params = {"Bucket": S3_BUCKET_NAME, "Key": s3_key}
        if download:
            params["ResponseContentDisposition"] = f'attachment; filename="veedo_{job_id}.mp4"'

        presigned_url = s3.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=3600,
        )
    except (BotoCoreError, ClientError) as err:
        print(f"❌ Failed to generate presigned URL for job {job_id}: {err}")
        raise HTTPException(status_code=500, detail="Failed to generate presigned URL")
    except Exception as err:
        print(f"❌ Unexpected error generating presigned URL for job {job_id}: {err}")
        raise HTTPException(status_code=500, detail="Failed to generate presigned URL")

    return {"url": presigned_url, "expires_in": 3600}


class YoutubeConnectRequest(BaseModel):
    access_token: str
    refresh_token: str | None = None
    expires_in: int | None = None


@app.post("/api/youtube/connect")
async def youtube_connect(body: YoutubeConnectRequest, current_user=Depends(get_current_user)):
    if not _youtube_is_configured():
        raise HTTPException(status_code=503, detail="YouTube integration is not configured")
    if not body.access_token:
        raise HTTPException(status_code=400, detail="Missing Google access token")

    user_id = str(current_user.id)
    existing = _load_youtube_tokens(user_id) or {}
    refresh_token = body.refresh_token or existing.get("refresh_token")
    if not refresh_token:
        raise HTTPException(status_code=400, detail="Missing Google refresh token")

    expires_in = int(body.expires_in or 3300)
    access_expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    channel_info = _youtube_fetch_channel(body.access_token)
    stored = _store_youtube_tokens(
        user_id,
        {
            "refresh_token": refresh_token,
            "access_token": body.access_token,
            "access_expires_at": access_expires_at,
            "channel_id": channel_info.get("channel_id"),
            "channel_title": channel_info.get("channel_title"),
        },
    )

    _log_event(
        "youtube_connect",
        user_id=user_id,
        channel_id=stored.get("channel_id"),
        channel_title=stored.get("channel_title"),
    )
    return {
        "connected": True,
        "channel_id": stored.get("channel_id"),
        "channel_title": stored.get("channel_title"),
        "storage": "aws" if _use_aws_youtube_store() else "supabase",
    }


@app.get("/api/youtube/connect/status")
async def youtube_connect_status(current_user=Depends(get_current_user)):
    tokens = _load_youtube_tokens(str(current_user.id))
    if not tokens:
        return {"connected": False, "configured": _youtube_is_configured()}
    return {
        "connected": True,
        "configured": _youtube_is_configured(),
        "channel_id": tokens.get("channel_id"),
        "channel_title": tokens.get("channel_title"),
        "storage": "aws" if _use_aws_youtube_store() else "supabase",
    }


@app.get("/api/youtube/metadata/{job_id}")
async def get_youtube_metadata(job_id: str, current_user=Depends(get_current_user)):
    job = _fetch_job_for_user(job_id, current_user)
    metadata = job.get("youtube_metadata")
    if not metadata:
        raise HTTPException(status_code=404, detail="Metadata not generated yet")
    return {
        "metadata": metadata,
        "youtube_status": job.get("youtube_status"),
        "youtube_url": job.get("youtube_url"),
    }


@app.post("/api/youtube/metadata/{job_id}")
async def generate_youtube_metadata(job_id: str, current_user=Depends(get_current_user), force: bool = False):
    job = _fetch_job_for_user(job_id, current_user)
    if job.get("status") != "done":
        raise HTTPException(status_code=409, detail="Video is not ready for metadata yet")

    if job.get("youtube_metadata") and not force:
        return {
            "metadata": job.get("youtube_metadata"),
            "youtube_status": job.get("youtube_status"),
            "youtube_url": job.get("youtube_url"),
        }

    script_row = _fetch_video_script(job_id, str(job.get("user_id") or ""))
    if not script_row or not script_row.get("script"):
        raise HTTPException(status_code=409, detail="Script not available for metadata generation")

    language = (job.get("language") or "en").lower()
    topic = job.get("template") or script_row.get("topic") or "Untitled"
    metadata = _generate_youtube_metadata(job.get("niche") or "", topic, script_row.get("script") or "", language)

    _update_job_youtube(
        job_id,
        {
            "youtube_metadata": metadata,
            "youtube_metadata_updated_at": _utc_now_iso(),
        },
    )
    _log_event("youtube_metadata_generated", job_id=job_id, user_id=str(job.get("user_id") or ""))
    return {"metadata": metadata, "youtube_status": job.get("youtube_status")}


@app.get("/api/youtube/status/{job_id}")
async def get_youtube_status(job_id: str, current_user=Depends(get_current_user)):
    job = _fetch_job_for_user(job_id, current_user)
    return {
        "youtube_status": job.get("youtube_status"),
        "youtube_url": job.get("youtube_url"),
        "youtube_error": job.get("youtube_error"),
    }


@app.post("/api/youtube/upload/{job_id}")
async def upload_youtube_video(job_id: str, current_user=Depends(get_current_user)):
    job = _fetch_job_for_user(job_id, current_user)
    if job.get("status") != "done":
        raise HTTPException(status_code=409, detail="Video is not ready for upload")

    youtube_status = job.get("youtube_status")
    if youtube_status == YOUTUBE_STATUS_UPLOADED:
        return {"youtube_status": youtube_status, "youtube_url": job.get("youtube_url")}
    if youtube_status == YOUTUBE_STATUS_UPLOADING:
        raise HTTPException(status_code=409, detail="Upload already in progress")

    raw_source = job.get("zip_url") or ""
    if not raw_source:
        raise HTTPException(status_code=409, detail="No source MP4 available for upload")

    # zip_url may be an S3 key or an (expired) presigned URL — generate a fresh link.
    if raw_source.startswith("http"):
        extracted = _s3_key_from_presigned_url(raw_source, S3_BUCKET_NAME)
        s3_key_for_yt = extracted if extracted else None
    else:
        s3_key_for_yt = raw_source

    if s3_key_for_yt:
        try:
            source_url = get_s3_client().generate_presigned_url(
                "get_object",
                Params={"Bucket": S3_BUCKET_NAME, "Key": s3_key_for_yt},
                ExpiresIn=3600,
            )
        except Exception:
            source_url = raw_source  # fall back to stored URL
    else:
        source_url = raw_source

    metadata = job.get("youtube_metadata")
    if not metadata:
        script_row = _fetch_video_script(job_id, str(job.get("user_id") or ""))
        if not script_row or not script_row.get("script"):
            raise HTTPException(status_code=409, detail="Script not available for metadata generation")
        language = (job.get("language") or "en").lower()
        topic = job.get("template") or script_row.get("topic") or "Untitled"
        metadata = _generate_youtube_metadata(job.get("niche") or "", topic, script_row.get("script") or "", language)
        _update_job_youtube(
            job_id,
            {"youtube_metadata": metadata, "youtube_metadata_updated_at": _utc_now_iso()},
        )

    user_id = str(job.get("user_id") or str(current_user.id))
    _update_job_youtube(
        job_id,
        {
            "youtube_status": YOUTUBE_STATUS_APPROVED,
            "youtube_approved_at": _utc_now_iso(),
            "youtube_error": None,
        },
    )
    _update_job_youtube(
        job_id,
        {
            "youtube_status": YOUTUBE_STATUS_UPLOADING,
            "youtube_upload_started_at": _utc_now_iso(),
            "youtube_error": None,
        },
    )

    try:
        token = _get_youtube_access_token(user_id)
        video_id = _youtube_upload_video(token.get("access_token"), source_url, metadata)
        youtube_url = f"https://youtu.be/{video_id}"
        _update_job_youtube(
            job_id,
            {
                "youtube_status": YOUTUBE_STATUS_UPLOADED,
                "youtube_url": youtube_url,
                "youtube_uploaded_at": _utc_now_iso(),
                "youtube_error": None,
            },
        )
        _log_event("youtube_upload_success", job_id=job_id, user_id=user_id, video_id=video_id)
        return {"youtube_status": YOUTUBE_STATUS_UPLOADED, "youtube_url": youtube_url}
    except HTTPException as exc:
        _update_job_youtube(
            job_id,
            {
                "youtube_status": YOUTUBE_STATUS_FAILED,
                "youtube_error": exc.detail,
                "youtube_failed_at": _utc_now_iso(),
            },
        )
        _log_event("youtube_upload_failed", job_id=job_id, user_id=user_id, error=str(exc.detail))
        raise
    except Exception as exc:
        _update_job_youtube(
            job_id,
            {
                "youtube_status": YOUTUBE_STATUS_FAILED,
                "youtube_error": str(exc),
                "youtube_failed_at": _utc_now_iso(),
            },
        )
        _log_event("youtube_upload_failed", job_id=job_id, user_id=user_id, error=str(exc))
        raise HTTPException(status_code=502, detail="YouTube upload failed")


@app.get("/api/metrics")
async def get_metrics(current_user=Depends(get_current_user)):
    if not _is_admin(current_user):
        raise HTTPException(status_code=403, detail="Admin access required")
    try:
        if not redis_client:
            return {"status": "error", "error": "Redis is not configured."}
        q_video = redis_client.llen("queue:video_jobs")
        q_proc = redis_client.llen("queue:video_jobs_processing")
        q_dead = redis_client.llen("queue:dead_letter")

        total = int(redis_client.get("metrics:jobs:total") or 0)
        failed = int(redis_client.get("metrics:jobs:failed") or 0)

        wait_times = redis_client.lrange("metrics:jobs:wait_times", 0, 99)
        process_times = redis_client.lrange("metrics:jobs:process_times", 0, 99)

        avg_wait = sum(float(t) for t in wait_times) / len(wait_times) if wait_times else 0
        avg_process = sum(float(t) for t in process_times) / len(process_times) if process_times else 0

        failure_rate = (failed / total * 100) if total > 0 else 0

        fail_script = int(redis_client.get("metrics:failures:stage:script") or 0)
        fail_assets = int(redis_client.get("metrics:failures:stage:assets") or 0)
        fail_assembly = int(redis_client.get("metrics:failures:stage:assembly") or 0)
        fail_upload = int(redis_client.get("metrics:failures:stage:upload") or 0)

        return {
            "queues": {"pending": q_video, "processing": q_proc, "dead_letter": q_dead},
            "performance": {
                "total_jobs": total,
                "failed_jobs": failed,
                "failure_rate_percent": round(failure_rate, 2),
                "avg_wait_time_seconds": round(avg_wait, 2),
                "avg_process_time_seconds": round(avg_process, 2)
            },
            "failures_by_stage": {
                "script": fail_script, "assets": fail_assets,
                "assembly": fail_assembly, "upload": fail_upload
            },
            "status": "healthy"
        }
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="Failed to retrieve metrics")


@app.get("/api/admin/overview")
async def admin_overview(admin=Depends(get_admin_user)):
    try:
        jobs_res = supabase.table("jobs").select("*").order("created_at", desc=True).limit(500).execute()
        videos_res = supabase.table("videos").select("*").order("created_at", desc=True).limit(500).execute()
        users_res = supabase.auth.admin.list_users()
        users = [
            {
                "id": str(u.id),
                "email": u.email,
                "created_at": u.created_at.isoformat() if u.created_at else None,
                "billing": _billing_metadata(u),
                "last_ip": _get_user_ip(str(u.id)),
                "is_banned": _is_ip_banned(_get_user_ip(str(u.id)) or "") if _get_user_ip(str(u.id)) else False,
                "is_admin_granted": bool((getattr(u, "app_metadata", None) or {}).get("is_admin")),
            }
            for u in users_res
        ]
        return {"users": users, "jobs": jobs_res.data or [], "videos": videos_res.data or []}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch admin data: {str(e)}")


class BanIPRequest(BaseModel):
    ip: str
    reason: str = ""


@app.get("/api/admin/banned-ips")
async def list_banned_ips(admin=Depends(get_admin_user)):
    return {"banned_ips": _get_all_banned_ips()}


@app.post("/api/admin/ban-ip")
async def ban_ip_endpoint(body: BanIPRequest, admin=Depends(get_admin_user)):
    if not body.ip or body.ip == "unknown":
        raise HTTPException(status_code=400, detail="Invalid IP address.")
    _ban_ip(body.ip, body.reason, getattr(admin, "email", "admin"))
    return {"message": f"IP {body.ip} has been banned."}


@app.delete("/api/admin/ban-ip/{ip}")
async def unban_ip_endpoint(ip: str, admin=Depends(get_admin_user)):
    _unban_ip(ip)
    return {"message": f"IP {ip} has been unbanned."}


class AdminAssignPlanRequest(BaseModel):
    user_id: str
    plan_id: str
    duration_days: int | None = None


@app.post("/api/admin/assign-plan")
async def admin_assign_plan(body: AdminAssignPlanRequest, admin=Depends(get_admin_user)):
    plan = PLAN_DEFINITIONS.get(body.plan_id)
    if not plan:
        raise HTTPException(status_code=400, detail="Invalid plan ID")

    try:
        user_resp = supabase.auth.admin.get_user_by_id(body.user_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"User not found: {str(e)}")

    if not user_resp.user:
        raise HTTPException(status_code=404, detail="User not found")

    duration = body.duration_days or plan.get("duration_days", 30)
    period_end = (datetime.now(timezone.utc) + timedelta(days=duration)).isoformat()
    now = _utc_now_iso()

    current_metadata = getattr(user_resp.user, "app_metadata", None) or {}
    _update_user_billing(
        body.user_id,
        current_metadata,
        {
            "billing_plan": body.plan_id,
            "billing_status": "active",
            "billing_payment_type": "admin_grant",
            "billing_current_period_end": period_end,
            "billing_currency": plan["currency"],
            "billing_amount": plan["amount"],
            "billing_paid_at": now,
            "billing_email": getattr(user_resp.user, "email", None),
            "billing_updated_at": now,
        },
    )

    return {
        "message": f"Plan '{plan['name']}' assigned successfully.",
        "user_email": getattr(user_resp.user, "email", None),
        "plan": plan["name"],
        "expires_at": period_end,
    }


class AdminEmailRequest(BaseModel):
    email: str


@app.post("/api/admin/add-admin")
async def add_admin(body: AdminEmailRequest, admin=Depends(get_admin_user)):
    email = body.email.strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Email is required")

    try:
        all_users = supabase.auth.admin.list_users()
        target = next((u for u in all_users if (u.email or "").lower() == email), None)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to list users: {str(e)}")

    if not target:
        raise HTTPException(status_code=404, detail=f"No account found for {email}")

    if email in ADMIN_EMAILS:
        raise HTTPException(status_code=400, detail="This user is already a root admin (set via environment variable)")

    current_metadata = getattr(target, "app_metadata", None) or {}
    if current_metadata.get("is_admin"):
        raise HTTPException(status_code=400, detail="This user already has admin access")

    supabase.auth.admin.update_user_by_id(str(target.id), {"app_metadata": {**current_metadata, "is_admin": True}})
    return {"message": f"{email} has been granted admin access.", "user_id": str(target.id), "email": email}


@app.delete("/api/admin/remove-admin/{user_id}")
async def remove_admin(user_id: str, admin=Depends(get_admin_user)):
    try:
        user_resp = supabase.auth.admin.get_user_by_id(user_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail=f"User not found: {str(e)}")

    if not user_resp.user:
        raise HTTPException(status_code=404, detail="User not found")

    email = (getattr(user_resp.user, "email", "") or "").lower()
    if email in ADMIN_EMAILS:
        raise HTTPException(status_code=400, detail="Cannot revoke root admin access (set via environment variable)")

    current_metadata = getattr(user_resp.user, "app_metadata", None) or {}
    updated = {**current_metadata, "is_admin": False}
    supabase.auth.admin.update_user_by_id(user_id, {"app_metadata": updated})
    return {"message": f"Admin access revoked for {email}"}


_TEMPLATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates.json")


def _read_templates():
    with open(_TEMPLATES_FILE) as f:
        return json.load(f)


def _write_templates(templates):
    with open(_TEMPLATES_FILE, "w") as f:
        json.dump(templates, f, indent=2)


class TemplateRequest(BaseModel):
    niche: str
    label: str
    emoji: str = "🎬"
    theme: str = "slate"
    segments: int = 7
    script_prompt: str
    hook_visual_queries: list[str]
    hashtags: list[str] = []


@app.get("/api/admin/templates")
async def list_templates(admin=Depends(get_admin_user)):
    return _read_templates()


@app.post("/api/admin/templates")
async def create_template(data: TemplateRequest, admin=Depends(get_admin_user)):
    if not re.match(r"^[a-z][a-z0-9_]*$", data.niche):
        raise HTTPException(400, "Niche ID must be lowercase letters, digits, and underscores, starting with a letter")
    templates = _read_templates()
    if any(t["niche"] == data.niche for t in templates):
        raise HTTPException(400, f"Template '{data.niche}' already exists")
    tmpl = {
        "niche": data.niche, "label": data.label, "emoji": data.emoji,
        "theme": data.theme, "segments": data.segments,
        "script_prompt": data.script_prompt,
        "hook_visual_queries": data.hook_visual_queries,
        "hashtags": data.hashtags, "is_builtin": False,
    }
    templates.append(tmpl)
    _write_templates(templates)
    return tmpl


@app.delete("/api/admin/templates/{niche}")
async def delete_template(niche: str, admin=Depends(get_admin_user)):
    templates = _read_templates()
    tmpl = next((t for t in templates if t["niche"] == niche), None)
    if not tmpl:
        raise HTTPException(404, f"Template '{niche}' not found")
    if tmpl.get("is_builtin"):
        raise HTTPException(400, "Built-in templates cannot be deleted")
    _write_templates([t for t in templates if t["niche"] != niche])
    return {"message": f"Template '{niche}' deleted"}

if _JOB_QUEUE_BACKEND != "redis":
    # Local SQLite mode: serve the Phase 8 FastAPI app without Redis/Supabase/Mangum.
    from backend.local_app import app  # noqa: E402, F811
    handler = None
else:
    from mangum import Mangum  # noqa: E402
    handler = Mangum(app)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
