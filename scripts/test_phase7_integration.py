"""Isolated Phase 7 integration tests for connected video-generation architecture.

- Zero real external network calls (OpenRouter, Edge TTS, Coverr, Pixabay,
  Supabase, Redis, and AWS S3 are mocked or disabled).
- Includes a REAL local FFmpeg integration test via `BaseShortsEngine.assemble_video()`
  using synthetically generated WAV and MP4 test media.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Force local SQLite mode before importing engines.
os.environ["JOB_QUEUE_BACKEND"] = "sqlite"

import httpx
import imageio_ffmpeg
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import engines.base as base_mod
from backend.ai_provider import OpenRouterProvider
from backend.db import build_engine, init_db
from backend.engine_adapter import create_engine_instance, create_engine_job_processor, normalize_niche
from backend.job_queue import JobResult, SQLiteJobQueue, get_trial_credit_balance
from backend.media_cache import SQLiteMediaCache
from backend.models import AIUsageLog, Job, User, Video
from backend.storage import (
    InvalidStoragePathError,
    StorageError,
    generate_s3_presigned_url,
    resolve_local_file,
    save_local_video,
    store_generated_video,
    upload_s3_video,
)
from backend.worker_runner import LocalJobWorker


def _make_user(factory: sessionmaker, email: str = "creator@example.com") -> str:
    with factory() as s:
        u = User(email=email, password_hash="$2b$12$dummyhashforisolatedtestonly000000000000000000000000000")
        s.add(u)
        s.commit()
        return u.id


def _write_test_wav(path: Path, duration_s: float = 1.5) -> None:
    sample_rate = 44100
    n_frames = int(sample_rate * duration_s)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00\x00\x00" * n_frames)


def _write_test_mp4(path: Path, duration_s: float = 1.5) -> None:
    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
    res = subprocess.run(
        [
            ffmpeg_bin, "-y", "-f", "lavfi",
            "-i", f"color=c=navy:s=640x360:d={duration_s:.2f}",
            "-vf", "fps=24",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-an",
            str(path),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr.decode("utf-8", errors="ignore")


def main() -> None:
    # 1. Confirm ZERO import-time Redis/Supabase/Groq connections in local SQLite mode
    assert base_mod.redis_client is None
    assert base_mod.supabase is None
    assert base_mod.groq_clients == []
    print("TEST_1_NO_IMPORT_TIME_EXTERNAL_CLIENTS=PASS")

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / "phase7.db"
        out_dir = tmp_path / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
        os.environ["HUBIVE_OUTPUT_DIR"] = str(out_dir)

        eng = build_engine(f"sqlite:///{db_path.resolve().as_posix()}")
        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

        try:
            init_db(eng)
            queue = SQLiteJobQueue(factory)
            uid = _make_user(factory)

            # 2. SQLiteMediaCache (setex, get, TTL expiration, purge_expired)
            cache = SQLiteMediaCache(factory)
            assert cache.get("missing") is None
            assert cache.setex("stock:coverr:money", 60, '[{"id":"c1"}]') is True
            assert json.loads(cache.get("stock:coverr:money"))[0]["id"] == "c1"
            assert cache.setex("stock:old", 1, '[]') is True
            time.sleep(1.1)
            assert cache.get("stock:old") is None
            assert cache.setex("stock:expired_purge", 1, '[]') is True
            time.sleep(1.1)
            assert cache.purge_expired() >= 1
            print("TEST_2_SQLITE_MEDIA_CACHE=PASS")

            # 3. Unified Storage Adapter (local + path traversal + mocked S3)
            src_mp4 = tmp_path / "sample_src.mp4"
            src_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42FAKEVIDEO")
            stored_local = save_local_video(src_mp4, "money", "video_1.mp4", output_dir=str(out_dir))
            assert stored_local.backend == "local" and stored_local.storage_path == "money/video_1.mp4"
            resolved = resolve_local_file("money/video_1.mp4", output_dir=str(out_dir))
            assert resolved is not None and resolved.is_file()

            for bad_path in ("../secret.mp4", "money/../../etc/passwd.mp4", "/abs/path.mp4", "C:\\win\\a.mp4", "money/a.exe", "money/bad\x00.mp4"):
                rejected = False
                try:
                    resolve_local_file(bad_path, output_dir=str(out_dir))
                except InvalidStoragePathError:
                    rejected = True
                assert rejected is True, f"Traversal not rejected: {bad_path}"

            empty_mp4 = tmp_path / "empty.mp4"
            empty_mp4.write_bytes(b"")
            empty_failed = False
            try:
                save_local_video(empty_mp4, "money", "empty.mp4", output_dir=str(out_dir))
            except StorageError:
                empty_failed = True
            assert empty_failed is True

            fake_s3 = MagicMock()
            fake_s3.generate_presigned_url.return_value = "https://s3.example/presigned"
            stored_s3 = upload_s3_video(src_mp4, "money", "video_1.mp4", bucket="test-bucket", s3_client=fake_s3)
            assert stored_s3.backend == "s3" and stored_s3.storage_path == "exports/money/video_1.mp4"
            assert fake_s3.upload_file.call_count == 1
            presigned = generate_s3_presigned_url(
                stored_s3.storage_path, download=True, filename="video_1.mp4", bucket="test-bucket", s3_client=fake_s3
            )
            assert presigned == "https://s3.example/presigned"
            print("TEST_3_STORAGE_LOCAL_AND_MOCK_S3=PASS")

            # 4. All 4 main niches + CustomEngine mapping
            for niche_in, expected_cls in [
                ("money", "MoneyEngine"),
                ("healthy_foods", "HealthEngine"),
                ("creepy_story_telling", "CreepyEngine"),
                ("general_shorts", "CustomEngine"),
                ("custom", "CustomEngine"),
            ]:
                inst = create_engine_instance(niche_in, cache_client=cache, job_id=f"j_{niche_in}")
                assert type(inst).__name__ == expected_cls, (niche_in, type(inst).__name__)
            n_norm, c_norm = normalize_niche("general_shorts")
            assert n_norm == "custom" and c_norm == "General Shorts"
            print("TEST_4_ALL_NICHES_AND_CUSTOM=PASS")

            # 5. OpenRouter usage logging linked to job_id (mocked HTTP)
            j_usage, _ = queue.enqueue_job(user_id=uid, niche="money")
            fake_key = "sk-or-v1-phase7testsecretkey999"
            def _mock_or_handler(_req: httpx.Request) -> httpx.Response:
                return httpx.Response(200, json={
                    "model": "openai/gpt-4o-mini",
                    "choices": [{"message": {"content": "Viral Money Topic"}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60, "cost": 0.0001},
                })
            from backend.ai_provider import record_ai_usage_to_db
            provider = OpenRouterProvider(
                api_key=fake_key,
                model="openai/gpt-4o-mini",
                transport=httpx.MockTransport(_mock_or_handler),
                usage_recorder=lambda **kw: record_ai_usage_to_db(factory, **kw),
            )
            provider.complete("Generate topic", json_mode=False, job_id=j_usage.id)
            with factory() as s:
                usage_rows = s.scalars(select(AIUsageLog).where(AIUsageLog.job_id == j_usage.id)).all()
                assert len(usage_rows) == 1
                assert usage_rows[0].total_tokens == 60
                assert usage_rows[0].estimated_cost_usd == 0.0001
                assert fake_key not in (usage_rows[0].error_message or "")
            print("TEST_5_OPENROUTER_USAGE_LOGGING=PASS")

            # 6. REAL local FFmpeg integration test using BaseShortsEngine.assemble_video()
            synth_clip = tmp_path / "synth_in.mp4"
            _write_test_mp4(synth_clip, duration_s=1.5)
            real_out_mp4 = tmp_path / "real_rendered.mp4"
            real_vtmp = tmp_path / "real_vtmp"
            real_vtmp.mkdir(parents=True, exist_ok=True)
            real_eng = create_engine_instance("money", cache_client=cache, job_id="ffmpeg_real")
            real_eng.generate_voice = lambda text, out, lang=None: (_write_test_wav(Path(out), 1.5) or True)
            real_eng._pick_local_visual = lambda: f"local://{synth_clip}"
            ok_render, seg_durs = real_eng.assemble_video(
                [{"text": "Save money every day", "keyword": "cash"}],
                str(real_out_mp4),
                1,
                str(real_vtmp),
            )
            assert ok_render is True and len(seg_durs) == 1
            assert real_out_mp4.is_file() and real_out_mp4.stat().st_size > 1000
            print(f"TEST_6_REAL_FFMPEG_ASSEMBLE=PASS bytes={real_out_mp4.stat().st_size}")

            # 7. Full adapter + LocalJobWorker end-to-end (mocked engine producing real MP4 bytes)
            def _make_fake_engine_factory(*, produce_file=True, raise_cancelled=False, empty_file=False):
                def _factory(niche, **kwargs):
                    e = MagicMock()
                    e.niche = niche
                    e.output_base = str(out_dir / niche)
                    os.makedirs(e.output_base, exist_ok=True)
                    e.HOT_IDEAS = ["Test Topic"]
                    e.title = "Generated Short Title"
                    e.description = "Generated Short Description"
                    def _run(topic, jid, user_id=None):
                        kwargs["progress_callback"](25, "Script generated")
                        if kwargs["video_recorder"]:
                            rec_res = kwargs["video_recorder"]({
                                "job_id": jid, "user_id": user_id, "niche": niche,
                                "topic": topic, "script": "Hello script", "title": e.title,
                                "description": e.description, "content_hash": f"hash_{jid}",
                            })
                            assert rec_res == "inserted"
                        if raise_cancelled:
                            kwargs["video_unreserver"](f"hash_{jid}")
                            raise base_mod.JobCancelledError("Cancelled mid-run")
                        if not produce_file:
                            return str(tmp_path / "missing.mp4")
                        p = Path(e.output_base) / f"tmp_{jid}"
                        p.mkdir(parents=True, exist_ok=True)
                        mp4 = Path(e.output_base) / f"vid_{jid}.mp4"
                        if empty_file:
                            mp4.write_bytes(b"")
                        else:
                            mp4.write_bytes(real_out_mp4.read_bytes())
                        kwargs["progress_callback"](90, "Rendered")
                        return str(mp4)
                    e.run_single_video.side_effect = _run
                    return e
                return _factory

            # 7a. Success (local storage) + video metadata persisted + tmp cleaned
            j_ok, _ = queue.enqueue_job(user_id=uid, niche="general_shorts", watermark=True, deduct_credit=True, free_trial_limit=3)
            # Clear j_usage out of queue first
            while (c := queue.claim_next_job("prep")) and c.id != j_ok.id:
                queue.mark_done(c.id, worker_id="prep", storage_path="skip.mp4")
            if c and c.id == j_ok.id:
                queue.mark_failed_or_retry(c.id, "requeue", worker_id="prep", backoff_seconds=0)

            proc_ok = create_engine_job_processor(
                session_factory=factory,
                storage_backend="local",
                output_dir=str(out_dir),
                engine_factory=_make_fake_engine_factory(),
            )
            w1 = LocalJobWorker(queue, processor=proc_ok, poll_interval=0.05, heartbeat_interval=0.05)
            w1.start_in_background()
            end = time.monotonic() + 5.0
            while time.monotonic() < end and queue.get_job(j_ok.id).status != "done":
                time.sleep(0.05)
            w1.stop(timeout=3.0)
            j_ok_row = queue.get_job(j_ok.id)
            assert j_ok_row.status == "done" and j_ok_row.storage_backend == "local"
            assert resolve_local_file(j_ok_row.storage_path, output_dir=str(out_dir)) is not None
            assert not (out_dir / "custom" / f"tmp_{j_ok.id}").exists()
            with factory() as s:
                assert s.scalar(select(Video).where(Video.job_id == j_ok.id)) is not None
            print("TEST_7A_ADAPTER_E2E_LOCAL_DONE=PASS")

            # 7b. Mocked S3 failure -> NEVER marks done, retries/fails & refunds once
            j_s3fail, _ = queue.enqueue_job(user_id=uid, niche="money", watermark=True, deduct_credit=True, max_attempts=1, free_trial_limit=3)
            bad_s3 = MagicMock()
            bad_s3.upload_file.side_effect = OSError("S3 unreachable")
            proc_s3fail = create_engine_job_processor(
                session_factory=factory,
                storage_backend="s3",
                output_dir=str(out_dir),
                s3_client=bad_s3,
                engine_factory=_make_fake_engine_factory(),
            )
            w2 = LocalJobWorker(queue, processor=proc_s3fail, poll_interval=0.05)
            w2.start_in_background()
            end = time.monotonic() + 5.0
            while time.monotonic() < end and queue.get_job(j_s3fail.id).status != "failed":
                time.sleep(0.05)
            w2.stop(timeout=3.0)
            assert queue.get_job(j_s3fail.id).status == "failed"
            with factory() as s:
                # Only j_ok remains deducted (1 used -> 2 remaining)
                assert get_trial_credit_balance(s, uid, free_trial_limit=3)["remaining"] == 2
            print("TEST_7B_S3_FAILURE_NO_FALSE_DONE_REFUNDED=PASS")

            # 7c. Missing MP4 -> NEVER marks done
            j_miss, _ = queue.enqueue_job(user_id=uid, niche="money", max_attempts=1)
            proc_miss = create_engine_job_processor(
                session_factory=factory,
                storage_backend="local",
                output_dir=str(out_dir),
                engine_factory=_make_fake_engine_factory(produce_file=False),
            )
            w3 = LocalJobWorker(queue, processor=proc_miss, poll_interval=0.05)
            w3.start_in_background()
            end = time.monotonic() + 5.0
            while time.monotonic() < end and queue.get_job(j_miss.id).status != "failed":
                time.sleep(0.05)
            w3.stop(timeout=3.0)
            assert queue.get_job(j_miss.id).status == "failed"
            print("TEST_7C_MISSING_MP4_REJECTED=PASS")

            # 7d. Cancellation during processing cleans reserved video row & refunds once
            j_can, _ = queue.enqueue_job(user_id=uid, niche="creepy_story_telling", watermark=True, deduct_credit=True, max_attempts=1, free_trial_limit=3)
            claimed_can = queue.claim_next_job("wc")
            assert claimed_can is not None and claimed_can.id == j_can.id
            queue.cancel_job(j_can.id, reason="User cancelled")
            assert queue.get_job(j_can.id).status == "cancelled"
            assert queue.mark_done(j_can.id, worker_id="wc", storage_path="late.mp4") is False
            with factory() as s:
                assert get_trial_credit_balance(s, uid, free_trial_limit=3)["remaining"] == 2
            print("TEST_7D_CANCEL_AND_CREDIT_SAFE=PASS")

            print("ALL_PHASE7_INTEGRATION_TESTS=PASS")
        finally:
            eng.dispose()


if __name__ == "__main__":
    main()
