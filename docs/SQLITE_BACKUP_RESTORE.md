# HUBIVE — SQLite Backup & Restore Runbook

This guide covers HUBIVE's local SQLite backup system (`backend/backup.py`). It uses SQLite's official **online backup API (`sqlite3.Connection.backup`)**, which produces consistent snapshots safely even while the backend is running in `WAL` mode.

> **Important:** Database backups contain **SQLite metadata only** (`hubive_local.db`), **not** generated MP4 video files under `D:\HUBIVE_DATA`. Back up `D:\HUBIVE_DATA` separately.

---

## Default Backup Location & Settings

| Setting | Default | Purpose |
| :--- | :--- | :--- |
| `BACKUP_ENABLED` | `true` | Enables safe startup + periodic backup inside FastAPI |
| `BACKUP_DIR` | `D:\HUBIVE_BACKUPS` | Where timestamped `.db` snapshots and `.meta.json` files are saved |
| `BACKUP_INTERVAL_SECONDS` | `21600` (`6 hours`) | Interval between automated background backups |

Old backups are **never** automatically deleted or overwritten.

---

## 1. Create a Manual Backup

From the repository root (`C:\Users\acer\Desktop\vid-gen-main\vid-gen-main`):

```powershell
.\.venv\Scripts\python.exe -m backend.backup create
```

This creates:
- `D:\HUBIVE_BACKUPS\hubive_local_YYYYMMDD_HHMMSS_ffffff.db`
- `D:\HUBIVE_BACKUPS\hubive_local_YYYYMMDD_HHMMSS_ffffff.db.meta.json` (non-secret metadata: timestamp, size, migration versions, `PRAGMA integrity_check`, FK violation count)

---

## 2. List Available Backups

```powershell
.\.venv\Scripts\python.exe -m backend.backup list
```

Displays every `.db` backup newest-first with size, UTC creation time, migration versions, and verification status.

---

## 3. Verify an Individual Backup

```powershell
.\.venv\Scripts\python.exe -m backend.backup verify "D:\HUBIVE_BACKUPS\<backup_file>.db"
```

Runs strictly read-only checks:
- File exists and is non-empty
- `PRAGMA integrity_check` returns `ok`
- `PRAGMA foreign_key_check` returns `0` violations
- `schema_migrations` is readable

Exits with code `1` if the backup is missing, empty, or corrupt.

---

## 4. Isolated Test Restore (Safe — Never Touches Live DB)

To practice recovery **without** risking the live `hubive_local.db`:

```powershell
.\.venv\Scripts\python.exe -c "from backend.backup import restore_backup_to_isolated_path; print(restore_backup_to_isolated_path(r'D:\HUBIVE_BACKUPS\<backup_file>.db', r'D:\HUBIVE_BACKUPS\_restore_test\test_restored.db'))"
```

`restore_backup_to_isolated_path()` **refuses** to overwrite any existing file and **refuses** to target `hubive_local.db`.

Verify recovered table counts (read-only):

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('file:D:/HUBIVE_BACKUPS/_restore_test/test_restored.db?mode=ro', uri=True); print('integrity:', c.execute('PRAGMA integrity_check').fetchall()); print('migrations:', c.execute('SELECT version, name FROM schema_migrations ORDER BY version').fetchall()); print({t: c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ('users','jobs','videos','credit_ledger','ai_usage_logs','refresh_tokens')})"
```

---

## 5. Real Production Recovery Plan (Manual, Only During an Incident)

**Do NOT run these steps during normal testing.**

1. **Stop the backend and any standalone worker** cleanly so no process holds open SQLite connections or `-wal`/`-shm` files.
2. **Preserve the current live DB files** by moving (never deleting) `hubive_local.db`, `hubive_local.db-wal`, and `hubive_local.db-shm` into a timestamped quarantine folder (e.g., `D:\HUBIVE_BACKUPS\quarantine_<date>\`).
3. **Verify your chosen backup** using `python -m backend.backup verify <backup_file>.db`. Do not restore an unverified or corrupt backup.
4. **Restore into a fresh file** using `restore_backup_to_isolated_path()` (never overwriting), confirm `integrity_check=ok`, `foreign_key_check=[]`, expected `schema_migrations`, and row counts.
5. **Move the verified restored file** into place as `hubive_local.db` (with no stale `-wal`/`-shm` files from the quarantined DB!).
6. **Start one backend instance**, confirm `GET /api/health` returns `200`, and verify users can log in and view existing videos.
7. **Keep quarantined files** until full recovery is confirmed.

---

## 6. Handling Corrupt or Incomplete Backups

- If `verify` reports `integrity_check != "ok"`, `empty`, or a SQLite error:
  1. Do **not** restore from that file.
  2. Do **not** delete it immediately if investigating an incident — inspect the next-newest backup with `list` and `verify`.
  3. Check `D:\` free space and backend logs for `sqlite_backup_failed` events.
  4. Once a healthy backup is verified, create a fresh backup immediately after the live DB passes `PRAGMA integrity_check`.
