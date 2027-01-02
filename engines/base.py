import os
import glob
import time
from datetime import datetime
import requests
import wave
import json
import zipfile
import shutil
import random
import hashlib
import asyncio
import threading
import unicodedata
import edge_tts
import subprocess
import imageio_ffmpeg
import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dotenv import load_dotenv

_ROOT_ENV_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
load_dotenv(_ROOT_ENV_PATH)

from engines.clip_quality import analyze_clip_quality
from engines.media_providers import (
    DEFAULT_PROVIDER_ORDER,
    download_video_file,
    fetch_stock_video_candidates,
    get_coverr_keys,
    get_pexels_keys,
    get_pixabay_keys,
    invalidate_cached_provider,
    parse_env_pool,
    pick_next_candidate,
)

# Environment Config (Multi-Key Pool)
COVERR_KEYS = get_coverr_keys()
PIXABAY_KEYS = get_pixabay_keys()
PEXELS_KEYS = get_pexels_keys()
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "hubive-video-storage-2026").strip()
AWS_REGION = os.getenv("AWS_REGION", "ap-south-1").strip()

# API Pools
GROQ_KEYS = parse_env_pool("GROQ_API", fallback_prefix="GROQ_API")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
# Limit simultaneous Edge TTS WebSocket streams to reduce close code 1006 throttling.
_TTS_SEMAPHORE = threading.Semaphore(2)

# Explicit FFmpeg subprocess timeouts (seconds)
TTS_FFMPEG_TIMEOUT_SECONDS = 60
AUDIO_CONCAT_TIMEOUT_SECONDS = 120
AUDIO_LOUDNORM_TIMEOUT_SECONDS = 90
AUDIO_MIX_TIMEOUT_SECONDS = 120
CLIP_PREPROCESS_TIMEOUT_SECONDS = 240
FALLBACK_CLIP_TIMEOUT_SECONDS = 60
FINAL_RENDER_TIMEOUT_SECONDS = 600

# Narration loudness targets (EBU R128 / YouTube Shorts)
NARRATION_TARGET_LUFS = -16.0
NARRATION_MAX_TRUE_PEAK_DB = -1.0
NARRATION_TARGET_LRA = 11.0

# Terminal job states that must stop execution and never be overwritten with "done"
TERMINAL_JOB_STATES = frozenset({"cancelled", "error", "failed"})

# Thread-local hook for Phase 7 OpenRouter usage logging & job attribution.
_ai_context = threading.local()


def set_ai_context(job_id=None, usage_recorder=None):
    """Attach job_id and optional usage recorder to the current thread."""
    _ai_context.job_id = job_id
    _ai_context.usage_recorder = usage_recorder


def clear_ai_context():
    _ai_context.job_id = None
    _ai_context.usage_recorder = None


# Legacy external clients: initialized eagerly ONLY in Redis legacy mode so local
# SQLite execution never connects to Redis, Supabase, or Groq during import.
_QUEUE_BACKEND = (os.getenv("JOB_QUEUE_BACKEND") or "sqlite").strip().lower()
redis_client = None
groq_clients = []
supabase = None


def get_legacy_redis_client():
    global redis_client
    if redis_client is None and os.getenv("REDIS_URL"):
        try:
            from redis_manager import get_redis_client
            redis_client = get_redis_client()
        except Exception as err:
            print(f"⚠️ Legacy Redis client unavailable: {err}")
    return redis_client


def get_legacy_groq_clients():
    global groq_clients
    if not groq_clients and GROQ_KEYS:
        try:
            from groq import Groq
            groq_clients = [Groq(api_key=key) for key in GROQ_KEYS]
        except Exception as err:
            print(f"⚠️ Legacy Groq client unavailable: {err}")
    return groq_clients


def get_legacy_supabase():
    global supabase
    if supabase is None and SUPABASE_URL and SUPABASE_KEY:
        try:
            from supabase import create_client
            supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
        except Exception as err:
            print(f"⚠️ Legacy Supabase client unavailable: {err}")
    return supabase


if _QUEUE_BACKEND == "redis":
    get_legacy_redis_client()
    get_legacy_groq_clients()
    get_legacy_supabase()


def _log_event(event: str, **fields):
    payload = {"event": event, "ts": datetime.utcnow().isoformat(), **fields}
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[event] {event} {fields}")

def get_s3_client(region_name=None):
    region = (region_name or AWS_REGION or "ap-south-1").strip()
    return boto3.client(
        "s3",
        region_name=region,
        endpoint_url=f"https://s3.{region}.amazonaws.com" if region != "us-east-1" else None,
        config=Config(signature_version="s3v4"),
    )


def upload_to_s3(local_path, niche, filename, content_type="application/zip"):
    if not local_path or not os.path.isfile(local_path):
        raise FileNotFoundError(f"S3 upload failed: local file not found at {local_path}")
    bucket = (S3_BUCKET_NAME or os.getenv("S3_BUCKET_NAME", "")).strip()
    if not bucket:
        raise ValueError("S3 upload failed: S3_BUCKET_NAME is not configured")

    s3_key = f"exports/{niche}/{filename}"
    file_size = os.path.getsize(local_path)
    print(f"📤 [S3] Uploading {filename} ({file_size} bytes) to s3://{bucket}/{s3_key}")
    s3_client = get_s3_client()
    try:
        s3_client.upload_file(
            local_path,
            bucket,
            s3_key,
            ExtraArgs={"ContentType": content_type},
        )
    except (BotoCoreError, ClientError) as err:
        raise RuntimeError(f"S3 upload failed for s3://{bucket}/{s3_key}: {err}") from err

    print(f"✅ [S3] Upload complete: s3://{bucket}/{s3_key}")
    # Return the S3 key so the API layer can issue fresh presigned URLs on demand.
    return s3_key

def _call_groq_legacy(prompt, json_mode=True, system_message=None):
    """Legacy fallback generator: Groq using configurable GROQ_MODEL."""
    clients = groq_clients or get_legacy_groq_clients()
    messages = []
    if system_message:
        messages.append({"role": "system", "content": system_message})
    messages.append({"role": "user", "content": prompt})
    kwargs = {"model": GROQ_MODEL, "messages": messages}
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    for i, client in enumerate(clients):
        try:
            resp = client.chat.completions.create(**kwargs)
            return resp.choices[0].message.content
        except Exception as e:
            print(f"Groq Key {i+1} failed: {e}")
            continue
    return None


def call_groq(prompt, json_mode=True, system_message=None, *, job_id=None, usage_recorder=None):
    """Primary AI generator via OpenRouter, falling back to legacy Groq during migration.

    Kept under the `call_groq` name for backward compatibility with all existing
    niche engines and server callers.
    """
    from backend.ai_provider import OpenRouterProvider, generate_text

    active_job_id = job_id if job_id is not None else getattr(_ai_context, "job_id", None)
    active_recorder = (
        usage_recorder if usage_recorder is not None else getattr(_ai_context, "usage_recorder", None)
    )
    provider = OpenRouterProvider(usage_recorder=active_recorder) if active_recorder is not None else None
    fallback = _call_groq_legacy if (groq_clients or (_QUEUE_BACKEND == "redis" and GROQ_KEYS)) else None

    return generate_text(
        prompt,
        json_mode=json_mode,
        system_message=system_message,
        job_id=active_job_id,
        provider=provider,
        fallback_fn=fallback,
    )


call_ai = call_groq

class JobCancelledError(Exception):
    pass

class BaseShortsEngine:
    def __init__(
        self,
        niche,
        language="en",
        extra_languages=[],
        instructions=None,
        script_language="English",
        watermark=False,
        job_id=None,
        *,
        cancel_check=None,
        progress_callback=None,
        cache_client=None,
        duplicate_checker=None,
        video_recorder=None,
        video_unreserver=None,
        ai_usage_recorder=None,
        skip_legacy_upload=False,
    ):
        from backend.storage import ensure_contained_path, validate_safe_segment

        self.niche = validate_safe_segment(niche)
        self.language = language.lower()
        self.extra_languages = [l.lower() for l in extra_languages if l.lower() != self.language]
        if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
            self.output_base = str(ensure_contained_path("/tmp/output", self.niche))
        else:
            output_root = os.getenv("HUBIVE_OUTPUT_DIR", "output").strip() or "output"
            self.output_base = str(ensure_contained_path(output_root, self.niche))
        os.makedirs(self.output_base, exist_ok=True)
        self.instructions = instructions or {}
        self.script_language = script_language  # Full language name for LLM prompts (e.g. "Tamil", "Hindi")
        self.watermark = watermark  # If True, overlay FREE TRIAL watermark tiles on the video
        self.job_id = job_id
        self._cancel_check = cancel_check
        self._progress_callback = progress_callback
        self._cache_client = cache_client
        self._duplicate_checker = duplicate_checker
        self._video_recorder = video_recorder
        self._video_unreserver = video_unreserver
        self._ai_usage_recorder = ai_usage_recorder
        self._skip_legacy_upload = bool(skip_legacy_upload)

        # Asset Rotation: Avoid consecutive repeats (thread-safe across download workers)
        self.recent_visuals = deque(maxlen=15)
        self._visuals_lock = threading.Lock()
        self.visuals_cache = {}

        self.styles = {
            "money": {"color": (255, 255, 0), "music": "default_music.mp3"},
            "healthy_foods": {"color": (100, 255, 100), "music": "default_music.mp3"},
            "creepy_story_telling": {"color": (255, 50, 50), "music": "horror_music.mp3"}
        }
        self.style = self.styles.get(self.niche, {"color": (255, 255, 255), "music": "default_music.mp3"})

        self.voice_mapping = {
            "en": {
                "money": ("en-US-AndrewMultilingualNeural", "+10%", "+5Hz"),
                "healthy_foods": ("en-US-AndrewMultilingualNeural", "+10%", "+5Hz"),
                "creepy_story_telling": ("en-US-BrianNeural", "-10%", "-5Hz"),
                "default": ("en-US-RogerNeural", "+5%", "+0Hz")
            },
            "ta": { "money": ("ta-IN-ValluvarNeural", "+5%", "+0Hz"), "healthy_foods": ("ta-IN-PallaviNeural", "+5%", "+0Hz"), "creepy_story_telling": ("ta-IN-ValluvarNeural", "-15%", "-5Hz"), "default": ("ta-IN-PallaviNeural", "+0%", "+0Hz") },
            "hi": { "money": ("hi-IN-SwaraNeural", "+5%", "+0Hz"), "healthy_foods": ("hi-IN-SwaraNeural", "+5%", "+0Hz"), "creepy_story_telling": ("hi-IN-SwaraNeural", "-15%", "-5Hz"), "default": ("hi-IN-SwaraNeural", "+0%", "+0Hz") }
        }
        self.voice_fallbacks = {
            "en": [
                ("en-US-GuyNeural", "+5%", "+0Hz"),
                ("en-US-AriaNeural", "+5%", "+0Hz"),
                ("en-US-RogerNeural", "+5%", "+0Hz"),
            ]
        }

        self.strategy = {
            "audience": "General",
            "objective": "High Retention Engagement",
            "pacing": {"pause": 0.4, "v_freq": 3.5, "line_dur": (1.8, 2.5)},
            "tone": "Engaging",
            "rules": "No fluff, keep it fast, complete the story."
        }
        if "strategy_override" in self.instructions:
            self.strategy.update(self.instructions["strategy_override"])

        self.lang_names = {"en": "English", "ta": "Tamil", "hi": "Hindi", "es": "Spanish", "fr": "French"}

        # Niche-specific hashtags
        self.hashtags = {
            "money": ["#money", "#makemoney", "#moneymaker", "#cashflow", "#financialfreedom", "#wealthbuilding", "#passive_income", "#moneytips", "#investment", "#entrepreneurship", "#sidehustle", "#wealth", "#richlifestyle", "#moneyglow", "#viral"],
            "healthy_foods": ["#healthyeating", "#nutrition", "#fitnessfood", "#healthy", "#wellness", "#fitfood", "#cleaneating", "#healthylifestyle", "#mealprep", "#nutritiontips", "#fitnessmotivation", "#gym", "#healthyliving", "#foodie", "#viral"],
            "creepy_story_telling": ["#horror", "#creepy", "#scary", "#horrorstory", "#scarytok", "#creepystory", "#mysterystory", "#thriller", "#suspense", "#ghoststory", "#paranormal", "#darktales", "#spooky", "#haunted", "#viral"]
        }

    def _cancel_reason(self):
        return "Video Cancelled in Mid-of-Generation"

    def _get_redis_job_status(self):
        if not self.job_id or not redis_client:
            return None
        try:
            status = redis_client.hget(f"job:{self.job_id}", "status")
            return str(status or "").strip().lower() or None
        except Exception:
            return None

    def _report_progress(self, progress, message=None):
        if self._progress_callback is not None:
            try:
                self._progress_callback(int(progress), message or "")
            except Exception:
                pass
        elif self.job_id and redis_client:
            try:
                pipe = redis_client.pipeline()
                pipe.hset(f"job:{self.job_id}", "progress", int(progress))
                pipe.hincrby(f"job:{self.job_id}", "version", 1)
                pipe.execute()
            except Exception:
                pass

    def _get_cache_client(self):
        return self._cache_client if self._cache_client is not None else redis_client

    def _is_cancelled(self):
        if self._cancel_check is not None:
            try:
                return bool(self._cancel_check())
            except Exception:
                return False
        return self._get_redis_job_status() in TERMINAL_JOB_STATES

    def _raise_if_cancelled(self, stage, content_hash=None):
        if not self._is_cancelled():
            return
        status = self._get_redis_job_status() or "cancelled"
        print(f"[Cancel] Job {self.job_id} stopped during {stage} (status={status}).")
        if content_hash:
            if self._video_unreserver is not None:
                try:
                    self._video_unreserver(content_hash)
                except Exception as cleanup_err:
                    print(f"[Cancel] Failed to cleanup reserved video row: {cleanup_err}")
            elif supabase is not None:
                try:
                    supabase.table("videos").delete().eq("content_hash", content_hash).execute()
                except Exception as cleanup_err:
                    print(f"[Cancel] Failed to cleanup reserved video row: {cleanup_err}")
        reason = self._cancel_reason() if status == "cancelled" else f"Job stopped in terminal state: {status}"
        raise JobCancelledError(reason)

    def _mark_job_done_if_processing(self, job_id, s3_key):
        """Update Supabase job to done ONLY if it is still in 'processing' state."""
        payload_full = {
            "status": "done",
            "progress": 100,
            "zip_url": s3_key,
            "youtube_status": "ready_for_approval",
            "youtube_ready_at": datetime.utcnow().isoformat(),
            "youtube_error": None,
        }
        payload_minimal = {"status": "done", "progress": 100, "zip_url": s3_key}
        try:
            res = (
                supabase.table("jobs")
                .update(payload_full)
                .eq("id", job_id)
                .eq("status", "processing")
                .execute()
            )
        except Exception as update_err:
            _log_event("youtube_status_update_failed", job_id=job_id, error=str(update_err))
            res = (
                supabase.table("jobs")
                .update(payload_minimal)
                .eq("id", job_id)
                .eq("status", "processing")
                .execute()
            )
        updated_rows = getattr(res, "data", None)
        if updated_rows is not None and len(updated_rows) == 0:
            print(f"⚠️ [StateGuard] Skipped marking job {job_id} as done (no longer in 'processing' state).")
            _log_event("job_done_update_skipped_terminal", job_id=job_id)
            return False
        return True

    def get_lang_timing(self):
        timing_map = {
            "ta": {"total_min": 45, "total_max": 85, "segment_min": 4, "segment_max": 7, "segment_word_min": 5, "target_seconds": "20-40 seconds", "fallback_min_words": 35},
            "hi": {"total_min": 45, "total_max": 85, "segment_min": 4, "segment_max": 7, "segment_word_min": 5, "target_seconds": "20-40 seconds", "fallback_min_words": 35},
        }
        return timing_map.get(self.language,
               {"total_min": 45, "total_max": 85, "segment_min": 4, "segment_max": 7, "segment_word_min": 5, "target_seconds": "20-40 seconds", "fallback_min_words": 35})

    def count_words(self, text):
        return len([word for word in str(text).split() if word.strip()])

    def normalize_video_package(self, video):
        timing = self.get_lang_timing()
        raw_segments = video.get("segments")
        if not isinstance(raw_segments, list):
            return video

        segments = []
        for segment in raw_segments:
            if not isinstance(segment, dict):
                continue
            text = str(segment.get("text", "")).strip()
            keyword = str(segment.get("keyword", "")).strip()
            if text and keyword:
                segments.append({"text": text, "keyword": keyword})

        if not segments:
            video["segments"] = []
            return video

        while len(segments) < timing["segment_min"]:
            longest_idx = max(range(len(segments)), key=lambda idx: self.count_words(segments[idx]["text"]))
            longest = segments[longest_idx]
            words = longest["text"].split()
            if len(words) < timing["segment_word_min"] * 2:
                break

            split_at = max(timing["segment_word_min"], len(words) // 2)
            first_text = " ".join(words[:split_at]).strip()
            second_text = " ".join(words[split_at:]).strip()
            if not first_text or not second_text:
                break

            segments[longest_idx:longest_idx + 1] = [
                {"text": first_text, "keyword": longest["keyword"]},
                {"text": second_text, "keyword": longest["keyword"]},
            ]

        if len(segments) > timing["segment_max"]:
            head = segments[: timing["segment_max"] - 1]
            tail = segments[ timing["segment_max"] - 1 :]
            merged_text = " ".join(segment["text"] for segment in tail).strip()
            merged_keyword = tail[-1]["keyword"]
            segments = head + [{"text": merged_text, "keyword": merged_keyword}]

        video["segments"] = segments
        return video

    def validate_video_package(self, video):
        timing = self.get_lang_timing()
        video = self.normalize_video_package(video)
        segments = video.get("segments")
        if not isinstance(segments, list):
            return False, "The JSON must include a segments array."

        if not (timing["segment_min"] <= len(segments) <= timing["segment_max"]):
            return False, (
                f"The script must contain exactly {timing['segment_min']} or {timing['segment_max']} segments; "
                f"you returned {len(segments)}."
            )

        segment_word_min = timing.get("segment_word_min", 6)
        title = str(video.get("title", "")).strip().lower()
        topic = str(video.get("topic", "")).strip().lower()
        for idx, segment in enumerate(segments, start=1):
            text = segment.get("text", "") if isinstance(segment, dict) else ""
            keyword = segment.get("keyword", "") if isinstance(segment, dict) else ""
            if not text or not keyword:
                return False, f"Segment {idx} is missing text or keyword."
            text_normalized = " ".join(str(text).strip().lower().split())
            if text_normalized and text_normalized in {title, topic}:
                return False, f"Segment {idx} repeats the title/topic without content."
            if self.count_words(text) < segment_word_min:
                return False, (
                    f"Segment {idx} is too short. Each segment must have at least "
                    f"{segment_word_min} words to avoid sub-10-second videos."
                )

        total_words = sum(self.count_words(segment.get("text", "")) for segment in segments if isinstance(segment, dict))
        if total_words < timing["total_min"]:
            return False, (
                f"The script is too short at {total_words} words. It must be at least "
                f"{timing['total_min']} words to reach {timing['target_seconds']}."
            )
        if total_words > timing["total_max"]:
            return False, (
                f"The script is too long at {total_words} words. It must stay under "
                f"{timing['total_max']} words."
            )

        return True, ""

    def generate_validated_packages(self, prompt, engine_name, system_message=None, max_attempts=3):
        retry_feedback = ""
        best_candidate = None
        best_word_count = 0
        timing = self.get_lang_timing()
        for attempt in range(1, max_attempts + 1):
            self._raise_if_cancelled(f"llm_attempt_{attempt}")
            full_prompt = f"{prompt}\n{retry_feedback}".strip()
            res = call_groq(full_prompt, system_message=system_message)
            self._raise_if_cancelled(f"llm_response_{attempt}")
            if res:
                print(f"🔤 [{engine_name}] LLM response attempt {attempt} (first 200 chars): {res[:200]}")
            else:
                retry_feedback = "Your previous reply was empty. Return valid JSON only."
                continue
            try:
                videos = json.loads(res)["videos"]
            except Exception:
                retry_feedback = (
                    "Your previous reply was invalid JSON. Return ONLY valid JSON matching the requested schema."
                )
                continue

            valid_videos = []
            validation_error = "No valid videos were returned."
            for video in videos:
                video = self.normalize_video_package(video)
                total_words = sum(
                    self.count_words(segment.get("text", ""))
                    for segment in video.get("segments", [])
                    if isinstance(segment, dict)
                )
                if total_words > best_word_count:
                    best_candidate = video
                    best_word_count = total_words
                is_valid, issue = self.validate_video_package(video)
                if is_valid:
                    valid_videos.append(video)
                else:
                    validation_error = issue

            if valid_videos:
                return valid_videos

            retry_feedback = (
                "Your previous reply was rejected. Fix this exactly: "
                f"{validation_error} Keep the script complete, high-retention, and return fresh JSON only."
            )

        if best_candidate and best_word_count >= timing.get("fallback_min_words", 35):
            print(
                f"⚠️ [{engine_name}] Using best-effort script fallback after validation retries "
                f"({best_word_count} words, {len(best_candidate.get('segments', []))} segments)."
            )
            return [best_candidate]

        return None

    def get_hashtags(self):
        """Return niche-specific hashtags for the video."""
        hashtags = self.hashtags.get(self.niche)
        if not hashtags:
            # Fallback for custom niches
            clean_niche = self.niche.replace("_", "").replace("-", "")
            hashtags = [f"#{clean_niche}", "#shorts", "#viral", "#foryou", "#trending", f"#{clean_niche}shorts"]
        return " ".join(hashtags)

    def clean_script(self, text):
        import re
        text = re.sub(r'\[.*?\]', '', str(text or ""))
        text = re.sub(r'\/.*?\/', '', text)
        text = re.sub(r'\w+:', '', text)
        text = text.replace("$", " dollars ").replace("GPT", " G P T ")
        # Strip emojis/pictographs (So) and control/format/surrogate/private-use chars
        # while preserving letters, combining marks (Tamil/Hindi vowel signs), numbers, and punctuation.
        cleaned_chars = []
        for ch in text:
            if ch.isspace():
                cleaned_chars.append(" ")
                continue
            cat = unicodedata.category(ch)
            if cat in ("Cc", "Cf", "Cs", "Co", "So"):
                continue
            if ord(ch) in (0x200D, 0xFE0E, 0xFE0F):
                continue
            cleaned_chars.append(ch)
        return " ".join("".join(cleaned_chars).split())

    def is_duplicate(self, content_hash):
        if self._duplicate_checker is not None:
            try:
                return bool(self._duplicate_checker(content_hash))
            except Exception:
                return False
        if supabase is None:
            return False
        try:
            res = supabase.table("videos").select("id").eq("content_hash", content_hash).execute()
            if res.data: return True
        except: pass
        return False

    def generate_voice(self, text, output_path, lang=None):
        lang = (lang or self.language).lower()
        self._raise_if_cancelled("tts_start")

        clean_text = self.clean_script(text)
        if not clean_text:
            print(f"❌ TTS input text is empty after cleaning for {output_path}")
            return False

        lang_cfg = self.voice_mapping.get(lang, self.voice_mapping["en"])
        primary = lang_cfg.get(self.niche, lang_cfg.get("default", ("en-US-AndrewMultilingualNeural", "0%", "0Hz")))
        voice_candidates = [primary]
        seen_voices = {primary[0]}
        for fb in self.voice_fallbacks.get(lang, []):
            if fb[0] not in seen_voices:
                voice_candidates.append(fb)
                seen_voices.add(fb[0])
        # For languages without extra fallback voices (ta/hi), retry primary once.
        if len(voice_candidates) == 1:
            voice_candidates.append(primary)

        async def _synthesize_mp3(voice_tuple, tmp_mp3):
            v, r, p = voice_tuple
            communicate = edge_tts.Communicate(clean_text, v, rate=r, pitch=p)
            with open(tmp_mp3, "wb") as f:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        f.write(chunk["data"])
                    self._raise_if_cancelled("tts_stream")

        def _convert_to_wav(tmp_mp3):
            FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
            try:
                audio_res = subprocess.run(
                    [FFMPEG_BIN, '-y', '-i', tmp_mp3, '-ar', '44100', '-ac', '2', output_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    timeout=TTS_FFMPEG_TIMEOUT_SECONDS,
                )
            except subprocess.TimeoutExpired:
                print(f"❌ FFMPEG TTS CONVERT TIMEOUT after {TTS_FFMPEG_TIMEOUT_SECONDS}s: {output_path}")
                return False
            if audio_res.returncode != 0:
                print("❌ FFMPEG TTS CONVERT ERROR:")
                print(audio_res.stderr.decode('utf-8', errors='ignore'))
                return False
            if not os.path.exists(output_path) or os.path.getsize(output_path) == 0:
                print(f"❌ TTS output WAV missing or empty: {output_path}")
                return False
            return True

        total_attempts = len(voice_candidates)
        for attempt_idx, voice_tuple in enumerate(voice_candidates, start=1):
            tmp_mp3 = output_path.replace(".wav", ".mp3")
            try:
                self._raise_if_cancelled("tts_attempt")
                # Throttle only the Edge TTS network call; visual downloads stay parallel.
                with _TTS_SEMAPHORE:
                    asyncio.run(_synthesize_mp3(voice_tuple, tmp_mp3))
                if not os.path.exists(tmp_mp3) or os.path.getsize(tmp_mp3) == 0:
                    print(f"⚠️ TTS attempt {attempt_idx}/{total_attempts} ({voice_tuple[0]}) produced empty MP3.")
                elif _convert_to_wav(tmp_mp3):
                    if attempt_idx > 1:
                        print(f"✅ TTS succeeded using fallback voice {voice_tuple[0]} (attempt {attempt_idx}/{total_attempts}).")
                    return True
            except JobCancelledError:
                raise
            except Exception as e:
                print(f"TTS ERROR (attempt {attempt_idx}/{total_attempts}, voice={voice_tuple[0]}): {e}")
            finally:
                if os.path.exists(tmp_mp3):
                    try:
                        os.remove(tmp_mp3)
                    except OSError:
                        pass

            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    pass

            if attempt_idx < total_attempts:
                self._raise_if_cancelled("tts_retry")
                delay = min(0.5 * (2 ** (attempt_idx - 1)), 3.0)
                time.sleep(delay)
        return False

    def qualify_visual_query(self, query):
        base = str(query or "").strip()
        if not base:
            return self.get_hook_query()

        niche_terms = {
            "money": ["money", "finance", "cash", "investment"],
            "healthy_foods": ["healthy", "nutrition", "food", "fitness"],
            "creepy_story_telling": ["horror", "creepy", "scary", "dark"],
        }
        terms = niche_terms.get(self.niche, [self.niche.replace("_", " ")])
        lower = base.lower()
        if any(term in lower for term in terms):
            return base
        return f"{terms[0]} {base}"

    def _pick_local_visual(self):
        niche_map = {"money": "money", "creepy_story_telling": "creepy", "healthy_foods": "health"}
        niche_prefix = niche_map.get(self.niche, self.niche)
        local_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "assets", niche_prefix))
        if not os.path.exists(local_dir):
            return None

        videos = [f for f in os.listdir(local_dir) if f.endswith(".mp4")]
        if not videos:
            return None

        with self._visuals_lock:
            available = [v for v in videos if f"local:{v}" not in self.recent_visuals]
            if not available:
                available = videos  # reset if we run out
            selected = random.choice(available)
            self.recent_visuals.append(f"local:{selected}")
        return f"local://{os.path.join(local_dir, selected)}"

    def get_outro_query(self, final_text="", raw_keyword=""):
        """Build a concise, visually strong closing-scene search query from narration."""
        import re

        niche_fallbacks = {
            "money": "city skyline sunset success",
            "healthy_foods": "healthy lifestyle morning sunlight",
            "creepy_story_telling": "dark empty hallway night",
        }
        niche_fallback = niche_fallbacks.get(self.niche, "cinematic city lights night")

        try:
            text_clean = " ".join(str(final_text or "").split())
            kw_clean = " ".join(str(raw_keyword or "").split())

            # Extract the final narration sentence and strip generic CTA filler FIRST
            # so phrases like "Save this!" or "Drop your favorite!" don't trigger false themes
            sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text_clean) if s.strip()]
            closing_sentence = sentences[-1] if sentences else text_clean
            cta_patterns = (
                r"\b(drop your|comment below|comment|subscribe|follow|like|share|"
                r"favorite|favourite|hit the bell|link in bio|save this|bookmark|"
                r"watch again|part \d+|let me know|tell me|click|tap|swipe)\b"
            )
            cleaned_closing = re.sub(cta_patterns, " ", closing_sentence.lower())
            cleaned_kw = re.sub(cta_patterns, " ", kw_clean.lower())
            combined_lower = f"{cleaned_closing} {cleaned_kw}".lower()

            # Check theme intents first (most visually reliable on stock video APIs)
            financial_terms = {
                "money", "wealth", "invest", "investing", "investment", "profit",
                "income", "savings", "save", "budget", "rich", "million", "lakh",
                "crore", "dollar", "rupee", "freedom", "compound", "portfolio",
                "cashflow", "business", "finance", "financial", "growth",
            }
            motivational_terms = {
                "focus", "discipline", "habit", "habits", "mindset", "start",
                "dream", "achieve", "journey", "future", "success", "winner",
                "winning", "consistency", "consistent", "strong", "believe",
                "change", "transform", "improve", "better", "level up",
            }
            health_terms = {
                "healthy", "health", "sleep", "energy", "water", "nutrition",
                "protein", "workout", "fitness", "wellness", "diet", "morning",
                "meal", "gut", "body",
            }
            creepy_terms = {
                "creepy", "horror", "scary", "ghost", "shadow", "dark", "alone",
                "knock", "whisper", "empty", "hallway", "midnight", "watching",
                "behind", "door", "basement",
            }

            tokens = set(re.findall(r"[a-z]+", combined_lower))

            if self.niche == "creepy_story_telling" and (tokens & creepy_terms):
                return "dark empty hallway night"
            if tokens & health_terms and self.niche in ("healthy_foods", "custom"):
                return "fresh healthy meal sunlight"
            if tokens & financial_terms:
                return "city skyline sunset success"
            if tokens & motivational_terms:
                return "person sunrise mountain peak"
            if tokens & creepy_terms:
                return "dark empty hallway night"

            # Filter stopwords; keep concrete words if any remain
            stripped = cleaned_closing
            stopwords = {
                "the", "and", "for", "that", "this", "with", "from", "your", "you",
                "will", "just", "into", "about", "what", "when", "where", "which",
                "their", "there", "them", "then", "than", "more", "most", "some",
                "such", "very", "here", "make", "take", "know", "want", "need",
                "have", "has", "had", "was", "were", "are", "is", "be", "been",
                "being", "do", "does", "did", "can", "could", "should", "would",
                "one", "two", "now", "today", "every", "always", "never", "really",
                "right", "next", "video", "below", "tips", "tip", "ideas", "idea",
                "it", "to", "of", "in", "on", "at", "by", "as", "an", "a", "or",
                "if", "so", "no", "my", "our", "up", "out", "all", "get",
            }
            meaningful = [w for w in re.findall(r"[a-z]{3,}", stripped) if w not in stopwords]
            if len(meaningful) >= 2:
                return " ".join(meaningful[:3])

            return niche_fallback
        except Exception:
            return niche_fallback

    def fetch_visual_candidates(self, query, is_hook=False, is_outro=False, exclude_keys=None, final_text=""):
        niche_outro_fallbacks = {
            "money": "city skyline sunset success",
            "healthy_foods": "healthy lifestyle morning sunlight",
            "creepy_story_telling": "dark empty hallway night",
        }
        if is_hook:
            query = self.get_hook_query()
        elif is_outro:
            query = self.get_outro_query(final_text=final_text, raw_keyword=query)

        query = self.qualify_visual_query(query)
        candidates = fetch_stock_video_candidates(
            query=query,
            redis_client=self._get_cache_client(),
            per_page=15,
            providers=DEFAULT_PROVIDER_ORDER,
            allow_query_fallback=True,
            exclude_keys=exclude_keys,
        )
        # Safe closing-scene fallback if primary concept returns no candidates
        if is_outro and not candidates:
            fallback_q = self.qualify_visual_query(
                niche_outro_fallbacks.get(self.niche, "cinematic city lights night")
            )
            if fallback_q.lower() != query.lower():
                candidates = fetch_stock_video_candidates(
                    query=fallback_q,
                    redis_client=self._get_cache_client(),
                    per_page=15,
                    providers=DEFAULT_PROVIDER_ORDER,
                    allow_query_fallback=True,
                    exclude_keys=exclude_keys,
                )
                return fallback_q, candidates
        return query, candidates

    def fetch_visual(self, query, is_hook=False):
        # 1. Check Local Asset Pool (Fastest, 0 API calls)
        local_url = self._pick_local_visual()
        if local_url:
            return local_url

        # 2. Check Redis cache & API providers: Coverr -> Pixabay -> Pexels (temp fallback)
        _, candidates = self.fetch_visual_candidates(query, is_hook=is_hook)
        chosen = pick_next_candidate(candidates, self.recent_visuals, self._visuals_lock)
        return chosen["url"] if chosen else None

    def get_hook_query(self):
        return "cinematic atmosphere"

    def get_visual_query(self, segment_text):
        text = " ".join(str(segment_text or "").split())
        return text or "cinematic atmosphere"
    def _normalize_narration_audio(self, input_wav, output_wav, tmp_dir, ffmpeg_bin):
        """Two-pass FFmpeg loudnorm targeting -16 LUFS / -1.0 dBTP at 44.1 kHz stereo.

        Returns True when `output_wav` was created cleanly; False on any safe
        skip/error/timeout so callers fall back to raw narration without failing.
        """
        import math
        import re

        in_path = os.path.join(tmp_dir, os.path.basename(input_wav)) if not os.path.isabs(input_wav) else input_wav
        out_path = os.path.join(tmp_dir, os.path.basename(output_wav)) if not os.path.isabs(output_wav) else output_wav
        if not os.path.exists(in_path) or os.path.getsize(in_path) == 0:
            return False

        self._raise_if_cancelled("audio_loudnorm_measure")
        measure_filter = (
            f"loudnorm=I={NARRATION_TARGET_LUFS}:TP={NARRATION_MAX_TRUE_PEAK_DB}"
            f":LRA={NARRATION_TARGET_LRA}:print_format=json"
        )
        try:
            m_res = subprocess.run(
                [
                    ffmpeg_bin, '-hide_banner', '-y',
                    '-i', os.path.basename(in_path),
                    '-af', measure_filter,
                    '-f', 'null', '-',
                ],
                cwd=tmp_dir,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=AUDIO_LOUDNORM_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            print(f"⚠️  Narration loudnorm measure timed out after {AUDIO_LOUDNORM_TIMEOUT_SECONDS}s; using raw audio.")
            return False
        except Exception as err:
            print(f"⚠️  Narration loudnorm measure error ({err}); using raw audio.")
            return False

        if m_res.returncode != 0:
            print("⚠️  Narration loudnorm measure failed; using raw audio.")
            return False

        stderr_text = m_res.stderr.decode('utf-8', errors='ignore')
        match = re.search(r'\{[^{}]*"input_i"[^{}]*\}', stderr_text, re.DOTALL)
        if not match:
            print("⚠️  Narration loudnorm JSON not found; using raw audio.")
            return False

        try:
            stats = json.loads(match.group(0))
            input_i = float(stats["input_i"])
            input_tp = float(stats["input_tp"])
            input_lra = float(stats["input_lra"])
            input_thresh = float(stats["input_thresh"])
            target_offset = float(stats["target_offset"])
        except (ValueError, KeyError, TypeError):
            print("⚠️  Narration loudnorm stats invalid; using raw audio.")
            return False

        vals = (input_i, input_tp, input_lra, input_thresh, target_offset)
        if not all(math.isfinite(v) for v in vals):
            print("⚠️  Narration loudnorm stats non-finite (silence?); using raw audio.")
            return False

        # Guard against boosting near-silent noise floors or distorting invalid levels
        if input_i < -50.0 or input_i > 0.0:
            print(f"⚠️  Narration loudness {input_i:.1f} LUFS out of safe range [-50, 0]; skipping normalization.")
            return False

        self._raise_if_cancelled("audio_loudnorm_apply")
        apply_filter = (
            f"loudnorm=I={NARRATION_TARGET_LUFS}:TP={NARRATION_MAX_TRUE_PEAK_DB}"
            f":LRA={NARRATION_TARGET_LRA}"
            f":measured_I={input_i:.2f}:measured_TP={input_tp:.2f}"
            f":measured_LRA={input_lra:.2f}:measured_thresh={input_thresh:.2f}"
            f":offset={target_offset:.2f}:linear=true:print_format=summary"
        )
        try:
            a_res = subprocess.run(
                [
                    ffmpeg_bin, '-hide_banner', '-y',
                    '-i', os.path.basename(in_path),
                    '-af', apply_filter,
                    '-ar', '44100', '-ac', '2', '-c:a', 'pcm_s16le',
                    os.path.basename(out_path),
                ],
                cwd=tmp_dir,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=AUDIO_LOUDNORM_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            print(f"⚠️  Narration loudnorm apply timed out after {AUDIO_LOUDNORM_TIMEOUT_SECONDS}s; using raw audio.")
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass
            return False
        except Exception as err:
            print(f"⚠️  Narration loudnorm apply error ({err}); using raw audio.")
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass
            return False

        if a_res.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
            print("⚠️  Narration loudnorm apply failed; using raw audio.")
            if os.path.exists(out_path):
                try:
                    os.remove(out_path)
                except OSError:
                    pass
            return False

        print(f"🔊 Narration normalized: {input_i:.1f} LUFS (TP {input_tp:.1f} dBTP) -> target {NARRATION_TARGET_LUFS:.1f} LUFS (max TP {NARRATION_MAX_TRUE_PEAK_DB:.1f} dBTP)")
        return True

    def assemble_video(self, segments, output_path, video_id, tmp_dir):
        import wave
        import struct
        from concurrent.futures import ThreadPoolExecutor, as_completed

        # Resolve to absolute path so all file operations are CWD-independent
        tmp_dir = os.path.abspath(tmp_dir)
        output_path = os.path.abspath(output_path)
        os.makedirs(tmp_dir, exist_ok=True)

        with self._visuals_lock:
            self.recent_visuals.clear()
        # Per-video unbounded set of stable asset IDs + canonical URLs (never shared across jobs/users)
        used_asset_keys = set()
        segment_durations = []
        prefix = os.path.join(tmp_dir, f"v_t_{video_id}_{random.randint(0, 1000000)}")
        total_steps = len(segments)
        self._raise_if_cancelled("assemble_start")

        print("🎬 Starting parallel asset generation...")

        # 1. Start TTS AND Visual Fetching Concurrently
        audio_paths = [f"{prefix}_a_{i}.wav" for i in range(total_steps)]

        t_start_parallel = time.time()

        def gen_voice_worker(i):
            success = self.generate_voice(segments[i]["text"], audio_paths[i])
            return i, success

        # Prepare visual requests (1 visual per segment for maximum parallelism)
        visual_requests = []
        for i, s in enumerate(segments):
            visual_requests.append({
                "segment_idx": i,
                "sub_idx": 0,
                "keyword": self.get_visual_query(s.get("keyword") or s.get("text")),
                "raw_text": s.get("text", ""),
                "is_hook": (i == 0),
                "is_outro": (i == total_steps - 1 and total_steps > 1),
            })

        def fetch_and_download_visual(req, idx):
            path = f"{prefix}_v_{idx}.mp4"
            # 1. Local asset pool first
            local_url = self._pick_local_visual()
            if local_url and local_url.startswith("local://"):
                try:
                    local_path = local_url.replace("local://", "")
                    local_key = f"id:local:{os.path.basename(local_path).lower()}"
                    with self._visuals_lock:
                        used_asset_keys.add(local_key)
                    shutil.copy2(local_path, path)
                    req["url"] = local_url
                    req["file_path"] = path
                    return idx, True
                except Exception as copy_err:
                    print(f"⚠️ [Visual] Failed to copy local asset {local_url}: {copy_err}")

            # 2. Fetch candidates across Coverr -> Pixabay -> Pexels with validation & fallback retry
            with self._visuals_lock:
                exclude_snapshot = set(used_asset_keys)
            qualified_query, candidates = self.fetch_visual_candidates(
                req["keyword"],
                is_hook=req["is_hook"],
                is_outro=req.get("is_outro", False),
                exclude_keys=exclude_snapshot,
                final_text=req.get("raw_text", ""),
            )
            attempted = set()
            max_download_attempts = 5
            max_quality_evaluations = 3
            attempts = 0
            quality_evals = 0
            best_path = f"{path}.best"
            best_meta = None
            best_score = -1.0
            try:
                while attempts < max_download_attempts:
                    cand = pick_next_candidate(
                        candidates,
                        self.recent_visuals,
                        self._visuals_lock,
                        attempted_ids=attempted,
                        used_keys=used_asset_keys,
                    )
                    if not cand:
                        break
                    attempts += 1
                    url = cand["url"]
                    provider = cand.get("provider", "unknown")
                    cid = cand.get("id", "unknown")
                    try:
                        ok, reason = download_video_file(
                            url,
                            path,
                            timeout=120,
                            cancel_check=lambda: self._raise_if_cancelled("fetch_visual"),
                        )
                        if not ok:
                            print(f"⚠️ [Visual] Rejected {cid} ({reason}). Trying next candidate...")
                            continue

                        quality = analyze_clip_quality(path)
                        if not quality.readable:
                            print(f"⚠️ [Visual] Rejected unreadable {cid} ({quality.reason}). Trying next candidate...")
                            continue

                        quality_evals += 1
                        if not quality.analysis_ok or quality.is_good:
                            req["url"] = url
                            req["provider"] = provider
                            req["visual_id"] = cid
                            req["file_path"] = path
                            return idx, True

                        # Keep the strongest valid clip so intentional static footage never fails a render
                        if quality.score > best_score:
                            shutil.copy2(path, best_path)
                            best_score = quality.score
                            best_meta = (url, provider, cid, quality.reason)

                        if quality_evals >= max_quality_evaluations:
                            break
                        print(f"ℹ️ [Visual] Weak clip {cid} ({quality.reason}, score={quality.score}). Checking alternative...")
                    except JobCancelledError:
                        raise
                    except Exception as dl_err:
                        print(f"⚠️ [Visual] Download failed for {cid}: {dl_err}")
                        status = getattr(getattr(dl_err, "response", None), "status_code", None)
                        if provider == "coverr" and status in (401, 403):
                            invalidate_cached_provider(self._get_cache_client(), "coverr", qualified_query)

                if best_meta and os.path.isfile(best_path):
                    url, provider, cid, q_reason = best_meta
                    shutil.move(best_path, path)
                    print(f"ℹ️ [Visual] Using best available clip {cid} ({q_reason}, score={best_score:.1f}).")
                    req["url"] = url
                    req["provider"] = provider
                    req["visual_id"] = cid
                    req["file_path"] = path
                    return idx, True
            finally:
                if os.path.exists(best_path):
                    try:
                        os.remove(best_path)
                    except OSError:
                        pass

            req["url"] = None
            req["file_path"] = None
            return idx, False

        tts_results = {}
        with ThreadPoolExecutor(max_workers=4) as executor:
            tts_futures = {executor.submit(gen_voice_worker, i): i for i in range(total_steps)}
            vis_futures = [executor.submit(fetch_and_download_visual, req, idx) for idx, req in enumerate(visual_requests)]
            for fut in as_completed(list(tts_futures.keys()) + vis_futures):
                result = fut.result()
                if fut in tts_futures:
                    seg_idx, ok = result
                    tts_results[seg_idx] = bool(ok)

        t_parallel_elapsed = time.time() - t_start_parallel
        # Store same time for both since they ran together
        self._timing_tts = t_parallel_elapsed
        self._timing_assets = t_parallel_elapsed

        # 2. Measure Audio Durations
        def get_wav_duration(path):
            try:
                with wave.open(path, 'rb') as f:
                    frames = f.getnframes()
                    rate = f.getframerate()
                    return frames / float(rate)
            except Exception:
                return 0.0

        raw_durations = [get_wav_duration(p) for p in audio_paths]
        failed_tts = [
            i for i in range(total_steps)
            if not tts_results.get(i)
            or not os.path.exists(audio_paths[i])
            or os.path.getsize(audio_paths[i]) == 0
            or raw_durations[i] <= 0.0
        ]
        if failed_tts:
            print(f"❌ TTS failed or produced zero-duration audio for segment index(es): {failed_tts}. Aborting render.")
            return False, []
        pause_dur = self.strategy['pacing']['pause']

        # Assign durations back to visual requests for preprocessing
        for req in visual_requests:
            req["duration"] = raw_durations[req["segment_idx"]] + pause_dur

        # 3. Create Silent Wav for padding
        silence_path = f"{prefix}_silence.wav"

        def generate_silence_wav(duration, filepath):
            num_samples = int(duration * 44100)
            # Use explicit open/close to avoid Python 3.13 Wave_write.__del__ AttributeError
            w = None
            try:
                w = wave.open(filepath, 'wb')
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(44100)
                w.writeframes(struct.pack('<h', 0) * num_samples * 2)
                w.close()
                return True
            except Exception as e:
                print(f"⚠️  Silence WAV generation failed: {e}")
                try:
                    if w is not None:
                        w.close()
                except Exception:
                    pass
                return False

        generate_silence_wav(pause_dur, silence_path)

        # 7. Concatenate Segment Audios with silence into a single master TTS WAV
        print("🎵 Compiling master audio track...")
        t_start_render = time.time()
        concat_audio_txt = f"{prefix}_concat_audio.txt"
        with open(concat_audio_txt, "w", encoding="utf-8") as f:
            for i in range(total_steps):
                f.write(f"file '{os.path.basename(audio_paths[i])}'\n")
                if os.path.exists(silence_path):
                    f.write(f"file '{os.path.basename(silence_path)}'\n")
        self._raise_if_cancelled("audio_concat")

        master_tts_wav = f"{prefix}_master_tts.wav"
        FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
        try:
            concat_res = subprocess.run([
                FFMPEG_BIN, '-y', '-f', 'concat', '-safe', '0',
                '-i', os.path.basename(concat_audio_txt), '-c', 'copy',
                os.path.basename(master_tts_wav)
            ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=AUDIO_CONCAT_TIMEOUT_SECONDS)
            if concat_res.returncode != 0:
                print("❌ FFMPEG AUDIO CONCAT ERROR:")
                print(concat_res.stderr.decode('utf-8', errors='ignore'))
        except subprocess.TimeoutExpired:
            print(f"❌ FFMPEG AUDIO CONCAT TIMEOUT after {AUDIO_CONCAT_TIMEOUT_SECONDS}s")
            if os.path.exists(master_tts_wav):
                try:
                    os.remove(master_tts_wav)
                except OSError:
                    pass
            return False, []

        self._raise_if_cancelled("post_audio_concat")

        # Mix background music
        master_mixed_wav = f"{prefix}_master_mixed.wav"
        current_dir = os.path.dirname(os.path.abspath(__file__))
        full_bg_path = os.path.join(os.path.dirname(current_dir), self.style["music"])
        if not os.path.exists(full_bg_path):
            full_bg_path = os.path.join(current_dir, self.style["music"])

        tts_wav_ok = os.path.exists(master_tts_wav) and os.path.getsize(master_tts_wav) > 0
        # Normalize ONLY narration track before BG mixing to preserve intended music balance
        narration_wav = master_tts_wav
        if tts_wav_ok:
            master_tts_norm_wav = f"{prefix}_master_tts_norm.wav"
            if self._normalize_narration_audio(master_tts_wav, master_tts_norm_wav, tmp_dir, FFMPEG_BIN):
                narration_wav = master_tts_norm_wav

        self._raise_if_cancelled("post_audio_loudnorm")

        if tts_wav_ok and os.path.exists(full_bg_path):
            try:
                mix_res = subprocess.run([
                    FFMPEG_BIN, '-y', '-i', os.path.basename(narration_wav),
                    '-stream_loop', '-1', '-i', full_bg_path,
                    '-filter_complex', '[1:a]volume=0.08[bg];[0:a][bg]amix=inputs=2:duration=first[a]',
                    '-map', '[a]', os.path.basename(master_mixed_wav)
                ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=AUDIO_MIX_TIMEOUT_SECONDS)
                if mix_res.returncode != 0:
                    print("⚠️  BG music mixing failed, using TTS-only audio.")
                    print(mix_res.stderr.decode('utf-8', errors='ignore'))
                    shutil.copy(narration_wav, master_mixed_wav)
            except subprocess.TimeoutExpired:
                print(f"⚠️  BG music mixing timed out after {AUDIO_MIX_TIMEOUT_SECONDS}s, using TTS-only audio.")
                if os.path.exists(master_mixed_wav):
                    try:
                        os.remove(master_mixed_wav)
                    except OSError:
                        pass
                shutil.copy(narration_wav, master_mixed_wav)
        elif tts_wav_ok:
            shutil.copy(narration_wav, master_mixed_wav)
        else:
            print("⚠️  master_tts_wav missing or empty — audio concat likely failed.")

        if not os.path.exists(master_mixed_wav) or os.path.getsize(master_mixed_wav) == 0:
            print("❌ master_mixed_wav not created. Aborting render.")
            return False, []

        self._raise_if_cancelled("post_audio_mix")

        # 8. Preprocess each visual clip in parallel (Crop & Resize to 720x1280 at 24fps)
        print("⚡ Preprocessing visual clips at 720p safe-zone...")
        prepped_clips = [f"{prefix}_prep_{idx}.mp4" for idx in range(len(visual_requests))]

        def preprocess_clip_worker(idx):
            self._raise_if_cancelled("preprocess_clip")
            req = visual_requests[idx]
            out_clip = prepped_clips[idx]
            out_clip_path = os.path.join(tmp_dir, os.path.basename(out_clip))
            in_file = req["file_path"]
            dur = req["duration"]

            FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
            if in_file and os.path.exists(in_file):
                try:
                    res = subprocess.run([
                        FFMPEG_BIN, '-y', '-stream_loop', '-1', '-i', os.path.basename(in_file),
                        '-t', f"{dur:.3f}",
                        '-vf', "scale='iw*max(720/iw,1280/ih)':'ih*max(720/iw,1280/ih)',crop=720:1280:(in_w-720)/2:(in_h-1280)/2,fps=24,setsar=1",
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-crf', '28', '-pix_fmt', 'yuv420p', '-an',
                        os.path.basename(out_clip)
                    ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=CLIP_PREPROCESS_TIMEOUT_SECONDS)

                    if res.returncode != 0 or not os.path.exists(out_clip_path):
                        print("⚠️ FFMPEG PREPROCESS ERROR (Real Clip):")
                        print(res.stderr.decode('utf-8', errors='ignore'))
                        in_file = None
                except subprocess.TimeoutExpired:
                    print(f"⚠️ FFMPEG PREPROCESS TIMEOUT after {CLIP_PREPROCESS_TIMEOUT_SECONDS}s (Real Clip {idx})")
                    if os.path.exists(out_clip_path):
                        try:
                            os.remove(out_clip_path)
                        except OSError:
                            pass
                    self._raise_if_cancelled("preprocess_clip_timeout")
                    in_file = None

            if not in_file or not os.path.exists(in_file):
                try:
                    fb_res = subprocess.run([
                        FFMPEG_BIN, '-y', '-f', 'lavfi', '-i', f'color=c=black:s=720x1280:d={dur:.3f}',
                        '-vf', 'fps=24,setsar=1',
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-crf', '28', '-pix_fmt', 'yuv420p', '-an',
                        os.path.basename(out_clip)
                    ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=FALLBACK_CLIP_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    print(f"❌ FFMPEG PREPROCESS TIMEOUT after {FALLBACK_CLIP_TIMEOUT_SECONDS}s (Fallback Clip {idx})")
                    if os.path.exists(out_clip_path):
                        try:
                            os.remove(out_clip_path)
                        except OSError:
                            pass
                    raise Exception("Fallback clip generation timed out")

                if fb_res.returncode != 0:
                    print("❌ FFMPEG PREPROCESS ERROR (Fallback Clip):")
                    print(fb_res.stderr.decode('utf-8', errors='ignore'))
                    raise Exception("Fallback clip generation failed")

        with ThreadPoolExecutor(max_workers=1) as executor:
            prep_futures = [executor.submit(preprocess_clip_worker, idx) for idx in range(len(visual_requests))]
            for fut in as_completed(prep_futures):
                fut.result()

        self._raise_if_cancelled("post_preprocess")

        # 9. Write video concat list & Validate
        concat_video_txt = f"{prefix}_concat_video.txt"
        with open(concat_video_txt, "w", encoding="utf-8") as f:
            for clip in prepped_clips:
                clip_path = os.path.join(tmp_dir, os.path.basename(clip))
                if not os.path.exists(clip_path) or os.path.getsize(clip_path) == 0:
                    raise Exception(f"❌ Invalid or missing clip detected before concat: {clip}")
                f.write(f"file '{os.path.basename(clip)}'\n")

        # 10. Write clean word wrapped subtitles ASS file
        subs_ass = f"{prefix}_subs.ass"
        current_time = 0.0

        def cs_to_ass_time(total_cs):
            total_cs = max(0, int(total_cs))
            h, rem = divmod(total_cs, 360000)
            m, rem = divmod(rem, 6000)
            s, cs = divmod(rem, 100)
            return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

        def escape_ass_text(text):
            return text.replace("{", "(").replace("}", ")")

        def allocate_chunk_centiseconds(chunks_list, total_cs):
            """Distribute total_cs across chunks (>= 1 cs each, exact sum == total_cs)."""
            n = len(chunks_list)
            base = [1] * n
            remaining = total_cs - n
            if remaining <= 0:
                return base
            weights = [len(c) for c in chunks_list]
            weight_sum = sum(weights) or n
            raw_shares = [(remaining * w) / weight_sum for w in weights]
            extras = [int(share) for share in raw_shares]
            leftover = remaining - sum(extras)
            if leftover > 0:
                order = sorted(range(n), key=lambda idx: raw_shares[idx] - extras[idx], reverse=True)
                for idx in order[:leftover]:
                    extras[idx] += 1
            return [base[idx] + extras[idx] for idx in range(n)]

        niche_colors = {
            "money": "00FFFF",
            "healthy_foods": "64FF64",
            "creepy_story_telling": "3232FF"
        }
        color_hex = niche_colors.get(self.niche, "FFFFFF")

        with open(subs_ass, "w", encoding="utf-8") as f:
            f.write("[Script Info]\n")
            f.write("ScriptType: v4.00+\n")
            f.write("PlayResX: 720\n")
            f.write("PlayResY: 1280\n\n")

            f.write("[V4+ Styles]\n")
            f.write("Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n")
            f.write(f"Style: Default,Arial Black,46,&H00{color_hex},&H00000000,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,4.5,1,2,30,30,420,1\n")
            if self.watermark:
                # Alignment=5 (center anchor) with clean opacity for legible, non-intrusive branding
                f.write("Style: Watermark,Arial,24,&HB8FFFFFF,&H00000000,&HC0000000,&H00000000,1,0,0,0,100,100,1,0,1,1.2,0.5,5,0,0,0,1\n")
            f.write("\n")

            f.write("[Events]\n")
            f.write("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")

            for i, s in enumerate(segments):
                dur = raw_durations[i]

                # Split this segment's text into small chunks of 3 words (dynamic/modern look)
                words = s["text"].upper().split()
                chunks = [
                    " ".join(words[idx:idx + 3])
                    for idx in range(0, len(words), 3)
                ]

                segment_start = current_time
                seg_start_cs = int(round(segment_start * 100))
                seg_end_cs = int(round((segment_start + dur) * 100))
                seg_dur_cs = max(0, seg_end_cs - seg_start_cs)

                if chunks:
                    if seg_dur_cs >= len(chunks):
                        durations_cs = allocate_chunk_centiseconds(chunks, seg_dur_cs)
                        cursor_cs = seg_start_cs
                        for chunk, dur_cs in zip(chunks, durations_cs):
                            start_cs = cursor_cs
                            end_cs = cursor_cs + dur_cs
                            cursor_cs = end_cs
                            safe_chunk = escape_ass_text(chunk)
                            f.write(
                                f"Dialogue: 0,{cs_to_ass_time(start_cs)},{cs_to_ass_time(end_cs)},"
                                f"Default,,0,0,0,,{safe_chunk}\n"
                            )
                    elif seg_dur_cs >= 1:
                        merged_chunk = escape_ass_text(" ".join(chunks))
                        f.write(
                            f"Dialogue: 0,{cs_to_ass_time(seg_start_cs)},{cs_to_ass_time(seg_end_cs)},"
                            f"Default,,0,0,0,,{merged_chunk}\n"
                        )
                    else:
                        print(
                            f"⚠️ Subtitle segment {i} duration rounds to 0 cs ({dur:.4f}s); "
                            f"skipping to stay within segment boundary."
                        )

                current_time = segment_start + dur + pause_dur
                segment_durations.append(dur + pause_dur)

            if self.watermark:
                # Dedicated safe coordinates on 720x1280 (Alignment=5 center anchor):
                # - Horizontal bounds keep full text well inside [40, 680] (no left/right clipping)
                # - Vertical positions strictly exclude subtitle safe zone y=[680, 960]
                #   (Default subtitles use Alignment=2, MarginV=420 -> bottom edge y=860)
                watermark_positions = (
                    (190, 120), (530, 120),   # upper band
                    (360, 320),               # upper-mid center
                    (190, 530), (530, 530),   # above subtitle exclusion zone
                    (360, 1045),              # below subtitle exclusion zone, above bottom edge
                )
                for x, y in watermark_positions:
                    f.write(f"Dialogue: 0,0:00:00.00,1:00:00.00,Watermark,,0,0,0,,{{\\pos({x},{y})}}FREE TRIAL\n")

        # 11. Compile Final Video (Concatenate videos + Overlay mixed audio + Burn ASS Subtitles)
        print("🎬 Rendering Final Video via FFMPEG (LightSpeed)...")
        self._raise_if_cancelled("pre_render")

        vf_filter = f"subtitles={os.path.basename(subs_ass)}"
        if self.watermark:
            print("🔖 Applying FREE TRIAL watermark overlay (via ASS subtitles)...")

        FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
        abs_output_path = os.path.abspath(output_path)
        try:
            res = subprocess.run([
                FFMPEG_BIN, '-y', '-f', 'concat', '-safe', '0',
                '-i', os.path.basename(concat_video_txt),
                '-i', os.path.basename(master_mixed_wav),
                '-vf', vf_filter,
                '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-crf', '28',
                '-c:a', 'aac', '-b:a', '128k', '-ar', '44100', '-ac', '2', '-shortest',
                abs_output_path
            ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=FINAL_RENDER_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            print(f"❌ FFMPEG FINAL RENDER TIMEOUT after {FINAL_RENDER_TIMEOUT_SECONDS}s")
            if os.path.exists(abs_output_path):
                try:
                    os.remove(abs_output_path)
                except OSError:
                    pass
            return False, []

        if res.returncode != 0:
            print("❌ FFMPEG CONCAT ERROR:")
            print(res.stderr.decode('utf-8', errors='ignore'))
            return False, []

        self._raise_if_cancelled("post_render")

        print("✅ LightSpeed Rendering Complete!")

        import gc
        gc.collect()

        self._timing_render = time.time() - t_start_render
        return True, segment_durations

    def translate_segments(self, segments, target_lang):
        texts = [s["text"] for s in segments]
        prompt = f"Translate to {target_lang}: {json.dumps(texts)}. Return JSON: {{\"translations\": []}}"
        res = call_groq(prompt)
        try:
            trans = json.loads(res)["translations"]
            return [{"text": trans[i], "keyword": segments[i]["keyword"]} for i in range(len(segments))]
        except: return segments

    def add_extra_audio_tracks(self, output_dir, segments, extra_languages, tmp_dir, target_durations):
        for lang in extra_languages:
            translated = self.translate_segments(segments, lang)
            lang_clips = []
            for i, s in enumerate(translated):
                p = os.path.join(tmp_dir, f"tr_{lang}_{i}.wav")
                if self.generate_voice(s["text"], p, lang):
                    c = AudioFileClip(p).with_duration(target_durations[i])
                    lang_clips.append(c)
            if lang_clips:
                from moviepy import concatenate_audioclips
                full = concatenate_audioclips(lang_clips)
                full.write_audiofile(os.path.join(output_dir, f"Audio_{self.lang_names.get(lang, lang)}.mp3"), logger=None)
                full.close()
                for c in lang_clips:
                    c.close()
                del full
                del lang_clips

    def process_single_video(self, idx, topic, data, count, job_id, niche_dir, tmp_dir, user_id=None):
        print(f"[{self.niche}] Video {idx}/{count} ({int(((idx-1)/count)*100)}%): {topic}")
        full_script = " ".join(s['text'] for s in data['segments'])
        content_hash = hashlib.md5(full_script.encode()).hexdigest()

        title = data.get("title", topic)[:85]
        raw_desc = data.get("description", f"a {self.niche} story about {topic}")
        # Add niche-specific hashtags
        description = raw_desc.lower() + " " + self.get_hashtags()
        self.title = title
        self.description = description

        self._raise_if_cancelled("pre_insert")

        # 1. ATOMIC INSERT BEFORE VIDEO ASSEMBLY — guarantees uniqueness via DB constraint
        if self._video_recorder is not None:
            video_row = {
                "niche": self.niche,
                "topic": topic,
                "script": full_script,
                "title": title,
                "description": description,
                "content_hash": content_hash,
                "normalized_topic": topic.lower().strip(),
                "user_id": user_id,
                "job_id": job_id,
            }
            rec_status = self._video_recorder(video_row)
            if rec_status == "duplicate":
                print(f"⚠️ Duplicate script detected for: {topic}. Triggering regeneration.")
                return "duplicate"
        elif supabase is not None:
            try:
                video_row = {
                    "niche": self.niche,
                    "topic": topic,
                    "script": full_script,
                    "title": title,
                    "description": description,
                    "content_hash": content_hash,
                    "normalized_topic": topic.lower().strip(),
                }
                if user_id:
                    video_row["user_id"] = user_id
                if job_id:
                    video_row["job_id"] = job_id
                supabase.table("videos").insert(video_row).execute()
            except Exception as e:
                err_str = str(e)
                if "duplicate key value" in err_str or "already exists" in err_str or "23505" in err_str:
                    print(f"⚠️ Duplicate script database violation found for: {topic}. Triggering regeneration.")
                    return "duplicate"
                if "job_id" in err_str and "column" in err_str:
                    video_row.pop("job_id", None)
                    try:
                        supabase.table("videos").insert(video_row).execute()
                    except Exception as retry_err:
                        print(f"⚠️ Failed to insert video row without job_id: {retry_err}")
                    else:
                        _log_event("video_insert_fallback", job_id=job_id, reason="missing_job_id_column")
                else:
                    print(f"⚠️ Non-duplicate database warning: {e}")

        self._raise_if_cancelled("post_insert", content_hash=content_hash)

        vdir = niche_dir; os.makedirs(vdir, exist_ok=True)
        v_tmp = os.path.abspath(os.path.join(tmp_dir, f"v_tmp_{idx}")); os.makedirs(v_tmp, exist_ok=True)
        video_p = os.path.join(vdir, f"video_{idx}.mp4")

        # Notify progress: Assets assembly
        if job_id:
            self._report_progress(50, "Assembling audio, subtitles, and visual clips")

        self._raise_if_cancelled("pre_assemble", content_hash=content_hash)
        success, durations = self.assemble_video(data["segments"], video_p, idx, v_tmp)
        if success:
            self._raise_if_cancelled("post_assemble", content_hash=content_hash)
            if job_id:
                self._report_progress(90, "Finalizing video output")
            if self.extra_languages: self.add_extra_audio_tracks(vdir, data["segments"], self.extra_languages, v_tmp, durations)

            # Save metadata file
            with open(os.path.join(vdir, f"metadata_{idx}.txt"), "w", encoding="utf-8") as f:
                f.write(f"Title: {title}\n\n")
                f.write(f"Description:\n{description}\n")
            return "success"
        else:
            if self._video_unreserver is not None:
                try:
                    self._video_unreserver(content_hash)
                except Exception as clean_err:
                    print(f"⚠️ Failed to clean up reserved duplicate record: {clean_err}")
            elif supabase is not None:
                try:
                    supabase.table("videos").delete().eq("content_hash", content_hash).execute()
                except Exception as clean_err:
                    print(f"⚠️ Failed to clean up reserved duplicate record: {clean_err}")
        return "failed"

    def run_single_video(self, topic, job_id=None, user_id=None):
        if job_id:
            self.job_id = job_id
        if job_id:
            self._report_progress(5, "Starting script generation")

        self._raise_if_cancelled("start")

        niche_map = {
            "money": "money",
            "creepy_story_telling": "creepy",
            "healthy_foods": "health"
        }
        niche_prefix = niche_map.get(self.niche, self.niche)
        from backend.storage import ensure_contained_path, validate_safe_segment

        safe_niche_prefix = validate_safe_segment(niche_prefix)
        safe_job_id = validate_safe_segment(str(job_id))
        timestamp = datetime.now().strftime("%d-%m_%H-%M-%S")
        niche_dir = str(ensure_contained_path(self.output_base, f"{safe_niche_prefix}_{timestamp}"))
        tmp_dir = str(ensure_contained_path(self.output_base, f"tmp_{safe_job_id}"))
        os.makedirs(niche_dir, exist_ok=True); os.makedirs(tmp_dir, exist_ok=True)

        t_start_script = time.time()
        all_data = self.generate_bulk_packages([topic])
        t_script = time.time() - t_start_script
        self._timing_script = t_script

        self._raise_if_cancelled("post_script")

        if not all_data:
            print("❌ Failed to generate script package.")
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise Exception("Failed to generate script package")

        if job_id:
            self._report_progress(25, "Script generated")

        data = all_data[0]
        actual_topic = data.get("topic", topic)
        retries = 0
        success = False
        while retries < 3:
            self._raise_if_cancelled("pre_process")
            res = self.process_single_video(
                1, actual_topic, data, 1, job_id, niche_dir, tmp_dir, user_id=user_id
            )
            if res == "success":
                success = True
                break
            elif res == "duplicate":
                print(f"🔄 Retrying with new content for topic: {actual_topic}")
                self._raise_if_cancelled("retry_llm")
                new_pkg = self.generate_bulk_packages([actual_topic])
                if new_pkg:
                    data = new_pkg[0]
                retries += 1
            else:
                break

        if success:
            url = niche_dir
            t_upload = 0.0
            if job_id and self._skip_legacy_upload:
                mp4_files = sorted(glob.glob(os.path.join(niche_dir, "*.mp4")))
                if not mp4_files:
                    shutil.rmtree(tmp_dir, ignore_errors=True)
                    raise Exception(f"No MP4 output found in {niche_dir}.")
                url = mp4_files[0]
            elif job_id:
                t_start_upload = time.time()
                mp4_files = sorted(glob.glob(os.path.join(niche_dir, "*.mp4")))
                if not mp4_files:
                    err_msg = f"No MP4 output found in {niche_dir}."
                    print(f"❌ [Storage] {err_msg}")
                    _log_event("storage_mp4_missing", job_id=job_id, error=err_msg)
                    if supabase is not None:
                        try:
                            supabase.table("jobs").update({"status": "failed", "error": err_msg, "progress": 0}).eq("id", job_id).eq("status", "processing").execute()
                        except Exception as update_err:
                            print(f"⚠️ [Storage] Failed to persist MP4 missing error: {update_err}")
                    if redis_client is not None and not self._is_cancelled():
                        try:
                            redis_client.hset(f"job:{job_id}", mapping={"status": "error", "error": err_msg})
                        except Exception:
                            pass
                    raise Exception(err_msg)

                if len(mp4_files) > 1:
                    print(f"⚠️ [Storage] Multiple MP4 files found. Using first: {mp4_files[0]}")
                mp4_path = mp4_files[0]
                mp4_filename = os.path.basename(mp4_path)
                print(f"🎥 [Storage] Selected MP4 for upload: {mp4_filename} (job_id={job_id})")
                self._raise_if_cancelled("pre_upload")
                try:
                    s3_key = upload_to_s3(mp4_path, self.niche, mp4_filename, content_type="video/mp4")
                    url = s3_key
                except Exception as storage_err:
                    print(f"⚠️ [Storage] MP4 upload failed: {storage_err}")
                    _log_event("storage_upload_failed", job_id=job_id, error=str(storage_err))
                    if supabase is not None:
                        try:
                            supabase.table("jobs").update({"status": "failed", "error": "Failed to upload MP4 to cloud storage. Check backend credentials.", "progress": 0}).eq("id", job_id).eq("status", "processing").execute()
                        except Exception as update_err:
                            print(f"⚠️ [Storage] Failed to persist MP4 upload error: {update_err}")
                    if redis_client is not None and not self._is_cancelled():
                        try:
                            redis_client.hset(f"job:{job_id}", mapping={"status": "error", "error": "Failed to upload MP4 to cloud storage."})
                        except Exception:
                            pass
                    return
                t_upload = time.time() - t_start_upload
                self._raise_if_cancelled("post_upload")
                if supabase is not None and not self._mark_job_done_if_processing(job_id, s3_key):
                    raise JobCancelledError("Job stopped because it is no longer in processing state")
            print("\n" + "="*50)
            print("⏱️  PIPELINE PERFORMANCE METRICS")
            print(f"Script gen: {getattr(self, '_timing_script', 0.0):.2f} sec")
            print(f"TTS: {getattr(self, '_timing_tts', 0.0):.2f} sec")
            print(f"Asset fetch: {getattr(self, '_timing_assets', 0.0):.2f} sec")
            print(f"FFmpeg render: {getattr(self, '_timing_render', 0.0):.2f} sec")
            if job_id:
                print(f"Upload: {t_upload:.2f} sec")
            print("="*50 + "\n")
        else:
            url = None
            print("❌ Failed to generate video.")
            if job_id and not self._skip_legacy_upload and supabase is not None:
                supabase.table("jobs").update(
                    {"status": "failed", "progress": 0}
                ).eq("id", job_id).eq("status", "processing").execute()

        shutil.rmtree(tmp_dir, ignore_errors=True)

        import gc
        gc.collect()

        if not success:
            raise Exception("Video assembly returned failure")

        return url

    def generate_single_topic(self):
        prompt = f"Generate 1 highly viral, catchy, and specific video topic/title idea for a {self.niche} video. Return ONLY the topic text, no introduction, quotes, or formatting."
        res = call_groq(prompt, json_mode=False)
        if res:
            return res.strip().replace('"', '')
        return f"{self.niche} topic {random.randint(100, 999)}"
