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
import multiprocessing
import pickle
import signal
import subprocess
import urllib.request
from urllib.parse import unquote
from http.server import HTTPServer, BaseHTTPRequestHandler
from dotenv import load_dotenv

load_dotenv()

_QUEUE_BACKEND = (os.getenv("JOB_QUEUE_BACKEND") or "sqlite").strip().lower()
if _QUEUE_BACKEND == "redis":
    from engines import ShortsProductionEngine, supabase, JobCancelledError
    from redis_manager import get_redis_client
    redis_client = get_redis_client()
    if not redis_client:
        print("❌ All Redis URLs failed. Worker cannot start.")
        exit(1)
else:
    # Local SQLite mode: keep legacy Redis/Supabase/Groq clients lazy & uninitialized.
    ShortsProductionEngine = None
    supabase = None
    JobCancelledError = None
    redis_client = None

WORKER_HEARTBEAT_INTERVAL = int(os.getenv("WORKER_HEARTBEAT_INTERVAL_SECONDS", "15"))
WORKER_TTL_SECONDS = int(os.getenv("WORKER_TTL_SECONDS", "180"))

CANCEL_REASON_DEFAULT = "Video Cancelled in Mid-of-Generation"

# ==============================================================================
# PHASE 1 PROCESS-ISOLATION HELPERS (not yet wired into main() job loop)
# ==============================================================================
_SIMPLE_SPEC_TYPES = (str, int, float, bool, type(None))


def _validate_serializable_spec(value, _depth=0):
    """Ensure only simple pickle/JSON-safe primitives cross the spawn boundary."""
    if _depth > 4:
        raise ValueError("job_spec nesting exceeds maximum allowed depth")
    if isinstance(value, _SIMPLE_SPEC_TYPES):
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError("job_spec dictionary keys must be strings")
            _validate_serializable_spec(v, _depth + 1)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _validate_serializable_spec(item, _depth + 1)
        return
    raise TypeError(f"Unsupported non-primitive type in job_spec: {type(value).__name__}")


def _close_pipe_quietly(conn):
    if conn is None:
        return
    try:
        conn.close()
    except (OSError, ValueError):
        pass


def _close_process_quietly(proc):
    """Close a multiprocessing.Process handle only after it has exited."""
    if proc is None:
        return
    try:
        if proc.is_alive():
            return
    except (ValueError, OSError):
        return
    close = getattr(proc, "close", None)
    if callable(close):
        try:
            close()
        except (ValueError, OSError, AttributeError):
            pass


def _is_valid_confirmed_pgid(pgid, pid):
    """Validate a child-confirmed POSIX process group ID strictly.

    Rejects booleans, non-ints, values <= 1, PID mismatches, and the worker's
    own process group ID so os.killpg cannot target the worker itself.
    """
    if isinstance(pgid, bool) or not isinstance(pgid, int):
        return False
    if isinstance(pid, bool) or not isinstance(pid, int):
        return False
    if pgid <= 1 or pgid != pid:
        return False
    if os.name != "nt" and hasattr(os, "getpgrp"):
        try:
            if pgid == os.getpgrp():
                return False
        except OSError:
            return False
    return True


def _probe_pgid_empty(pgid):
    """Return True only when os.killpg(pgid, 0) confirms the group is empty."""
    try:
        os.killpg(pgid, 0)
        return False
    except ProcessLookupError:
        return True
    except OSError:
        return False


def _drain_pipe_messages(conn, max_messages=32):
    """Read all immediately available Pipe messages without blocking."""
    messages = []
    if conn is None:
        return messages
    for _ in range(max_messages):
        try:
            if not conn.poll(0):
                break
            msg = conn.recv()
            if isinstance(msg, dict):
                messages.append(msg)
        except (EOFError, OSError, ValueError, pickle.UnpicklingError):
            break
    return messages


def _terminate_process_tree(proc, confirmed_pgid=None, grace_seconds=2.0, kill_timeout=10.0):
    """Terminate a spawned child process and its descendants safely per OS.

    Returns a dict with:
    - child_exited: True when the Python child process is no longer alive.
    - exited: Backward-compatible alias for child_exited (does NOT imply tree cleanup).
    - tree_verified: True only when platform-specific descendant cleanup was verified.
    - method: Termination strategy executed.
    - returncode: Child exit code if available.
    - details: Bounded diagnostic notes.
    """
    if proc is None:
        return {
            "method": "none",
            "child_exited": True,
            "exited": True,
            "tree_verified": True,
            "returncode": None,
            "details": "no process",
        }

    pid = proc.pid
    child_already_exited = not proc.is_alive()
    details = []
    tree_verified = False

    if os.name == "nt":
        if child_already_exited:
            proc.join(timeout=1.0)
            return {
                "method": "already_exited",
                "child_exited": not proc.is_alive(),
                "exited": not proc.is_alive(),
                "tree_verified": False,
                "returncode": proc.exitcode,
                "details": "child already exited;descendants_not_verified",
            }

        method = "taskkill"
        taskkill_ok = False
        try:
            res = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=kill_timeout,
            )
            if res.returncode == 0:
                taskkill_ok = True
            else:
                stderr_txt = (res.stderr or b"").decode("utf-8", errors="ignore").strip()
                details.append(f"taskkill_rc={res.returncode}:{stderr_txt[:200]}")
        except subprocess.TimeoutExpired:
            details.append(f"taskkill_timeout={kill_timeout}s")
        except FileNotFoundError:
            details.append("taskkill_not_found")
        except Exception as err:
            details.append(f"taskkill_error={type(err).__name__}")

        proc.join(timeout=max(1.0, float(grace_seconds)))
        if proc.is_alive():
            method = "taskkill_fallback_kill"
            taskkill_ok = False
            try:
                proc.terminate()
            except Exception:
                pass
            proc.join(timeout=1.0)
            if proc.is_alive() and hasattr(proc, "kill"):
                try:
                    proc.kill()
                except Exception:
                    pass
                proc.join(timeout=2.0)

        child_exited = not proc.is_alive()
        tree_verified = bool(taskkill_ok and child_exited)
    else:
        pgid_confirmed = _is_valid_confirmed_pgid(confirmed_pgid, pid)
        if pgid_confirmed:
            can_waitid = all(
                hasattr(os, attr) for attr in ("waitid", "P_PID", "WEXITED", "WNOWAIT", "WNOHANG")
            )
            if child_already_exited:
                method = "already_exited_killpg"
                details.append("child_already_exited")
                group_empty = _probe_pgid_empty(confirmed_pgid)
                if not group_empty:
                    try:
                        os.killpg(confirmed_pgid, signal.SIGTERM)
                    except ProcessLookupError:
                        group_empty = True
                    except OSError as err:
                        details.append(f"sigterm_err={err}")
                    if not group_empty:
                        wait_end = time.monotonic() + min(max(0.1, float(grace_seconds)), 0.5)
                        while time.monotonic() < wait_end:
                            if _probe_pgid_empty(confirmed_pgid):
                                group_empty = True
                                break
                            time.sleep(0.05)
                    if not group_empty:
                        try:
                            os.killpg(confirmed_pgid, signal.SIGKILL)
                        except ProcessLookupError:
                            group_empty = True
                        except OSError as err:
                            details.append(f"sigkill_err={err}")
                    if not group_empty:
                        verify_end = time.monotonic() + min(max(0.2, float(kill_timeout)), 2.0)
                        while time.monotonic() < verify_end:
                            if _probe_pgid_empty(confirmed_pgid):
                                group_empty = True
                                break
                            time.sleep(0.05)
                proc.join(timeout=1.0)
                child_exited = not proc.is_alive()
                tree_verified = bool(group_empty and child_exited)
            elif can_waitid:
                method = "killpg"
                try:
                    os.killpg(confirmed_pgid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except OSError as err:
                    details.append(f"sigterm_err={err}")

                # Keep the child unreaped (WNOWAIT) so its PID/PGID cannot be reused
                # before we verify and SIGKILL any surviving grandchildren.
                grace_end = time.monotonic() + max(0.05, float(grace_seconds))
                group_empty = False
                while time.monotonic() < grace_end:
                    if _probe_pgid_empty(confirmed_pgid):
                        group_empty = True
                        break
                    try:
                        os.waitid(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
                    except ChildProcessError:
                        break
                    except OSError as err:
                        details.append(f"waitid_err={err}")
                        break
                    time.sleep(0.05)

                if not group_empty:
                    group_empty = _probe_pgid_empty(confirmed_pgid)
                if not group_empty:
                    try:
                        os.killpg(confirmed_pgid, signal.SIGKILL)
                    except ProcessLookupError:
                        group_empty = True
                    except OSError as err:
                        details.append(f"sigkill_err={err}")

                # Reap child only after final process-group signal has been sent.
                proc.join(timeout=min(max(1.0, float(kill_timeout)), 5.0))
                child_exited = not proc.is_alive()

                if not group_empty and child_exited:
                    verify_end = time.monotonic() + min(max(0.2, float(kill_timeout)), 2.0)
                    while time.monotonic() < verify_end:
                        if _probe_pgid_empty(confirmed_pgid):
                            group_empty = True
                            break
                        time.sleep(0.05)
                tree_verified = bool(group_empty and child_exited)
            else:
                # Conservative fallback when non-reaping waitid is unavailable:
                # do not risk signalling a reused PGID after joining/reaping.
                method = "killpg_conservative_no_waitid"
                details.append("waitid_unsupported")
                try:
                    os.killpg(confirmed_pgid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except OSError as err:
                    details.append(f"sigterm_err={err}")
                proc.join(timeout=max(0.5, float(grace_seconds)))
                if proc.is_alive() and hasattr(proc, "kill"):
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    proc.join(timeout=2.0)
                child_exited = not proc.is_alive()
                tree_verified = False
        else:
            # Never call os.killpg without a valid, confirmed child process group.
            if child_already_exited:
                proc.join(timeout=1.0)
                child_exited = not proc.is_alive()
                return {
                    "method": "already_exited",
                    "child_exited": child_exited,
                    "exited": child_exited,
                    "tree_verified": False,
                    "returncode": proc.exitcode,
                    "details": "child already exited;pgid_not_confirmed",
                }
            method = "direct_process_unconfirmed_pgid"
            details.append("pgid_not_confirmed")
            try:
                proc.terminate()
            except Exception:
                pass
            proc.join(timeout=max(0.5, float(grace_seconds)))
            if proc.is_alive() and hasattr(proc, "kill"):
                try:
                    proc.kill()
                except Exception:
                    pass
                proc.join(timeout=2.0)
            child_exited = not proc.is_alive()
            tree_verified = False

    return {
        "method": method,
        "child_exited": child_exited,
        "exited": child_exited,
        "tree_verified": tree_verified,
        "returncode": proc.exitcode,
        "details": ";".join(details),
    }


def run_in_isolated_process(
    job_spec,
    timeout_seconds=300.0,
    *,
    child_target=None,
    poll_interval=0.25,
    startup_timeout=None,
    on_timeout=None,
    should_cancel=None,
    grace_seconds=2.0,
    kill_timeout=10.0,
):
    """Run a picklable child target in a spawned process with a hard deadline.

    Uses `multiprocessing.get_context("spawn")` and `Pipe(duplex=False)`.
    Always drains available Pipe messages before joining and closes both ends
    of the Pipe reliably.
    """
    if not isinstance(job_spec, dict):
        raise TypeError("job_spec must be a dict of serializable primitives")
    _validate_serializable_spec(job_spec)

    if child_target is None:
        from worker_child import run_job_child
        child_target = run_job_child

    ctx = multiprocessing.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=child_target, args=(job_spec, child_conn), daemon=False)

    ready = False
    confirmed_pgid = None
    paths = {}
    result_msg = None
    term_info = None
    outcome = None
    child_pid = None
    exitcode = None
    started = False

    def _consume(messages):
        nonlocal ready, confirmed_pgid, result_msg
        for msg in messages:
            msg_type = msg.get("type")
            if msg_type == "ready":
                ready = True
                pgid = msg.get("pgid")
                if _is_valid_confirmed_pgid(pgid, proc.pid):
                    confirmed_pgid = pgid
            elif msg_type == "paths":
                if msg.get("tmp_dir"):
                    paths["tmp_dir"] = msg["tmp_dir"]
                if msg.get("niche_dir"):
                    paths["niche_dir"] = msg["niche_dir"]
            elif msg_type == "result":
                result_msg = msg

    try:
        proc.start()
        started = True
        child_pid = proc.pid
        # Parent must close its copy of the write end so EOF works if child dies.
        _close_pipe_quietly(child_conn)
        child_conn = None

        now = time.monotonic()
        deadline = now + max(0.01, float(timeout_seconds))
        startup_deadline = (
            now + max(0.01, float(startup_timeout)) if startup_timeout is not None else None
        )
        poll_slice_cap = max(0.01, float(poll_interval))

        while True:
            remaining = deadline - time.monotonic()
            wait_time = min(poll_slice_cap, max(0.0, remaining))
            try:
                if parent_conn.poll(wait_time):
                    _consume(_drain_pipe_messages(parent_conn))
            except (EOFError, OSError, ValueError):
                pass

            if result_msg is not None:
                outcome = result_msg.get("outcome", "error")
                break

            if should_cancel is not None:
                try:
                    cancelled = bool(should_cancel())
                except Exception:
                    cancelled = False
                if cancelled:
                    term_info = _terminate_process_tree(
                        proc,
                        confirmed_pgid=confirmed_pgid,
                        grace_seconds=grace_seconds,
                        kill_timeout=kill_timeout,
                    )
                    outcome = "cancelled"
                    break

            if not proc.is_alive():
                # Drain any final message flushed just before exit.
                _consume(_drain_pipe_messages(parent_conn))
                if result_msg is not None:
                    outcome = result_msg.get("outcome", "error")
                else:
                    outcome = "startup_failed" if not ready else "error"
                break

            current_now = time.monotonic()
            if startup_deadline is not None and not ready and current_now >= startup_deadline:
                term_info = _terminate_process_tree(
                    proc,
                    confirmed_pgid=confirmed_pgid,
                    grace_seconds=grace_seconds,
                    kill_timeout=kill_timeout,
                )
                outcome = "startup_timeout"
                break

            if current_now >= deadline:
                if on_timeout is not None:
                    try:
                        on_timeout()
                    except Exception:
                        pass
                term_info = _terminate_process_tree(
                    proc,
                    confirmed_pgid=confirmed_pgid,
                    grace_seconds=grace_seconds,
                    kill_timeout=kill_timeout,
                )
                outcome = "timeout"
                break
    finally:
        if started:
            # Drain any leftover messages before joining to prevent pipe deadlock.
            if parent_conn is not None:
                _consume(_drain_pipe_messages(parent_conn))
            if proc.is_alive():
                proc.join(timeout=2.0)
                if proc.is_alive():
                    term_info = _terminate_process_tree(
                        proc,
                        confirmed_pgid=confirmed_pgid,
                        grace_seconds=grace_seconds,
                        kill_timeout=kill_timeout,
                    )
            else:
                proc.join(timeout=1.0)
            exitcode = proc.exitcode
            _close_process_quietly(proc)
        _close_pipe_quietly(parent_conn)
        _close_pipe_quietly(child_conn)

    response = {
        "outcome": outcome or "error",
        "ready": ready,
        "pid": child_pid,
        "confirmed_pgid": confirmed_pgid,
        "exitcode": exitcode,
        "paths": paths,
        "terminated": term_info,
        "child_exited": term_info["child_exited"] if term_info is not None else (started and exitcode is not None),
        "tree_verified": term_info["tree_verified"] if term_info is not None else None,
    }
    if result_msg is not None:
        for key in (
            "url",
            "title",
            "description",
            "reason",
            "terminal_status",
            "error_type",
            "error_message",
            "traceback_tail",
        ):
            if key in result_msg:
                response[key] = result_msg[key]
    elif outcome == "timeout":
        response["error_type"] = "TimeoutError"
        response["error_message"] = f"Child process timed out after {timeout_seconds}s"
    elif outcome == "startup_timeout":
        response["error_type"] = "TimeoutError"
        response["error_message"] = f"Child process did not send ready handshake within {startup_timeout}s"
    elif outcome == "startup_failed":
        response["error_type"] = "RuntimeError"
        response["error_message"] = f"Child process exited before ready handshake (exitcode={response['exitcode']})"
    elif outcome == "error":
        response["error_type"] = "RuntimeError"
        response["error_message"] = f"Child process exited unexpectedly without result (exitcode={response['exitcode']})"

    return response


def _log_event(event: str, **fields):
    payload = {"event": event, "ts": datetime.datetime.utcnow().isoformat(), **fields}
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[event] {event} {fields}")

def _refund_free_trial_credit(user_id: str):
    try:
        user_resp = supabase.auth.admin.get_user_by_id(user_id)
        metadata = getattr(user_resp.user, "app_metadata", {}) or {}
        trial_used = int(metadata.get("free_trial_videos_used", 0))
        if trial_used > 0:
            metadata["free_trial_videos_used"] = trial_used - 1
            supabase.auth.admin.update_user_by_id(user_id, {"app_metadata": metadata})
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
            skip_processing_removal = False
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
                                        "Check your AWS credential chain (`aws configure` or IAM role), "
                                        "S3_BUCKET_NAME, AWS_REGION, and IAM bucket permissions."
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
                        skip_processing_removal = False

                        if retries < 2:
                            print(f"🔄 Re-queueing job {job_id} (Retry {retries + 1}/2)")
                            job["retries"] = retries + 1
                            try:
                                if retries == 0:
                                    redis_client.lpush("queue:video_jobs", json.dumps(job))
                                else:
                                    redis_client.rpush("queue:video_jobs", json.dumps(job))
                                try:
                                    redis_client.hset(
                                        f"job:{job_id}",
                                        mapping={
                                            "status": "queued",
                                            "heartbeat": time.time(),
                                        },
                                    )
                                    redis_client.hincrby(f"job:{job_id}", "version", 1)
                                except Exception as status_err:
                                    print(f"⚠️ Failed to update Redis queued status for job {job_id}: {status_err}")
                            except Exception as requeue_err:
                                # Keep job in processing queue so it is not silently lost.
                                skip_processing_removal = True
                                print(f"❌ Failed to re-queue job {job_id}: {requeue_err}")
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

                            # Step 5: Stage-Level Failure Metrics (terminal failure only)
                            try:
                                last_progress = int(redis_client.hget(f"job:{job_id}", "progress") or 0)
                                stage = "unknown"
                                if last_progress <= 5: stage = "script"
                                elif last_progress <= 25: stage = "assets"
                                elif last_progress <= 90: stage = "assembly"
                                else: stage = "upload"
                                redis_client.incr(f"metrics:failures:stage:{stage}")
                            except Exception as metric_err:
                                print(f"⚠️ Failed to record stage failure metric for job {job_id}: {metric_err}")

                            # Move to dead letter queue (terminal failure only)
                            dlq_persisted = False
                            try:
                                redis_client.lpush("queue:dead_letter", job_data_str)
                                # Bounding dead letter queue to 100 items
                                redis_client.ltrim("queue:dead_letter", 0, 99)
                                dlq_persisted = True
                            except Exception as dlq_err:
                                print(f"❌ Failed to push job {job_id} to DLQ: {dlq_err}")

                            # Step 4: DLQ Persistence to Supabase DB (terminal failure only)
                            db_persisted = False
                            error_trace = traceback.format_exc()
                            try:
                                supabase.table("jobs").update({
                                    "status": "failed",
                                    "progress": 0,
                                    "error": error_trace
                                }).eq("id", job_id).execute()
                                db_persisted = True
                            except Exception as db_err:
                                print(f"❌ Failed to mark job as failed in Supabase: {db_err}")

                            if not dlq_persisted and not db_persisted:
                                # Preserve in processing queue so the job is not silently lost.
                                skip_processing_removal = True

                            # Record Failed Metrics (terminal failure only)
                            try:
                                redis_client.incr("metrics:jobs:total")
                                redis_client.incr("metrics:jobs:failed")
                            except Exception as metric_err:
                                print(f"⚠️ Failed to record terminal failure metrics for job {job_id}: {metric_err}")

                        if skip_processing_removal:
                            break
            
            # Finally block per-job execution
            # Remove job from processing queue (unless requeue or terminal persistence failed)
            if not skip_processing_removal:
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

def run_local_sqlite_worker():
    """Run the durable local SQLite queue worker with connected video engines."""
    from backend.config import settings
    from backend.db import init_db
    from backend.engine_adapter import create_engine_job_processor
    from backend.worker_runner import LocalJobWorker

    init_db()
    processor = create_engine_job_processor()
    print("🚀 Hubive Local SQLite Worker Started!")
    print(f"⚙️  Config: {json.dumps(settings.safe_summary(), ensure_ascii=True)}")
    LocalJobWorker(processor=processor).run_forever()


if __name__ == "__main__":
    if _QUEUE_BACKEND == "redis":
        main()
    else:
        run_local_sqlite_worker()
