"""Independent, safe backup, verification, and isolated restore for HUBIVE MP4 videos.

Design guarantees:
- Completely independent from SQLite database backups (`backend/backup.py`).
- Discovers and copies `.mp4` files only, preserving relative directory structure.
- Ignores unrelated temp files, `.wav`, `.ass`, `.txt`, logs, databases, `.env`,
  and symlinks.
- Never deletes, moves, renames, or modifies source videos or existing backups.
- Never overwrites an existing backup folder or restore target.
- Copies into a hidden staging directory, verifies source stability (no mid-copy
  modification), destination file size, and SHA-256 hash for every file, writes
  `manifest.json` only after verification succeeds, then publishes exclusively.
- Cleans up only the current operation's own staging directory on failure.
- Manual execution only (no automatic scheduler).
- CLI: `python -m backend.video_backup create | list | verify <backup_dir> | inspect <backup_dir>`
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Optional

from backend.config import PROJECT_ROOT, settings

MANIFEST_FILENAME = "manifest.json"
VIDEOS_SUBDIR = "videos"
VIDEO_BACKUP_PREFIX = "hubive_videos"
_HASH_CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming reads
_FREE_SPACE_RESERVE_BYTES = 64 * 1024 * 1024  # keep 64 MiB safety margin


class VideoBackupError(RuntimeError):
    """Raised when a video backup, verification, or isolated restore fails."""


@dataclass(frozen=True)
class VideoBackupResult:
    backup_id: str
    backup_dir: str
    manifest_path: str
    created_at_utc: str
    source_dir_id: str
    video_count: int
    total_bytes: int
    verification_status: str  # "ok"


def default_video_backup_root() -> Path:
    env_override = os.getenv("VIDEO_BACKUP_DIR", "").strip()
    if env_override:
        return Path(env_override).resolve()
    if Path("D:\\").exists():
        return Path(r"D:\HUBIVE_VIDEO_BACKUPS")
    return (PROJECT_ROOT / "video_backups").resolve()


def _log_event(event: str, **fields: Any) -> None:
    payload = {
        "event": event,
        "ts": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[video_backup] {event}")


def sha256_file(path: Path) -> tuple[str, int]:
    """Compute streaming SHA-256 hex digest and total bytes read (read-only)."""
    if path.is_symlink() or not path.is_file():
        raise VideoBackupError(f"Expected regular file, not found or symlink: {path.name}")
    digest = hashlib.sha256()
    total = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(_HASH_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest().upper(), total


def _stat_signature(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_size, st.st_mtime_ns


def _validate_rel_mp4_path(rel_posix: str) -> PurePosixPath:
    raw = str(rel_posix or "").strip()
    if (
        not raw
        or "\x00" in raw
        or "\\" in raw
        or ":" in raw
        or raw.startswith("/")
    ):
        raise VideoBackupError(f"Unsafe relative video path in manifest: {raw!r}")
    p = PurePosixPath(raw)
    if p.is_absolute() or ".." in p.parts or "." in p.parts:
        raise VideoBackupError(f"Traversal or invalid segment in manifest path: {raw!r}")
    if len(p.parts) == 0 or p.suffix.lower() != ".mp4":
        raise VideoBackupError(f"Manifest entry must be an .mp4 file: {raw!r}")
    return p


def _ensure_contained(root: Path, target: Path) -> Path:
    resolved_root = root.resolve()
    resolved_target = target.resolve()
    try:
        resolved_target.relative_to(resolved_root)
    except ValueError as exc:
        raise VideoBackupError("Resolved path escapes allowed directory.") from exc
    if resolved_target == resolved_root:
        raise VideoBackupError("Resolved path must be inside the root directory.")
    return resolved_target


def discover_mp4_files(source_dir: str | Path) -> list[tuple[str, Path]]:
    """Recursively discover regular `.mp4` files inside `source_dir`.

    Returns sorted `(relative_posix_path, absolute_path)` pairs. Ignores symlinks
    and all non-MP4 files (`.wav`, `.ass`, `.txt`, `.db`, `.env`, logs, etc.).
    """
    root = Path(source_dir).resolve()
    if not root.is_dir():
        raise VideoBackupError(f"Source video directory does not exist: {root}")

    discovered: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        # Do not descend into symlinked directories
        dirnames[:] = sorted(d for d in dirnames if not (current / d).is_symlink())
        for name in sorted(filenames):
            if not name.lower().endswith(".mp4"):
                continue
            candidate = current / name
            if candidate.is_symlink() or not candidate.is_file():
                continue
            resolved = _ensure_contained(root, candidate)
            rel_posix = resolved.relative_to(root).as_posix()
            _validate_rel_mp4_path(rel_posix)
            discovered.append((rel_posix, resolved))

    discovered.sort(key=lambda item: item[0])
    return discovered


def _make_unique_backup_id(prefix: str = VIDEO_BACKUP_PREFIX) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    return f"{prefix}_{ts}"


def _ensure_free_space(target_dir: Path, required_bytes: int) -> None:
    check_path = target_dir
    while not check_path.exists() and check_path.parent != check_path:
        check_path = check_path.parent
    usage = shutil.disk_usage(check_path)
    needed = required_bytes + _FREE_SPACE_RESERVE_BYTES
    if usage.free < needed:
        raise VideoBackupError(
            f"Insufficient free space at {check_path}: available={usage.free} bytes, "
            f"required_with_reserve={needed} bytes."
        )


def create_video_backup(
    *,
    source_dir: Optional[str | Path] = None,
    backup_root: Optional[str | Path] = None,
    backup_id: Optional[str] = None,
    copy_hook: Optional[Callable[[Path, Path, str], None]] = None,
) -> VideoBackupResult:
    """Create a staged, SHA-256-verified, non-overwriting MP4 backup with manifest."""
    src_root = Path(source_dir or settings.output_dir).resolve()
    if not src_root.is_dir():
        raise VideoBackupError(f"Source video directory not found: {src_root}")

    out_root = Path(backup_root or default_video_backup_root()).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    chosen_id = (backup_id or _make_unique_backup_id()).strip()
    if not chosen_id or "/" in chosen_id or "\\" in chosen_id or ".." in chosen_id or ":" in chosen_id:
        raise VideoBackupError(f"Invalid backup_id: {chosen_id!r}")

    final_dir = out_root / chosen_id
    if final_dir.exists():
        raise VideoBackupError(f"Refusing to overwrite existing video backup: {chosen_id}")

    files = discover_mp4_files(src_root)
    estimated_bytes = sum(path.stat().st_size for _rel, path in files)
    _ensure_free_space(out_root, estimated_bytes)

    staging_dir = out_root / f".{chosen_id}.staging_{os.getpid()}_{secrets.token_hex(3)}"
    staging_videos_dir = staging_dir / VIDEOS_SUBDIR
    staging_videos_dir.mkdir(parents=True, exist_ok=False)

    manifest_entries: list[dict[str, Any]] = []
    total_bytes = 0
    try:
        for rel_posix, src_path in files:
            if not src_path.is_file() or src_path.is_symlink():
                raise VideoBackupError(f"Source MP4 missing or became symlink: {rel_posix}")

            pre_sig = _stat_signature(src_path)
            pre_hash, pre_size = sha256_file(src_path)

            dst_path = staging_videos_dir / Path(*PurePosixPath(rel_posix).parts)
            _ensure_contained(staging_videos_dir, dst_path)
            dst_path.parent.mkdir(parents=True, exist_ok=True)

            if copy_hook is not None:
                copy_hook(src_path, dst_path, rel_posix)
            else:
                shutil.copy2(src_path, dst_path)

            # Confirm source file still exists and was not modified during backup
            if not src_path.is_file():
                raise VideoBackupError(f"Source MP4 disappeared during backup: {rel_posix}")
            post_sig = _stat_signature(src_path)
            if post_sig != pre_sig:
                raise VideoBackupError(f"Source MP4 modified during backup: {rel_posix}")
            post_src_hash, post_src_size = sha256_file(src_path)
            if post_src_hash != pre_hash or post_src_size != pre_size:
                raise VideoBackupError(f"Source MP4 content changed during backup: {rel_posix}")

            # Verify destination copy size and SHA-256 hash
            if not dst_path.is_file():
                raise VideoBackupError(f"Copied destination MP4 missing: {rel_posix}")
            dst_hash, dst_size = sha256_file(dst_path)
            if dst_size != pre_size or dst_hash != pre_hash:
                raise VideoBackupError(
                    f"Backup verification mismatch for {rel_posix}: "
                    f"src=({pre_size}, {pre_hash[:12]}), dst=({dst_size}, {dst_hash[:12]})"
                )

            manifest_entries.append(
                {
                    "relative_path": rel_posix,
                    "size_bytes": dst_size,
                    "sha256": dst_hash,
                }
            )
            total_bytes += dst_size

        created_at = datetime.now(timezone.utc).isoformat()
        manifest_payload = {
            "backup_id": chosen_id,
            "created_at_utc": created_at,
            "source_dir_id": src_root.name,
            "video_count": len(manifest_entries),
            "total_bytes": total_bytes,
            "verification_status": "ok",
            "files": manifest_entries,
        }
        manifest_staging = staging_dir / MANIFEST_FILENAME
        with open(manifest_staging, "x", encoding="utf-8") as f:
            json.dump(manifest_payload, f, indent=2)

        # Exclusive publish: never overwrite an existing backup folder
        if final_dir.exists():
            raise VideoBackupError(f"Refusing to overwrite existing video backup: {chosen_id}")
        os.rename(str(staging_dir), str(final_dir))

        result = VideoBackupResult(
            backup_id=chosen_id,
            backup_dir=str(final_dir),
            manifest_path=str(final_dir / MANIFEST_FILENAME),
            created_at_utc=created_at,
            source_dir_id=src_root.name,
            video_count=len(manifest_entries),
            total_bytes=total_bytes,
            verification_status="ok",
        )
        _log_event(
            "video_backup_created",
            backup_id=result.backup_id,
            video_count=result.video_count,
            total_bytes=result.total_bytes,
            verification_status="ok",
        )
        return result
    except Exception as exc:
        _log_event("video_backup_failed", backup_id=chosen_id, error=str(exc))
        # Clean up ONLY this operation's own staging directory
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        raise


def load_manifest(backup_dir: str | Path) -> dict[str, Any]:
    root = Path(backup_dir).resolve()
    manifest_path = root / MANIFEST_FILENAME
    if not manifest_path.is_file():
        raise VideoBackupError(f"Manifest not found in backup directory: {root.name}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise VideoBackupError(f"Failed to read manifest JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise VideoBackupError("Manifest schema is invalid.")
    return data


def verify_video_backup(backup_dir: str | Path) -> dict[str, Any]:
    """Verify every MP4 in a backup directory against its manifest (read-only)."""
    root = Path(backup_dir).resolve()
    if not root.is_dir():
        return {
            "backup_dir": str(root),
            "exists": False,
            "ok": False,
            "video_count": 0,
            "total_bytes": 0,
            "errors": ["Backup directory does not exist."],
        }

    try:
        manifest = load_manifest(root)
    except VideoBackupError as exc:
        return {
            "backup_dir": str(root),
            "exists": True,
            "ok": False,
            "video_count": 0,
            "total_bytes": 0,
            "errors": [str(exc)],
        }

    videos_root = root / VIDEOS_SUBDIR
    errors: list[str] = []
    expected_rels: set[str] = set()
    computed_bytes = 0

    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            errors.append("Manifest contains non-object file entry.")
            continue
        rel_raw = str(entry.get("relative_path") or "")
        try:
            rel_path = _validate_rel_mp4_path(rel_raw)
        except VideoBackupError as exc:
            errors.append(str(exc))
            continue

        rel_posix = rel_path.as_posix()
        if rel_posix in expected_rels:
            errors.append(f"Duplicate manifest entry: {rel_posix}")
            continue
        expected_rels.add(rel_posix)

        expected_size = entry.get("size_bytes")
        expected_hash = str(entry.get("sha256") or "").upper()
        candidate = videos_root / Path(*rel_path.parts)
        try:
            resolved = _ensure_contained(videos_root, candidate)
        except VideoBackupError as exc:
            errors.append(f"{rel_posix}: {exc}")
            continue

        if resolved.is_symlink() or not resolved.is_file():
            errors.append(f"Missing video file: {rel_posix}")
            continue

        actual_hash, actual_size = sha256_file(resolved)
        computed_bytes += actual_size
        if actual_size != expected_size:
            errors.append(f"Size mismatch for {rel_posix}: expected={expected_size}, actual={actual_size}")
        if actual_hash != expected_hash:
            errors.append(f"SHA-256 mismatch for {rel_posix}")

    if videos_root.is_dir():
        actual_files = {rel for rel, _p in discover_mp4_files(videos_root)}
        extras = sorted(actual_files - expected_rels)
        for extra in extras:
            errors.append(f"Unexpected extra MP4 not in manifest: {extra}")
    elif expected_rels:
        errors.append("videos/ subdirectory missing from backup.")

    if manifest.get("video_count") != len(expected_rels):
        errors.append(
            f"Manifest video_count mismatch: manifest={manifest.get('video_count')}, entries={len(expected_rels)}"
        )
    if manifest.get("total_bytes") != computed_bytes:
        errors.append(
            f"Manifest total_bytes mismatch: manifest={manifest.get('total_bytes')}, computed={computed_bytes}"
        )

    ok = len(errors) == 0
    return {
        "backup_id": manifest.get("backup_id"),
        "backup_dir": str(root),
        "exists": True,
        "ok": ok,
        "video_count": len(expected_rels),
        "total_bytes": computed_bytes,
        "errors": errors,
    }


def list_video_backups(backup_root: Optional[str | Path] = None) -> list[dict[str, Any]]:
    """List published video backups newest-first (ignores hidden staging dirs)."""
    root = Path(backup_root or default_video_backup_root()).resolve()
    if not root.is_dir():
        return []

    results: list[dict[str, Any]] = []
    for child in sorted(root.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not child.is_dir() or child.name.startswith("."):
            continue
        manifest_file = child / MANIFEST_FILENAME
        meta: dict[str, Any] = {}
        if manifest_file.is_file():
            try:
                meta = json.loads(manifest_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                meta = {}
        results.append(
            {
                "backup_id": meta.get("backup_id") or child.name,
                "path": str(child),
                "created_at_utc": meta.get("created_at_utc"),
                "source_dir_id": meta.get("source_dir_id"),
                "video_count": meta.get("video_count"),
                "total_bytes": meta.get("total_bytes"),
                "verification_status": meta.get("verification_status", "unverified"),
                "has_manifest": manifest_file.is_file(),
            }
        )
    return results


def _paths_overlap(a: Path, b: Path) -> bool:
    ra = a.resolve()
    rb = b.resolve()
    if ra == rb:
        return True
    try:
        ra.relative_to(rb)
        return True
    except ValueError:
        pass
    try:
        rb.relative_to(ra)
        return True
    except ValueError:
        return False


def restore_video_backup_to_isolated_dir(
    backup_dir: str | Path,
    target_dir: str | Path,
    *,
    forbidden_live_dir: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Restore a verified video backup into a new, empty isolated directory."""
    src_root = Path(backup_dir).resolve()
    dst_root = Path(target_dir).resolve()
    live_default = Path(settings.output_dir).resolve()
    forbidden = Path(forbidden_live_dir).resolve() if forbidden_live_dir else live_default

    if _paths_overlap(dst_root, forbidden) or _paths_overlap(dst_root, live_default):
        raise VideoBackupError("Refusing to restore directly into or overlapping the live video directory.")
    if _paths_overlap(dst_root, src_root):
        raise VideoBackupError("Refusing to restore into or overlapping the backup directory itself.")

    if dst_root.exists():
        if not dst_root.is_dir():
            raise VideoBackupError(f"Restore target exists and is not a directory: {dst_root}")
        if any(dst_root.iterdir()):
            raise VideoBackupError(f"Refusing to restore into non-empty directory: {dst_root}")

    check = verify_video_backup(src_root)
    if not check["ok"]:
        raise VideoBackupError(f"Cannot restore corrupt or incomplete backup: {check['errors']}")

    manifest = load_manifest(src_root)
    _ensure_free_space(dst_root, int(manifest.get("total_bytes") or 0))
    dst_root.mkdir(parents=True, exist_ok=True)

    videos_root = src_root / VIDEOS_SUBDIR
    restored_count = 0
    restored_bytes = 0

    for entry in manifest["files"]:
        rel_path = _validate_rel_mp4_path(entry["relative_path"])
        expected_size = int(entry["size_bytes"])
        expected_hash = str(entry["sha256"]).upper()

        src_file = _ensure_contained(videos_root, videos_root / Path(*rel_path.parts))
        dst_file = _ensure_contained(dst_root, dst_root / Path(*rel_path.parts))
        if dst_file.exists():
            raise VideoBackupError(f"Refusing to overwrite existing restored file: {rel_path.as_posix()}")

        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)

        actual_hash, actual_size = sha256_file(dst_file)
        if actual_size != expected_size or actual_hash != expected_hash:
            raise VideoBackupError(
                f"Restored video verification failed for {rel_path.as_posix()}: "
                f"expected=({expected_size}, {expected_hash[:12]}), actual=({actual_size}, {actual_hash[:12]})"
            )
        restored_count += 1
        restored_bytes += actual_size

    _log_event(
        "video_backup_restored_isolated",
        backup_id=manifest.get("backup_id"),
        video_count=restored_count,
        total_bytes=restored_bytes,
    )
    return {
        "ok": True,
        "backup_id": manifest.get("backup_id"),
        "target_dir": str(dst_root),
        "video_count": restored_count,
        "total_bytes": restored_bytes,
    }


def _cli() -> None:
    parser = argparse.ArgumentParser(description="HUBIVE independent MP4 video backup utility")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create", help="Create a verified MP4 backup in D:\\HUBIVE_VIDEO_BACKUPS")
    sub.add_parser("list", help="List available MP4 backups")
    v_parser = sub.add_parser("verify", help="Verify an MP4 backup against its manifest")
    v_parser.add_argument("backup_dir", help="Path to the backup directory")
    i_parser = sub.add_parser("inspect", help="Print summary metadata from a backup manifest")
    i_parser.add_argument("backup_dir", help="Path to the backup directory")

    args = parser.parse_args()
    if args.command == "create":
        res = create_video_backup()
        print(json.dumps(res.__dict__, indent=2))
    elif args.command == "list":
        print(json.dumps(list_video_backups(), indent=2))
    elif args.command == "verify":
        res = verify_video_backup(args.backup_dir)
        print(json.dumps(res, indent=2))
        if not res["ok"]:
            raise SystemExit(1)
    elif args.command == "inspect":
        manifest = load_manifest(args.backup_dir)
        summary = {k: v for k, v in manifest.items() if k != "files"}
        summary["sample_files"] = manifest["files"][:5]
        print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    _cli()
