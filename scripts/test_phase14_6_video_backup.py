"""Phase 14.6 tests: Independent MP4 Video Backup, Manifest, Verification & Isolated Restore.

All tests run strictly on synthetic MP4-like files in isolated temporary directories.
NEVER touches D:\\HUBIVE_DATA or D:\\HUBIVE_VIDEO_BACKUPS.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.video_backup import (  # noqa: E402
    MANIFEST_FILENAME,
    VIDEOS_SUBDIR,
    VideoBackupError,
    create_video_backup,
    list_video_backups,
    load_manifest,
    restore_video_backup_to_isolated_dir,
    sha256_file,
    verify_video_backup,
)


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _write_file(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    digest, _sz = sha256_file(path)
    return digest


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p14_6_"))
    src_root = tmp / "synthetic_source"
    backup_root = tmp / "video_backups"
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
        # Build synthetic nested source tree with unrelated non-MP4 files & an empty dir
        expected_hashes = {
            "money/nested/clip_a.mp4": _write_file(src_root / "money" / "nested" / "clip_a.mp4", b"FAKE_MP4_A" * 200),
            "money/same_name.mp4": _write_file(src_root / "money" / "same_name.mp4", b"FAKE_MP4_MONEY" * 150),
            "custom/same_name.mp4": _write_file(src_root / "custom" / "same_name.mp4", b"FAKE_MP4_CUSTOM" * 175),
            "creepy_story_telling/deep/l2/final.mp4": _write_file(src_root / "creepy_story_telling" / "deep" / "l2" / "final.mp4", b"FAKE_MP4_FINAL" * 120),
        }
        (src_root / "empty_niche").mkdir(parents=True, exist_ok=True)
        # Unrelated files that MUST NOT be backed up
        _write_file(src_root / ".env", b"SECRET=SHOULD_NOT_COPY")
        _write_file(src_root / "money" / "temp.wav", b"WAV_DATA")
        _write_file(src_root / "money" / "subs.ass", b"ASS_DATA")
        _write_file(src_root / "notes.txt", b"NOTES")
        _write_file(src_root / "app.log", b"LOG_DATA")
        _write_file(src_root / "hubive_local.db", b"DB_DATA")

        state: dict = {}

        # 1. Multiple nested directories + excludes unrelated files
        def t1_nested_and_filtering():
            res = create_video_backup(source_dir=src_root, backup_root=backup_root, backup_id="hubive_videos_t1")
            bdir = Path(res.backup_dir)
            _assert(res.video_count == 4, f"expected 4 mp4s, got {res.video_count}")
            _assert(res.verification_status == "ok", "bad status")
            copied = sorted(p.relative_to(bdir / VIDEOS_SUBDIR).as_posix() for p in (bdir / VIDEOS_SUBDIR).rglob("*") if p.is_file())
            _assert(copied == sorted(expected_hashes.keys()), f"unexpected copied files: {copied}")
            state["b1"] = bdir

        run_test("1. Multiple nested directories & non-MP4 exclusion", t1_nested_and_filtering)

        # 2. Empty directories do not fail backup or appear as files
        def t2_empty_dir():
            empty_src = tmp / "empty_only_src"
            (empty_src / "empty_sub").mkdir(parents=True, exist_ok=True)
            res = create_video_backup(source_dir=empty_src, backup_root=backup_root, backup_id="hubive_videos_empty")
            _assert(res.video_count == 0 and res.total_bytes == 0, f"unexpected empty backup: {res}")
            v = verify_video_backup(res.backup_dir)
            _assert(v["ok"] is True and v["video_count"] == 0, f"empty verify failed: {v}")

        run_test("2. Empty directories handled cleanly", t2_empty_dir)

        # 3. Duplicate filenames in different folders stay isolated & distinct
        def t3_duplicate_filenames():
            m = load_manifest(state["b1"])
            by_rel = {e["relative_path"]: e["sha256"] for e in m["files"]}
            _assert(by_rel["money/same_name.mp4"] == expected_hashes["money/same_name.mp4"], "money hash mismatch")
            _assert(by_rel["custom/same_name.mp4"] == expected_hashes["custom/same_name.mp4"], "custom hash mismatch")
            _assert(by_rel["money/same_name.mp4"] != by_rel["custom/same_name.mp4"], "duplicate filenames collided!")

        run_test("3. Duplicate filenames in different folders preserved separately", t3_duplicate_filenames)

        # 4. SHA-256 verification & tamper detection
        def t4_sha256_verify():
            ok = verify_video_backup(state["b1"])
            _assert(ok["ok"] is True and ok["video_count"] == 4, f"verify failed: {ok}")
            # Tamper a separate copy of backup
            tampered = tmp / "tampered_backup"
            shutil.copytree(state["b1"], tampered)
            target = tampered / VIDEOS_SUBDIR / "money" / "same_name.mp4"
            target.write_bytes(b"X" + target.read_bytes()[1:])
            bad = verify_video_backup(tampered)
            _assert(bad["ok"] is False and any("SHA-256 mismatch" in e for e in bad["errors"]), f"tamper missed: {bad}")

        run_test("4. SHA-256 verification passes and detects tampering", t4_sha256_verify)

        # 5. File-size verification detects truncation/growth
        def t5_size_verify():
            bad_size = tmp / "bad_size_backup"
            shutil.copytree(state["b1"], bad_size)
            target = bad_size / VIDEOS_SUBDIR / "custom" / "same_name.mp4"
            target.write_bytes(target.read_bytes()[:10])
            bad = verify_video_backup(bad_size)
            _assert(bad["ok"] is False and any("Size mismatch" in e for e in bad["errors"]), f"size mismatch missed: {bad}")

        run_test("5. File-size verification detects truncation", t5_size_verify)

        # 6. Interrupted backup cleans staging dir & leaves existing backups intact
        def t6_interrupted_backup():
            before = sorted(p.name for p in backup_root.iterdir())
            def _boom(_src, dst, _rel):
                dst.write_bytes(b"PARTIAL_DATA")
                raise RuntimeError("Simulated mid-copy interruption")
            failed_ok = False
            try:
                create_video_backup(source_dir=src_root, backup_root=backup_root, backup_id="hubive_videos_boom", copy_hook=_boom)
            except RuntimeError:
                failed_ok = True
            _assert(failed_ok, "expected interrupted backup to raise")
            after = sorted(p.name for p in backup_root.iterdir())
            _assert(before == after, f"staging artifact left behind! before={before} after={after}")
            _assert(not (backup_root / "hubive_videos_boom").exists(), "incomplete backup was published!")

        run_test("6. Interrupted backup cleans staging dir and publishes nothing", t6_interrupted_backup)

        # 7. Existing backup collision refused without overwriting
        def t7_collision():
            collided = False
            try:
                create_video_backup(source_dir=src_root, backup_root=backup_root, backup_id="hubive_videos_t1")
            except VideoBackupError:
                collided = True
            _assert(collided, "must refuse colliding backup_id")
            _assert(verify_video_backup(state["b1"])["ok"], "existing backup altered on collision")

        run_test("7. Existing backup collision refused without overwrite", t7_collision)

        # 8. Manifest generation contains required fields & zero secrets/PII
        def t8_manifest():
            m = load_manifest(state["b1"])
            required_keys = {"backup_id", "created_at_utc", "source_dir_id", "video_count", "total_bytes", "verification_status", "files"}
            _assert(required_keys.issubset(set(m.keys())), f"missing manifest keys: {required_keys - set(m.keys())}")
            _assert(m["source_dir_id"] == "synthetic_source", f"unexpected source_dir_id: {m['source_dir_id']}")
            raw = json.dumps(m).lower()
            for forbidden in ("password", "jwt_secret", "api_key", "secret", "email", "token"):
                _assert(forbidden not in raw, f"forbidden field/text in manifest: {forbidden}")
            listed = list_video_backups(backup_root)
            _assert(len(listed) == 2, f"expected 2 backups listed, got {len(listed)}")

        run_test("8. Manifest schema valid and contains zero secrets or PII", t8_manifest)

        # 9. Missing source file during backup aborts & cleans staging
        def t9_missing_source():
            def _delete_during_copy(src, dst, rel):
                if rel == "custom/same_name.mp4":
                    raise VideoBackupError(f"Simulated missing source: {rel}")
                shutil.copy2(src, dst)
            failed_ok = False
            try:
                create_video_backup(source_dir=src_root, backup_root=backup_root, backup_id="hubive_videos_missing", copy_hook=_delete_during_copy)
            except VideoBackupError:
                failed_ok = True
            _assert(failed_ok, "expected missing source to fail backup")
            _assert(not (backup_root / "hubive_videos_missing").exists(), "incomplete backup published")
            _assert(all(not p.name.startswith(".") for p in backup_root.iterdir()), "staging dir leaked")

        run_test("9. Missing source file aborts cleanly without publishing", t9_missing_source)

        # 10. Source file modification during backup detected & aborted
        def t10_source_modified():
            mod_src = tmp / "mod_source"
            _write_file(mod_src / "money" / "a.mp4", b"ORIGINAL_BYTES" * 100)
            def _mutate_src(src, dst, _rel):
                shutil.copy2(src, dst)
                src.write_bytes(b"MODIFIED_BYTES" * 100)
            caught = False
            try:
                create_video_backup(source_dir=mod_src, backup_root=backup_root, backup_id="hubive_videos_mod", copy_hook=_mutate_src)
            except VideoBackupError as exc:
                caught = "modified during backup" in str(exc).lower() or "changed during backup" in str(exc).lower()
            _assert(caught, "source modification during backup was not caught!")
            _assert(not (backup_root / "hubive_videos_mod").exists(), "inconsistent backup was published")

        run_test("10. Source file modification during backup detected and aborted", t10_source_modified)

        # 11. Isolated restore verifies SHA-256 & refuses live/non-empty targets
        def t11_isolated_restore():
            restore_dir = tmp / "isolated_restore"
            res = restore_video_backup_to_isolated_dir(state["b1"], restore_dir, forbidden_live_dir=src_root)
            _assert(res["ok"] and res["video_count"] == 4, f"restore failed: {res}")
            for rel, h in expected_hashes.items():
                restored_h, _sz = sha256_file(restore_dir / Path(*rel.split("/")))
                _assert(restored_h == h, f"restored hash mismatch for {rel}")

            # Refuse restoring into non-empty target
            blocked_nonempty = False
            try:
                restore_video_backup_to_isolated_dir(state["b1"], restore_dir, forbidden_live_dir=src_root)
            except VideoBackupError:
                blocked_nonempty = True
            _assert(blocked_nonempty, "must refuse non-empty restore target")

            # Refuse restoring directly into live source directory (and D:\HUBIVE_DATA)
            blocked_live = False
            try:
                restore_video_backup_to_isolated_dir(state["b1"], src_root, forbidden_live_dir=src_root)
            except VideoBackupError:
                blocked_live = True
            _assert(blocked_live, "must refuse restoring into live dir")

            blocked_prod = False
            try:
                restore_video_backup_to_isolated_dir(state["b1"], Path(r"D:\HUBIVE_DATA\restore_test"))
            except VideoBackupError:
                blocked_prod = True
            _assert(blocked_prod, "must refuse restoring inside live D:\\HUBIVE_DATA")

        run_test("11. Isolated restore verifies SHA-256 and refuses overwrite/live dirs", t11_isolated_restore)

        # 12. Original source files remain completely preserved (hashes unchanged)
        def t12_source_preserved():
            for rel, h in expected_hashes.items():
                p = src_root / Path(*rel.split("/"))
                _assert(p.is_file(), f"source missing: {rel}")
                actual_h, _sz = sha256_file(p)
                _assert(actual_h == h, f"source modified: {rel}")
            _assert(verify_video_backup(state["b1"])["ok"], "backup altered after restore")

        run_test("12. Original source files and backup remain preserved", t12_source_preserved)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 14.6 tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
