"""Local email/password authentication, bcrypt hashing, JWTs, and refresh rotation.

Security guarantees:
- Passwords hashed with salted bcrypt (never stored or logged in plain text).
- Refresh tokens stored ONLY as SHA-256 hashes with family-based reuse detection.
- JWT signing secret comes exclusively from backend `JWT_SECRET` (never hardcoded).
- Every protected request reloads the live DB user row so revocation/admin changes
  take effect immediately.
- Admin privileges come strictly from DB `is_admin` or server-side `ADMIN_EMAILS`.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Optional

import bcrypt
import jwt
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from backend.config import settings
from backend.db import get_db
from backend.models import LoginAttempt, RefreshToken, RegistrationAttempt, RegistrationInvite, User, utc_now

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
JWT_ALGORITHM = "HS256"
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72  # bcrypt hard limit
GENERIC_LOGIN_ERROR = "Invalid email or password."


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def validate_email(email: str) -> str:
    normalized = normalize_email(email)
    if not normalized or len(normalized) > 320 or not EMAIL_RE.fullmatch(normalized):
        raise ValueError("Please provide a valid email address.")
    return normalized


def validate_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError("Password is too long (maximum 72 bytes).")
    return password


def hash_password(password: str) -> str:
    validated = validate_password(password)
    return bcrypt.hashpw(validated.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    if not password or not password_hash:
        return False
    encoded = password.encode("utf-8")
    if len(encoded) > MAX_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(encoded, password_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive datetimes back to UTC for safe comparison."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_jwt_secret() -> str:
    secret = settings.jwt_secret
    if not secret:
        raise RuntimeError(
            "JWT_SECRET is not configured in the backend environment. "
            "Set a strong random JWT_SECRET in the project-root .env file."
        )
    if len(secret) < 16:
        raise RuntimeError("JWT_SECRET must be at least 16 characters long (32+ recommended).")
    return secret


def is_admin_email(email: str) -> bool:
    return normalize_email(email) in settings.admin_emails


def is_effective_admin(user: User) -> bool:
    return bool(user.is_admin or is_admin_email(user.email))


def hash_refresh_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_invite_token(raw_token: str) -> str:
    """Hash a raw invitation token using SHA-256 (raw token is never persisted)."""
    return hashlib.sha256((raw_token or "").strip().encode("utf-8")).hexdigest()


def hash_invite_email(email: str) -> str:
    """Hash a normalized email address for email-bound invites (no raw PII stored).

    Uses a domain-separated SHA-256 so active invites remain valid across JWT_SECRET
    rotations while keeping raw email addresses out of the invitations table.
    """
    normalized = normalize_email(email)
    return hashlib.sha256(f"invite_email:{normalized}".encode("utf-8")).hexdigest()


def generate_invite_token() -> str:
    """Generate a high-entropy single-use invitation code (192 bits randomness)."""
    return secrets.token_urlsafe(24)


def create_registration_invite(
    db: Session,
    *,
    created_by_user_id: Optional[str],
    expires_in_hours: int = 72,
    note: Optional[str] = None,
    allowed_email: Optional[str] = None,
    commit: bool = True,
) -> tuple[str, RegistrationInvite]:
    """Create a single-use expiring invite; return `(raw_token, row)` once."""
    hours = max(1, min(720, int(expires_in_hours)))
    allowed_email_hash: Optional[str] = None
    if allowed_email is not None:
        validated_email = validate_email(allowed_email)
        allowed_email_hash = hash_invite_email(validated_email)
    raw_token = generate_invite_token()
    now = utc_now()
    row = RegistrationInvite(
        token_hash=hash_invite_token(raw_token),
        allowed_email_hash=allowed_email_hash,
        note=note.strip()[:160] if note else None,
        created_by_user_id=created_by_user_id,
        created_at=now,
        expires_at=now + timedelta(hours=hours),
    )
    db.add(row)
    if commit:
        db.commit()
        db.refresh(row)
    else:
        db.flush()
    return raw_token, row


def serialize_invite(row: RegistrationInvite) -> dict:
    """Serialize invite metadata without ever exposing hashes or raw tokens/emails."""
    now = utc_now()
    if row.revoked_at is not None:
        invite_status = "revoked"
    elif row.used_at is not None:
        invite_status = "used"
    elif _ensure_utc(row.expires_at) <= now:
        invite_status = "expired"
    else:
        invite_status = "active"
    return {
        "id": row.id,
        "note": row.note,
        "status": invite_status,
        "email_restricted": bool(row.allowed_email_hash),
        "created_by_user_id": row.created_by_user_id,
        "created_at": _ensure_utc(row.created_at).isoformat() if row.created_at else None,
        "expires_at": _ensure_utc(row.expires_at).isoformat() if row.expires_at else None,
        "used_at": _ensure_utc(row.used_at).isoformat() if row.used_at else None,
        "used_by_user_id": row.used_by_user_id,
        "revoked_at": _ensure_utc(row.revoked_at).isoformat() if row.revoked_at else None,
    }


def create_access_token(
    user: User,
    *,
    expires_delta: Optional[timedelta] = None,
) -> tuple[str, int]:
    """Create a signed HS256 JWT access token and return (token, expires_in_sec)."""
    now = utc_now()
    delta = expires_delta if expires_delta is not None else timedelta(minutes=settings.jwt_expire_minutes)
    exp = now + delta
    payload = {
        "sub": str(user.id),
        "email": user.email,
        "is_admin": is_effective_admin(user),
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    token = jwt.encode(payload, _get_jwt_secret(), algorithm=JWT_ALGORITHM)
    return token, max(0, int(delta.total_seconds()))


def decode_access_token(token: str) -> dict:
    """Verify signature, expiration, and token type; raise HTTP 401 on failure."""
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Access token has expired.",
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token.",
        )
    if payload.get("type") != "access" or not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid access token.",
        )
    return payload


def issue_refresh_token(
    db: Session,
    user_id: str,
    *,
    family_id: Optional[str] = None,
) -> tuple[str, RefreshToken]:
    """Generate a high-entropy refresh token and persist only its SHA-256 hash."""
    raw_token = secrets.token_urlsafe(48)
    now = utc_now()
    row = RefreshToken(
        user_id=user_id,
        token_hash=hash_refresh_token(raw_token),
        family_id=family_id or str(uuid.uuid4()),
        expires_at=now + timedelta(days=settings.jwt_refresh_expire_days),
    )
    db.add(row)
    db.flush()
    return raw_token, row


def revoke_token_family(db: Session, family_id: str) -> int:
    """Revoke all active refresh tokens belonging to the same rotation family."""
    now = utc_now()
    result = db.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    return int(result.rowcount or 0)


def rotate_refresh_token(db: Session, raw_token: str) -> tuple[User, str, RefreshToken]:
    """Validate and rotate a refresh token atomically with replay protection.

    If a previously revoked refresh token is presented (reuse attack), the entire
    token family is immediately revoked and HTTP 401 is raised.
    """
    if not raw_token or not isinstance(raw_token, str):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    token_hash = hash_refresh_token(raw_token.strip())
    existing = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    if existing.revoked_at is not None:
        revoke_token_family(db, existing.family_id)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked. Please sign in again.",
        )

    if _ensure_utc(existing.expires_at) <= utc_now():
        existing.revoked_at = utc_now()
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has expired. Please sign in again.",
        )

    user = db.get(User, existing.user_id)
    if user is None or not user.is_active:
        revoke_token_family(db, existing.family_id)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account is inactive or no longer exists.",
        )

    new_raw, new_row = issue_refresh_token(db, user.id, family_id=existing.family_id)
    existing.revoked_at = utc_now()
    existing.replaced_by_id = new_row.id
    db.commit()
    return user, new_raw, new_row


def revoke_refresh_token(db: Session, raw_token: str) -> bool:
    """Revoke the refresh token and its entire rotation family (used on logout)."""
    if not raw_token or not isinstance(raw_token, str):
        return False
    token_hash = hash_refresh_token(raw_token.strip())
    existing = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    if existing is None:
        return False
    revoke_token_family(db, existing.family_id)
    db.commit()
    return True


def serialize_user(user: User) -> dict:
    """Return safe public user fields only — never expose password hashes or tokens."""
    display_name = user.profile.display_name if user.profile else None
    return {
        "id": user.id,
        "email": user.email,
        "display_name": display_name,
        "auth_provider": user.auth_provider,
        "is_active": bool(user.is_active),
        "is_admin": is_effective_admin(user),
        "email_verified": bool(user.email_verified),
        "created_at": _ensure_utc(user.created_at).isoformat() if user.created_at else None,
    }


class LoginRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter for login attempts."""

    def __init__(self, max_attempts: int | None = None, window_seconds: int | None = None) -> None:
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds

    @property
    def max_attempts(self) -> int:
        return self._max_attempts if self._max_attempts is not None else settings.login_rate_limit_max

    @property
    def window_seconds(self) -> int:
        return (
            self._window_seconds
            if self._window_seconds is not None
            else settings.login_rate_limit_window_seconds
        )

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check_allowed(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(key)
            if not bucket:
                return True, 0
            self._prune(bucket, cutoff)
            if len(bucket) >= self.max_attempts:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
                return False, retry_after
            return True, 0

    def record_failure(self, key: str) -> None:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            self._prune(bucket, cutoff)
            bucket.append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()


login_rate_limiter = LoginRateLimiter()


def _parse_valid_ip(raw: str | None) -> Optional[str]:
    """Validate and normalize an IPv4/IPv6 address using stdlib `ipaddress`."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def get_client_ip(request: Request) -> str:
    """Resolve client IP safely without trusting spoofable client headers.

    Trust assumptions:
    - When `TRUST_CLOUDFLARE_PROXY=true`: assumes FastAPI binds to loopback (or a
      firewalled internal network) reachable ONLY through Cloudflare Tunnel /
      Cloudflare proxy. Reads and validates `CF-Connecting-IP` using `ipaddress`;
      falls back safely to the socket address if missing or invalid (never falls
      back to untrusted `X-Forwarded-For`).
    - When `TRUST_PROXY_HEADERS=true` (and not using Cloudflare mode): assumes a
      trusted reverse proxy (e.g. Caddy/Nginx) sanitizes `X-Forwarded-For`. Only
      the first IP is parsed and validated via `ipaddress`.
    - When both flags are `false` (default): ignores ALL proxy headers and returns
      the direct socket client host.
    """
    socket_ip = request.client.host if request.client else "unknown"
    valid_socket_ip = _parse_valid_ip(socket_ip) or socket_ip

    if settings.trust_cloudflare_proxy:
        cf_ip = _parse_valid_ip(request.headers.get("cf-connecting-ip"))
        if cf_ip is not None:
            return cf_ip
        return valid_socket_ip

    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first_ip = _parse_valid_ip(forwarded.split(",", 1)[0])
            if first_ip is not None:
                return first_ip
        return valid_socket_ip

    return valid_socket_ip


def hash_client_identity(client_ip: str) -> str:
    """Return a non-reversible SHA-256 hash so raw client IPs are not stored."""
    normalized = (client_ip or "unknown").strip().lower()
    salt = (settings.jwt_secret[:16] if settings.jwt_secret else "hubive-local-reg")
    return hashlib.sha256(f"reg:{salt}:{normalized}".encode("utf-8")).hexdigest()


def hash_login_key(rate_key: str) -> str:
    """Return a non-reversible SHA-256 hash for `(client_ip:email)` (no raw PII)."""
    normalized = (rate_key or "unknown").strip().lower()
    salt = (settings.jwt_secret[:16] if settings.jwt_secret else "hubive-local-login")
    return hashlib.sha256(f"login:{salt}:{normalized}".encode("utf-8")).hexdigest()


def check_login_allowed(
    db: Session,
    rate_key: str,
    *,
    max_attempts: int | None = None,
    window_seconds: int | None = None,
) -> tuple[bool, int]:
    """Check persistent login failure rate limit atomically (survives restarts)."""
    limit = max(1, login_rate_limiter.max_attempts if max_attempts is None else int(max_attempts))
    window = max(1, login_rate_limiter.window_seconds if window_seconds is None else int(window_seconds))
    now = utc_now()
    cutoff = now - timedelta(seconds=window)
    key_hash = hash_login_key(rate_key)

    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        if db.in_transaction():
            db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))

    db.execute(delete(LoginAttempt).where(LoginAttempt.created_at <= cutoff))

    recent_count = int(
        db.scalar(
            select(func.count(LoginAttempt.id)).where(
                LoginAttempt.key_hash == key_hash,
                LoginAttempt.created_at > cutoff,
            )
        )
        or 0
    )

    if recent_count >= limit:
        oldest = db.scalar(
            select(LoginAttempt.created_at)
            .where(
                LoginAttempt.key_hash == key_hash,
                LoginAttempt.created_at > cutoff,
            )
            .order_by(LoginAttempt.created_at.asc())
            .limit(1)
        )
        db.commit()
        if oldest is not None:
            elapsed = (now - _ensure_utc(oldest)).total_seconds()
            retry_after = max(1, int(window - elapsed))
        else:
            retry_after = window
        return False, retry_after

    db.commit()
    return True, 0


def record_login_failure(db: Session, rate_key: str) -> None:
    """Persist a failed login attempt atomically using only a hashed key."""
    now = utc_now()
    key_hash = hash_login_key(rate_key)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "sqlite":
        if db.in_transaction():
            db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))
    db.add(LoginAttempt(key_hash=key_hash, created_at=now))
    db.commit()


def reset_login_failures(db: Session, rate_key: str) -> None:
    """Clear persisted failed login attempts for a key after a successful login."""
    key_hash = hash_login_key(rate_key)
    db.execute(delete(LoginAttempt).where(LoginAttempt.key_hash == key_hash))
    db.commit()


def check_and_record_registration_attempt(
    db: Session,
    client_ip: str,
    *,
    max_attempts: int | None = None,
    window_seconds: int | None = None,
) -> tuple[bool, int]:
    """Atomically check and persist a registration attempt in SQLite/PostgreSQL.

    Uses `BEGIN IMMEDIATE` on SQLite so concurrent registration requests cannot
    race past the configured rate limit. Stores only hashed client identities
    and prunes expired rows automatically.
    """
    limit = max(1, settings.register_rate_limit_max if max_attempts is None else int(max_attempts))
    window = max(
        1,
        settings.register_rate_limit_window_seconds
        if window_seconds is None
        else int(window_seconds),
    )
    now = utc_now()
    cutoff = now - timedelta(seconds=window)
    client_hash = hash_client_identity(client_ip)

    bind = db.get_bind()
    is_sqlite = bool(bind is not None and bind.dialect.name == "sqlite")

    if is_sqlite:
        if db.in_transaction():
            db.rollback()
        db.execute(text("BEGIN IMMEDIATE"))

    # Prune expired rows to keep the table bounded
    db.execute(delete(RegistrationAttempt).where(RegistrationAttempt.created_at <= cutoff))

    recent_count = int(
        db.scalar(
            select(func.count(RegistrationAttempt.id)).where(
                RegistrationAttempt.client_hash == client_hash,
                RegistrationAttempt.created_at > cutoff,
            )
        )
        or 0
    )

    if recent_count >= limit:
        oldest = db.scalar(
            select(RegistrationAttempt.created_at)
            .where(
                RegistrationAttempt.client_hash == client_hash,
                RegistrationAttempt.created_at > cutoff,
            )
            .order_by(RegistrationAttempt.created_at.asc())
            .limit(1)
        )
        db.commit()
        if oldest is not None:
            elapsed = (now - _ensure_utc(oldest)).total_seconds()
            retry_after = max(1, int(window - elapsed))
        else:
            retry_after = window
        return False, retry_after

    db.add(RegistrationAttempt(client_hash=client_hash, created_at=now))
    db.commit()
    return True, 0


def _extract_bearer_token(authorization: Optional[str]) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authorization header.",
        )
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid authorization header.",
        )
    return token


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    token = _extract_bearer_token(authorization)
    payload = decode_access_token(token)
    user_id = str(payload["sub"])
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive user session.",
        )
    return user


def get_optional_user(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> Optional[User]:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    try:
        return get_current_user(authorization=authorization, db=db)
    except HTTPException:
        return None


def get_admin_user(current_user: User = Depends(get_current_user)) -> User:
    if not is_effective_admin(current_user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required.",
        )
    return current_user
