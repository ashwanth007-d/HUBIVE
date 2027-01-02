"""Durable SQLite-backed job queue & idempotent credit ledger for HUBIVE.

Features:
- Atomic job claiming (`BEGIN IMMEDIATE` on SQLite; `FOR UPDATE SKIP LOCKED`
  on PostgreSQL) preventing duplicate execution across concurrent workers.
- Persistent statuses: queued, processing, done, failed, cancelled.
- Safe retry scheduling with exponential backoff and max-attempt limits.
- Stale-job recovery for crashed workers.
- Full audit trail via `job_events`.
- Idempotent `credit_ledger` deductions & refunds keyed by `job_id`.
- Zero Redis, Supabase, Groq, or S3 imports — safe for pure local execution.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.config import settings
from backend.db import SessionLocal
from backend.models import CreditLedger, Job, JobEvent, utc_now


class QueueError(RuntimeError):
    """Base error for queue operations."""


class InsufficientCreditsError(QueueError):
    """Raised when a free-trial user has no remaining credits."""


class JobNotFoundError(QueueError):
    """Raised when a referenced job does not exist."""


class EngineNotConnectedError(RuntimeError):
    """Raised when the local worker runs without a connected video engine adapter."""


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_sqlite_session(session: Session) -> bool:
    bind = session.get_bind()
    return bool(bind is not None and bind.dialect.name == "sqlite")


def _begin_immediate_if_sqlite(session: Session) -> None:
    """Acquire a SQLite write reservation before read-then-claim to prevent races."""
    if not _is_sqlite_session(session):
        return
    if session.in_transaction():
        session.rollback()
    session.execute(text("BEGIN IMMEDIATE"))


# ---------------------------------------------------------------------------
# Idempotent CreditLedger operations
# ---------------------------------------------------------------------------

def get_trial_credit_balance(
    session: Session,
    user_id: str,
    *,
    free_trial_limit: Optional[int] = None,
) -> dict[str, int]:
    """Compute authoritative free-trial usage and remaining balance from ledger."""
    limit = settings.free_trial_limit if free_trial_limit is None else max(0, free_trial_limit)
    net_delta = session.scalar(
        select(func.coalesce(func.sum(CreditLedger.delta), 0)).where(
            CreditLedger.user_id == user_id
        )
    ) or 0
    trial_delta = session.scalar(
        select(func.coalesce(func.sum(CreditLedger.delta), 0)).where(
            CreditLedger.user_id == user_id,
            CreditLedger.reason.in_(("trial_deduct", "trial_refund")),
        )
    ) or 0
    used = max(0, -int(trial_delta))
    remaining = max(0, limit + int(net_delta))
    return {"limit": limit, "used": used, "remaining": remaining}


def deduct_trial_credit(
    session: Session,
    user_id: str,
    job_id: str,
    *,
    free_trial_limit: Optional[int] = None,
) -> tuple[bool, str]:
    """Idempotently deduct 1 free-trial credit for `job_id`.

    Must be called inside an active transaction that commits atomically with
    the job row (or raises `InsufficientCreditsError` to trigger rollback).
    """
    idem_key = f"deduct:{job_id}"
    existing = session.scalar(
        select(CreditLedger).where(
            (CreditLedger.idempotency_key == idem_key)
            | ((CreditLedger.job_id == job_id) & (CreditLedger.reason == "trial_deduct"))
        )
    )
    if existing is not None:
        return True, "already_deducted"

    balance = get_trial_credit_balance(session, user_id, free_trial_limit=free_trial_limit)
    if balance["remaining"] <= 0:
        raise InsufficientCreditsError("No free trial credits remaining.")

    session.add(
        CreditLedger(
            user_id=user_id,
            job_id=job_id,
            reason="trial_deduct",
            delta=-1,
            idempotency_key=idem_key,
        )
    )
    session.flush()
    return True, "deducted"


def refund_trial_credit(
    session: Session,
    user_id: str,
    job_id: str,
) -> tuple[bool, str]:
    """Idempotently refund 1 free-trial credit for `job_id` if it was deducted."""
    deduct_row = session.scalar(
        select(CreditLedger).where(
            CreditLedger.job_id == job_id,
            CreditLedger.reason == "trial_deduct",
        )
    )
    if deduct_row is None:
        return False, "not_deducted"

    idem_key = f"refund:{job_id}"
    existing_refund = session.scalar(
        select(CreditLedger).where(
            (CreditLedger.idempotency_key == idem_key)
            | ((CreditLedger.job_id == job_id) & (CreditLedger.reason == "trial_refund"))
        )
    )
    if existing_refund is not None:
        return True, "already_refunded"

    session.add(
        CreditLedger(
            user_id=user_id,
            job_id=job_id,
            reason="trial_refund",
            delta=1,
            idempotency_key=idem_key,
        )
    )
    session.flush()
    return True, "refunded"


# ---------------------------------------------------------------------------
# Processor Adapter Types
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class JobResult:
    storage_backend: str = "local"
    storage_path: Optional[str] = None
    zip_url: Optional[str] = None
    title: Optional[str] = None
    description: Optional[str] = None


@dataclass
class JobContext:
    job_id: str
    user_id: str
    niche: str
    custom_niche_name: Optional[str]
    template: Optional[str]
    language: str
    script_language: str
    watermark: bool
    attempt: int
    max_attempts: int
    _queue: "SQLiteJobQueue"
    _worker_id: str

    def update_progress(self, progress: int, message: Optional[str] = None) -> bool:
        return self._queue.update_progress(
            self.job_id, progress, worker_id=self._worker_id, message=message
        )

    def heartbeat(self) -> bool:
        return self._queue.heartbeat(self.job_id, worker_id=self._worker_id)

    def is_cancelled(self) -> bool:
        return self._queue.is_cancelled(self.job_id)

    def record_event(self, event_type: str, message: str = "") -> None:
        self._queue.record_event(self.job_id, event_type, message)


JobProcessorFn = Callable[[JobContext], JobResult]


def unconfigured_engine_processor(ctx: JobContext) -> JobResult:
    """Honest placeholder until Phase 7 connects the real video engines."""
    raise EngineNotConnectedError(
        f"No video-generation engine adapter is attached yet for niche='{ctx.niche}' "
        "(scheduled for Phase 7)."
    )


# ---------------------------------------------------------------------------
# Durable SQLite Job Queue
# ---------------------------------------------------------------------------

class SQLiteJobQueue:
    """Durable SQLAlchemy-backed queue (SQLite WAL locally, PostgreSQL-ready)."""

    def __init__(self, session_factory: sessionmaker[Session] | None = None) -> None:
        self.session_factory = session_factory or SessionLocal

    def _add_event(self, session: Session, job_id: str, event_type: str, message: str = "") -> None:
        session.add(JobEvent(job_id=job_id, event_type=event_type[:64], message=message[:2000]))

    def record_event(self, job_id: str, event_type: str, message: str = "") -> None:
        with self.session_factory() as session:
            self._add_event(session, job_id, event_type, message)
            session.commit()

    def enqueue_job(
        self,
        *,
        user_id: str,
        niche: str,
        custom_niche_name: Optional[str] = None,
        template: Optional[str] = None,
        language: str = "en",
        script_language: str = "English",
        watermark: bool = False,
        idempotency_key: Optional[str] = None,
        max_attempts: int = 3,
        storage_backend: Optional[str] = None,
        deduct_credit: bool = False,
        free_trial_limit: Optional[int] = None,
    ) -> tuple[Job, bool]:
        """Create a queued job atomically (with optional idempotent credit deduction).

        Returns `(job, created)` where `created=False` indicates an idempotent hit.
        """
        clean_idem = idempotency_key.strip() if idempotency_key else None
        backend = (storage_backend or settings.storage_backend or "local").strip().lower()

        with self.session_factory() as session:
            try:
                _begin_immediate_if_sqlite(session)
                if clean_idem:
                    existing = session.scalar(
                        select(Job).where(Job.idempotency_key == clean_idem)
                    )
                    if existing is not None:
                        session.expunge(existing)
                        session.rollback()
                        return existing, False

                now = utc_now()
                job = Job(
                    user_id=user_id,
                    niche=niche.strip().lower(),
                    custom_niche_name=custom_niche_name.strip() if custom_niche_name else None,
                    template=template,
                    language=(language or "en").strip().lower(),
                    script_language=(script_language or "English").strip(),
                    status="queued",
                    progress=0,
                    watermark=bool(watermark),
                    idempotency_key=clean_idem,
                    storage_backend=backend,
                    attempts=0,
                    max_attempts=max(1, int(max_attempts)),
                    next_run_at=now,
                    created_at=now,
                    updated_at=now,
                )
                session.add(job)
                session.flush()

                if deduct_credit:
                    deduct_trial_credit(
                        session,
                        user_id,
                        job.id,
                        free_trial_limit=free_trial_limit,
                    )
                    self._add_event(session, job.id, "credit_deducted", "Trial credit deducted (1)")

                self._add_event(session, job.id, "enqueued", f"niche={job.niche} lang={job.language}")
                session.commit()
                session.refresh(job)
                return job, True
            except IntegrityError:
                session.rollback()
                if clean_idem:
                    existing = session.scalar(
                        select(Job).where(Job.idempotency_key == clean_idem)
                    )
                    if existing is not None:
                        session.expunge(existing)
                        return existing, False
                raise
            except Exception:
                session.rollback()
                raise

    def claim_next_job(self, worker_id: str) -> Optional[Job]:
        """Atomically claim the next ready queued job, preventing duplicate workers."""
        with self.session_factory() as session:
            try:
                _begin_immediate_if_sqlite(session)
                now = utc_now()

                stmt = (
                    select(Job)
                    .where(Job.status == "queued", Job.next_run_at <= now)
                    .order_by(Job.next_run_at.asc(), Job.created_at.asc())
                    .limit(1)
                )
                if not _is_sqlite_session(session):
                    stmt = stmt.with_for_update(skip_locked=True)

                job = session.scalar(stmt)
                if job is None:
                    session.rollback()
                    return None

                job_id = job.id
                result = session.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.status == "queued")
                    .values(
                        status="processing",
                        worker_id=worker_id,
                        locked_at=now,
                        heartbeat_at=now,
                        attempts=Job.attempts + 1,
                        updated_at=now,
                    )
                )
                if (result.rowcount or 0) != 1:
                    session.rollback()
                    return None

                self._add_event(session, job_id, "claimed", f"worker={worker_id}")
                session.commit()
                return session.get(Job, job_id)
            except Exception:
                session.rollback()
                raise

    def heartbeat(self, job_id: str, *, worker_id: Optional[str] = None) -> bool:
        now = utc_now()
        with self.session_factory() as session:
            conds = [Job.id == job_id, Job.status == "processing"]
            if worker_id is not None:
                conds.append(Job.worker_id == worker_id)
            res = session.execute(update(Job).where(*conds).values(heartbeat_at=now, updated_at=now))
            session.commit()
            return (res.rowcount or 0) == 1

    def update_progress(
        self,
        job_id: str,
        progress: int,
        *,
        worker_id: Optional[str] = None,
        message: Optional[str] = None,
    ) -> bool:
        clamped = max(0, min(100, int(progress)))
        now = utc_now()
        with self.session_factory() as session:
            conds = [Job.id == job_id, Job.status == "processing"]
            if worker_id is not None:
                conds.append(Job.worker_id == worker_id)
            res = session.execute(
                update(Job).where(*conds).values(progress=clamped, heartbeat_at=now, updated_at=now)
            )
            if (res.rowcount or 0) == 1:
                if message:
                    self._add_event(session, job_id, "progress", f"{clamped}%: {message}")
                session.commit()
                return True
            session.rollback()
            return False

    def is_cancelled(self, job_id: str) -> bool:
        with self.session_factory() as session:
            status_val = session.scalar(select(Job.status).where(Job.id == job_id))
            return status_val == "cancelled"

    def cancel_job(self, job_id: str, *, reason: str = "Video Cancelled in Mid-of-Generation") -> bool:
        """Cancel a queued or processing job safely and refund credit once if deducted."""
        with self.session_factory() as session:
            try:
                _begin_immediate_if_sqlite(session)
                job = session.get(Job, job_id)
                if job is None:
                    session.rollback()
                    return False
                if job.status in {"done", "failed", "cancelled"}:
                    session.rollback()
                    return False

                now = utc_now()
                job.status = "cancelled"
                job.error = reason[:2000]
                job.worker_id = None
                job.locked_at = None
                job.completed_at = now
                job.updated_at = now
                self._add_event(session, job.id, "cancelled", reason[:500])

                refunded, refund_state = refund_trial_credit(session, job.user_id, job.id)
                if refunded and refund_state == "refunded":
                    self._add_event(session, job.id, "credit_refunded", "Trial credit refunded on cancel")

                session.commit()
                return True
            except Exception:
                session.rollback()
                raise

    def mark_done(
        self,
        job_id: str,
        *,
        worker_id: Optional[str] = None,
        storage_backend: str = "local",
        storage_path: Optional[str] = None,
        zip_url: Optional[str] = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
    ) -> bool:
        """Conditionally mark a processing job as done (never overwrites terminal states)."""
        now = utc_now()
        with self.session_factory() as session:
            try:
                _begin_immediate_if_sqlite(session)
                conds = [Job.id == job_id, Job.status == "processing"]
                if worker_id is not None:
                    conds.append(Job.worker_id == worker_id)
                res = session.execute(
                    update(Job)
                    .where(*conds)
                    .values(
                        status="done",
                        progress=100,
                        storage_backend=storage_backend,
                        storage_path=storage_path,
                        zip_url=zip_url or storage_path,
                        title=(title[:255] if title else None),
                        description=description,
                        error=None,
                        locked_at=None,
                        completed_at=now,
                        updated_at=now,
                    )
                )
                if (res.rowcount or 0) != 1:
                    session.rollback()
                    return False
                self._add_event(session, job_id, "completed", f"backend={storage_backend}")
                session.commit()
                return True
            except Exception:
                session.rollback()
                raise

    def mark_failed_or_retry(
        self,
        job_id: str,
        error_message: str,
        *,
        worker_id: Optional[str] = None,
        retryable: bool = True,
        backoff_seconds: Optional[float] = None,
    ) -> str:
        """Transition a failed processing job to `queued` (retry) or terminal `failed`.

        Returns the resulting state: `"queued"`, `"failed"`, or `"skipped"`.
        """
        safe_error = (error_message or "Unknown job error")[:4000]
        with self.session_factory() as session:
            try:
                _begin_immediate_if_sqlite(session)
                job = session.get(Job, job_id)
                if job is None or job.status != "processing":
                    session.rollback()
                    return "skipped"
                if worker_id is not None and job.worker_id != worker_id:
                    session.rollback()
                    return "skipped"

                now = utc_now()
                if retryable and job.attempts < job.max_attempts:
                    delay = (
                        float(backoff_seconds)
                        if backoff_seconds is not None
                        else min(5.0 * (2 ** max(0, job.attempts - 1)), 60.0)
                    )
                    job.status = "queued"
                    job.error = safe_error
                    job.worker_id = None
                    job.locked_at = None
                    job.next_run_at = now + timedelta(seconds=delay)
                    job.updated_at = now
                    self._add_event(
                        session,
                        job.id,
                        "retry_scheduled",
                        f"attempt={job.attempts}/{job.max_attempts} delay={delay:.1f}s err={safe_error[:300]}",
                    )
                    session.commit()
                    return "queued"

                job.status = "failed"
                job.error = safe_error
                job.worker_id = None
                job.locked_at = None
                job.completed_at = now
                job.updated_at = now
                self._add_event(session, job.id, "failed", safe_error[:500])

                refunded, refund_state = refund_trial_credit(session, job.user_id, job.id)
                if refunded and refund_state == "refunded":
                    self._add_event(session, job.id, "credit_refunded", "Trial credit refunded on failure")

                session.commit()
                return "failed"
            except Exception:
                session.rollback()
                raise

    def recover_stale_jobs(self, *, stale_after_seconds: float = 300.0) -> dict[str, int]:
        """Recover processing jobs whose worker heartbeat expired."""
        now = utc_now()
        cutoff = now - timedelta(seconds=max(1.0, float(stale_after_seconds)))
        requeued = 0
        failed = 0

        with self.session_factory() as session:
            try:
                _begin_immediate_if_sqlite(session)
                processing_jobs = session.scalars(
                    select(Job).where(Job.status == "processing")
                ).all()
                for job in processing_jobs:
                    last_seen = _ensure_utc(job.heartbeat_at) or _ensure_utc(job.locked_at) or _ensure_utc(job.updated_at)
                    if last_seen is None or last_seen > cutoff:
                        continue

                    if job.attempts < job.max_attempts:
                        job.status = "queued"
                        job.worker_id = None
                        job.locked_at = None
                        job.next_run_at = now
                        job.updated_at = now
                        self._add_event(
                            session,
                            job.id,
                            "stale_recovered_requeued",
                            f"Recovered stale job (attempt {job.attempts}/{job.max_attempts})",
                        )
                        requeued += 1
                    else:
                        job.status = "failed"
                        job.error = "Job expired after worker crash/timeout (retries exhausted)."
                        job.worker_id = None
                        job.locked_at = None
                        job.completed_at = now
                        job.updated_at = now
                        self._add_event(
                            session,
                            job.id,
                            "stale_recovered_failed",
                            "Stale job exceeded max attempts",
                        )
                        refunded, refund_state = refund_trial_credit(session, job.user_id, job.id)
                        if refunded and refund_state == "refunded":
                            self._add_event(
                                session, job.id, "credit_refunded", "Trial credit refunded on stale failure"
                            )
                        failed += 1

                session.commit()
            except Exception:
                session.rollback()
                raise

        return {"requeued": requeued, "failed": failed}

    def get_job(self, job_id: str) -> Optional[Job]:
        with self.session_factory() as session:
            return session.get(Job, job_id)

    def get_job_events(self, job_id: str) -> list[JobEvent]:
        with self.session_factory() as session:
            return list(
                session.scalars(
                    select(JobEvent)
                    .where(JobEvent.job_id == job_id)
                    .order_by(JobEvent.id.asc())
                ).all()
            )
