# HUBIVE — Independent Video Backup & Recovery Runbook

HUBIVE uses **two completely independent backup systems**:

| Backup System | Location | What It Covers | Execution Mode |
| :--- | :--- | :--- | :--- |
| **SQLite Database Backups** (`backend/backup.py`) | `D:\HUBIVE_BACKUPS` | `hubive_local.db` (users, jobs, videos metadata, credits, ledger, AI usage logs, migrations) | Automated startup + every 6 hours (`21600s`) + manual CLI |
| **MP4 Video Backups** (`backend/video_backup.py`) | `D:\HUBIVE_VIDEO_BACKUPS` | Generated `.mp4` files inside `D:\HUBIVE_DATA` (preserving relative paths + SHA-256 `manifest.json`) | Manual CLI only (no automatic scheduler) |

### What Is NOT Included in Either Backup System
- `.env`, API keys, `JWT_SECRET`, or other credentials
- Temporary audio/subtitle/text artifacts (`.wav`, `.ass`, `.txt`) inside `D:\HUBIVE_DATA`
- Source code, Git repository, `.venv`, or `node_modules` (managed separately via Git)
- Legacy cloud storage/resources (AWS S3, Supabase, Redis)

---

## 1. Create a Video Backup

From `C:\Users\acer\Desktop\vid-gen-main\vid-gen-main`:

```powershell
.\.venv\Scripts\python.exe -m backend.video_backup create
```

This creates a unique timestamped directory under `D:\HUBIVE_VIDEO_BACKUPS`:
- `D:\HUBIVE_VIDEO_BACKUPS\hubive_videos_YYYYMMDD_HHMMSS_ffffff\videos\<relative_path>.mp4`
- `D:\HUBIVE_VIDEO_BACKUPS\hubive_videos_YYYYMMDD_HHMMSS_ffffff\manifest.json`

Every backup:
- Copies `.mp4` files only (never `.env`, `.db`, `.wav`, `.ass`, `.txt`, or logs)
- Stages into a hidden `.staging_*` folder and publishes only after every file passes size + SHA-256 + source-stability checks
- Never overwrites or deletes previous backups or source videos

---

## 2. List Available Video Backups

```powershell
.\.venv\Scripts\python.exe -m backend.video_backup list
```

---

## 3. Verify a Video Backup

```powershell
.\.venv\Scripts\python.exe -m backend.video_backup verify "D:\HUBIVE_VIDEO_BACKUPS\<backup_id>"
```

Checks:
- `manifest.json` exists and is valid
- Every listed `.mp4` exists, is a regular file (not symlink), matches exact byte size, and matches exact SHA-256 hash
- No unexpected extra `.mp4` files exist inside `videos/`
- Total count and total bytes match the manifest

Exits with code `1` if any error or mismatch is detected.

---

## 4. Inspect a Backup Manifest

```powershell
.\.venv\Scripts\python.exe -m backend.video_backup inspect "D:\HUBIVE_VIDEO_BACKUPS\<backup_id>"
```

Manifests contain only non-sensitive metadata (`backup_id`, `created_at_utc`, `source_dir_id`, `video_count`, `total_bytes`, `verification_status`, and per-file `relative_path`, `size_bytes`, `sha256`).

---

## 5. Restore Into a Separate Directory (Safe Isolation)

`restore_video_backup_to_isolated_dir()` restores **only into a new, empty directory** and refuses to overwrite files or target `D:\HUBIVE_DATA`:

```powershell
.\.venv\Scripts\python.exe -c "from backend.video_backup import restore_video_backup_to_isolated_dir; print(restore_video_backup_to_isolated_dir(r'D:\HUBIVE_VIDEO_BACKUPS\<backup_id>', r'D:\HUBIVE_VIDEO_RESTORE_TEST'))"
```

Verify restored videos match the manifest:
- The restore function itself checks every restored file's byte size and SHA-256 hash against `manifest.json` before returning `{"ok": true, ...}`.
- To re-verify a restored copy manually, compare `Get-FileHash -Algorithm SHA256` against the matching `relative_path` entry in `manifest.json`.

**Manual Production Recovery (Incident Only):**
1. Stop the backend and worker cleanly.
2. Restore a verified video backup into a **fresh** directory using `restore_video_backup_to_isolated_dir()`.
3. Confirm `ok: true` and spot-check key videos referenced in `hubive_local.db`.
4. Move (never delete) the damaged directory to a quarantine location, then place the verified restored folder at `D:\HUBIVE_DATA`.
5. Keep both the original backup and quarantined directory until recovery is confirmed.

---

## 6. Recovering From Interrupted Backups

- If a backup fails or is interrupted mid-copy, `backend/video_backup.py` cleans up its own hidden `.staging_*` directory and publishes nothing.
- If the machine loses power before cleanup runs, inspect `D:\HUBIVE_VIDEO_BACKUPS` for hidden `.<backup_id>.staging_*` directories — they are ignored by `list` and never overwrite valid backups. Verify your latest published backup and re-run `create` to produce a fresh verified snapshot.
