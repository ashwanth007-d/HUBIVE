# HUBIVE — Production Deployment Configuration Guide

> This document separates **frontend-public** build-time variables from **backend-private** runtime configuration and secrets. Never place private secrets in `VITE_*` variables.

---

## 1. Frontend-Public Variables (Build-Time — Visible to Every Browser)

File: `frontend/.env.production` (currently points to a legacy AWS Lambda URL — **do not update until the final production backend domain is confirmed**).

| Variable | Example / Guidance | Notes |
| :--- | :--- | :--- |
| `VITE_API_URL` | `https://api.yourdomain.com` | HTTPS origin of the FastAPI backend (no trailing slash). Must **never** be `localhost` or `127.0.0.1` in production. |

> Never put `JWT_SECRET`, `OPENROUTER_API_KEY`, `ADMIN_EMAILS`, database URLs, or payment keys in any `VITE_*` variable.

---

## 2. Backend-Private Runtime Configuration & Secrets

Set in the hosting platform's secret/environment store (or root `.env` locally — ignored by `.gitignore`).

| Variable | Secret? | Local Default | Production Requirement |
| :--- | :---: | :--- | :--- |
| `JWT_SECRET` | **YES** | (64 chars in local `.env`) | Rotate before launch (`secrets.token_urlsafe(48)`). Never hardcode or reuse leaked value. |
| `OPENROUTER_API_KEY` | **YES** | (set in local `.env`) | Rotate before launch; configure spend limit in OpenRouter dashboard. |
| `OPENROUTER_MODEL` | No | `openai/gpt-4o-mini` | Confirm approved production model. |
| `ADMIN_EMAILS` | No | *(empty locally)* | Set comma-separated root admin email(s) before launch so initial admin bootstrap works safely. |
| `FRONTEND_URL` | No | `http://localhost:5173` | Exact HTTPS production frontend origin(s), comma-separated (never `*`). |
| `BACKEND_URL` | No | `http://127.0.0.1:8000` | Exact HTTPS production backend origin (used for signed media URLs). |
| `DATABASE_URL` | Maybe | `sqlite:///./hubive_local.db` | For single-instance SQLite, mount on a persistent volume; for multi-instance scaling, migrate to PostgreSQL. |
| `HUBIVE_OUTPUT_DIR` | No | `D:\HUBIVE_DATA` (local) | Mount persistent volume path (e.g. `/data/videos`). |
| `BACKUP_ENABLED` | No | `true` | Keep `true` for SQLite deployments. |
| `BACKUP_INTERVAL_SECONDS` | No | `21600` (6 hours) | Keep `21600` unless RPO requires shorter interval. |
| `BACKUP_DIR` | No | `D:\HUBIVE_BACKUPS` (local) | Persistent volume path separate from ephemeral container layer (replicate off-host/off-drive for DR). |
| `TRUST_PROXY_HEADERS` | No | `false` | Set `true` **only** behind a trusted reverse proxy that overwrites `X-Forwarded-For`. |
| `SECURITY_HEADERS_ENABLED` | No | `true` | Emits `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Content-Security-Policy` on API responses. |
| `HSTS_ENABLED` | No | `false` | Set `true` in production once HTTPS termination is confirmed. |
| `HTTPS_REDIRECT_ENABLED` | No | `false` | Optional; typically handled by the reverse proxy (Render/Nginx/Cloudflare). Keep `false` on localhost. |
| `TRUSTED_HOSTS` | No | *(empty locally)* | Comma-separated exact production hostnames (e.g. `api.yourdomain.com`). Never use `*`. |
| `REGISTER_RATE_LIMIT_MAX` | No | `5` | Persistent SQLite registration limit per client hash. |
| `REGISTER_RATE_LIMIT_WINDOW_SECONDS` | No | `3600` | Registration limit window in seconds. |

---

## 3. Reverse-Proxy Configuration (Production HTTPS)

When deploying behind Render, Nginx, Caddy, or Cloudflare:
1. Terminate TLS/HTTPS at the proxy and redirect plain HTTP → HTTPS (`301`/`308`).
2. Forward `Host`, `X-Forwarded-Proto: https`, and a sanitized `X-Forwarded-For` header.
3. Enable `TRUST_PROXY_HEADERS=true` only if direct public access to the Uvicorn port is blocked.
4. Enable `HSTS_ENABLED=true` and set `TRUSTED_HOSTS=api.yourdomain.com`.
5. Keep `CORS` restricted strictly to `FRONTEND_URL` (no `*` with `allow_credentials=True`).

---

## 4. Persistent Storage & Backup Requirements

Container filesystems on PaaS hosts are ephemeral. Before running SQLite in production:
- Mount a **persistent disk** for `hubive_local.db` (plus `-wal`/`-shm` sidecars) — run **exactly 1 backend instance** with SQLite.
- Mount persistent storage for `HUBIVE_OUTPUT_DIR` (generated MP4s).
- Mount separate persistent storage or ship snapshots off-host for `BACKUP_DIR` (SQLite) and `D:\HUBIVE_VIDEO_BACKUPS` (MP4 backups).
- Note: On the current local machine, `D:\HUBIVE_DATA`, `D:\HUBIVE_BACKUPS`, and `D:\HUBIVE_VIDEO_BACKUPS` reside on the **same physical drive (`D:`)**. Replicate verified backups off-drive for hardware-failure disaster recovery.

---

## 5. Billing Readiness Note

- Razorpay is **not configured** in local SQLite mode (`razorpay_configured: false`; checkout/confirm endpoints return `HTTP 503`).
- `BillingPage.jsx` displays an explicit **Online payments are currently unavailable** notice, skips loading the external Razorpay script, and disables paid checkout buttons until `razorpay_configured === true`.
- Before exposing public billing, wire verified Razorpay order creation, HMAC signature verification, and webhook handling.

---

## 6. Docker Container Deployment Hardening (`Dockerfile.render` & `.dockerignore`)

- `Dockerfile.render` runs as dedicated non-root user **`hubive`** (`COPY --chown=hubive:hubive`), includes **`COPY backend/ ./backend/`**, and defines a Python-based **`HEALTHCHECK`** targeting `/api/health`.
- `.dockerignore` excludes `.env`, `.env.*` (except `.env.example`), `*.db`, `*.db-wal`, `*.db-shm`, `hubive_local.db*`, `backups/`, `video_backups/`, `output/`, `*.log`, and `*.mp4`/`*.wav`/`*.mp3`, while explicitly allowing `!audio_sample/*.mp3`.
- Persistent volume mounts required: SQLite database directory, `HUBIVE_OUTPUT_DIR`, and `BACKUP_DIR` (ensure writable by UID/GID of `hubive`).
- Admin email format: `ADMIN_EMAILS=admin@example.com,ops@example.com` (empty grants zero admin access; malformed entries are safely ignored).

---

## 7. Remaining Domain-Dependent Steps (Blocked Until Final HTTPS Domain Confirmed)

1. Set `VITE_API_URL=https://<api-domain>` in `frontend/.env.production` (do **not** guess or set localhost).
2. Set backend `FRONTEND_URL=https://<app-domain>` and `BACKEND_URL=https://<api-domain>`.
3. Set `TRUSTED_HOSTS=<api-domain>` (never `*`).
4. Set `HSTS_ENABLED=true` and confirm reverse-proxy TLS termination / HTTP→HTTPS redirect.
5. Set `TRUST_PROXY_HEADERS=true` **only** when direct access to the Uvicorn port is blocked behind the proxy.
6. Set `ADMIN_EMAILS` with the approved operator email(s).
7. Rotate `JWT_SECRET` and `OPENROUTER_API_KEY` per [PRODUCTION_SECRET_ROTATION.md](PRODUCTION_SECRET_ROTATION.md).
