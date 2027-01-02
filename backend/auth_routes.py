"""FastAPI router for local email/password authentication endpoints.

Endpoints:
- POST /api/auth/register
- POST /api/auth/login
- GET  /api/auth/me
- POST /api/auth/refresh
- POST /api/auth/logout
- GET  /api/auth/providers
"""

from __future__ import annotations

import hmac
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.auth import (
    GENERIC_LOGIN_ERROR,
    _ensure_utc,
    check_and_record_registration_attempt,
    check_login_allowed,
    create_access_token,
    get_client_ip,
    get_current_user,
    hash_invite_email,
    hash_invite_token,
    hash_password,
    is_admin_email,
    issue_refresh_token,
    login_rate_limiter,
    normalize_email,
    record_login_failure,
    reset_login_failures,
    revoke_refresh_token,
    rotate_refresh_token,
    serialize_user,
    validate_email,
    validate_password,
    verify_password,
)
from backend.config import settings
from backend.db import get_db
from backend.models import RegistrationInvite, User, UserProfile, utc_now

router = APIRouter(prefix="/api/auth", tags=["auth"])


class RegisterRequest(BaseModel):
    # Extra fields (e.g. client-supplied `is_admin`) are rejected outright.
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., max_length=320)
    password: str = Field(..., min_length=1, max_length=128)
    display_name: Optional[str] = Field(default=None, max_length=120)
    invite_code: Optional[str] = Field(default=None, max_length=128)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(..., max_length=320)
    password: str = Field(..., min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(..., min_length=1, max_length=512)


class LogoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: Optional[str] = Field(default=None, max_length=512)


def _token_response(user: User, access_token: str, expires_in: int, refresh_token: str) -> dict:
    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": expires_in,
        "user": serialize_user(user),
    }


@router.get("/providers")
def get_auth_providers() -> dict:
    return {
        "local": True,
        "google": settings.google_oauth_configured,
        "registration_mode": settings.registration_mode,
    }


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(
    body: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    client_ip = get_client_ip(request)
    allowed, retry_after = check_and_record_registration_attempt(db, client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    invite_required = settings.registration_mode != "open"
    raw_invite = (body.invite_code or "").strip()
    if invite_required and not raw_invite:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Registration is currently invite-only. A valid invitation code is required.",
        )

    try:
        email = validate_email(body.email)
        validate_password(body.password)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    bind = db.get_bind()
    is_sqlite = bool(bind is not None and bind.dialect.name == "sqlite")
    invite_row: Optional[RegistrationInvite] = None
    now = utc_now()

    if invite_required:
        if is_sqlite:
            if db.in_transaction():
                db.rollback()
            db.execute(text("BEGIN IMMEDIATE"))
        token_hash = hash_invite_token(raw_invite)
        invite_row = db.scalar(
            select(RegistrationInvite).where(RegistrationInvite.token_hash == token_hash)
        )
        if invite_row is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Invalid invitation code.",
            )
        if invite_row.revoked_at is not None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This invitation code has been revoked.",
            )
        if invite_row.used_at is not None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This invitation code has already been used.",
            )
        if _ensure_utc(invite_row.expires_at) <= now:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This invitation code has expired.",
            )
        if invite_row.allowed_email_hash is not None:
            if not hmac.compare_digest(
                invite_row.allowed_email_hash,
                hash_invite_email(email),
            ):
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This invitation code is not authorized for this email address.",
                )

    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    display_name = body.display_name.strip()[:120] if body.display_name else None
    # Initial admin bootstrap comes strictly from server-side ADMIN_EMAILS.
    user = User(
        email=email,
        password_hash=hash_password(body.password),
        auth_provider="local",
        is_active=True,
        is_admin=is_admin_email(email),
        email_verified=True,
    )
    user.profile = UserProfile(display_name=display_name, last_ip=client_ip)

    try:
        db.add(user)
        db.flush()
        if invite_row is not None:
            invite_row.used_at = now
            invite_row.used_by_user_id = user.id
        access_token, expires_in = create_access_token(user)
        raw_refresh, _ = issue_refresh_token(db, user.id)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    return _token_response(user, access_token, expires_in, raw_refresh)


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    email = normalize_email(body.email)
    client_ip = get_client_ip(request)
    rate_key = f"{client_ip}:{email}"

    allowed, retry_after = check_login_allowed(db, rate_key)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.scalar(select(User).where(User.email == email))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        record_login_failure(db, rate_key)
        # Always return the same generic error so attackers cannot enumerate emails.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_LOGIN_ERROR,
        )

    reset_login_failures(db, rate_key)
    login_rate_limiter.reset(rate_key)
    if user.profile is not None:
        user.profile.last_ip = client_ip
    else:
        user.profile = UserProfile(last_ip=client_ip)

    access_token, expires_in = create_access_token(user)
    raw_refresh, _ = issue_refresh_token(db, user.id)
    db.commit()

    return _token_response(user, access_token, expires_in, raw_refresh)


@router.get("/me")
def get_me(current_user: User = Depends(get_current_user)) -> dict:
    return {"user": serialize_user(current_user)}


@router.post("/refresh")
def refresh(
    body: RefreshRequest,
    db: Session = Depends(get_db),
) -> dict:
    user, new_refresh, _ = rotate_refresh_token(db, body.refresh_token)
    access_token, expires_in = create_access_token(user)
    return _token_response(user, access_token, expires_in, new_refresh)


@router.post("/logout")
def logout(
    body: LogoutRequest | None = None,
    db: Session = Depends(get_db),
) -> dict:
    if body and body.refresh_token:
        revoke_refresh_token(db, body.refresh_token)
    return {"message": "Logged out successfully."}
