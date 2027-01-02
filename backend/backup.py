"""Safe online SQLite backup, verification, listing, and isolated restore module.

Design guarantees:
- Uses SQLite's official online backup API (`sqlite3.Connection.backup`), safe
  for live WAL-mode databases without stopping readers/writers.
- Opens the source database strictly read-only (`mode=ro`).
- Stages every backup to a temporary file, runs `PRAGMA integrity_check` and
  `PRAGMA foreign_key_check`, and publishes exclusively without ever
  overwriting an existing backup file.
- Never copies MP4 videos, never deletes old backups, never resets or modifies
  the live database, and never exposes secrets or sensitive row contents.
- CLI: `python -m backend.backup create | list | verify <backup_path>`
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from backend.config import PROJECT_ROOT, settings


class BackupError(RuntimeError):
    """Raised when a backup, verification, or isolated restore fails."""


@dataclass(frozen=True)
class BackupMetadata:
    backup_path: str
    metadata_path: str
    created_at_utc: str
    source_db_name: str
    size_bytes: int
    migrations: list[int]
    integrity_check: str
    foreign_key_violations: int
    status: str  # "ok" | "corrupt"


def _log_backup(event: str, **fields: Any) -> None:
    payload = {
        "event": event,
        "ts": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[backup] {event}")


def resolve_sqlite_db_path(database_url: Optional[str] = None) -> Path:
    """Resolve a SQLite file path from a SQLAlchemy DATABASE_URL."""
    url = (database_url or settings.database_url).strip()
    if not url.startswith("sqlite:///"):
        raise BackupError("Online SQLite backup requires a file-based sqlite:/// DATABASE_URL.")
    raw_path = url[len("sqlite:///") :]
    if not raw_path or raw_path == ":memory:":
        raise BackupError("In-memory SQLite databases cannot be backed up to disk.")
    return Path(raw_path).resolve()


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise BackupError(f"Database file not found: {db_path.name}")
    # Open strictly read-only so backups and checks never mutate the source file.
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=30.0)
    conn.execute("PRAGMA busy_timeout=5000;")
    return conn


def _read_migrations(conn: sqlite3.Connection) -> list[int]:
    has_table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not has_table:
        return []
    rows = conn.execute("SELECT version FROM schema_migrations ORDER BY version ASC").fetchall()
    return [int(r[0]) for r in rows]


def _make_unique_backup_path(backup_dir: Path, prefix: str = "hubive_local") -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    candidate = backup_dir / f"{prefix}_{ts}.db"
    if not candidate.exists():
        return candidate
    suffix = secrets.token_hex(3)
    return backup_dir / f"{prefix}_{ts}_{suffix}.db"


def verify_backup(backup_path: str | Path) -> dict[str, Any]:
    """Verify an individual SQLite backup file without modifying it."""
    path = Path(backup_path).resolve()
    if not path.is_file():
        return {
            "path": str(path),
            "exists": False,
            "ok": False,
            "size_bytes": 0,
            "integrity_check": "missing",
            "foreign_key_violations": -1,
            "migrations": [],
            "error": "Backup file does not exist.",
        }

    size = path.stat().st_size
    if size <= 0:
        return {
            "path": str(path),
            "exists": True,
            "ok": False,
            "size_bytes": 0,
            "integrity_check": "empty",
            "foreign_key_violations": -1,
            "migrations": [],
            "error": "Backup file is empty (incomplete backup).",
        }

    conn: Optional[sqlite3.Connection] = None
    try:
        conn = _connect_readonly(path)
        integ_rows = conn.execute("PRAGMA integrity_check;").fetchall()
        integ = str(integ_rows[0][0]) if integ_rows else "unknown"
        fk_rows = conn.execute("PRAGMA foreign_key_check;").fetchall()
        fk_count = len(fk_rows)
        migrations = _read_migrations(conn)
        ok = (integ.lower() == "ok") and (fk_count == 0)
        return {
            "path": str(path),
            "exists": True,
            "ok": ok,
            "size_bytes": size,
            "integrity_check": integ,
            "foreign_key_violations": fk_count,
            "migrations": migrations,
            "error": None if ok else "Integrity or foreign-key check failed.",
        }
    except sqlite3.DatabaseError as exc:
        return {
            "path": str(path),
            "exists": True,
            "ok": False,
            "size_bytes": size,
            "integrity_check": "error",
            "foreign_key_violations": -1,
            "migrations": [],
            "error": f"SQLite error: {exc}",
        }
    finally:
        if conn is not None:
            conn.close()


def create_sqlite_backup(
    *,
    source_db_path: Optional[str | Path] = None,
    backup_dir: Optional[str | Path] = None,
    prefix: str = "hubive_local",
    backup_hook: Optional[Callable[[sqlite3.Connection, sqlite3.Connection], None]] = None,
) -> BackupMetadata:
    """Create a verified, timestamped, non-overwriting online SQLite backup."""
    src_path = Path(source_db_path).resolve() if source_db_path else resolve_sqlite_db_path()
    out_dir = Path(backup_dir or settings.backup_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    final_path = _make_unique_backup_path(out_dir, prefix=prefix)
    meta_path = final_path.with_suffix(".db.meta.json")
    if final_path.exists() or meta_path.exists():
        raise BackupError(f"Refusing to overwrite existing backup: {final_path.name}")

    staging_path = out_dir / f".{final_path.name}.tmp_{os.getpid()}_{secrets.token_hex(3)}"

    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        src_conn = _connect_readonly(src_path)
        dst_conn = sqlite3.connect(str(staging_path), timeout=30.0)
        if backup_hook is not None:
            backup_hook(src_conn, dst_conn)
        else:
            # SQLite's online backup API produces a transactionally consistent snapshot
            # even while the source DB is actively running in WAL mode.
            src_conn.backup(dst_conn)
        dst_conn.commit()
        # Convert the destination snapshot copy ONLY (never the live source DB)
        # to DELETE journal mode so each published backup is a portable single
        # .db file and does not create -wal/-shm sidecars during verification.
        jm_row = dst_conn.execute("PRAGMA journal_mode=DELETE;").fetchone()
        jm_value = str(jm_row[0]).lower() if jm_row else ""
        if jm_value != "delete":
            raise BackupError(
                f"Failed to set backup snapshot journal_mode=DELETE (got {jm_value!r})."
            )
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        check = verify_backup(staging_path)
        if not check["ok"]:
            raise BackupError(
                f"Backup verification failed (integrity={check['integrity_check']}, "
                f"fk_violations={check['foreign_key_violations']})."
            )

        # Exclusive publish: hard-link/rename only if target does not exist
        if final_path.exists():
            raise BackupError(f"Refusing to overwrite existing backup: {final_path.name}")
        os.rename(str(staging_path), str(final_path))

        created_at = datetime.now(timezone.utc).isoformat()
        size_bytes = final_path.stat().st_size
        meta = BackupMetadata(
            backup_path=str(final_path),
            metadata_path=str(meta_path),
            created_at_utc=created_at,
            source_db_name=src_path.name,
            size_bytes=size_bytes,
            migrations=check["migrations"],
            integrity_check=check["integrity_check"],
            foreign_key_violations=check["foreign_key_violations"],
            status="ok",
        )
        meta_payload = {
            "backup_file": final_path.name,
            "created_at_utc": meta.created_at_utc,
            "source_db_name": meta.source_db_name,
            "size_bytes": meta.size_bytes,
            "migrations": meta.migrations,
            "integrity_check": meta.integrity_check,
            "foreign_key_violations": meta.foreign_key_violations,
            "status": meta.status,
        }
        with open(meta_path, "x", encoding="utf-8") as f:
            json.dump(meta_payload, f, indent=2)

        _log_backup(
            "sqlite_backup_created",
            file=final_path.name,
            size_bytes=size_bytes,
            migrations=meta.migrations,
            integrity="ok",
        )
        return meta
    except Exception as exc:
        _log_backup("sqlite_backup_failed", error=str(exc))
        # Close both handles BEFORE unlinking so Windows releases file locks cleanly.
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
            dst_conn = None
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass
            src_conn = None
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(f"{staging_path}{suffix}")
            if candidate.exists():
                try:
                    candidate.unlink()
                except OSError:
                    pass
        raise
    finally:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass


def list_backups(backup_dir: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """List available SQLite backups newest-first without modifying or deleting any file."""
    out_dir = Path(backup_dir or settings.backup_dir).resolve()
    if not out_dir.is_dir():
        return []

    results: list[dict[str, Any]] = []
    for db_file in sorted(out_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        meta_file = db_file.with_suffix(".db.meta.json")
        meta: dict[str, Any] = {}
        if meta_file.is_file():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        stat = db_file.stat()
        results.append(
            {
                "file": db_file.name,
                "path": str(db_file),
                "size_bytes": stat.st_size,
                "created_at_utc": meta.get("created_at_utc")
                or datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                "migrations": meta.get("migrations"),
                "integrity_check": meta.get("integrity_check", "unverified"),
                "status": meta.get("status", "unknown"),
                "has_metadata": meta_file.is_file(),
            }
        )
    return results


def restore_backup_to_isolated_path(
    backup_path: str | Path,
    target_path: str | Path,
    *,
    forbidden_live_path: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Restore a verified backup into a separate NEW database file (never overwrites)."""
    src = Path(backup_path).resolve()
    dst = Path(target_path).resolve()
    live_default = (PROJECT_ROOT / "hubive_local.db").resolve()
    forbidden = Path(forbidden_live_path).resolve() if forbidden_live_path else live_default

    if dst == forbidden or dst == live_default:
        raise BackupError("Refusing to restore directly over the live database file.")
    if dst.exists():
        raise BackupError(f"Refusing to overwrite existing target file: {dst.name}")

    check = verify_backup(src)
    if not check["ok"]:
        raise BackupError(f"Cannot restore corrupt or missing backup: {check.get('error')}")

    dst.parent.mkdir(parents=True, exist_ok=True)
    src_conn: Optional[sqlite3.Connection] = None
    dst_conn: Optional[sqlite3.Connection] = None
    try:
        src_conn = _connect_readonly(src)
        dst_conn = sqlite3.connect(str(dst), timeout=30.0)
        src_conn.backup(dst_conn)
        dst_conn.execute("PRAGMA journal_mode=WAL;")
        dst_conn.execute("PRAGMA foreign_keys=ON;")
        dst_conn.commit()
    except Exception:
        if dst_conn is not None:
            try:
                dst_conn.close()
            except Exception:
                pass
            dst_conn = None
        if src_conn is not None:
            try:
                src_conn.close()
            except Exception:
                pass
            src_conn = None
        for suffix in ("", "-wal", "-shm", "-journal"):
            candidate = Path(f"{dst}{suffix}")
            if candidate.exists():
                try:
                    candidate.unlink()
                except OSError:
                    pass
        raise
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    post = verify_backup(dst)
    if not post["ok"]:
        raise BackupError(f"Restored database failed verification: {post.get('error')}")
    return post


class SQLiteBackupScheduler:
    """Single lightweight daemon scheduler for startup + periodic online backups."""

    def __init__(
        self,
        *,
        source_db_path: Optional[str | Path] = None,
        backup_dir: Optional[str | Path] = None,
        interval_seconds: Optional[int] = None,
    ) -> None:
        self.source_db_path = source_db_path
        self.backup_dir = backup_dir or settings.backup_dir
        self.interval_seconds = max(
            60,
            int(settings.backup_interval_seconds if interval_seconds is None else interval_seconds),
        )
        self._stop_event = threading.Event()
        self._run_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None

    @property
    def is_running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def run_backup_once(self) -> bool:
        """Run one non-overlapping backup safely; never raises into caller."""
        if not self._run_lock.acquire(blocking=False):
            _log_backup("sqlite_backup_skipped_overlap")
            return False
        try:
            create_sqlite_backup(
                source_db_path=self.source_db_path,
                backup_dir=self.backup_dir,
            )
            return True
        except Exception as exc:
            _log_backup("sqlite_backup_scheduler_error", error=str(exc))
            return False
        finally:
            self._run_lock.release()

    def _loop(self) -> None:
        _log_backup(
            "sqlite_backup_scheduler_started",
            interval_seconds=self.interval_seconds,
            backup_dir=str(self.backup_dir),
        )
        # Safe non-blocking startup backup
        if not self._stop_event.is_set():
            self.run_backup_once()
        # Periodic loop
        while not self._stop_event.wait(self.interval_seconds):
            self.run_backup_once()
        _log_backup("sqlite_backup_scheduler_stopped")

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="hubive-sqlite-backup",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)


def _cli() -> None:
    parser = argparse.ArgumentParser(description="HUBIVE SQLite backup management")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create", help="Create a verified online SQLite backup")
    sub.add_parser("list", help="List available backups")
    v_parser = sub.add_parser("verify", help="Verify an individual backup file")
    v_parser.add_argument("path", help="Path to the .db backup file")

    args = parser.parse_args()
    if args.command == "create":
        meta = create_sqlite_backup()
        print(json.dumps(meta.__dict__, indent=2))
    elif args.command == "list":
        print(json.dumps(list_backups(), indent=2))
    elif args.command == "verify":
        res = verify_backup(args.path)
        print(json.dumps(res, indent=2))
        if not res["ok"]:
            raise SystemExit(1)


if __name__ == "__main__":
    _cli()

