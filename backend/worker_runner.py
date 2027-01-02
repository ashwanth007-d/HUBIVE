"""Local SQLite worker runner supporting embedded & standalone modes.

- Zero Redis, Supabase, Groq, or S3 imports at module load time.
- Uses `SQLiteJobQueue` for atomic claiming, heartbeats, retries, stale
  recovery, and idempotent credit refunds.
- Supports configurable `MAX_CONCURRENT_JOBS` (default 1 for 8 GB RAM safety).
"""

from __future__ import annotations

import json
import os
import random
import signal
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Optional

from backend.config import settings
from backend.job_queue import (
    EngineNotConnectedError,
    JobContext,
    JobProcessorFn,
    JobResult,
    SQLiteJobQueue,
    unconfigured_engine_processor,
)


def _log_worker(event: str, **fields: Any) -> None:
    payload = {
        "event": event,
        "ts": datetime.now(timezone.utc).isoformat(),
        **fields,
    }
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[worker] {event}")


class LocalJobWorker:
    """Thread-safe durable SQLite job worker (embedded or standalone)."""

    def __init__(
        self,
        queue: Optional[SQLiteJobQueue] = None,
        *,
        processor: Optional[JobProcessorFn] = None,
        max_concurrent_jobs: Optional[int] = None,
        poll_interval: float = 1.0,
        heartbeat_interval: float = 10.0,
        stale_after_seconds: float = 300.0,
        stale_check_interval: float = 60.0,
        worker_id: Optional[str] = None,
    ) -> None:
        self.queue = queue or SQLiteJobQueue()
        self.processor = processor or unconfigured_engine_processor
        self.max_concurrent_jobs = max(
            1,
            int(settings.max_concurrent_jobs if max_concurrent_jobs is None else max_concurrent_jobs),
        )
        self.poll_interval = max(0.05, float(poll_interval))
        self.heartbeat_interval = max(0.05, float(heartbeat_interval))
        self.stale_after_seconds = max(1.0, float(stale_after_seconds))
        self.stale_check_interval = max(0.5, float(stale_check_interval))
        self.worker_id = worker_id or f"local_worker_{os.getpid()}_{random.randint(1000, 9999)}"

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active_lock = threading.Lock()
        self._active_futures: set[Future[None]] = set()
        self._last_stale_check = 0.0

    @property
    def is_running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive())

    def request_stop(self) -> None:
        self._stop_event.set()

    def _run_heartbeat_loop(self, job_id: str, done_event: threading.Event) -> None:
        while not done_event.wait(self.heartbeat_interval):
            try:
                self.queue.heartbeat(job_id, worker_id=self.worker_id)
            except Exception as exc:
                _log_worker("heartbeat_error", worker_id=self.worker_id, job_id=job_id, error=str(exc))

    def _execute_job(self, job_snapshot: dict[str, Any]) -> None:
        job_id = job_snapshot["id"]
        done_event = threading.Event()
        hb_thread = threading.Thread(
            target=self._run_heartbeat_loop,
            args=(job_id, done_event),
            daemon=True,
        )
        hb_thread.start()

        ctx = JobContext(
            job_id=job_id,
            user_id=job_snapshot["user_id"],
            niche=job_snapshot["niche"],
            custom_niche_name=job_snapshot["custom_niche_name"],
            template=job_snapshot["template"],
            language=job_snapshot["language"],
            script_language=job_snapshot["script_language"],
            watermark=job_snapshot["watermark"],
            attempt=job_snapshot["attempts"],
            max_attempts=job_snapshot["max_attempts"],
            _queue=self.queue,
            _worker_id=self.worker_id,
        )

        try:
            if ctx.is_cancelled():
                _log_worker("job_cancelled_before_run", worker_id=self.worker_id, job_id=job_id)
                return

            _log_worker(
                "job_started",
                worker_id=self.worker_id,
                job_id=job_id,
                niche=ctx.niche,
                attempt=ctx.attempt,
                max_attempts=ctx.max_attempts,
            )
            result = self.processor(ctx)
            if not isinstance(result, JobResult):
                raise RuntimeError("Job processor must return a JobResult instance.")

            if ctx.is_cancelled():
                _log_worker("job_cancelled_after_run", worker_id=self.worker_id, job_id=job_id)
                return

            marked = self.queue.mark_done(
                job_id,
                worker_id=self.worker_id,
                storage_backend=result.storage_backend,
                storage_path=result.storage_path,
                zip_url=result.zip_url,
                title=result.title,
                description=result.description,
            )
            _log_worker(
                "job_completed" if marked else "job_done_skipped_terminal",
                worker_id=self.worker_id,
                job_id=job_id,
            )
        except EngineNotConnectedError as exc:
            state = self.queue.mark_failed_or_retry(
                job_id, str(exc), worker_id=self.worker_id, retryable=False
            )
            _log_worker("job_engine_not_connected", worker_id=self.worker_id, job_id=job_id, state=state)
        except Exception as exc:
            state = self.queue.mark_failed_or_retry(
                job_id, str(exc), worker_id=self.worker_id, retryable=True
            )
            _log_worker(
                "job_error",
                worker_id=self.worker_id,
                job_id=job_id,
                state=state,
                error=str(exc)[:500],
            )
        finally:
            done_event.set()
            hb_thread.join(timeout=1.0)

    def _prune_futures(self) -> int:
        with self._active_lock:
            done = {f for f in self._active_futures if f.done()}
            self._active_futures -= done
            return len(self._active_futures)

    def _maybe_recover_stale(self) -> None:
        now = time.monotonic()
        if now - self._last_stale_check < self.stale_check_interval:
            return
        self._last_stale_check = now
        try:
            summary = self.queue.recover_stale_jobs(stale_after_seconds=self.stale_after_seconds)
            if summary["requeued"] or summary["failed"]:
                _log_worker("stale_jobs_recovered", worker_id=self.worker_id, **summary)
        except Exception as exc:
            _log_worker("stale_recovery_error", worker_id=self.worker_id, error=str(exc))

    def _run_loop(self) -> None:
        _log_worker(
            "worker_started",
            worker_id=self.worker_id,
            max_concurrent_jobs=self.max_concurrent_jobs,
            queue_backend="sqlite",
        )
        # Immediate stale recovery on startup.
        self._last_stale_check = 0.0
        self._maybe_recover_stale()

        with ThreadPoolExecutor(max_workers=self.max_concurrent_jobs) as executor:
            while not self._stop_event.is_set():
                self._maybe_recover_stale()
                active_count = self._prune_futures()
                if active_count >= self.max_concurrent_jobs:
                    self._stop_event.wait(self.poll_interval)
                    continue

                claimed = self.queue.claim_next_job(self.worker_id)
                if claimed is None:
                    self._stop_event.wait(self.poll_interval)
                    continue

                snapshot = {
                    "id": claimed.id,
                    "user_id": claimed.user_id,
                    "niche": claimed.niche,
                    "custom_niche_name": claimed.custom_niche_name,
                    "template": claimed.template,
                    "language": claimed.language,
                    "script_language": claimed.script_language,
                    "watermark": bool(claimed.watermark),
                    "attempts": int(claimed.attempts),
                    "max_attempts": int(claimed.max_attempts),
                }
                fut = executor.submit(self._execute_job, snapshot)
                with self._active_lock:
                    self._active_futures.add(fut)

        _log_worker("worker_stopped", worker_id=self.worker_id)

    def start_in_background(self) -> None:
        """Start the worker loop in a background daemon thread (embedded mode)."""
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            name=f"hubive-{self.worker_id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Signal graceful shutdown and wait up to `timeout` seconds."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def run_forever(self) -> None:
        """Run in the current thread until SIGINT/SIGTERM (standalone mode)."""
        self._stop_event.clear()

        def _handle_signal(_signum: int, _frame: Any) -> None:
            _log_worker("worker_signal_received", worker_id=self.worker_id)
            self._stop_event.set()

        if threading.current_thread() is threading.main_thread():
            for sig_name in ("SIGINT", "SIGTERM"):
                sig = getattr(signal, sig_name, None)
                if sig is not None:
                    try:
                        signal.signal(sig, _handle_signal)
                    except (ValueError, OSError):
                        pass

        self._run_loop()


def create_embedded_worker_lifespan(worker_factory: Any = None):
    """Build a FastAPI lifespan handler that starts/stops the embedded SQLite worker."""

    @asynccontextmanager
    async def _lifespan(_app: Any):
        worker_instance: Optional[LocalJobWorker] = None
        if settings.embedded_worker and settings.job_queue_backend == "sqlite":
            worker_instance = worker_factory() if callable(worker_factory) else LocalJobWorker()
            worker_instance.start_in_background()
        try:
            yield
        finally:
            if worker_instance is not None:
                worker_instance.stop(timeout=10.0)

    return _lifespan
