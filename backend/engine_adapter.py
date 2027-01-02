"""Adapter connecting `LocalJobWorker` / `SQLiteJobQueue` to HUBIVE video engines.

Preserves all existing niche engines (`money`, `healthy_foods`,
`creepy_story_telling`, `custom` / `general_shorts`), OpenRouter AI usage
logging, SQLite media caching, Edge TTS, FFmpeg rendering, subtitle burn-in,
and unified local / optional AWS S3 storage.
"""

from __future__ import annotations

import os
import random
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.ai_provider import record_ai_usage_to_db
from backend.config import settings
from backend.db import SessionLocal
from backend.job_queue import JobContext, JobProcessorFn, JobResult
from backend.media_cache import SQLiteMediaCache
from backend.models import Video
from backend.storage import (
    InvalidStoragePathError,
    StorageError,
    ensure_contained_path,
    store_generated_video,
    validate_custom_niche_name,
    validate_safe_segment,
)

SUPPORTED_NICHES = {
    "money": "money",
    "healthy_foods": "healthy_foods",
    "health": "healthy_foods",
    "creepy_story_telling": "creepy_story_telling",
    "creepy": "creepy_story_telling",
    "custom": "custom",
    "general_shorts": "custom",
    "general": "custom",
}

LANGUAGE_MAP = {
    "en": "English",
    "ta": "Tamil",
    "hi": "Hindi",
}


def normalize_niche(niche: str, custom_niche_name: Optional[str] = None) -> tuple[str, Optional[str]]:
    """Normalize incoming niche names and strictly validate custom niche names.

    Raises `InvalidStoragePathError` on malicious, empty (for custom), traversal,
    separator, control-character, or encoded niche inputs without silently
    rewriting them into another directory name.
    """
    if not isinstance(niche, str) or not niche.strip():
        raise InvalidStoragePathError("Niche name must not be empty.")
    raw = niche.strip().lower().replace(" ", "_")

    # Reject traversal/separators/control chars in `niche` itself
    if raw not in ("general_shorts", "general") and raw not in SUPPORTED_NICHES:
        validated_niche = validate_custom_niche_name(niche)
        if custom_niche_name is not None:
            validated_custom = validate_custom_niche_name(custom_niche_name)
            return "custom", validated_custom
        return "custom", validated_niche

    if raw in ("general_shorts", "general") or SUPPORTED_NICHES[raw] == "custom":
        if custom_niche_name is None:
            return "custom", "General Shorts"
        return "custom", validate_custom_niche_name(custom_niche_name)

    canonical = SUPPORTED_NICHES[raw]
    # Built-in niches ignore empty omitted string (UI default), but reject any non-empty unsafe input
    if custom_niche_name is None or custom_niche_name == "":
        return canonical, None
    return canonical, validate_custom_niche_name(custom_niche_name)


def _make_video_repository_hooks(session_factory: sessionmaker[Session]):
    def is_duplicate(content_hash: str) -> bool:
        with session_factory() as session:
            return (
                session.scalar(select(Video.id).where(Video.content_hash == content_hash))
                is not None
            )

    def reserve_video(row: dict[str, Any]) -> str:
        with session_factory() as session:
            try:
                session.add(
                    Video(
                        job_id=row.get("job_id"),
                        user_id=row["user_id"],
                        niche=row["niche"],
                        topic=row["topic"],
                        normalized_topic=(row.get("normalized_topic") or row["topic"].lower().strip())[:255],
                        script=row["script"],
                        title=(row.get("title") or row["topic"])[:255],
                        description=row.get("description") or "",
                        content_hash=row["content_hash"],
                    )
                )
                session.commit()
                return "inserted"
            except IntegrityError:
                session.rollback()
                return "duplicate"

    def unreserve_video(content_hash: str) -> None:
        with session_factory() as session:
            session.execute(delete(Video).where(Video.content_hash == content_hash))
            session.commit()

    return is_duplicate, reserve_video, unreserve_video


def create_engine_instance(
    niche: str,
    *,
    custom_niche_name: Optional[str] = None,
    language: str = "en",
    script_language: Optional[str] = None,
    watermark: bool = False,
    job_id: Optional[str] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
    progress_callback: Optional[Callable[[int, str], None]] = None,
    cache_client: Any = None,
    duplicate_checker: Optional[Callable[[str], bool]] = None,
    video_recorder: Optional[Callable[[dict[str, Any]], str]] = None,
    video_unreserver: Optional[Callable[[str], None]] = None,
    ai_usage_recorder: Optional[Callable[..., None]] = None,
) -> Any:
    """Instantiate the matching existing HUBIVE engine with local injected hooks."""
    from engines import ShortsProductionEngine

    norm_niche, norm_custom = normalize_niche(niche, custom_niche_name)
    lang = (language or "en").strip().lower()
    if lang not in LANGUAGE_MAP:
        lang = "en"
    resolved_script_lang = script_language or LANGUAGE_MAP[lang]

    return ShortsProductionEngine(
        norm_niche,
        custom_niche_name=norm_custom,
        language=lang,
        script_language=resolved_script_lang,
        watermark=bool(watermark),
        job_id=job_id,
        cancel_check=cancel_check,
        progress_callback=progress_callback,
        cache_client=cache_client,
        duplicate_checker=duplicate_checker,
        video_recorder=video_recorder,
        video_unreserver=video_unreserver,
        ai_usage_recorder=ai_usage_recorder,
        skip_legacy_upload=True,
    )


def create_engine_job_processor(
    *,
    session_factory: sessionmaker[Session] | None = None,
    storage_backend: Optional[str] = None,
    output_dir: Optional[str] = None,
    s3_client: Any = None,
    engine_factory: Optional[Callable[..., Any]] = None,
) -> JobProcessorFn:
    """Build a `JobProcessorFn` wiring SQLite queue jobs to real HUBIVE engines."""
    active_factory = session_factory or SessionLocal
    media_cache = SQLiteMediaCache(active_factory)
    build_engine_fn = engine_factory or create_engine_instance

    def _usage_recorder(**kwargs: Any) -> None:
        record_ai_usage_to_db(active_factory, **kwargs)

    def _process(ctx: JobContext) -> JobResult:
        from engines.base import JobCancelledError, clear_ai_context, set_ai_context

        if not ctx.niche or not ctx.job_id or not ctx.user_id:
            raise ValueError("Job is missing required niche, job_id, or user_id.")

        norm_niche, norm_custom = normalize_niche(ctx.niche, ctx.custom_niche_name)
        is_duplicate, reserve_video, unreserve_video = _make_video_repository_hooks(active_factory)

        engine = build_engine_fn(
            norm_niche,
            custom_niche_name=norm_custom,
            language=ctx.language,
            script_language=ctx.script_language,
            watermark=ctx.watermark,
            job_id=ctx.job_id,
            cancel_check=ctx.is_cancelled,
            progress_callback=lambda pct, msg: ctx.update_progress(pct, msg),
            cache_client=media_cache,
            duplicate_checker=is_duplicate,
            video_recorder=reserve_video,
            video_unreserver=unreserve_video,
            ai_usage_recorder=_usage_recorder,
        )

        # Ensure per-job output base and temp dir are strictly contained inside configured output_dir.
        target_output_root = output_dir or settings.output_dir
        safe_engine_niche = validate_safe_segment(engine.niche)
        safe_job_id = validate_safe_segment(str(ctx.job_id))
        if target_output_root and not os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
            contained_base = ensure_contained_path(target_output_root, safe_engine_niche)
            engine.output_base = str(contained_base)
            os.makedirs(engine.output_base, exist_ok=True)

        tmp_dir_guess = str(ensure_contained_path(engine.output_base, f"tmp_{safe_job_id}"))
        set_ai_context(job_id=ctx.job_id, usage_recorder=_usage_recorder)
        try:
            if ctx.is_cancelled():
                raise JobCancelledError("Job cancelled before topic selection.")

            if ctx.template and str(ctx.template).strip().lower() != "none":
                topic = str(ctx.template).strip()
            elif hasattr(engine, "HOT_IDEAS") and engine.HOT_IDEAS:
                topic = random.choice(engine.HOT_IDEAS)
            else:
                topic = engine.generate_single_topic()

            ctx.record_event("topic_selected", f"niche={norm_niche} topic={topic[:120]}")

            rendered_mp4_path = engine.run_single_video(topic, ctx.job_id, user_id=ctx.user_id)
            if not rendered_mp4_path or not Path(rendered_mp4_path).is_file():
                raise StorageError("Video engine completed without producing a valid MP4 file.")
            if Path(rendered_mp4_path).stat().st_size <= 0:
                raise StorageError("Video engine produced an empty MP4 file.")

            if ctx.is_cancelled():
                raise JobCancelledError("Job cancelled before storage persistence.")

            ctx.update_progress(95, "Persisting generated video")
            safe_niche = validate_safe_segment(norm_niche)
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            safe_filename = f"{safe_niche}_{ts}_{ctx.job_id[:8]}.mp4"

            stored = store_generated_video(
                rendered_mp4_path,
                safe_niche,
                safe_filename,
                backend=storage_backend or settings.storage_backend,
                output_dir=target_output_root,
                s3_client=s3_client,
                content_type="video/mp4",
            )

            ctx.record_event(
                "video_stored",
                f"backend={stored.backend} path={stored.storage_path} bytes={stored.size_bytes}",
            )
            return JobResult(
                storage_backend=stored.backend,
                storage_path=stored.storage_path,
                zip_url=stored.storage_path,
                title=getattr(engine, "title", topic)[:255],
                description=getattr(engine, "description", ""),
            )
        finally:
            clear_ai_context()
            shutil.rmtree(tmp_dir_guess, ignore_errors=True)

    return _process
