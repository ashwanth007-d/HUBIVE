# HUBIVE — Production Secret Rotation Procedure

> [!WARNING]
> Previously shared `JWT_SECRET` and `OPENROUTER_API_KEY` values **must be rotated before any public production exposure**. Rotating `JWT_SECRET` **immediately invalidates all active JWT access tokens and short-lived signed media URLs (`/api/media/...`)**. Users will need to sign in again or exchange a still-valid refresh token (note: changing `JWT_SECRET` does not change `refresh_tokens.token_hash` in SQLite, which uses SHA-256 of the random opaque token, though `hash_client_identity()` for registration rate limits incorporates a slice of `JWT_SECRET`).

Do **not** revoke old credentials until the new credentials are verified working.

---

## 1. Generate a New `JWT_SECRET`

Generate a cryptographically secure random 64-byte URL-safe secret locally (do not paste it into chat, tickets, or Git):

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

Keep the generated value exclusively in your password manager and backend environment configuration (`.env` locally, platform Secret Manager in production).

---

## 2. Create a New `OPENROUTER_API_KEY`

1. Sign in to the OpenRouter dashboard.
2. Navigate to **Keys** and create a **new** API key named for the target environment (e.g. `hubive-prod-2027`).
3. Set a reasonable monthly credit/spend limit on the new key.
4. Keep the old key active temporarily during verification.

---

## 3. Update Backend Environment Variables

- **Local development:** Edit `C:\Users\acer\Desktop\vid-gen-main\vid-gen-main\.env` and update:
  - `JWT_SECRET=<new_jwt_secret>`
  - `OPENROUTER_API_KEY=<new_openrouter_key>`
- **Production:** Update the backend service's secret environment variables only.
- **Never** place either secret inside `frontend/.env*`, any `VITE_*` variable, `Dockerfile*`, or Git-tracked files.

---

## 4. Safely Restart the Backend

1. Stop the running backend gracefully (`Ctrl+C` or process manager stop) so the embedded worker and `SQLiteBackupScheduler` stop cleanly.
2. Confirm port `8000` (or the production port) is free.
3. Start **one** backend instance so the new environment variables load.
4. Confirm startup logs show `sqlite_backup_scheduler_started`, `worker_started`, and zero secret values printed.

---

## 5. Validate After Rotation

1. `GET /api/health` returns `HTTP 200` with `"openrouter_configured": true`.
2. Confirm an **old** JWT access token is rejected with `HTTP 401` on `GET /api/auth/me`.
3. Log in with a valid account and verify:
   - New JWT access token works on `GET /api/auth/me`.
   - `POST /api/auth/refresh` rotates cleanly.
   - `POST /api/auth/logout` revokes the refresh token family.
4. Confirm OpenRouter works with one minimal generation check (when authorized).

---

## 6. Revoke Old Credentials

1. Only **after** Step 5 passes completely:
   - Revoke/delete the old API key in the OpenRouter dashboard.
   - Remove any temporary copies of the old `JWT_SECRET`.
2. Verify existing backups and live database integrity remain intact.

---

## 7. Session & Token Impact Summary

| Artifact | Effect of Rotating `JWT_SECRET` |
| :--- | :--- |
| Existing JWT access tokens | Immediately invalidated (`HTTP 401`) |
| Existing signed `/api/media/{job_id}?token=...` URLs | Immediately invalidated (`HTTP 401`) |
| Existing refresh tokens in SQLite | Remain valid until revoked or expired (SHA-256 opaque tokens); to force global sign-out, revoke rows in `refresh_tokens` manually |
| Registration rate-limit hashes (`registration_attempts`) | Window resets for clients because the hash salt uses `JWT_SECRET[:16]` |
| Login rate-limit hashes (`login_attempts`) | Window resets for clients because the hash salt uses `JWT_SECRET[:16]` |
| User accounts, jobs, credits, videos | **Unaffected** |

---

## 8. Explicit Approval Checklist (Do Not Execute Without Sign-Off)

- [ ] New `JWT_SECRET` generated locally (never pasted into chat or Git)
- [ ] New `OPENROUTER_API_KEY` created in OpenRouter dashboard with spend cap
- [ ] Old key kept active temporarily during validation
- [ ] Backend `.env` / platform secrets updated
- [ ] Single backend restart completed cleanly
- [ ] `GET /api/health` returns `200` with `"openrouter_configured": true`
- [ ] Old JWT access token confirmed rejected (`401`)
- [ ] Fresh login, `/api/auth/me`, refresh rotation, and logout verified
- [ ] One approved minimal OpenRouter generation verified
- [ ] Old OpenRouter API key revoked in dashboard
- [ ] Live SQLite and video backups verified intact
