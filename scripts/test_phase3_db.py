"""Isolated Phase 3 verification tests for the SQLAlchemy 2.x SQLite layer.

Does NOT touch Supabase, Redis, S3, OpenRouter, or any production database.
Uses a temporary SQLite file and cleans it up automatically.
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bcrypt
import sqlalchemy
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.config import settings
from backend.db import build_engine, check_db_connection, init_db, session_scope
from backend.models import (
    AIUsageLog,
    BannedIP,
    CreditLedger,
    Job,
    JobEvent,
    MediaCache,
    SchemaMigration,
    Subscription,
    Template,
    User,
    UserProfile,
    Video,
    YouTubeToken,
)


def main() -> None:
    print(f"SQLALCHEMY_VERSION={sqlalchemy.__version__}")
    print(f"BCRYPT_VERSION={bcrypt.__version__}")
    assert sqlalchemy.__version__.startswith("2."), "SQLAlchemy 2.x is required"
    assert settings.embedded_worker is True or os.getenv("EMBEDDED_WORKER") is not None
    print("CONFIG_SAFE_SUMMARY=", settings.safe_summary())

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "test_hubive.db"
        db_url = f"sqlite:///{db_path.resolve().as_posix()}"
        eng = build_engine(db_url)
        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

        try:
            # 1. Connection & SQLite pragmas
            assert check_db_connection(eng) is True
            with eng.connect() as conn:
                fk_on = conn.execute(text("PRAGMA foreign_keys")).scalar()
                journal = str(conn.execute(text("PRAGMA journal_mode")).scalar()).lower()
                assert fk_on == 1, f"Expected foreign_keys=1, got {fk_on}"
                assert journal == "wal", f"Expected journal_mode=wal, got {journal}"
            print(f"TEST_1_CONNECTION_PRAGMAS=PASS fk={fk_on} journal={journal}")

            # 2. Idempotent init_db() & schema_migrations
            first_applied = init_db(eng)
            second_applied = init_db(eng)
            assert first_applied == [1, 2, 3, 4, 5], f"Expected [1, 2, 3, 4, 5], got {first_applied}"
            assert second_applied == [], f"Expected [], got {second_applied}"
            with factory() as s:
                versions = s.scalars(select(SchemaMigration.version)).all()
                assert versions == [1, 2, 3, 4, 5]
            print(f"TEST_2_MIGRATIONS_IDEMPOTENT=PASS first={first_applied} second={second_applied}")

            # 3. Create & retrieve records across all tables/relationships
            pw_hash = bcrypt.hashpw(b"StrongPass!123", bcrypt.gensalt()).decode("utf-8")
            assert pw_hash != "StrongPass!123" and pw_hash.startswith("$2")
            now = datetime.now(timezone.utc)

            with session_scope(factory) as s:
                user = User(email="alice@example.com", password_hash=pw_hash, is_admin=False)
                user.profile = UserProfile(display_name="Alice", last_ip="127.0.0.1")
                s.add(user)
                s.flush()
                uid = user.id

                sub = Subscription(
                    user_id=uid,
                    plan_id="pro",
                    status="active",
                    payment_type="manual_admin",
                    currency="INR",
                    amount=49900,
                    external_order_id="order_001",
                    current_period_end=now + timedelta(days=30),
                )
                job = Job(
                    user_id=uid,
                    niche="money",
                    language="en",
                    script_language="English",
                    status="queued",
                    progress=0,
                    watermark=True,
                    idempotency_key="req_job_001",
                )
                s.add_all([sub, job])
                s.flush()
                jid = job.id

                video = Video(
                    job_id=jid,
                    user_id=uid,
                    niche="money",
                    topic="Save money fast",
                    normalized_topic="save money fast",
                    script="Sample script text.",
                    title="Save Money Fast",
                    description="Tips",
                    content_hash="hash_001",
                )
                deduct = CreditLedger(
                    user_id=uid,
                    job_id=jid,
                    reason="trial_deduct",
                    delta=-1,
                    idempotency_key=f"deduct:{jid}",
                )
                refund = CreditLedger(
                    user_id=uid,
                    job_id=jid,
                    reason="trial_refund",
                    delta=1,
                    idempotency_key=f"refund:{jid}",
                )
                usage = AIUsageLog(
                    job_id=jid,
                    provider="openrouter",
                    model="openai/gpt-4o-mini",
                    prompt_tokens=100,
                    completion_tokens=200,
                    total_tokens=300,
                    latency_ms=420,
                    status="ok",
                )
                event = JobEvent(job_id=jid, event_type="enqueued", message="Queued locally")
                s.add_all([
                    video,
                    deduct,
                    refund,
                    usage,
                    event,
                    BannedIP(ip="203.0.113.99", reason="test", banned_by="admin@example.com"),
                    Template(niche="money", display_name="Money", config_json="{}", is_builtin=True),
                    MediaCache(cache_key="stock:coverr:nature", payload_json="[]", expires_at=now + timedelta(hours=1)),
                    YouTubeToken(user_id=uid, token_data_encrypted="enc_blob"),
                ])

            with factory() as s:
                loaded = s.get(User, uid)
                assert loaded is not None
                assert loaded.profile is not None and loaded.profile.display_name == "Alice"
                assert len(loaded.subscriptions) == 1
                assert len(loaded.jobs) == 1 and loaded.jobs[0].video is not None
                assert loaded.jobs[0].video.content_hash == "hash_001"
                assert len(loaded.credit_entries) == 2
                assert len(loaded.jobs[0].ai_usage_logs) == 1
                assert len(loaded.jobs[0].events) == 1
                assert loaded.youtube_token is not None
                assert s.get(BannedIP, "203.0.113.99") is not None
                assert s.get(Template, "money") is not None
                assert s.get(MediaCache, "stock:coverr:nature") is not None
            print("TEST_3_CRUD_AND_RELATIONSHIPS=PASS")

            # 4. Foreign key enforcement
            fk_failed = False
            try:
                with session_scope(factory) as s:
                    s.add(Job(user_id="nonexistent-user-id", niche="money", status="queued"))
            except IntegrityError:
                fk_failed = True
            assert fk_failed is True, "Foreign key constraint did not reject invalid user_id!"
            print("TEST_4_FOREIGN_KEY_CONSTRAINT=PASS")

            # 5. CreditLedger idempotency (duplicate idempotency_key AND duplicate (job_id, reason))
            dup_key_failed = False
            try:
                with session_scope(factory) as s:
                    s.add(CreditLedger(
                        user_id=uid,
                        job_id=jid,
                        reason="admin_adjust",
                        delta=1,
                        idempotency_key=f"deduct:{jid}",
                    ))
            except IntegrityError:
                dup_key_failed = True
            assert dup_key_failed is True

            dup_job_reason_failed = False
            try:
                with session_scope(factory) as s:
                    s.add(CreditLedger(
                        user_id=uid,
                        job_id=jid,
                        reason="trial_deduct",
                        delta=-1,
                        idempotency_key=f"deduct_retry:{jid}",
                    ))
            except IntegrityError:
                dup_job_reason_failed = True
            assert dup_job_reason_failed is True

            # Verify admin_adjust with job_id=None is allowed multiple times
            with session_scope(factory) as s:
                s.add(CreditLedger(user_id=uid, job_id=None, reason="admin_adjust", delta=1, idempotency_key="adm_1"))
                s.add(CreditLedger(user_id=uid, job_id=None, reason="admin_adjust", delta=1, idempotency_key="adm_2"))
            print("TEST_5_CREDIT_LEDGER_UNIQUENESS=PASS")

            # 6. Job status CHECK constraint & idempotency_key uniqueness & Video content_hash uniqueness
            bad_status_failed = False
            try:
                with session_scope(factory) as s:
                    s.add(Job(user_id=uid, niche="money", status="bogus_status"))
            except IntegrityError:
                bad_status_failed = True
            assert bad_status_failed is True

            dup_job_key_failed = False
            try:
                with session_scope(factory) as s:
                    s.add(Job(user_id=uid, niche="money", status="queued", idempotency_key="req_job_001"))
            except IntegrityError:
                dup_job_key_failed = True
            assert dup_job_key_failed is True

            dup_hash_failed = False
            try:
                with session_scope(factory) as s:
                    s.add(Video(
                        user_id=uid,
                        niche="money",
                        topic="dup",
                        normalized_topic="dup",
                        script="dup",
                        title="dup",
                        content_hash="hash_001",
                    ))
            except IntegrityError:
                dup_hash_failed = True
            assert dup_hash_failed is True
            print("TEST_6_CHECK_AND_UNIQUE_CONSTRAINTS=PASS")

            # 7. Transaction rollback on error leaves zero partial rows
            rollback_user_email = "rollback@example.com"
            try:
                with session_scope(factory) as s:
                    s.add(User(email=rollback_user_email, password_hash=pw_hash))
                    s.flush()
                    raise RuntimeError("forced rollback")
            except RuntimeError:
                pass
            with factory() as s:
                assert s.scalar(select(User).where(User.email == rollback_user_email)) is None
            print("TEST_7_TRANSACTION_ROLLBACK=PASS")

            print("ALL_PHASE3_DB_TESTS=PASS")
        finally:
            eng.dispose()


if __name__ == "__main__":
    main()
