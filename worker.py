import os
import json
import time
import random
import traceback
import errno
from pathlib import Path
import redis
import datetime
import threading
import concurrent.futures
import urllib.request
from urllib.parse import unquote
from http.server import HTTPServer, BaseHTTPRequestHandler
from dotenv import load_dotenv
from engines import ShortsProductionEngine, supabase, JobCancelledError

load_dotenv()
from redis_manager import get_redis_client
redis_client = get_redis_client()

if not redis_client:
    print("❌ All Redis URLs failed. Worker cannot start.")
    exit(1)
WORKER_HEARTBEAT_INTERVAL = int(os.getenv("WORKER_HEARTBEAT_INTERVAL_SECONDS", "15"))
WORKER_TTL_SECONDS = int(os.getenv("WORKER_TTL_SECONDS", "180"))

CANCEL_REASON_DEFAULT = "Video Cancelled in Mid-of-Generation"


def _log_event(event: str, **fields):
    payload = {"event": event, "ts": datetime.datetime.utcnow().isoformat(), **fields}
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[event] {event} {fields}")

def _refund_free_trial_credit(user_id: str):
    try:
        user_resp = supabase.auth.admin.get_user_by_id(user_id)
        metadata = getattr(user_resp.user, "user_metadata", {}) or {}
        trial_used = int(metadata.get("free_trial_videos_used", 0))
        if trial_used > 0:
            metadata["free_trial_videos_used"] = trial_used - 1
            supabase.auth.admin.update_user_by_id(user_id, {"user_metadata": metadata})
            print(f"💰 Refunded 1 free trial credit for user {user_id}")
    except Exception as refund_err:
        print(f"❌ Failed to refund free trial credit: {refund_err}")

def _get_job_state(job_id: str) -> dict:
    try:
        return redis_client.hgetall(f"job:{job_id}") or {}
    except Exception:
        return {}

def _get_job_progress(job_id: str) -> int:
    try:
        return int(redis_client.hget(f"job:{job_id}", "progress") or 0)
    except Exception:
        return 0

def _is_job_cancelled(job_id: str) -> bool:
    state = _get_job_state(job_id)
    if str(state.get("status") or "").lower() == "cancelled":
        return True
    try:
        res = supabase.table("jobs").select("status").eq("id", job_id).execute()
        if res.data and str(res.data[0].get("status") or "").lower() == "cancelled":
            return True
    except Exception:
        pass
    return False

def _mark_job_cancelled(job_id: str, reason: str, progress: int | None = None) -> None:
    progress = _get_job_progress(job_id) if progress is None else progress
    try:
        pipe = redis_client.pipeline()
        pipe.hset(
            f"job:{job_id}",
            mapping={
                "status": "cancelled",
                "error": reason,
                "progress": progress,
                "url": "",
                "cancelled_at": time.time(),
            },
        )
        pipe.hincrby(f"job:{job_id}", "version", 1)
        pipe.expire(f"job:{job_id}", 86400)
        pipe.execute()
    except Exception as redis_err:
        print(f"[Cancel] Failed to update Redis for job {job_id}: {redis_err}")
    try:
        supabase.table("jobs").update({"status": "failed", "error": reason, "progress": progress}).eq("id", job_id).execute()
    except Exception as db_err:
        print(f"[Cancel] Failed to update Supabase for job {job_id}: {db_err}")

# Remove timeout_handler since we use ThreadPoolExecutor

# ==============================================================================
# RENDER FREE TIER HACK
# Render requires "Web Services" to bind to a port, otherwise it crashes.
# Since Background Workers aren't free, we run this fake HTTP server in a thread.
# ==============================================================================
class DummyHealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/api/local_download/"):
            self.serve_local_zip()
            return

        self.send_response(200)
        self.send_header('Content-type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"status":"worker_alive"}')

    def serve_local_zip(self):
        parts = [unquote(p) for p in self.path.split("/") if p]
        if len(parts) < 4:
            self.send_error(404, "Invalid download path")
            return

        niche = parts[2]
        filename = os.path.basename(parts[3])
        base_dir = Path(__file__).resolve().parent
        output_dir = base_dir / "output"
        candidate = output_dir / niche / filename

        if not candidate.exists() and output_dir.exists():
            for subdir in output_dir.iterdir():
                maybe = subdir / filename
                if subdir.is_dir() and maybe.exists():
                    candidate = maybe
                    break

        if not candidate.exists() or not candidate.is_file():
            self.send_response(404)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"error": "File not found", "path": str(candidate)}).encode("utf-8"))
            return

        self.send_response(200)
        self.send_header("Content-type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(candidate.stat().st_size))
        self.end_headers()
        with candidate.open("rb") as file_obj:
            self.wfile.write(file_obj.read())

    def log_message(self, format, *args):
        pass # Suppress logs to keep terminal clean

def run_dummy_server():
    port_value = os.environ.get("WORKER_HEALTH_PORT") or os.environ.get("PORT")
    if not port_value:
        print("ℹ️ Dummy health server skipped because no PORT is configured.")
        return

    try:
        port = int(port_value)
    except ValueError:
        print(f"⚠️ Dummy health server skipped because port '{port_value}' is invalid.")
        return

    try:
        server = HTTPServer(("0.0.0.0", port), DummyHealthHandler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            print(f"⚠️ Dummy health server skipped because port {port} is already in use.")
            return
        raise

    print(f"🌐 Worker Dummy Health Server listening on port {port} (Render compliance)")
    server.serve_forever()

def keep_alive_cron():
    backend_url = os.getenv("BACKEND_URL")
    if not backend_url:
        print("⚠️ BACKEND_URL not set — worker keep-alive ping disabled.")
        return
        
    print("⏰ Worker Keep-Alive cron started...")
    while True:
        try:
            time.sleep(300) # 5 minutes
            
            # Ping main backend
            if backend_url:
                try:
                    url = f"{backend_url.rstrip('/')}/api/health"
                    urllib.request.urlopen(url, timeout=10)
                    print("💓 Worker pinged backend to prevent cold start.")
                except Exception:
                    pass
                    
            # Ping itself (to keep the Render Web Service awake)
            worker_url = os.environ.get("WORKER_URL")
            if worker_url:
                try:
                    urllib.request.urlopen(worker_url, timeout=10)
                    print("💓 Worker pinged ITSELF to stay awake.")
                except Exception:
                    pass
        except Exception:
            pass

def main():
    print("🚀 Video Generation Redis Worker Started!")
    print("🔗 Connected to Redis")
    print("⏳ Waiting for jobs in 'video_jobs_queue'...")
    
    # Start Keep-Alive Cron
    threading.Thread(target=keep_alive_cron, daemon=True).start()
    
    # Start Dummy HTTP Server for Render Port Binding
    threading.Thread(target=run_dummy_server, daemon=True).start()
    
    worker_id = f"worker_{os.getpid()}_{random.randint(1000, 9999)}"
    
    while True:
        # Register worker as active
        redis_client.setex(f"worker:{worker_id}", WORKER_TTL_SECONDS, "active")
        try:
            # Step 2: Reliable Queue - move job to processing queue atomically
            # Using blmove to prevent job loss if worker crashes mid-execution
            timeout_sec = 5 if os.getenv("AWS_LAMBDA_FUNCTION_NAME") else 0
            job_data_str = redis_client.blmove("queue:video_jobs", "queue:video_jobs_processing", timeout_sec, "RIGHT", "LEFT")
            if not job_data_str:
                if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
                    print("💤 No jobs in queue. Exiting Lambda worker to free concurrency slots.")
                    break
                continue
                
            job = json.loads(job_data_str)
            
            niche = job["niche"]
            job_id = job["job_id"]
            template = job.get("template")
            user_key = job.get("user_key")
            user_id = job.get("user_id")
            watermark = bool(job.get("watermark", False))
            language = job.get("language", "en")
            script_language = job.get("script_language", "English")
            custom_niche_name = job.get("custom_niche_name")

            print(f"\n🎬 [Worker] Picked up job {job_id} for niche '{niche}'")
            print(f"🌐 [Worker] Language: '{language}' | Script Language: '{script_language}'")
            retries = job.get("retries", 0)
            _log_event("job_picked", job_id=job_id, user_id=user_id, niche=niche, retries=retries)

            if _is_job_cancelled(job_id):
                print(f"[Cancel] Job {job_id} already cancelled before processing. Skipping.")
                _mark_job_cancelled(job_id, CANCEL_REASON_DEFAULT)
                redis_client.lrem("queue:video_jobs_processing", 1, job_data_str)
                if user_key:
                    redis_client.delete(user_key)
                    print(f"[Cancel] Released legacy concurrency lock for {user_key}")
                continue

            # Start of job processing
            started_at = time.time()
            enqueued_at = job.get("enqueued_at", started_at)
            wait_time = started_at - enqueued_at
            
            # Record Wait Time Metric
            redis_client.lpush("metrics:jobs:wait_times", wait_time)
            redis_client.ltrim("metrics:jobs:wait_times", 0, 99)
            
            # Step 3: Exponential Retries
            max_attempts = 3
            attempt = 0
            success = False
            
            cancelled = False
            while attempt < max_attempts and not success:
                attempt += 1
                try:
                    if _is_job_cancelled(job_id):
                        print(f"[Cancel] Job {job_id} cancelled before attempt {attempt}.")
                        _mark_job_cancelled(job_id, CANCEL_REASON_DEFAULT)
                        cancelled = True
                        break
                    # Update status to processing
                    pipe = redis_client.pipeline()
                    pipe.hset(
                        f"job:{job_id}",
                        mapping={
                            "status": "processing",
                            "worker_id": worker_id,
                            "heartbeat": time.time(),
                        },
                    )
                    pipe.hincrby(f"job:{job_id}", "version", 1)
                    pipe.execute()
                    
                    try:
                        supabase.table("jobs").update({"status": "processing"}).eq("id", job_id).execute()
                    except Exception as db_err:
                        print(f"⚠️ Failed to mirror processing status in Supabase: {db_err}")
                    
                    # Instantiate engine
                    engine = ShortsProductionEngine(
                        niche,
                        custom_niche_name=custom_niche_name,
                        language=language,
                        script_language=script_language,
                        watermark=watermark,
                        job_id=job_id,
                    )
                    
                    # Pick topic
                    if template and template.lower() != "none":
                        topic = template
                    else:
                        if hasattr(engine, "HOT_IDEAS") and engine.HOT_IDEAS:
                            topic = random.choice(engine.HOT_IDEAS)
                            print(f"🎲 Selected random hot template: '{topic}'")
                        else:
                            topic = engine.generate_single_topic()
                    
                    print(f"💡 [Worker] Attempt {attempt}/{max_attempts} - Final Topic: '{topic}'")
                    
                    # Execute pipeline synchronously in this process
                    # Wrap job in thread-safe timeout (5 minutes)
                    
                    job_active = True
                    def heartbeat_daemon():
                        while job_active:
                            try:
                                redis_client.hset(f"job:{job_id}", "heartbeat", time.time())
                                redis_client.setex(f"worker:{worker_id}", WORKER_TTL_SECONDS, "active")
                            except Exception:
                                pass
                            time.sleep(WORKER_HEARTBEAT_INTERVAL)
                            
                    hb_thread = threading.Thread(target=heartbeat_daemon, daemon=True)
                    hb_thread.start()
                    
                    try:
                        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                            future = executor.submit(engine.run_single_video, topic, job_id, user_id=user_id)
                            try:
                                url = future.result(timeout=300)
                                if not url:
                                    raise RuntimeError(
                                        "Engine returned no URL — S3 upload likely failed. "
                                        "Check AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, "
                                        "S3_BUCKET_NAME, and IAM bucket permissions."
                                    )
                            except JobCancelledError as cancel_err:
                                raise cancel_err
                            except concurrent.futures.TimeoutError:
                                print(f"⏱️ [Worker] Job {job_id} exceeded 5 minute timeout. Failing immediately.")
                                attempt = max_attempts  # Prevent local retries
                                retries = 2  # Prevent global requeueing
                                raise Exception("Processing timed out after 5 minutes.")
                    finally:
                        job_active = False
                        hb_thread.join(timeout=1.0)

                    if _is_job_cancelled(job_id):
                        cancelled = True
                        print(f"[Cancel] Job {job_id} cancelled after engine completion. Skipping finalization.")
                        _mark_job_cancelled(job_id, CANCEL_REASON_DEFAULT)
                        break

                    success = True
                    print(f"✅ [Worker] Completed job {job_id} successfully.")
                    
                    # Keep Redis and Supabase aligned so polling clients receive the download URL immediately.
                    pipe = redis_client.pipeline()
                    pipe.hset(
                        f"job:{job_id}",
                        mapping={
                            "status": "ready",
                            "progress": 100,
                            "url": url or "",
                            "title": getattr(engine, "title", ""),
                            "description": getattr(engine, "description", ""),
                            "error": "",
                            "worker_id": worker_id,
                            "heartbeat": time.time(),
                        },
                    )
                    pipe.hincrby(f"job:{job_id}", "version", 1)
                    pipe.expire(f"job:{job_id}", 86400) # Reset TTL to 24h
                    pipe.execute()
                    
                    # Update Supabase Status (Single Source of Truth)
                    try:
                        try:
                            supabase.table("jobs").update({
                                "status": "done",
                                "progress": 100,
                                "zip_url": url,
                                "youtube_status": "ready_for_approval",
                                "youtube_ready_at": datetime.datetime.utcnow().isoformat(),
                                "youtube_error": None,
                            }).eq("id", job_id).execute()
                        except Exception as update_err:
                            _log_event("youtube_status_update_failed", job_id=job_id, error=str(update_err))
                            supabase.table("jobs").update({"status": "done", "progress": 100, "zip_url": url}).eq("id", job_id).execute()
                    except Exception as db_err:
                        print(f"❌ Failed to mark job as done in Supabase: {db_err}")
                        
                    # Record Successful Metrics
                    process_time = time.time() - started_at
                    redis_client.incr("metrics:jobs:total")
                    redis_client.lpush("metrics:jobs:process_times", process_time)
                    redis_client.ltrim("metrics:jobs:process_times", 0, 99)
                    _log_event("job_completed", job_id=job_id, user_id=user_id, duration=round(process_time, 2))
                    
                except JobCancelledError as cancel_err:
                    print(f"[Cancel] Job {job_id} cancelled during processing: {cancel_err}")
                    _log_event("job_cancelled", job_id=job_id, user_id=user_id, error=str(cancel_err))
                    _mark_job_cancelled(job_id, str(cancel_err) or CANCEL_REASON_DEFAULT)
                    
                    if job.get("watermark", False) and user_id:
                        _refund_free_trial_credit(user_id)
                        
                    break
                except Exception as e:
                    print(f"❌ [Worker] Error processing job {job_id} (Attempt {attempt}): {e}")
                    traceback.print_exc()
                    _log_event("job_failed", job_id=job_id, user_id=user_id, attempt=attempt, error=str(e))
                    if attempt < max_attempts:
                        delay = 5 if attempt == 1 else 20
                        print(f"⏳ Retrying in {delay} seconds...")
                        time.sleep(delay)
                    else:
                        print(f"💀 [Worker] Job {job_id} failed this attempt cycle after {max_attempts} attempts.")
                        
                        if retries < 2:
                            print(f"🔄 Re-queueing job {job_id} (Retry {retries + 1}/2)")
                            job["retries"] = retries + 1
                            if retries == 0:
                                redis_client.lpush("queue:video_jobs", json.dumps(job))
                            else:
                                redis_client.rpush("queue:video_jobs", json.dumps(job))
                        else:
                            print(f"💀💀 [Worker] Job {job_id} failed permanently. Sending to DLQ.")
                            
                            # MUST DO REFUND FIRST before any Redis operations that might fail!
                            if job.get("watermark", False) and user_id:
                                _refund_free_trial_credit(user_id)
                                
                            try:
                                pipe = redis_client.pipeline()
                                pipe.hset(
                                    f"job:{job_id}",
                                    mapping={
                                        "status": "error",
                                        "error": str(e),
                                        "worker_id": worker_id,
                                        "heartbeat": time.time(),
                                    },
                                )
                                pipe.hincrby(f"job:{job_id}", "version", 1)
                                pipe.expire(f"job:{job_id}", 86400) # Reset TTL to 24h
                                pipe.execute()
                            except Exception as pipe_err:
                                print(f"⚠️ Failed to update Redis DLQ state (likely rate limit): {pipe_err}")
                                
                            # Step 5: Stage-Level Failure Metrics
                        last_progress = int(redis_client.hget(f"job:{job_id}", "progress") or 0)
                        stage = "unknown"
                        if last_progress <= 5: stage = "script"
                        elif last_progress <= 25: stage = "assets"
                        elif last_progress <= 90: stage = "assembly"
                        else: stage = "upload"
                        redis_client.incr(f"metrics:failures:stage:{stage}")
                        
                        # Move to dead letter queue
                        redis_client.lpush("queue:dead_letter", job_data_str)
                        # Bounding dead letter queue to 1000 items
                        redis_client.ltrim("queue:dead_letter", 0, 99)
                        
                        # Step 4: DLQ Persistence to Supabase DB (Replaces local file)
                        error_trace = traceback.format_exc()
                        try:
                            supabase.table("jobs").update({
                                "status": "failed", 
                                "progress": 0,
                                "error": error_trace
                            }).eq("id", job_id).execute()
                        except Exception as db_err:
                            print(f"❌ Failed to mark job as failed in Supabase: {db_err}")
                            
                        # Record Failed Metrics
                        redis_client.incr("metrics:jobs:total")
                        redis_client.incr("metrics:jobs:failed")
            
            # Finally block per-job execution
            # Remove job from processing queue (whether success or terminal failure)
            redis_client.lrem("queue:video_jobs_processing", 1, job_data_str)
            
            # Release user concurrency lock if it exists (legacy, we now use Supabase counting)
            if user_key:
                redis_client.delete(user_key)
                print(f"🔓 Released legacy concurrency lock for {user_key}")
                
            # Garbage collection to free memory
            import gc
            gc.collect()

        except redis.RedisError as re:
            print(f"⚠️ Redis Connection Error: {re}. Retrying in 5s...")
            time.sleep(5)
        except KeyboardInterrupt:
            print("\n👋 Worker stopping...")
            break
        except Exception as general_err:
            print(f"⚠️ Unexpected Error in worker loop: {general_err}")
            time.sleep(2)

if __name__ == "__main__":
    main()
