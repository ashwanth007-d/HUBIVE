"""Unified local & optional AWS S3 storage adapter for HUBIVE.

Modes (controlled by `STORAGE_BACKEND` env var / `settings.storage_backend`):
- `local` (default): Stores videos under `HUBIVE_OUTPUT_DIR` with strict
  path-traversal prevention and serves them via authenticated backend routes.
- `s3`: Uploads to the configured AWS S3 bucket using boto3's standard
  credential chain (never hardcodes or logs AWS keys) and issues SigV4
  presigned GET URLs on demand. Never deletes existing S3 objects.
"""

from __future__ import annotations

import os
import re
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from backend.config import settings

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_CUSTOM_NICHE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9 _-]*[A-Za-z0-9])?$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")
MAX_CUSTOM_NICHE_LENGTH = 64
ALLOWED_VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".webm", ".zip"})


class StorageError(RuntimeError):
    """Base error for video storage operations."""


class InvalidStoragePathError(StorageError):
    """Raised when a niche, filename, or relative path fails safety validation."""


@dataclass(frozen=True)
class StoredObject:
    backend: str  # "local" | "s3"
    storage_path: str  # safe relative path (local) or S3 object key (s3)
    size_bytes: int
    content_type: str = "video/mp4"


def validate_safe_segment(segment: str) -> str:
    raw = str(segment or "").strip()
    decoded = unquote(raw)
    if (
        not raw
        or "\x00" in raw
        or "\x00" in decoded
        or ".." in raw
        or ".." in decoded
        or "/" in raw
        or "\\" in raw
        or "/" in decoded
        or "\\" in decoded
        or ":" in raw
        or ":" in decoded
    ):
        raise InvalidStoragePathError("Invalid storage segment.")
    if not _SAFE_SEGMENT_RE.fullmatch(raw):
        raise InvalidStoragePathError("Storage segment contains disallowed characters.")
    return raw


def validate_safe_filename(filename: str) -> str:
    raw = str(filename or "").strip()
    decoded = unquote(raw)
    if (
        not raw
        or "\x00" in raw
        or "\x00" in decoded
        or ".." in raw
        or ".." in decoded
        or "/" in raw
        or "\\" in raw
        or "/" in decoded
        or "\\" in decoded
        or ":" in raw
        or ":" in decoded
    ):
        raise InvalidStoragePathError("Invalid filename.")
    if not _SAFE_FILENAME_RE.fullmatch(raw):
        raise InvalidStoragePathError("Filename contains disallowed characters.")
    p = Path(raw)
    if p.is_absolute() or p.name != raw:
        raise InvalidStoragePathError("Filename must not include directories.")
    if p.suffix.lower() not in ALLOWED_VIDEO_EXTENSIONS:
        raise InvalidStoragePathError("Disallowed file extension.")
    return raw


def validate_custom_niche_name(
    name: Optional[str],
    *,
    max_length: int = MAX_CUSTOM_NICHE_LENGTH,
) -> str:
    """Strictly validate a user-supplied custom niche display name.

    Rejects path traversal (`..`), slashes, backslashes, drive prefixes, colons,
    null bytes, control characters, Unicode/encoded separator tricks, empty or
    whitespace-only values, and excessively long names WITHOUT silently
    rewriting malicious input into a different valid directory name.
    """
    if not isinstance(name, str):
        raise InvalidStoragePathError("Custom niche name must be a non-empty string.")

    # Reject control characters (including \x00, \r, \n, \t) in raw and decoded forms
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        raise InvalidStoragePathError("Custom niche name contains invalid control characters.")

    decoded = unquote(name)
    if decoded != name:
        # Reject percent-encoded tricks outright (e.g. %2e%2e%2f, %00, %5c)
        raise InvalidStoragePathError("Custom niche name contains disallowed encoded characters.")

    # Normalize Unicode compatibility forms so fullwidth slashes/dots cannot slip past
    nfkc = unicodedata.normalize("NFKC", name)
    if nfkc != name:
        raise InvalidStoragePathError("Custom niche name contains disallowed Unicode characters.")

    cleaned = name.strip()
    if not cleaned:
        raise InvalidStoragePathError("Custom niche name must not be empty or whitespace-only.")
    if len(cleaned) > max_length:
        raise InvalidStoragePathError(f"Custom niche name must be at most {max_length} characters.")

    # Reject traversal, separators, drive letters, colons, or dots anywhere
    if (
        ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or ":" in cleaned
        or _DRIVE_PREFIX_RE.match(cleaned)
        or any(ch in cleaned for ch in ('<', '>', '"', '|', '?', '*', '.'))
    ):
        raise InvalidStoragePathError("Custom niche name contains disallowed path characters.")

    if not _SAFE_CUSTOM_NICHE_RE.fullmatch(cleaned):
        raise InvalidStoragePathError("Custom niche name may only contain letters, numbers, spaces, hyphens, and underscores.")

    return cleaned


def custom_niche_to_slug(name: str, *, max_length: int = MAX_CUSTOM_NICHE_LENGTH) -> str:
    """Validate a custom niche name and convert it to a strict safe path segment."""
    validated = validate_custom_niche_name(name, max_length=max_length)
    slug = re.sub(r"\s+", "_", validated.lower())
    return validate_safe_segment(slug)


def ensure_contained_path(base_root: str | Path, *parts: str) -> Path:
    """Resolve `base_root / parts...` and enforce strict containment + no symlink escape."""
    root = Path(base_root).resolve()
    if not parts:
        raise InvalidStoragePathError("Path component is required.")

    current = root
    for raw_part in parts:
        part = str(raw_part or "").strip()
        decoded = unquote(part)
        if (
            not part
            or "\x00" in part
            or "\x00" in decoded
            or ".." in part
            or ".." in decoded
            or "/" in part
            or "\\" in part
            or "/" in decoded
            or "\\" in decoded
            or ":" in part
            or ":" in decoded
        ):
            raise InvalidStoragePathError("Invalid path component.")
        if current.exists() and current.is_symlink():
            raise InvalidStoragePathError("Symlink path components are not allowed.")
        candidate = current / part
        if candidate.exists() and candidate.is_symlink():
            raise InvalidStoragePathError("Symlink path components are not allowed.")
        current = candidate

    resolved = current.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise InvalidStoragePathError("Resolved path escapes allowed output root.") from exc
    if resolved == root:
        raise InvalidStoragePathError("Resolved path must be inside the output root.")
    return resolved


def validate_relative_storage_path(rel_path: str) -> tuple[str, str]:
    """Validate `<niche>/<filename>` (or nested safe segments) without traversal."""
    raw = str(rel_path or "").strip().replace("\\", "/")
    decoded = unquote(raw)
    if not raw or "\x00" in raw or "\x00" in decoded:
        raise InvalidStoragePathError("Invalid storage path.")
    if raw.startswith("/") or decoded.startswith("/") or ":" in raw or ":" in decoded:
        raise InvalidStoragePathError("Absolute paths are not allowed.")
    parts = [p for p in raw.split("/") if p]
    if len(parts) < 2:
        raise InvalidStoragePathError("Storage path must include niche and filename.")
    safe_dirs = [validate_safe_segment(p) for p in parts[:-1]]
    safe_name = validate_safe_filename(parts[-1])
    return "/".join(safe_dirs), safe_name


def get_output_root(output_dir: Optional[str] = None) -> Path:
    root = Path(output_dir or settings.output_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_local_file(storage_path: str, *, output_dir: Optional[str] = None) -> Optional[Path]:
    """Resolve a validated relative path strictly inside the configured output root."""
    safe_dir_rel, safe_name = validate_relative_storage_path(storage_path)
    root = get_output_root(output_dir)
    candidate = (root / safe_dir_rel / safe_name).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise InvalidStoragePathError("Resolved path escapes storage root.") from exc
    if candidate.is_symlink() or not candidate.is_file():
        return None
    return candidate


def _assert_nonempty_source(source_path: str | Path) -> tuple[Path, int]:
    src = Path(source_path)
    if not src.is_file():
        raise StorageError(f"Generated media file not found: {src.name}")
    size = src.stat().st_size
    if size <= 0:
        raise StorageError(f"Generated media file is empty: {src.name}")
    return src, size


def save_local_video(
    source_path: str | Path,
    niche: str,
    filename: str,
    *,
    output_dir: Optional[str] = None,
    content_type: str = "video/mp4",
) -> StoredObject:
    src, size = _assert_nonempty_source(source_path)
    safe_niche = validate_safe_segment(niche)
    safe_name = validate_safe_filename(filename)

    root = get_output_root(output_dir)
    target_dir = (root / safe_niche).resolve()
    try:
        target_dir.relative_to(root)
    except ValueError as exc:
        raise InvalidStoragePathError("Target niche directory escapes storage root.") from exc
    target_dir.mkdir(parents=True, exist_ok=True)

    dest = (target_dir / safe_name).resolve()
    try:
        dest.relative_to(target_dir)
    except ValueError as exc:
        raise InvalidStoragePathError("Target file escapes niche directory.") from exc

    if src.resolve() != dest:
        shutil.copy2(src, dest)

    final_size = dest.stat().st_size
    if final_size <= 0:
        raise StorageError("Stored local video file is empty.")

    rel_key = f"{safe_niche}/{safe_name}"
    return StoredObject(backend="local", storage_path=rel_key, size_bytes=final_size, content_type=content_type)


def get_s3_client(region_name: Optional[str] = None) -> Any:
    region = (region_name or settings.aws_region or "ap-south-1").strip()
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com" if region != "us-east-1" else None,
        config=Config(signature_version="s3v4"),
    )


def upload_s3_video(
    source_path: str | Path,
    niche: str,
    filename: str,
    *,
    content_type: str = "video/mp4",
    bucket: Optional[str] = None,
    region_name: Optional[str] = None,
    s3_client: Any = None,
) -> StoredObject:
    src, size = _assert_nonempty_source(source_path)
    safe_niche = validate_safe_segment(niche)
    safe_name = validate_safe_filename(filename)

    target_bucket = (bucket or settings.s3_bucket_name or "").strip()
    if not target_bucket:
        raise StorageError("S3_BUCKET_NAME is not configured.")

    s3_key = f"exports/{safe_niche}/{safe_name}"
    client = s3_client if s3_client is not None else get_s3_client(region_name)
    try:
        client.upload_file(
            str(src),
            target_bucket,
            s3_key,
            ExtraArgs={"ContentType": content_type},
        )
    except (BotoCoreError, ClientError, OSError) as exc:
        raise StorageError(f"S3 upload failed for key '{s3_key}': {exc}") from exc

    return StoredObject(backend="s3", storage_path=s3_key, size_bytes=size, content_type=content_type)


def generate_s3_presigned_url(
    s3_key: str,
    *,
    download: bool = False,
    filename: Optional[str] = None,
    expires_in: int = 3600,
    bucket: Optional[str] = None,
    region_name: Optional[str] = None,
    s3_client: Any = None,
) -> str:
    target_bucket = (bucket or settings.s3_bucket_name or "").strip()
    if not target_bucket:
        raise StorageError("S3_BUCKET_NAME is not configured.")
    client = s3_client if s3_client is not None else get_s3_client(region_name)
    params: dict[str, Any] = {"Bucket": target_bucket, "Key": s3_key}
    if download:
        dl_name = validate_safe_filename(filename or Path(s3_key).name)
        params["ResponseContentDisposition"] = f'attachment; filename="{dl_name}"'
    try:
        return client.generate_presigned_url("get_object", Params=params, ExpiresIn=expires_in)
    except (BotoCoreError, ClientError) as exc:
        raise StorageError(f"Failed to generate presigned URL: {exc}") from exc


def store_generated_video(
    source_path: str | Path,
    niche: str,
    filename: str,
    *,
    backend: Optional[str] = None,
    output_dir: Optional[str] = None,
    s3_client: Any = None,
    bucket: Optional[str] = None,
    region_name: Optional[str] = None,
    content_type: str = "video/mp4",
) -> StoredObject:
    mode = (backend or settings.storage_backend or "local").strip().lower()
    if mode == "s3":
        return upload_s3_video(
            source_path,
            niche,
            filename,
            content_type=content_type,
            bucket=bucket,
            region_name=region_name,
            s3_client=s3_client,
        )
    if mode == "local":
        return save_local_video(
            source_path,
            niche,
            filename,
            output_dir=output_dir,
            content_type=content_type,
        )
    raise StorageError(f"Unsupported STORAGE_BACKEND: {mode}")
