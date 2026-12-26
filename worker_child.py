"""Standalone spawned child entrypoint for isolated Hubive job execution.

Important:
- Never import `worker` from this module.
- Do not initialize Redis, Supabase, Groq, or S3 clients at import time;
  `engines` is imported lazily inside `run_job_child()` only when running
  a real video job (Phase 2).
"""

from __future__ import annotations

import os
import sys
import traceback
from typing import Any

MAX_FIELD_CHARS = 2000
MAX_ERROR_TYPE_CHARS = 256
MAX_ERROR_MESSAGE_CHARS = 4000
MAX_TRACEBACK_CHARS = 4000
_TRUNC_SUFFIX = "... [truncated]"


def truncate_text(value: Any, max_chars: int = MAX_ERROR_MESSAGE_CHARS, *, keep_tail: bool = False) -> str:
    """Convert value to str and bound its length safely."""
    text = "" if value is None else str(value)
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if len(_TRUNC_SUFFIX) >= max_chars:
        return text[-max_chars:] if keep_tail else text[:max_chars]
    budget = max_chars - len(_TRUNC_SUFFIX)
    if keep_tail:
        return _TRUNC_SUFFIX + text[-budget:]
    return text[:budget] + _TRUNC_SUFFIX


def configure_utf8_stdio() -> None:
    """Reconfigure stdout/stderr to UTF-8 with replacement to avoid cp1252 crashes."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def setup_process_group() -> int | None:
    """On POSIX/Linux, place this child into its own process group.

    Returns the confirmed pgid (equal to os.getpid()) only if setpgrp succeeded
    and matches this process PID. Always returns None on Windows.
    """
    if os.name == "nt" or not hasattr(os, "setpgrp") or not hasattr(os, "getpgrp"):
        return None
    try:
        os.setpgrp()
        pgid = os.getpgrp()
        return pgid if pgid == os.getpid() else None
    except OSError:
        return None


def send_bounded_message(conn: Any, payload: dict[str, Any]) -> bool:
    """Send a small dict over a multiprocessing Pipe without raising on closed pipe."""
    try:
        conn.send(payload)
        return True
    except (BrokenPipeError, EOFError, OSError, ValueError):
        return False


def close_pipe_quietly(conn: Any) -> None:
    if conn is None:
        return
    try:
        conn.close()
    except (OSError, ValueError):
        pass


def make_ready_payload(pgid: int | None) -> dict[str, Any]:
    return {
        "type": "ready",
        "pid": os.getpid(),
        "pgid": pgid,
    }


def make_paths_payload(tmp_dir: str | None = None, niche_dir: str | None = None) -> dict[str, Any]:
    return {
        "type": "paths",
        "tmp_dir": truncate_text(tmp_dir, MAX_FIELD_CHARS) if tmp_dir else None,
        "niche_dir": truncate_text(niche_dir, MAX_FIELD_CHARS) if niche_dir else None,
    }


def make_success_payload(url: str, title: str = "", description: str = "") -> dict[str, Any]:
    return {
        "type": "result",
        "outcome": "success",
        "url": truncate_text(url, MAX_FIELD_CHARS),
        "title": truncate_text(title, MAX_FIELD_CHARS),
        "description": truncate_text(description, MAX_FIELD_CHARS),
    }


def make_cancelled_payload(reason: str = "", terminal_status: str = "cancelled") -> dict[str, Any]:
    status = str(terminal_status or "cancelled").strip().lower()
    if status not in {"cancelled", "error", "failed"}:
        status = "cancelled"
    return {
        "type": "result",
        "outcome": "cancelled",
        "terminal_status": status,
        "reason": truncate_text(reason, MAX_ERROR_MESSAGE_CHARS),
    }


def make_error_payload(error_type: str, error_message: str, traceback_text: str = "") -> dict[str, Any]:
    return {
        "type": "result",
        "outcome": "error",
        "error_type": truncate_text(error_type, MAX_ERROR_TYPE_CHARS),
        "error_message": truncate_text(error_message, MAX_ERROR_MESSAGE_CHARS),
        "traceback_tail": truncate_text(traceback_text, MAX_TRACEBACK_CHARS, keep_tail=True),
    }


def prepare_child_runtime(conn: Any) -> int | None:
    """Configure UTF-8 stdio, isolate POSIX process group, and send ready handshake."""
    configure_utf8_stdio()
    pgid = setup_process_group()
    send_bounded_message(conn, make_ready_payload(pgid))
    return pgid


def run_job_child(job_spec: dict[str, Any], conn: Any) -> None:
    """Execute one Hubive video-generation attempt inside a spawned child process.

    Phase 1 note: This function is NOT wired into `worker.py`'s `main()` loop yet.
    Heavy engine imports happen lazily here so importing `worker_child` never
    creates Redis, Supabase, Groq, or S3 clients.
    """
    prepare_child_runtime(conn)
    try:
        if not isinstance(job_spec, dict):
            send_bounded_message(conn, make_error_payload("ValueError", "job_spec must be a dict"))
            return

        niche = job_spec.get("niche")
        job_id = job_spec.get("job_id")
        if not niche or not job_id:
            send_bounded_message(
                conn,
                make_error_payload("ValueError", "job_spec requires non-empty 'niche' and 'job_id'"),
            )
            return

        custom_niche_name = job_spec.get("custom_niche_name")
        language = job_spec.get("language", "en")
        script_language = job_spec.get("script_language", "English")
        watermark = bool(job_spec.get("watermark", False))
        user_id = job_spec.get("user_id")
        requested_topic = job_spec.get("topic")

        # Lazy import so module import stays side-effect free.
        import random
        from engines import JobCancelledError, ShortsProductionEngine

        engine = ShortsProductionEngine(
            niche,
            custom_niche_name=custom_niche_name,
            language=language,
            script_language=script_language,
            watermark=watermark,
            job_id=job_id,
        )

        output_base = getattr(engine, "output_base", None)
        if output_base:
            tmp_dir = os.path.abspath(os.path.join(output_base, f"tmp_{job_id}"))
            send_bounded_message(conn, make_paths_payload(tmp_dir=tmp_dir, niche_dir=None))

        if requested_topic and str(requested_topic).lower() != "none":
            topic = str(requested_topic)
        elif hasattr(engine, "HOT_IDEAS") and engine.HOT_IDEAS:
            topic = random.choice(engine.HOT_IDEAS)
        else:
            topic = engine.generate_single_topic()

        try:
            url = engine.run_single_video(topic, job_id, user_id=user_id)
        except JobCancelledError as cancel_err:
            terminal_status = "cancelled"
            get_status = getattr(engine, "_get_redis_job_status", None)
            if callable(get_status):
                redis_status = get_status()
                if redis_status in {"cancelled", "error", "failed"}:
                    terminal_status = redis_status
            send_bounded_message(
                conn,
                make_cancelled_payload(str(cancel_err), terminal_status=terminal_status),
            )
            return

        if not url:
            send_bounded_message(
                conn,
                make_error_payload(
                    "RuntimeError",
                    "Engine returned no URL — S3 upload likely failed.",
                ),
            )
            return

        send_bounded_message(
            conn,
            make_success_payload(
                url=url,
                title=getattr(engine, "title", ""),
                description=getattr(engine, "description", ""),
            ),
        )
    except Exception as exc:
        send_bounded_message(
            conn,
            make_error_payload(
                error_type=type(exc).__name__,
                error_message=str(exc),
                traceback_text=traceback.format_exc(),
            ),
        )
    finally:
        close_pipe_quietly(conn)
