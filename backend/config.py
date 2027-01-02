"""Centralized backend configuration for HUBIVE.

Reads environment variables from the project-root `.env` file without
printing, logging, or exposing any secret values.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

_ADMIN_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")


def parse_admin_emails(raw: str) -> tuple[str, ...]:
    """Validate and normalize comma-separated ADMIN_EMAILS safely.

    Empty inputs return `()` (grants zero admin privileges). Malformed entries
    are dropped without printing raw email addresses.
    """
    if not raw:
        return ()
    valid: set[str] = set()
    invalid_count = 0
    for item in raw.split(","):
        cleaned = item.strip().lower()
        if not cleaned:
            continue
        if len(cleaned) <= 320 and _ADMIN_EMAIL_RE.fullmatch(cleaned):
            valid.add(cleaned)
        else:
            invalid_count += 1
    if invalid_count:
        print(f"[config] Ignored {invalid_count} invalid ADMIN_EMAILS entry(ies).")
    return tuple(sorted(valid))

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ROOT_ENV_PATH = PROJECT_ROOT / ".env"

# Load project-root .env once if present (does not override already-set OS env vars).
load_dotenv(ROOT_ENV_PATH, override=False)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.getenv(name) or ""
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _normalize_database_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        default_db_path = (PROJECT_ROOT / "hubive_local.db").resolve()
        return f"sqlite:///{default_db_path.as_posix()}"
    # SQLAlchemy 2.x requires postgresql:// (not legacy postgres://).
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


@dataclass(frozen=True)
class Settings:
    # Database (SQLite local default; switchable to PostgreSQL via DATABASE_URL)
    database_url: str
    db_echo: bool

    # Automated SQLite backups (no auto-deletion)
    backup_enabled: bool
    backup_dir: str
    backup_interval_seconds: int

    # Local vs cloud execution modes
    embedded_worker: bool
    job_queue_backend: str  # "sqlite" | "redis"
    storage_backend: str  # "local" | "s3"
    max_concurrent_jobs: int

    # Output storage
    output_dir: str
    aws_region: str
    s3_bucket_name: str

    # AI provider (OpenRouter)
    openrouter_api_key: str
    openrouter_model: str
    openrouter_base_url: str
    openrouter_timeout_seconds: int
    openrouter_max_retries: int

    # Auth & security
    jwt_secret: str
    jwt_expire_minutes: int
    jwt_refresh_expire_days: int
    login_rate_limit_max: int
    login_rate_limit_window_seconds: int
    register_rate_limit_max: int
    register_rate_limit_window_seconds: int
    trust_proxy_headers: bool
    trust_cloudflare_proxy: bool
    api_docs_enabled: bool
    registration_mode: str  # "invite_only" (default) | "open"
    admin_emails: tuple[str, ...]
    google_oauth_client_id: str
    google_oauth_client_secret: str

    # URLs & CORS
    frontend_url: str
    backend_url: str

    # Production security middleware (safe localhost defaults)
    security_headers_enabled: bool
    hsts_enabled: bool
    https_redirect_enabled: bool
    trusted_hosts: tuple[str, ...]

    # Media providers
    coverr_api_key: str
    pixabay_api_key: str
    pexels_api_key: str

    # App quotas
    free_trial_limit: int
    daily_video_limit: int

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def cors_origins(self) -> list[str]:
        origins = [
            "http://localhost:5173",
            "http://localhost:5175",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:5175",
        ]
        for item in self.frontend_url.split(","):
            cleaned = item.strip().rstrip("/")
            if cleaned and cleaned != "*" and cleaned not in origins:
                origins.append(cleaned)
        return origins

    @property
    def openrouter_configured(self) -> bool:
        return bool(self.openrouter_api_key)

    @property
    def google_oauth_configured(self) -> bool:
        return bool(self.google_oauth_client_id and self.google_oauth_client_secret)

    def safe_summary(self) -> dict[str, object]:
        """Return non-secret config status suitable for diagnostics/logs."""
        return {
            "database_dialect": "sqlite" if self.is_sqlite else ("postgresql" if self.is_postgres else "other"),
            "embedded_worker": self.embedded_worker,
            "job_queue_backend": self.job_queue_backend,
            "storage_backend": self.storage_backend,
            "max_concurrent_jobs": self.max_concurrent_jobs,
            "aws_region": self.aws_region,
            "s3_bucket_configured": bool(self.s3_bucket_name),
            "openrouter_configured": self.openrouter_configured,
            "openrouter_model": self.openrouter_model,
            "openrouter_max_retries": self.openrouter_max_retries,
            "google_oauth_configured": self.google_oauth_configured,
            "coverr_configured": bool(self.coverr_api_key),
            "pixabay_configured": bool(self.pixabay_api_key),
            "pexels_configured": bool(self.pexels_api_key),
            "free_trial_limit": self.free_trial_limit,
            "daily_video_limit": self.daily_video_limit,
            "register_rate_limit_max": self.register_rate_limit_max,
            "register_rate_limit_window_seconds": self.register_rate_limit_window_seconds,
            "trust_proxy_headers": self.trust_proxy_headers,
            "trust_cloudflare_proxy": self.trust_cloudflare_proxy,
            "api_docs_enabled": self.api_docs_enabled,
            "registration_mode": self.registration_mode,
            "backup_enabled": self.backup_enabled,
            "backup_interval_seconds": self.backup_interval_seconds,
            "security_headers_enabled": self.security_headers_enabled,
            "hsts_enabled": self.hsts_enabled,
            "https_redirect_enabled": self.https_redirect_enabled,
            "trusted_hosts_configured": bool(self.trusted_hosts),
            "admin_emails_configured": bool(self.admin_emails),
            "admin_emails_count": len(self.admin_emails),
        }


def load_settings() -> Settings:
    admin_raw = os.getenv("ADMIN_EMAILS") or os.getenv("ADMIN_EMAIL") or ""
    admin_emails = parse_admin_emails(admin_raw)

    output_dir_raw = os.getenv("HUBIVE_OUTPUT_DIR", "").strip()
    output_dir = output_dir_raw if output_dir_raw else str((PROJECT_ROOT / "output").resolve())

    backup_dir_raw = os.getenv("BACKUP_DIR", "").strip()
    if backup_dir_raw:
        backup_dir = backup_dir_raw
    elif Path("D:\\").exists():
        backup_dir = r"D:\HUBIVE_BACKUPS"
    else:
        backup_dir = str((PROJECT_ROOT / "backups").resolve())

    queue_backend = (os.getenv("JOB_QUEUE_BACKEND") or "sqlite").strip().lower()
    if queue_backend not in {"sqlite", "redis"}:
        queue_backend = "sqlite"

    storage_backend = (os.getenv("STORAGE_BACKEND") or "local").strip().lower()
    if storage_backend not in {"local", "s3"}:
        storage_backend = "local"

    registration_mode = (os.getenv("REGISTRATION_MODE") or "invite_only").strip().lower()
    if registration_mode not in {"invite_only", "open"}:
        # Fail closed to invite_only on unknown configuration values.
        registration_mode = "invite_only"

    return Settings(
        database_url=_normalize_database_url(os.getenv("DATABASE_URL", "")),
        db_echo=_env_bool("DB_ECHO", False),
        backup_enabled=_env_bool("BACKUP_ENABLED", True),
        backup_dir=backup_dir,
        backup_interval_seconds=max(60, _env_int("BACKUP_INTERVAL_SECONDS", 21600)),
        embedded_worker=_env_bool("EMBEDDED_WORKER", True),
        job_queue_backend=queue_backend,
        storage_backend=storage_backend,
        max_concurrent_jobs=max(1, _env_int("MAX_CONCURRENT_JOBS", 1)),
        output_dir=output_dir,
        aws_region=(os.getenv("AWS_REGION") or "ap-south-1").strip(),
        s3_bucket_name=(os.getenv("S3_BUCKET_NAME") or "hubive-video-storage-2026").strip(),
        openrouter_api_key=(os.getenv("OPENROUTER_API_KEY") or "").strip(),
        openrouter_model=(os.getenv("OPENROUTER_MODEL") or "openai/gpt-4o-mini").strip(),
        openrouter_base_url=(os.getenv("OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1").strip().rstrip("/"),
        openrouter_timeout_seconds=max(5, _env_int("OPENROUTER_TIMEOUT_SECONDS", 60)),
        openrouter_max_retries=min(5, max(0, _env_int("OPENROUTER_MAX_RETRIES", 2))),
        jwt_secret=(os.getenv("JWT_SECRET") or "").strip(),
        jwt_expire_minutes=max(5, _env_int("JWT_EXPIRE_MINUTES", 60)),
        jwt_refresh_expire_days=max(1, _env_int("JWT_REFRESH_EXPIRE_DAYS", 30)),
        login_rate_limit_max=max(1, _env_int("LOGIN_RATE_LIMIT_MAX", 10)),
        login_rate_limit_window_seconds=max(10, _env_int("LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300)),
        register_rate_limit_max=max(1, _env_int("REGISTER_RATE_LIMIT_MAX", 5)),
        register_rate_limit_window_seconds=max(1, _env_int("REGISTER_RATE_LIMIT_WINDOW_SECONDS", 3600)),
        trust_proxy_headers=_env_bool("TRUST_PROXY_HEADERS", False),
        trust_cloudflare_proxy=_env_bool("TRUST_CLOUDFLARE_PROXY", False),
        api_docs_enabled=_env_bool("API_DOCS_ENABLED", False),
        registration_mode=registration_mode,
        admin_emails=admin_emails,
        google_oauth_client_id=(os.getenv("GOOGLE_OAUTH_CLIENT_ID") or "").strip(),
        google_oauth_client_secret=(os.getenv("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip(),
        frontend_url=(os.getenv("FRONTEND_URL") or "http://localhost:5173").strip(),
        backend_url=(os.getenv("BACKEND_URL") or "http://127.0.0.1:8000").strip().rstrip("/"),
        security_headers_enabled=_env_bool("SECURITY_HEADERS_ENABLED", True),
        hsts_enabled=_env_bool("HSTS_ENABLED", False),
        https_redirect_enabled=_env_bool("HTTPS_REDIRECT_ENABLED", False),
        trusted_hosts=tuple(
            h for h in _env_list("TRUSTED_HOSTS") if h != "*"
        ),
        coverr_api_key=(os.getenv("COVERR_API_KEY") or "").strip(),
        pixabay_api_key=(os.getenv("PIXABAY_API_KEY") or "").strip(),
        pexels_api_key=(os.getenv("PEXELS") or "").strip(),
        free_trial_limit=max(0, _env_int("FREE_TRIAL_LIMIT", 3)),
        daily_video_limit=max(1, _env_int("DAILY_VIDEO_LIMIT", 3)),
    )


settings = load_settings()
