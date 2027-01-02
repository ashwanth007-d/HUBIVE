"""Local SQLite-backed FastAPI application routes for HUBIVE (Phase 8).

Reuses Phase 3–7 modules exclusively (SQLAlchemy models, JWT auth, SQLite job
queue, idempotent CreditLedger, OpenRouter usage logs, unified local/S3 storage).
Zero Redis or Supabase dependencies.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import jwt
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.auth import (
    JWT_ALGORITHM,
    _get_jwt_secret,
    create_registration_invite,
    get_admin_user,
    get_client_ip,
    get_current_user,
    is_admin_email,
    is_effective_admin,
    normalize_email,
    serialize_invite,
)
from backend.config import PROJECT_ROOT, settings
from backend.db import SessionLocal, check_db_connection, get_db
from backend.engine_adapter import LANGUAGE_MAP, normalize_niche
from backend.job_queue import (
    InsufficientCreditsError,
    SQLiteJobQueue,
    get_trial_credit_balance,
)
from backend.models import (
    AIUsageLog,
    BannedIP,
    Job,
    RegistrationInvite,
    Subscription,
    Template,
    User,
    UserProfile,
    Video,
    utc_now,
)
from backend.storage import (
    InvalidStoragePathError,
    StorageError,
    generate_s3_presigned_url,
    resolve_local_file,
    validate_safe_filename,
    validate_safe_segment,
)

router = APIRouter()

CANCEL_PROGRESS_CUTOFF = 50
MEDIA_TOKEN_EXPIRE_SECONDS = 900  # 15 minutes
_UUID_LIKE_RE = re.compile(r"^[0-9a-fA-F\-]{8,64}$")

BUILTIN_TEMPLATES: dict[str, list[str]] = {
    "money": [
        "₹500 to ₹1 Lakh Challenge",
        "Lazy Side Hustles 2026",
        "Savings Account Mistakes",
        "Instagram Reels Income",
        "Daily Paying Apps",
        "Zero to 1 Crore Plan",
        "Hidden Tax Saving Tricks",
        "Middle Class Investments",
        "Credit Card Traps",
        "No Spending Challenge",
    ],
    "healthy_foods": [
        "5 Morning Habits That Boost Energy",
        "Foods That Quietly Ruin Your Sleep",
        "Why Drinking Water First Thing Works",
        "Simple Protein Swaps for Fat Loss",
        "Best Anti-Inflammatory Foods Daily",
        "Hidden Sugar Traps in Healthy Snacks",
        "Gut Health Foods You Need Now",
        "Late Night Eating Myths Busted",
    ],
    "creepy_story_telling": [
        "The 3 AM Text Message Nobody Sent",
        "Footsteps Above an Empty Apartment",
        "The Security Camera That Recorded Tomorrow",
        "Why the Elevator Stopped at Floor 13",
        "The Voicemail From My Own Number",
        "The Missing Room in the Old Hotel",
        "Never Answer a Knock After Midnight",
    ],
    "custom": [
        "3 Mind-Blowing Facts You Didn't Know",
        "One Simple Rule That Changes Your Focus",
        "How Small Daily Habits Compound Fast",
        "The Science Behind Instant First Impressions",
    ],
}

PLAN_DEFINITIONS: dict[str, dict[str, Any]] = {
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
        "features": ["3 videos per day", "All 4 niches", "7-day access", "YouTube-safe output"],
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
        "features": ["3 videos per day", "All 4 niches", "30-day access", "YouTube-safe output"],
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
        "original_price_label_usd": "$119.99",
        "amount_usd": 9499,
        "description": "Quarterly pack for consistent creators.",
        "highlight": "Best Savings",
        "features": ["3 videos per day", "All 4 niches", "90-day access", "Priority support"],
        "duration_days": 90,
    },
    "6_months": {
        "id": "6_months",
        "name": "6 Months",
        "price_label": "₹14,999",
        "original_price_label": "₹17,999",
        "amount": 1499900,
        "currency": "INR",
        "price_label_usd": "$179.99",
        "original_price_label_usd": "$214.99",
        "amount_usd": 17999,
        "description": "Long-term studio access with maximum savings.",
        "highlight": "Studio",
        "features": ["3 videos per day", "All 4 niches", "180-day access", "Priority support"],
        "duration_days": 180,
    },
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    u = _ensure_utc(dt)
    return u.isoformat() if u else None


def _get_queue(request: Request) -> SQLiteJobQueue:
    q = getattr(request.app.state, "job_queue", None)
    if q is not None:
        return q
    return SQLiteJobQueue(SessionLocal)


def _active_subscription(db: Session, user_id: str) -> Optional[Subscription]:
    now = utc_now()
    subs = db.scalars(
        select(Subscription)
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.updated_at.desc())
    ).all()
    for sub in subs:
        if sub.status == "active" and sub.current_period_end and _ensure_utc(sub.current_period_end) >= now:
            return sub
    return None


def _ever_purchased(db: Session, user_id: str) -> bool:
    sub = db.scalar(
        select(Subscription.id)
        .where(Subscription.user_id == user_id, Subscription.plan_id != "free")
        .limit(1)
    )
    return sub is not None


def _billing_summary(db: Session, user: User) -> dict[str, Any]:
    active = _active_subscription(db, user.id)
    if active is not None:
        plan_def = PLAN_DEFINITIONS.get(active.plan_id)
        return {
            "plan_id": active.plan_id,
            "plan_name": plan_def["name"] if plan_def else active.plan_id,
            "status": active.status,
            "is_active": True,
            "payment_type": active.payment_type,
            "currency": active.currency,
            "amount": active.amount,
            "current_period_end": _iso(active.current_period_end),
            "paid_at": _iso(active.paid_at),
        }
    return {
        "plan_id": "free",
        "plan_name": "Free Trial",
        "status": "inactive",
        "is_active": False,
        "payment_type": None,
        "currency": "INR",
        "amount": 0,
        "current_period_end": None,
        "paid_at": None,
    }


def _trial_status(db: Session, user: User) -> dict[str, Any]:
    bal = get_trial_credit_balance(db, user.id, free_trial_limit=settings.free_trial_limit)
    ever = _ever_purchased(db, user.id)
    return {
        "trial_used": bal["used"],
        "trial_limit": bal["limit"],
        "trial_remaining": bal["remaining"],
        "trial_exhausted": bal["remaining"] <= 0,
        "ever_purchased": ever,
        "eligible": (not ever) and bal["remaining"] > 0,
    }


def _day_start_utc(offset_header: Optional[str]) -> datetime:
    now_utc = utc_now()
    try:
        offset_min = int(offset_header or "0")
        if abs(offset_min) > 14 * 60:
            offset_min = 0
    except ValueError:
        offset_min = 0
    local_now = now_utc - timedelta(minutes=offset_min)
    local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    return local_start + timedelta(minutes=offset_min)


def _validate_job_id(job_id: str) -> str:
    clean = (job_id or "").strip()
    if not clean or not _UUID_LIKE_RE.fullmatch(clean):
        raise HTTPException(status_code=400, detail="Invalid job ID.")
    return clean


def _create_media_token(job_id: str, user_id: str) -> str:
    now = utc_now()
    payload = {
        "sub": user_id,
        "job_id": job_id,
        "type": "media",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=MEDIA_TOKEN_EXPIRE_SECONDS)).timestamp()),
    }
    return jwt.encode(payload, _get_jwt_secret(), algorithm=JWT_ALGORITHM)


def _verify_media_token(token: str, job_id: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Media link has expired.")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid media link.")
    if payload.get("type") != "media" or payload.get("job_id") != job_id:
        raise HTTPException(status_code=403, detail="Access denied.")
    return payload


def _serialize_job_public(job: Job) -> dict[str, Any]:
    """Serialize a Job without exposing internal filesystem paths."""
    ui_status = "ready" if job.status == "done" else job.status
    return {
        "id": job.id,
        "job_id": job.id,
        "niche": job.niche,
        "custom_niche_name": job.custom_niche_name,
        "template": job.template,
        "language": job.language,
        "status": ui_status,
        "raw_status": job.status,
        "progress": job.progress,
        "title": job.title or "",
        "description": job.description or "",
        "error": job.error or "",
        "has_video": bool(job.status == "done" and job.storage_path),
        "url": f"/api/video/{job.id}" if job.status == "done" and job.storage_path else "",
        "storage_backend": job.storage_backend,
        "created_at": _iso(job.created_at),
        "updated_at": _iso(job.updated_at),
        "completed_at": _iso(job.completed_at),
    }


def _serialize_job_admin(job: Job) -> dict[str, Any]:
    data = _serialize_job_public(job)
    data.update({
        "user_id": job.user_id,
        "status": job.status,  # Admin dashboard expects DB status ("done"/"failed"/"processing"/"queued"/"cancelled")
        "attempts": job.attempts,
        "max_attempts": job.max_attempts,
        "worker_id": job.worker_id,
        "zip_url": f"/api/video/{job.id}" if job.status == "done" and job.storage_path else None,
        "watermark": bool(job.watermark),
        "youtube_status": job.youtube_status,
        "youtube_url": job.youtube_url,
        "youtube_error": job.youtube_error,
    })
    return data


def _serialize_video_public(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "niche": job.niche,
        "template": job.template or job.title or "",
        "title": job.title or job.template or "",
        "description": job.description or "",
        "status": job.status,
        "zip_url": f"/api/video/{job.id}" if job.storage_path else None,
        "created_at": _iso(job.created_at),
        "youtube_status": job.youtube_status,
        "youtube_url": job.youtube_url,
        "youtube_error": job.youtube_error,
    }


def _get_media_base_url(request: Request) -> str:
    if settings.backend_url:
        return settings.backend_url.rstrip("/")
    return str(request.base_url).rstrip("/")


# ---------------------------------------------------------------------------
# Request schemas
# ---------------------------------------------------------------------------

class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    niche: str = Field(..., min_length=1, max_length=64)
    template: Optional[str] = Field(default=None, max_length=500)
    custom_niche_name: Optional[str] = Field(default=None, max_length=120)
    language: Optional[str] = Field(default="en", max_length=16)
    idempotency_key: Optional[str] = Field(default=None, max_length=128)


class ProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = Field(default=None, max_length=120)
    avatar_url: Optional[str] = Field(default=None, max_length=512)


class AdminUserUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_active: Optional[bool] = None
    is_admin: Optional[bool] = None


class AssignPlanRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: Optional[str] = None
    email: Optional[str] = None
    plan_id: str = Field(..., min_length=1, max_length=64)
    duration_days: Optional[int] = Field(default=None, ge=1, le=3650)


class AddAdminRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., max_length=320)


class BanIPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ip: str = Field(..., min_length=1, max_length=64)
    reason: str = Field(default="", max_length=500)


class CreateInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expires_in_hours: int = Field(default=72, ge=1, le=720)
    note: Optional[str] = Field(default=None, max_length=160)


class TemplateCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    niche: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=120)
    hashtags: list[str] = Field(default_factory=list)
    hook_visual_queries: list[str] = Field(default_factory=list)
    script_prompt: str = Field(default="", max_length=4000)
    segments: int = Field(default=6, ge=3, le=10)


# ---------------------------------------------------------------------------
# Health & Templates
# ---------------------------------------------------------------------------

@router.get("/api/health")
def health_check() -> dict[str, Any]:
    db_ok = False
    try:
        db_ok = check_db_connection()
    except Exception:
        db_ok = False
    return {
        "status": "alive" if db_ok else "degraded",
        "mode": "local_sqlite",
        "database": "ok" if db_ok else "error",
        "storage_backend": settings.storage_backend,
        "embedded_worker": settings.embedded_worker,
        "openrouter_configured": settings.openrouter_configured,
    }


@router.get("/api/templates/{niche}")
def get_templates(niche: str, db: Session = Depends(get_db)) -> dict[str, Any]:
    try:
        norm_niche, _ = normalize_niche(niche)
    except InvalidStoragePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if norm_niche in BUILTIN_TEMPLATES:
        return {"templates": BUILTIN_TEMPLATES[norm_niche]}
    row = db.get(Template, norm_niche)
    if row is not None:
        try:
            cfg = json.loads(row.config_json)
            if isinstance(cfg.get("templates"), list):
                return {"templates": cfg["templates"]}
        except ValueError:
            pass
    return {"templates": BUILTIN_TEMPLATES.get("custom", [])}


# ---------------------------------------------------------------------------
# Profile, Usage, Credits & Billing
# ---------------------------------------------------------------------------

@router.get("/api/profile")
def get_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    profile = current_user.profile
    return {
        "id": current_user.id,
        "email": current_user.email,
        "display_name": profile.display_name if profile else None,
        "avatar_url": profile.avatar_url if profile else None,
        "is_admin": is_effective_admin(current_user),
        "auth_provider": current_user.auth_provider,
        "created_at": _iso(current_user.created_at),
        "billing": _billing_summary(db, current_user),
        "trial_status": _trial_status(db, current_user),
    }


@router.put("/api/profile")
def update_profile(
    body: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user = db.get(User, current_user.id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if user.profile is None:
        user.profile = UserProfile(user_id=user.id)
    if body.display_name is not None:
        user.profile.display_name = body.display_name.strip()[:120]
    if body.avatar_url is not None:
        cleaned_url = body.avatar_url.strip()
        if cleaned_url and not cleaned_url.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="Avatar URL must use http or https.")
        user.profile.avatar_url = cleaned_url[:512] or None
    db.commit()
    db.refresh(user)
    return {
        "message": "Profile updated.",
        "display_name": user.profile.display_name if user.profile else None,
        "avatar_url": user.profile.avatar_url if user.profile else None,
    }


@router.get("/api/free-trial/status")
def get_free_trial_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    status_data = _trial_status(db, current_user)
    return {
        **status_data,
        "has_active_plan": _active_subscription(db, current_user.id) is not None,
    }


@router.get("/api/billing/plans")
def get_billing_plans(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    plans = [
        {
            "id": p["id"],
            "name": p["name"],
            "price_label": p["price_label"],
            "original_price_label": p["original_price_label"],
            "currency": "INR",
            "description": p["description"],
            "highlight": p["highlight"],
            "features": p["features"],
            "duration_days": p["duration_days"],
            "configured": False,
        }
        for p in PLAN_DEFINITIONS.values()
    ]
    return {
        "gateway": "razorpay",
        "razorpay_configured": False,
        "plans": plans,
        "current_plan": _billing_summary(db, current_user),
        "trial_status": _trial_status(db, current_user),
        "detected_currency": "INR",
    }


@router.post("/api/billing/checkout")
@router.post("/api/billing/confirm")
@router.post("/api/billing/request-plan")
def billing_unconfigured_local(_current_user: User = Depends(get_current_user)) -> None:
    raise HTTPException(
        status_code=503,
        detail="Razorpay billing is not configured in local mode. Admins can assign plans manually.",
    )


@router.get("/api/usage/today")
def get_today_usage(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    if is_effective_admin(current_user):
        return {"used": 0, "limit": 9999, "remaining": 9999, "is_admin": True}
    day_start = _day_start_utc(request.headers.get("x-timezone-offset"))
    used = db.scalar(
        select(func.count(Job.id)).where(
            Job.user_id == current_user.id,
            Job.created_at >= day_start,
            Job.status.notin_(("cancelled", "failed")),
        )
    ) or 0
    return {
        "used": int(used),
        "limit": settings.daily_video_limit,
        "remaining": max(0, settings.daily_video_limit - int(used)),
    }


# ---------------------------------------------------------------------------
# Video Generation, Job Status & Cancellation
# ---------------------------------------------------------------------------

@router.post("/api/generate")
@router.post("/generate-video")
def generate_video(
    request: Request,
    body: GenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user_id = current_user.id
    admin = is_effective_admin(current_user)
    is_free_trial = False

    # Enforce plan / free-trial / daily quota authoritatively on backend
    if not admin:
        active_sub = _active_subscription(db, user_id)
        if active_sub is None:
            if _ever_purchased(db, user_id):
                raise HTTPException(
                    status_code=403,
                    detail="An active plan is required to generate videos. Please subscribe.",
                )
            trial = _trial_status(db, current_user)
            if trial["trial_remaining"] <= 0:
                raise HTTPException(
                    status_code=403,
                    detail=f"Your {settings.free_trial_limit} free trial videos have been used. Please subscribe to continue.",
                )
            is_free_trial = True
        else:
            day_start = _day_start_utc(request.headers.get("x-timezone-offset"))
            used_today = db.scalar(
                select(func.count(Job.id)).where(
                    Job.user_id == user_id,
                    Job.created_at >= day_start,
                    Job.status.notin_(("cancelled", "failed")),
                )
            ) or 0
            if int(used_today) >= settings.daily_video_limit:
                raise HTTPException(
                    status_code=429,
                    detail=f"Daily video limit ({settings.daily_video_limit}) reached.",
                )

        active_count = db.scalar(
            select(func.count(Job.id)).where(
                Job.user_id == user_id,
                Job.status.in_(("queued", "processing")),
            )
        ) or 0
        if int(active_count) >= 2:
            raise HTTPException(
                status_code=429,
                detail="You already have too many active generation jobs in progress.",
            )

    try:
        norm_niche, norm_custom = normalize_niche(body.niche, body.custom_niche_name)
    except InvalidStoragePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    lang = (body.language or "en").strip().lower()
    if lang not in LANGUAGE_MAP:
        lang = "en"
    script_lang = LANGUAGE_MAP[lang]

    queue = _get_queue(request)
    try:
        job, created = queue.enqueue_job(
            user_id=user_id,
            niche=norm_niche,
            custom_niche_name=norm_custom,
            template=body.template,
            language=lang,
            script_language=script_lang,
            watermark=is_free_trial,
            idempotency_key=body.idempotency_key,
            storage_backend=settings.storage_backend,
            deduct_credit=is_free_trial,
            free_trial_limit=settings.free_trial_limit,
        )
    except InsufficientCreditsError as exc:
        raise HTTPException(status_code=403, detail=str(exc))

    return {
        "message": "Job enqueued successfully." if created else "Job already enqueued.",
        "job_id": job.id,
        "status": "queued" if job.status == "queued" else job.status,
        "estimated_wait_seconds": 60,
    }


@router.get("/api/status/job/{job_id}")
def get_job_status(
    job_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clean_id = _validate_job_id(job_id)
    job = db.get(Job, clean_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.user_id != current_user.id and not is_effective_admin(current_user):
        # Consistent 404 prevents leaking whether another user's job exists.
        raise HTTPException(status_code=404, detail="Job not found.")
    return _serialize_job_public(job)


@router.get("/api/status/{niche}")
def get_niche_status(
    niche: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    try:
        norm_niche, _ = normalize_niche(niche)
    except InvalidStoragePathError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    job = db.scalar(
        select(Job)
        .where(Job.user_id == current_user.id, Job.niche == norm_niche)
        .order_by(Job.created_at.desc())
        .limit(1)
    )
    if job is None:
        return {"status": "idle", "progress": 0}
    return _serialize_job_public(job)


@router.post("/api/cancel/job/{job_id}")
def cancel_job(
    job_id: str,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clean_id = _validate_job_id(job_id)
    job = db.get(Job, clean_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")

    admin = is_effective_admin(current_user)
    if job.user_id != current_user.id and not admin:
        raise HTTPException(status_code=403, detail="You do not have access to cancel this job.")

    if job.status == "cancelled":
        return {"status": "cancelled", "progress": job.progress, "message": "Job is already cancelled."}
    if job.status == "done":
        raise HTTPException(status_code=409, detail="Job is already complete and cannot be cancelled.")
    if job.status == "failed":
        raise HTTPException(status_code=409, detail="Job has already failed and cannot be cancelled.")
    if not admin and job.progress > CANCEL_PROGRESS_CUTOFF:
        raise HTTPException(status_code=409, detail="Cancellation window closed after 50% progress.")

    queue = _get_queue(request)
    cancelled = queue.cancel_job(clean_id, reason="Video Cancelled in Mid-of-Generation")
    if not cancelled:
        raise HTTPException(status_code=409, detail="Job could not be cancelled in its current state.")

    return {
        "status": "cancelled",
        "progress": job.progress,
        "message": "Video Cancelled in Mid-of-Generation",
    }


# ---------------------------------------------------------------------------
# Video History, Preview & Authorized Download
# ---------------------------------------------------------------------------

@router.get("/api/my-videos")
def get_my_videos(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    jobs = db.scalars(
        select(Job)
        .where(Job.user_id == current_user.id, Job.status == "done")
        .order_by(Job.created_at.desc())
        .limit(50)
    ).all()
    return {"videos": [_serialize_video_public(j) for j in jobs]}


@router.get("/api/video/{job_id}")
@router.get("/video/{job_id}")
def get_video_access_url(
    job_id: str,
    request: Request,
    download: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clean_id = _validate_job_id(job_id)
    job = db.get(Job, clean_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Video not found.")
    if job.user_id != current_user.id and not is_effective_admin(current_user):
        raise HTTPException(status_code=403, detail="Access denied.")
    if job.status != "done" or not job.storage_path:
        raise HTTPException(status_code=404, detail="Video file is not ready yet.")

    if job.storage_backend == "s3":
        try:
            presigned = generate_s3_presigned_url(
                job.storage_path,
                download=download,
                filename=Path(job.storage_path).name,
                expires_in=3600,
            )
            return {"url": presigned, "expires_in": 3600, "backend": "s3"}
        except StorageError:
            raise HTTPException(status_code=500, detail="Failed to generate download URL.")

    # Local storage: return a short-lived signed URL scoped strictly to this job_id
    # so HTML5 <video src> and fetch() work securely without exposing disk paths.
    try:
        resolved = resolve_local_file(job.storage_path)
    except InvalidStoragePathError:
        raise HTTPException(status_code=400, detail="Invalid stored video path.")
    if resolved is None:
        raise HTTPException(status_code=404, detail="Video file not found on disk.")

    media_token = _create_media_token(job.id, current_user.id)
    dl_flag = "1" if download else "0"
    base = _get_media_base_url(request)
    signed_url = f"{base}/api/media/{job.id}?token={media_token}&download={dl_flag}"
    return {"url": signed_url, "expires_in": MEDIA_TOKEN_EXPIRE_SECONDS, "backend": "local"}


@router.get("/api/media/{job_id}")
def stream_local_media(
    job_id: str,
    token: str = Query(..., min_length=10),
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    clean_id = _validate_job_id(job_id)
    _verify_media_token(token, clean_id)
    job = db.get(Job, clean_id)
    if job is None or job.status != "done" or not job.storage_path:
        raise HTTPException(status_code=404, detail="Video not found.")
    if job.storage_backend == "s3":
        try:
            url = generate_s3_presigned_url(job.storage_path, download=download, expires_in=300)
            return RedirectResponse(url=url)
        except StorageError:
            raise HTTPException(status_code=500, detail="Failed to generate download URL.")

    try:
        resolved = resolve_local_file(job.storage_path)
    except InvalidStoragePathError:
        raise HTTPException(status_code=400, detail="Invalid download request.")
    if resolved is None:
        raise HTTPException(status_code=404, detail="File not found.")

    safe_name = resolved.name
    disposition = "attachment" if download else "inline"
    return FileResponse(
        path=str(resolved),
        media_type="video/mp4",
        filename=safe_name if download else None,
        headers={"Content-Disposition": f'{disposition}; filename="{safe_name}"'},
    )


@router.get("/api/local_download/{niche}/{filename}")
def local_download(
    niche: str,
    filename: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        safe_niche = validate_safe_segment(niche)
        safe_file = validate_safe_filename(filename)
    except InvalidStoragePathError:
        raise HTTPException(status_code=400, detail="Invalid download request.")

    rel_path = f"{safe_niche}/{safe_file}"
    if not is_effective_admin(current_user):
        owned = db.scalar(
            select(Job.id).where(
                Job.user_id == current_user.id,
                Job.status == "done",
                Job.storage_path == rel_path,
            )
        )
        if owned is None:
            raise HTTPException(status_code=403, detail="Access denied.")

    try:
        resolved = resolve_local_file(rel_path)
    except InvalidStoragePathError:
        raise HTTPException(status_code=400, detail="Invalid download request.")
    if resolved is None:
        raise HTTPException(status_code=404, detail="File not found.")

    media_type = "video/mp4" if safe_file.lower().endswith(".mp4") else "application/zip"
    return FileResponse(
        path=str(resolved),
        media_type=media_type,
        filename=safe_file,
        headers={"Content-Disposition": f'attachment; filename="{safe_file}"'},
    )


# ---------------------------------------------------------------------------
# Admin Dashboard & Management (Server-Side Auth Required on Every Route)
# ---------------------------------------------------------------------------

@router.get("/api/metrics")
def get_metrics(
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    counts = dict(
        db.execute(select(Job.status, func.count(Job.id)).group_by(Job.status)).all()
    )
    total_tokens = db.scalar(select(func.coalesce(func.sum(AIUsageLog.total_tokens), 0))) or 0
    total_cost = db.scalar(select(func.coalesce(func.sum(AIUsageLog.estimated_cost_usd), 0.0))) or 0.0
    return {
        "queue_depth": {
            "video_jobs": int(counts.get("queued", 0)),
            "processing": int(counts.get("processing", 0)),
            "dead_letter": int(counts.get("failed", 0)),
        },
        "metrics": {
            "total_jobs": sum(int(v) for v in counts.values()),
            "done_jobs": int(counts.get("done", 0)),
            "failed_jobs": int(counts.get("failed", 0)),
            "cancelled_jobs": int(counts.get("cancelled", 0)),
            "ai_total_tokens": int(total_tokens),
            "ai_estimated_cost_usd": round(float(total_cost), 6),
        },
    }


@router.get("/api/admin/overview")
def admin_overview(
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    banned_set = set(db.scalars(select(BannedIP.ip)).all())
    users = db.scalars(select(User).order_by(User.created_at.desc()).limit(500)).all()
    jobs = db.scalars(select(Job).order_by(Job.created_at.desc()).limit(500)).all()
    videos = db.scalars(select(Video).order_by(Video.created_at.desc()).limit(500)).all()

    return {
        "users": [
            {
                "id": u.id,
                "email": u.email,
                "display_name": u.profile.display_name if u.profile else None,
                "is_active": bool(u.is_active),
                "created_at": _iso(u.created_at),
                "billing": _billing_summary(db, u),
                "last_ip": u.profile.last_ip if u.profile else None,
                "is_banned": bool(u.profile and u.profile.last_ip in banned_set),
                "is_admin_granted": is_effective_admin(u),
            }
            for u in users
        ],
        "jobs": [_serialize_job_admin(j) for j in jobs],
        "videos": [
            {
                "id": v.id,
                "job_id": v.job_id,
                "user_id": v.user_id,
                "niche": v.niche,
                "topic": v.topic,
                "title": v.title,
                "content_hash": v.content_hash,
                "created_at": _iso(v.created_at),
            }
            for v in videos
        ],
    }


@router.get("/api/admin/users")
def admin_list_users(
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    users = db.scalars(select(User).order_by(User.created_at.desc()).limit(500)).all()
    return {
        "users": [
            {
                "id": u.id,
                "email": u.email,
                "is_active": bool(u.is_active),
                "is_admin": is_effective_admin(u),
                "created_at": _iso(u.created_at),
                "billing": _billing_summary(db, u),
                "trial_status": _trial_status(db, u),
            }
            for u in users
        ]
    }


@router.patch("/api/admin/users/{user_id}")
def admin_update_user(
    user_id: str,
    body: AdminUserUpdateRequest,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if body.is_active is False and target.id == admin.id:
        raise HTTPException(status_code=400, detail="You cannot deactivate your own account.")
    if body.is_admin is False and (target.id == admin.id or is_admin_email(target.email)):
        raise HTTPException(status_code=400, detail="Cannot revoke root or self admin privileges.")
    if body.is_active is not None:
        target.is_active = body.is_active
    if body.is_admin is not None:
        target.is_admin = body.is_admin
    db.commit()
    return {
        "id": target.id,
        "email": target.email,
        "is_active": bool(target.is_active),
        "is_admin": is_effective_admin(target),
    }


@router.get("/api/admin/jobs")
def admin_list_jobs(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    stmt = select(Job).order_by(Job.created_at.desc()).limit(500)
    if status_filter and status_filter in {"queued", "processing", "done", "failed", "cancelled"}:
        stmt = stmt.where(Job.status == status_filter)
    jobs = db.scalars(stmt).all()
    return {"jobs": [_serialize_job_admin(j) for j in jobs]}


@router.post("/api/admin/assign-plan")
def admin_assign_plan(
    body: AssignPlanRequest,
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    plan = PLAN_DEFINITIONS.get(body.plan_id)
    if plan is None and body.plan_id != "free":
        raise HTTPException(status_code=400, detail="Unknown plan_id.")

    target: Optional[User] = None
    if body.user_id:
        target = db.get(User, body.user_id)
    elif body.email:
        target = db.scalar(select(User).where(User.email == normalize_email(body.email)))
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    now = utc_now()
    expires_at: Optional[datetime] = None
    plan_name = "Free Trial"
    if body.plan_id == "free":
        # Deactivate active subscriptions
        for sub in db.scalars(select(Subscription).where(Subscription.user_id == target.id, Subscription.status == "active")).all():
            sub.status = "cancelled"
        db.commit()
    else:
        days = int(body.duration_days) if body.duration_days else int(plan["duration_days"])
        expires_at = now + timedelta(days=days)
        plan_name = plan["name"]
        db.add(
            Subscription(
                user_id=target.id,
                plan_id=plan["id"],
                status="active",
                payment_type="manual_admin",
                currency="INR",
                amount=0,
                current_period_end=expires_at,
                paid_at=now,
            )
        )
        db.commit()

    return {
        "message": "Plan assigned successfully.",
        "user_id": target.id,
        "user_email": target.email,
        "plan": plan_name,
        "expires_at": _iso(expires_at),
        "billing": _billing_summary(db, target),
    }


@router.post("/api/admin/add-admin")
def admin_add_admin(
    body: AddAdminRequest,
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = db.scalar(select(User).where(User.email == normalize_email(body.email)))
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    target.is_admin = True
    db.commit()
    return {"message": f"Granted admin access to {target.email}.", "user_id": target.id, "is_admin": True}


@router.delete("/api/admin/remove-admin/{user_id}")
def admin_remove_admin(
    user_id: str,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == admin.id or is_admin_email(target.email):
        raise HTTPException(status_code=400, detail="Cannot revoke root or self admin privileges.")
    target.is_admin = False
    db.commit()
    return {"message": f"Revoked admin access for {target.email}.", "user_id": target.id, "is_admin": False}


@router.get("/api/admin/banned-ips")
def admin_list_banned_ips(
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.scalars(select(BannedIP).order_by(BannedIP.banned_at.desc())).all()
    return {
        "banned_ips": [
            {"ip": r.ip, "reason": r.reason, "banned_by": r.banned_by, "banned_at": _iso(r.banned_at)}
            for r in rows
        ]
    }


@router.post("/api/admin/ban-ip")
def admin_ban_ip(
    body: BanIPRequest,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    ip = body.ip.strip()
    existing = db.get(BannedIP, ip)
    if existing is None:
        db.add(BannedIP(ip=ip, reason=body.reason.strip(), banned_by=admin.email))
    else:
        existing.reason = body.reason.strip()
        existing.banned_by = admin.email
        existing.banned_at = utc_now()
    db.commit()
    return {"message": f"Banned IP {ip}.", "ip": ip}


@router.delete("/api/admin/ban-ip/{ip}")
def admin_unban_ip(
    ip: str,
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    existing = db.get(BannedIP, ip.strip())
    if existing is not None:
        db.delete(existing)
        db.commit()
    return {"message": f"Unbanned IP {ip}.", "ip": ip}


def _seed_templates_if_empty(db: Session) -> None:
    if db.scalar(select(func.count(Template.niche))) or 0:
        return
    tfile = PROJECT_ROOT / "templates.json"
    if not tfile.is_file():
        return
    try:
        items = json.loads(tfile.read_text(encoding="utf-8"))
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("niche"):
                    db.add(
                        Template(
                            niche=str(item["niche"]),
                            display_name=str(item.get("display_name") or item["niche"]),
                            config_json=json.dumps(item),
                            is_builtin=bool(item.get("builtin", False)),
                        )
                    )
            db.commit()
    except Exception:
        db.rollback()


@router.get("/api/admin/templates")
def admin_list_templates(
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    _seed_templates_if_empty(db)
    rows = db.scalars(select(Template).order_by(Template.niche.asc())).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            cfg = json.loads(r.config_json)
        except ValueError:
            cfg = {}
        out.append({"niche": r.niche, "display_name": r.display_name, "builtin": r.is_builtin, **cfg})
    return out


@router.post("/api/admin/templates", status_code=status.HTTP_201_CREATED)
def admin_create_template(
    body: TemplateCreateRequest,
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    _seed_templates_if_empty(db)
    niche = body.niche.strip().lower().replace(" ", "_")
    if db.get(Template, niche) is not None:
        raise HTTPException(status_code=409, detail="Template niche already exists.")
    cfg = {
        "niche": niche,
        "display_name": body.display_name.strip(),
        "hashtags": body.hashtags,
        "hook_visual_queries": body.hook_visual_queries,
        "script_prompt": body.script_prompt,
        "segments": body.segments,
        "builtin": False,
    }
    db.add(Template(niche=niche, display_name=cfg["display_name"], config_json=json.dumps(cfg), is_builtin=False))
    db.commit()
    return cfg


@router.delete("/api/admin/templates/{niche}")
def admin_delete_template(
    niche: str,
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    row = db.get(Template, niche.strip().lower())
    if row is None:
        raise HTTPException(status_code=404, detail="Template not found.")
    if row.is_builtin:
        raise HTTPException(status_code=400, detail="Built-in templates cannot be deleted.")
    db.delete(row)
    db.commit()
    return {"message": f"Deleted template {niche}."}


@router.post("/api/admin/invites", status_code=status.HTTP_201_CREATED)
def admin_create_invite(
    body: CreateInviteRequest,
    admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    raw_token, row = create_registration_invite(
        db,
        created_by_user_id=admin.id,
        expires_in_hours=body.expires_in_hours,
        note=body.note,
    )
    # Return the raw invitation code once; it is never stored or logged.
    return {
        "invite_code": raw_token,
        "invite": serialize_invite(row),
    }


@router.get("/api/admin/invites")
def admin_list_invites(
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    rows = db.scalars(
        select(RegistrationInvite).order_by(RegistrationInvite.created_at.desc()).limit(200)
    ).all()
    return {"invites": [serialize_invite(r) for r in rows]}


@router.delete("/api/admin/invites/{invite_id}")
def admin_revoke_invite(
    invite_id: str,
    _admin: User = Depends(get_admin_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    clean_id = _validate_job_id(invite_id)
    row = db.get(RegistrationInvite, clean_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Invitation not found.")
    if row.used_at is not None:
        raise HTTPException(status_code=409, detail="Invitation has already been used.")
    if row.revoked_at is None:
        row.revoked_at = utc_now()
        db.commit()
    return {"invite": serialize_invite(row)}
