"""Phase 14.5D tests: Safe Online SQLite Backup, Verification & Isolated Restore.

All tests run strictly in temporary directories. NEVER touches or targets
the real hubive_local.db or D:\\HUBIVE_BACKUPS.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.backup import (  # noqa: E402
    BackupError,
    SQLiteBackupScheduler,
    create_sqlite_backup,
    list_backups,
    restore_backup_to_isolated_path,
    verify_backup,
)
from backend.migrations.runner import run_migrations  # noqa: E402
from backend.models import Job, User, UserProfile  # noqa: E402


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _create_populated_wal_db(db_path: Path) -> dict[str, int]:
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(eng, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON;")
        cur.execute("PRAGMA journal_mode=WAL;")
        cur.execute("PRAGMA busy_timeout=5000;")
        cur.close()

    run_migrations(eng)
    fac = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    with fac() as db:
        u = User(email="backup_test@hubive.test", password_hash="$2b$12$fakehashplaceholdervalue00000000000000000000000000000", is_admin=False)
        u.profile = UserProfile(display_name="Backup Tester")
        db.add(u)
        db.flush()
        db.add(Job(user_id=u.id, niche="money", template="Test Backup", language="en", script_language="English", status="done", progress=100))
        db.commit()
    eng.dispose()
    return _table_counts(db_path)


def _table_counts(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        tables = ("schema_migrations", "users", "user_profiles", "jobs", "credit_ledger")
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}
    finally:
        conn.close()


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p14_5d_"))
    src_db = tmp / "isolated_source.db"
    backup_dir = tmp / "backups"
    passed = 0
    failed = 0

    def run_test(name: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1

    try:
        baseline = _create_populated_wal_db(src_db)
        state: dict = {}

        # 1. Backup creation & timestamped filename
        def test_create_backup():
            meta = create_sqlite_backup(source_db_path=src_db, backup_dir=backup_dir)
            bp = Path(meta.backup_path)
            mp = Path(meta.metadata_path)
            _assert(bp.is_file() and mp.is_file(), "backup or metadata missing")
            _assert(bp.name.startswith("hubive_local_") and bp.suffix == ".db", f"bad filename: {bp.name}")
            _assert(meta.integrity_check == "ok" and meta.foreign_key_violations == 0, f"bad meta: {meta}")
            _assert(meta.migrations == [1, 2, 3, 4, 5], f"unexpected migrations: {meta.migrations}")
            meta_json = json.loads(mp.read_text(encoding="utf-8"))
            _assert("password" not in json.dumps(meta_json).lower() and "email" not in json.dumps(meta_json).lower(), "sensitive info in metadata!")
            state["backup_1"] = bp

        run_test("1. Online backup creation, timestamped filename & safe metadata", test_create_backup)

        # 2. Multiple backups never overwrite existing files
        def test_multiple_no_overwrite():
            time.sleep(0.01)
            meta2 = create_sqlite_backup(source_db_path=src_db, backup_dir=backup_dir)
            bp2 = Path(meta2.backup_path)
            _assert(bp2 != state["backup_1"] and state["backup_1"].is_file() and bp2.is_file(), "overwrite occurred!")
            listed = list_backups(backup_dir)
            _assert(len(listed) == 2, f"expected 2 backups listed, got {len(listed)}")

        run_test("2. Multiple backups created without overwriting & list_backups works", test_multiple_no_overwrite)

        # 3. Backup verification (integrity + FK consistency + journal modes)
        def test_verify_backup():
            res = verify_backup(state["backup_1"])
            _assert(res["ok"] and res["integrity_check"] == "ok" and res["foreign_key_violations"] == 0, f"verify failed: {res}")
            b_conn = sqlite3.connect(f"file:{state['backup_1'].as_posix()}?mode=ro", uri=True)
            try:
                b_jm = b_conn.execute("PRAGMA journal_mode;").fetchone()[0].lower()
            finally:
                b_conn.close()
            _assert(b_jm == "delete", f"expected backup snapshot journal_mode=delete, got {b_jm}")
            s_conn = sqlite3.connect(f"file:{src_db.as_posix()}?mode=ro", uri=True)
            try:
                s_jm = s_conn.execute("PRAGMA journal_mode;").fetchone()[0].lower()
            finally:
                s_conn.close()
            _assert(s_jm == "wal", f"expected live source DB journal_mode=wal, got {s_jm}")
            sidecars = [p.name for p in backup_dir.iterdir() if p.name.endswith(("-wal", "-shm", "-journal")) or ".tmp_" in p.name]
            _assert(sidecars == [], f"unexpected staging or WAL/SHM sidecars in backup dir: {sidecars}")

        run_test("3. Backup integrity, FK check, DELETE snapshot mode & source stays WAL", test_verify_backup)

        # 4. WAL-mode live concurrent write captured cleanly via online backup API
        def test_wal_consistency():
            live_conn = sqlite3.connect(str(src_db), timeout=10.0)
            live_conn.execute("PRAGMA journal_mode=WAL;")
            live_conn.execute("INSERT INTO banned_ips (ip, reason, banned_at) VALUES ('192.0.2.55', 'wal test', datetime('now'))")
            live_conn.commit()
            try:
                wal_meta = create_sqlite_backup(source_db_path=src_db, backup_dir=backup_dir)
                check_conn = sqlite3.connect(f"file:{Path(wal_meta.backup_path).as_posix()}?mode=ro", uri=True)
                try:
                    cnt = check_conn.execute("SELECT COUNT(*) FROM banned_ips WHERE ip='192.0.2.55'").fetchone()[0]
                    _assert(cnt == 1, f"WAL committed write missing from backup! cnt={cnt}")
                finally:
                    check_conn.close()
                state["wal_backup"] = Path(wal_meta.backup_path)
            finally:
                live_conn.close()

        run_test("4. WAL-mode committed write captured consistently in online backup", test_wal_consistency)

        # 5. Restore into isolated temporary DB matches record counts & migrations
        def test_isolated_restore():
            restore_target = tmp / "restored_isolated.db"
            res = restore_backup_to_isolated_path(state["backup_1"], restore_target)
            _assert(res["ok"] and res["migrations"] == [1, 2, 3, 4, 5], f"restore verify failed: {res}")
            restored_counts = _table_counts(restore_target)
            _assert(restored_counts == baseline, f"count mismatch! baseline={baseline} restored={restored_counts}")

            # Refuse to overwrite existing target file
            blocked = False
            try:
                restore_backup_to_isolated_path(state["backup_1"], restore_target)
            except BackupError:
                blocked = True
            _assert(blocked, "must refuse to overwrite existing restore target!")

            # Refuse to restore over live hubive_local.db path
            live_blocked = False
            try:
                restore_backup_to_isolated_path(state["backup_1"], PROJECT_ROOT / "hubive_local.db")
            except BackupError:
                live_blocked = True
            _assert(live_blocked, "must refuse to restore directly over live hubive_local.db!")

        run_test("5. Isolated restore preserves counts & migrations and refuses live/overwrite", test_isolated_restore)

        # 6. Corrupt & empty backup detection
        def test_corrupt_detection():
            corrupt = backup_dir / "corrupt_sample.db"
            corrupt.write_bytes(b"THIS_IS_NOT_A_SQLITE_DATABASE_AT_ALL" * 20)
            res = verify_backup(corrupt)
            _assert(res["ok"] is False and res["exists"] is True, f"corrupt backup not caught: {res}")

            empty = backup_dir / "empty_sample.db"
            empty.write_bytes(b"")
            res_e = verify_backup(empty)
            _assert(res_e["ok"] is False and res_e["integrity_check"] == "empty", f"empty backup not caught: {res_e}")

            missing = verify_backup(backup_dir / "missing.db")
            _assert(missing["ok"] is False and missing["exists"] is False, f"missing backup not caught: {missing}")

        run_test("6. Corrupt, empty, and missing backups detected cleanly", test_corrupt_detection)

        # 7. Interrupted backup closes handles, cleans staging/sidecars & preserves existing backups/sidecars
        def test_interrupted_backup():
            preexisting_sidecar = backup_dir / "preexisting_sample.db-shm"
            preexisting_sidecar.write_bytes(b"keep-me-intact")
            before_files = sorted(p.name for p in backup_dir.iterdir())
            def _boom(_src, _dst):
                # Trigger a real write on dst staging connection before failing
                _dst.execute("PRAGMA journal_mode=WAL;")
                _dst.execute("CREATE TABLE IF NOT EXISTS _tmp_fail (id INTEGER PRIMARY KEY);")
                _dst.commit()
                raise RuntimeError("Simulated mid-backup interruption")

            failed_as_expected = False
            try:
                create_sqlite_backup(source_db_path=src_db, backup_dir=backup_dir, backup_hook=_boom)
            except RuntimeError:
                failed_as_expected = True
            _assert(failed_as_expected, "expected interrupted backup to raise")
            after_files = sorted(p.name for p in backup_dir.iterdir())
            _assert(before_files == after_files, f"staging artifact left behind or existing file altered! before={before_files} after={after_files}")
            _assert(preexisting_sidecar.is_file() and preexisting_sidecar.read_bytes() == b"keep-me-intact", "pre-existing sidecar file was modified or removed!")

        run_test("7. Interrupted backup closes handles, cleans staging/sidecars & preserves pre-existing files", test_interrupted_backup)

        # 8. Scheduler starts, performs startup backup safely, and stops cleanly
        def test_scheduler_lifecycle():
            sched_dir = tmp / "sched_backups"
            sched = SQLiteBackupScheduler(source_db_path=src_db, backup_dir=sched_dir, interval_seconds=3600)
            sched.start()
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline and not list_backups(sched_dir):
                time.sleep(0.1)
            sched.stop(timeout=5.0)
            _assert(not sched.is_running, "scheduler thread failed to stop")
            _assert(len(list_backups(sched_dir)) == 1, "scheduler startup backup did not run")

        run_test("8. SQLiteBackupScheduler runs startup backup & stops cleanly", test_scheduler_lifecycle)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 14.5D tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
