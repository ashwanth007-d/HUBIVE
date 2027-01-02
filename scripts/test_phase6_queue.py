"""Isolated Phase 6 verification tests for the SQLite job queue & worker runner.

Uses temporary SQLite databases and mocked processors ONLY.
Zero real Redis, Supabase, S3, Groq, OpenRouter, or FFmpeg calls are made.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import tempfile
import threading
import time
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.db import build_engine, init_db
from backend.job_queue import (
    InsufficientCreditsError,
    JobContext,
    JobResult,
    SQLiteJobQueue,
    deduct_trial_credit,
    get_trial_credit_balance,
    refund_trial_credit,
)
from backend.models import CreditLedger, Job, User, utc_now
from backend.worker_runner import LocalJobWorker, create_embedded_worker_lifespan


def _make_user(factory: sessionmaker, email: str = "u@example.com") -> str:
    with factory() as s:
        u = User(email=email, password_hash="$2b$12$dummyhashforisolatedtestonly000000000000000000000000000")
        s.add(u)
        s.commit()
        return u.id


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "phase6_queue.db"
        eng = build_engine(f"sqlite:///{db_path.resolve().as_posix()}")
        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

        try:
            init_db(eng)
            queue = SQLiteJobQueue(factory)
            uid = _make_user(factory)

            # 1. Job creation + duplicate idempotency_key protection
            j1, created1 = queue.enqueue_job(
                user_id=uid,
                niche="money",
                template="Side hustles",
                language="en",
                watermark=True,
                idempotency_key="idem-001",
                deduct_credit=True,
                free_trial_limit=3,
            )
            j1_dup, created1_dup = queue.enqueue_job(
                user_id=uid,
                niche="money",
                idempotency_key="idem-001",
                deduct_credit=True,
                free_trial_limit=3,
            )
            assert created1 is True and created1_dup is False
            assert j1.id == j1_dup.id
            with factory() as s:
                bal = get_trial_credit_balance(s, uid, free_trial_limit=3)
                assert bal == {"limit": 3, "used": 1, "remaining": 2}, bal
            print("TEST_1_CREATE_AND_IDEMPOTENT_ENQUEUE=PASS")

            # 2. Credit deduction & refund idempotency + insufficient credits rollback
            with factory() as s:
                assert deduct_trial_credit(s, uid, j1.id, free_trial_limit=3) == (True, "already_deducted")
                s.commit()
            j2, _ = queue.enqueue_job(user_id=uid, niche="healthy_foods", watermark=True, deduct_credit=True, free_trial_limit=3)
            j3, _ = queue.enqueue_job(user_id=uid, niche="creepy_story_telling", watermark=True, deduct_credit=True, free_trial_limit=3)
            insuff = False
            try:
                queue.enqueue_job(
                    user_id=uid,
                    niche="money",
                    idempotency_key="idem-should-rollback",
                    watermark=True,
                    deduct_credit=True,
                    free_trial_limit=3,
                )
            except InsufficientCreditsError:
                insuff = True
            assert insuff is True
            j_paid, _ = queue.enqueue_job(user_id=uid, niche="money", watermark=False, deduct_credit=False)
            with factory() as s:
                assert s.scalar(select(Job).where(Job.idempotency_key == "idem-should-rollback")) is None
                assert get_trial_credit_balance(s, uid, free_trial_limit=3)["remaining"] == 0
                # Refund j1 twice -> only 1 refund entry!
                assert refund_trial_credit(s, uid, j1.id) == (True, "refunded")
                assert refund_trial_credit(s, uid, j1.id) == (True, "already_refunded")
                # Refund job with no deduction -> refused
                assert refund_trial_credit(s, uid, j_paid.id) == (False, "not_deducted")
                s.commit()
                assert get_trial_credit_balance(s, uid, free_trial_limit=3)["remaining"] == 1
            print("TEST_2_CREDIT_IDEMPOTENCY_AND_ROLLBACK=PASS")

            # 3. Cancel queued job refunds once & blocks mark_done
            assert queue.cancel_job(j2.id, reason="User cancelled") is True
            assert queue.cancel_job(j2.id, reason="Duplicate cancel") is False
            assert queue.mark_done(j2.id, storage_path="nope.mp4") is False
            assert queue.is_cancelled(j2.id) is True
            with factory() as s:
                assert get_trial_credit_balance(s, uid, free_trial_limit=3)["remaining"] == 2
                j2_row = s.get(Job, j2.id)
                assert j2_row is not None and j2_row.status == "cancelled"
            print("TEST_3_CANCEL_AND_GUARD=PASS")

            # 4. Atomic claiming + duplicate worker prevention across 2 concurrent threads
            uid2 = _make_user(factory, "race@example.com")
            race_ids = [queue.enqueue_job(user_id=uid2, niche="custom", custom_niche_name="General")[0].id for _ in range(10)]
            claimed_by_all: list[str] = []
            claim_lock = threading.Lock()
            barrier = threading.Barrier(2)

            def racer(wid: str) -> None:
                barrier.wait()
                while True:
                    job = queue.claim_next_job(wid)
                    if job is None:
                        break
                    with claim_lock:
                        claimed_by_all.append(job.id)
                    time.sleep(0.01)

            t_a = threading.Thread(target=racer, args=("wA",))
            t_b = threading.Thread(target=racer, args=("wB",))
            t_a.start(); t_b.start(); t_a.join(); t_b.join()
            # Filter to race_ids (j1, j3, j_paid were also queued)
            race_claimed = [x for x in claimed_by_all if x in race_ids]
            assert len(race_claimed) == 10 and len(set(race_claimed)) == 10
            print("TEST_4_ATOMIC_CLAIM_NO_DUPLICATES=PASS")

            # 5. Progress updates, heartbeats, and conditional done
            assert queue.update_progress(j1.id, 45, worker_id=queue.get_job(j1.id).worker_id, message="TTS done") is True
            assert queue.update_progress(j1.id, 150, worker_id=queue.get_job(j1.id).worker_id) is True  # clamped 100
            assert queue.heartbeat(j1.id, worker_id=queue.get_job(j1.id).worker_id) is True
            assert queue.get_job(j1.id).progress == 100
            assert queue.mark_done(j1.id, worker_id="wrong_worker", storage_path="x.mp4") is False
            assert queue.mark_done(j1.id, worker_id=queue.get_job(j1.id).worker_id, storage_path="out/j1.mp4", title="Done!") is True
            assert queue.update_progress(j1.id, 10) is False  # ignored once done
            print("TEST_5_PROGRESS_HEARTBEAT_DONE=PASS")

            # 6. Retry handling & max retry exhaustion (refunds once!)
            uid3 = _make_user(factory, "retry@example.com")
            jr, _ = queue.enqueue_job(user_id=uid3, niche="money", watermark=True, deduct_credit=True, max_attempts=2, free_trial_limit=3)
            c1 = queue.claim_next_job("wr")
            # Advance only jr if another job is ahead
            while c1 and c1.id != jr.id:
                queue.mark_done(c1.id, worker_id="wr", storage_path="skip.mp4")
                c1 = queue.claim_next_job("wr")
            assert c1 is not None and c1.id == jr.id and c1.attempts == 1
            assert queue.mark_failed_or_retry(jr.id, "temp glitch", worker_id="wr", backoff_seconds=0) == "queued"
            with factory() as s:
                assert get_trial_credit_balance(s, uid3, free_trial_limit=3)["remaining"] == 2  # NOT refunded yet
            c2 = queue.claim_next_job("wr")
            assert c2 is not None and c2.id == jr.id and c2.attempts == 2
            assert queue.mark_failed_or_retry(jr.id, "permanent error", worker_id="wr") == "failed"
            with factory() as s:
                assert get_trial_credit_balance(s, uid3, free_trial_limit=3)["remaining"] == 3  # refunded once!
            print("TEST_6_RETRY_AND_MAX_ATTEMPTS=PASS")

            # 7. Stale job recovery (requeueable & exhausted)
            uid4 = _make_user(factory, "stale@example.com")
            js_retry, _ = queue.enqueue_job(user_id=uid4, niche="money", max_attempts=3)
            js_fail, _ = queue.enqueue_job(user_id=uid4, niche="money", watermark=True, deduct_credit=True, max_attempts=1, free_trial_limit=3)
            old_ts = utc_now() - timedelta(seconds=600)
            with factory() as s:
                for row in (s.get(Job, js_retry.id), s.get(Job, js_fail.id)):
                    row.status = "processing"
                    row.attempts = 1
                    row.worker_id = "dead_worker"
                    row.heartbeat_at = old_ts
                    row.locked_at = old_ts
                s.commit()
            summary = queue.recover_stale_jobs(stale_after_seconds=300)
            assert summary["requeued"] >= 1 and summary["failed"] >= 1
            assert queue.get_job(js_retry.id).status == "queued"
            assert queue.get_job(js_fail.id).status == "failed"
            with factory() as s:
                assert get_trial_credit_balance(s, uid4, free_trial_limit=3)["remaining"] == 3
            events = queue.get_job_events(js_fail.id)
            assert any(e.event_type == "stale_recovered_failed" for e in events)
            print("TEST_7_STALE_JOB_RECOVERY=PASS")

            # 8. Embedded worker lifecycle + default unconfigured processor honesty + graceful shutdown
            uid5 = _make_user(factory, "emb@example.com")
            je, _ = queue.enqueue_job(user_id=uid5, niche="money")
            worker_emb = LocalJobWorker(queue, poll_interval=0.05, heartbeat_interval=0.05, stale_check_interval=60)
            worker_emb.start_in_background()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and queue.get_job(je.id).status != "failed":
                time.sleep(0.05)
            worker_emb.stop(timeout=3.0)
            assert not worker_emb.is_running
            je_after = queue.get_job(je.id)
            assert je_after.status == "failed" and "Phase 7" in (je_after.error or "")
            print("TEST_8_EMBEDDED_WORKER_HONEST_UNCONFIGURED_AND_STOP=PASS")

            # 9. Custom mock processor completes cleanly in worker
            uid6 = _make_user(factory, "mockproc@example.com")
            jm, _ = queue.enqueue_job(user_id=uid6, niche="healthy_foods")
            # Clear any leftover queued jobs first
            while (leftover := queue.claim_next_job("cleanup")) is not None:
                if leftover.id == jm.id:
                    queue.mark_failed_or_retry(leftover.id, "requeue jm", worker_id="cleanup", backoff_seconds=0)
                    break
                queue.mark_done(leftover.id, worker_id="cleanup", storage_path="cleanup.mp4")

            def fake_ok_processor(ctx: JobContext) -> JobResult:
                ctx.update_progress(50, "Mock rendering")
                return JobResult(storage_backend="local", storage_path="output/mock.mp4", title="Mock Title")

            w_ok = LocalJobWorker(queue, processor=fake_ok_processor, poll_interval=0.05, heartbeat_interval=0.05)
            w_ok.start_in_background()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and queue.get_job(jm.id).status != "done":
                time.sleep(0.05)
            w_ok.stop(timeout=3.0)
            jm_done = queue.get_job(jm.id)
            assert jm_done.status == "done" and jm_done.progress == 100 and jm_done.title == "Mock Title"
            print("TEST_9_WORKER_EXECUTION_FLOW=PASS")

            # 10. Embedded lifespan helper starts and stops worker cleanly
            created_workers: list[LocalJobWorker] = []
            def _make_worker() -> LocalJobWorker:
                w = LocalJobWorker(queue, processor=fake_ok_processor, poll_interval=0.1)
                created_workers.append(w)
                return w
            lifespan_fn = create_embedded_worker_lifespan(_make_worker)
            cm = lifespan_fn(None)
            def _drive(coro):
                try:
                    while True:
                        coro.send(None)
                except StopIteration as stop:
                    return stop.value
            _drive(cm.__aenter__())
            assert len(created_workers) == 1 and created_workers[0].is_running
            _drive(cm.__aexit__(None, None, None))
            assert not created_workers[0].is_running
            print("TEST_10A_EMBEDDED_LIFESPAN=PASS")

            # Verify worker.py sqlite mode does NOT import engines/supabase/groq or open Redis!
            for mod_name in ("worker", "engines", "redis", "supabase", "groq"):
                sys.modules.pop(mod_name, None)
            import os
            old_qb = os.environ.get("JOB_QUEUE_BACKEND")
            os.environ["JOB_QUEUE_BACKEND"] = "sqlite"
            try:
                w_mod = importlib.import_module("worker")
                assert w_mod.redis_client is None and w_mod.supabase is None and w_mod.ShortsProductionEngine is None
                assert "engines" not in sys.modules and "supabase" not in sys.modules and "groq" not in sys.modules
            finally:
                if old_qb is None:
                    os.environ.pop("JOB_QUEUE_BACKEND", None)
                else:
                    os.environ["JOB_QUEUE_BACKEND"] = old_qb
            print("TEST_10_NO_LEGACY_IMPORTS_IN_SQLITE_MODE=PASS")

            print("ALL_PHASE6_QUEUE_TESTS=PASS")
        finally:
            eng.dispose()


if __name__ == "__main__":
    main()
