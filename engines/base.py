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
import edge_tts
import subprocess
import imageio_ffmpeg
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from groq import Groq
from dotenv import load_dotenv
from supabase import create_client, Client
from supabase import create_client, Client

load_dotenv()

def parse_env_pool(env_name, fallback_prefix=None):
    val = os.getenv(env_name)
    keys = []
    if val:
        val = val.strip()
        if val.startswith("{") and val.endswith("}"):
            val = val[1:-1]
        keys = [k.strip() for k in val.split(",") if k.strip()]

    if not keys and fallback_prefix:
        keys = [k for k in [os.getenv(f"{fallback_prefix}{i}") for i in range(1, 10)] if k]
    return keys

# Environment Config (Multi-Key Pool)
PEXELS_KEYS = parse_env_pool("PEXELS", fallback_prefix="PEXELS")
SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_SERVICE_ROLE")
S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "veedo-gen-bucket")
AWS_REGION = os.getenv("AWS_REGION", "us-east-1")

# API Pools
GROQ_KEYS = parse_env_pool("GROQ_API", fallback_prefix="GROQ_API")

# Global Redis Cache (optional — disabled when REDIS_URL is not set)
import redis
from redis_manager import get_redis_client
redis_client = get_redis_client()

groq_clients = [Groq(api_key=key) for key in GROQ_KEYS]
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)


def _log_event(event: str, **fields):
    payload = {"event": event, "ts": datetime.utcnow().isoformat(), **fields}
    try:
        print(json.dumps(payload, ensure_ascii=True))
    except Exception:
        print(f"[event] {event} {fields}")

def upload_to_s3(local_path, niche, filename, content_type="application/zip"):
    s3_key = f"exports/{niche}/{filename}"
    file_size = os.path.getsize(local_path) if os.path.exists(local_path) else 0
    print(f"📤 [S3] Uploading {filename} ({file_size} bytes) to {s3_key}")
    from botocore.config import Config
    s3_client = boto3.client(
        "s3",
        region_name=AWS_REGION,
        endpoint_url=f"https://s3.{AWS_REGION}.amazonaws.com" if AWS_REGION != "us-east-1" else None,
        config=Config(signature_version="s3v4")
    )
    try:
        s3_client.upload_file(
            local_path,
            S3_BUCKET_NAME,
            s3_key,
            ExtraArgs={"ContentType": content_type},
        )
    except (BotoCoreError, ClientError) as err:
        raise Exception(f"S3 upload failed: {err}")
    
    print(f"✅ [S3] Upload complete: s3://{S3_BUCKET_NAME}/{s3_key}")
    # Return the S3 key so the API layer can issue fresh presigned URLs on demand.
    return s3_key

def call_groq(prompt, json_mode=True, system_message=None):
    """Primary Generator: Groq (Llama 3.3 70B) for 2s generation."""
    messages = []
    if system_message:
        messages.append({"role": "system", "content": system_message})
    messages.append({"role": "user", "content": prompt})
    for i, client in enumerate(groq_clients):
        try:
            resp = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                messages=messages,
                response_format={"type": "json_object"} if json_mode else None
            )
            return resp.choices[0].message.content
        except Exception as e:
            print(f"Groq Key {i+1} failed: {e}")
            continue
    return None

class JobCancelledError(Exception):
    pass

class BaseShortsEngine:
    def __init__(self, niche, language="en", extra_languages=[], instructions=None, script_language="English", watermark=False, job_id=None):
        self.niche = niche
        self.language = language.lower()
        self.extra_languages = [l.lower() for l in extra_languages if l.lower() != self.language]
        if os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
            self.output_base = f"/tmp/output/{self.niche}"
        else:
            self.output_base = f"output/{self.niche}"
        os.makedirs(self.output_base, exist_ok=True)
        self.instructions = instructions or {}
        self.script_language = script_language  # Full language name for LLM prompts (e.g. "Tamil", "Hindi")
        self.watermark = watermark  # If True, overlay FREE TRIAL watermark tiles on the video
        self.job_id = job_id

        # Asset Rotation: Avoid consecutive repeats
        self.recent_visuals = deque(maxlen=15)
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

    def _is_cancelled(self):
        if not self.job_id or not redis_client:
            return False
        try:
            status = redis_client.hget(f"job:{self.job_id}", "status")
            return str(status or "").lower() == "cancelled"
        except Exception:
            return False

    def _raise_if_cancelled(self, stage, content_hash=None):
        if not self._is_cancelled():
            return
        print(f"[Cancel] Job {self.job_id} cancelled during {stage}.")
        if content_hash:
            try:
                supabase.table("videos").delete().eq("content_hash", content_hash).execute()
            except Exception as cleanup_err:
                print(f"[Cancel] Failed to cleanup reserved video row: {cleanup_err}")
        raise JobCancelledError(self._cancel_reason())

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
        text = re.sub(r'\[.*?\]', '', text)
        text = re.sub(r'\/.*?\/', '', text)
        text = re.sub(r'\w+:', '', text)
        text = text.replace("$", " dollars ").replace("GPT", " G P T ")
        return " ".join(text.split())

    def is_duplicate(self, content_hash):
        try:
            res = supabase.table("videos").select("id").eq("content_hash", content_hash).execute()
            if res.data: return True
        except: pass
        return False

    def generate_voice(self, text, output_path, lang=None):
        lang = lang or self.language
        self._raise_if_cancelled("tts_start")
        async def _tts_task():
            clean_text = self.clean_script(text)
            lang_cfg = self.voice_mapping.get(lang, self.voice_mapping["en"])
            v, r, p = lang_cfg.get(self.niche, lang_cfg.get("default", ("en-US-AndrewMultilingualNeural", "0%", "0Hz")))
            communicate = edge_tts.Communicate(clean_text, v, rate=r, pitch=p)
            tmp_mp3 = output_path.replace(".wav", ".mp3")
            with open(tmp_mp3, "wb") as f:
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio": f.write(chunk["data"])
                    self._raise_if_cancelled("tts_stream")
            FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
            audio_res = subprocess.run([FFMPEG_BIN, '-y', '-i', tmp_mp3, '-ar', '44100', '-ac', '2', output_path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
            if audio_res.returncode != 0:
                print("❌ FFMPEG TTS CONVERT ERROR:")
                print(audio_res.stderr.decode('utf-8', errors='ignore'))
            if os.path.exists(tmp_mp3): os.remove(tmp_mp3)
        try:
            asyncio.run(_tts_task())
            return True
        except JobCancelledError:
            raise
        except Exception as e:
            print(f"TTS ERROR: {e}")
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

    def fetch_visual(self, query, is_hook=False):
        if is_hook:
            query = self.get_hook_query()

        query = self.qualify_visual_query(query)
        # 1. Check Local Asset Pool (Fastest, 0 API calls)
        niche_map = {"money": "money", "creepy_story_telling": "creepy", "healthy_foods": "health"}
        niche_prefix = niche_map.get(self.niche, self.niche)
        local_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "assets", niche_prefix))

        if os.path.exists(local_dir):
            videos = [f for f in os.listdir(local_dir) if f.endswith(".mp4")]
            available = [v for v in videos if v not in self.recent_visuals]
            if not available and videos:
                available = videos # reset if we run out

            if available:
                selected = random.choice(available)
                self.recent_visuals.append(selected)
                return f"local://{os.path.join(local_dir, selected)}"

        # 2. Check global Redis cache
        cache_key = f"cache:pexels:{query.replace(' ', '_')}"
        try:
            cached_url = redis_client.get(cache_key)
            if cached_url:
                return cached_url
        except Exception:
            pass

        # 3. Fallback to Pexels API
        url = f"https://api.pexels.com/videos/search?query={query}&per_page=15&orientation=portrait"
        for key in PEXELS_KEYS:
            try:
                r = requests.get(url, headers={"Authorization": key}, timeout=60)
                if r.status_code == 429: continue
                data = r.json()
                videos = data.get("videos", [])
                if videos:
                    # Filter out recently used visuals by Pexels ID to strictly prevent any duplicates in a single video
                    available = [v for v in videos if v["id"] not in self.recent_visuals]
                    target_vid = available[0] if available else videos[0]
                    # Target 720p files (closest to 720px width) to minimize download size and rendering time
                    files = target_vid.get("video_files", [])
                    best_file = min(files, key=lambda x: abs(x.get("width", 0) - 720) if x.get("width") else 9999)
                    link = best_file["link"]
                    self.recent_visuals.append(target_vid["id"])

                    try:
                        redis_client.setex(cache_key, 86400, link)
                    except Exception:
                        pass
                    return link
            except: continue
        return None

    def get_hook_query(self):
        return "cinematic atmosphere"

    def get_visual_query(self, segment_text):
        text = " ".join(str(segment_text or "").split())
        return text or "cinematic atmosphere"
    def assemble_video(self, segments, output_path, video_id, tmp_dir):
        import wave
        import struct
        from concurrent.futures import ThreadPoolExecutor, as_completed

        # Resolve to absolute path so all file operations are CWD-independent
        tmp_dir = os.path.abspath(tmp_dir)
        output_path = os.path.abspath(output_path)
        os.makedirs(tmp_dir, exist_ok=True)

        self.recent_visuals.clear()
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
                "is_hook": (i == 0)
            })

        def fetch_and_download_visual(req, idx):
            # Fetch URL (could be local:// path or https:// URL)
            url = self.fetch_visual(req["keyword"], is_hook=req["is_hook"])
            req["url"] = url
            path = f"{prefix}_v_{idx}.mp4"
            if url:
                try:
                    if url.startswith("local://"):
                        local_path = url.replace("local://", "")
                        import shutil
                        shutil.copy2(local_path, path)
                        req["file_path"] = path
                        return idx, True
                    r = requests.get(url, timeout=120, stream=True)
                    with open(path, 'wb') as f:
                        for chunk in r.iter_content(chunk_size=1024 * 1024):
                            if chunk:
                                f.write(chunk)
                                self._raise_if_cancelled("fetch_visual")
                    req["file_path"] = path
                    return idx, True
                except JobCancelledError:
                    raise
                except Exception:
                    pass
            req["file_path"] = None
            return idx, False

        with ThreadPoolExecutor(max_workers=4) as executor:
            tts_futures = [executor.submit(gen_voice_worker, i) for i in range(total_steps)]
            vis_futures = [executor.submit(fetch_and_download_visual, req, idx) for idx, req in enumerate(visual_requests)]
            for fut in as_completed(tts_futures + vis_futures):
                fut.result()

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
        with open(concat_audio_txt, "w") as f:
            for i in range(total_steps):
                f.write(f"file '{os.path.basename(audio_paths[i])}'\n")
                if os.path.exists(silence_path):
                    f.write(f"file '{os.path.basename(silence_path)}'\n")
        self._raise_if_cancelled("audio_concat")

        master_tts_wav = f"{prefix}_master_tts.wav"
        FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
        concat_res = subprocess.run([
            FFMPEG_BIN, '-y', '-f', 'concat', '-safe', '0',
            '-i', os.path.basename(concat_audio_txt), '-c', 'copy',
            os.path.basename(master_tts_wav)
        ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)

        if concat_res.returncode != 0:
            print("❌ FFMPEG AUDIO CONCAT ERROR:")
            print(concat_res.stderr.decode('utf-8', errors='ignore'))

        # Mix background music
        master_mixed_wav = f"{prefix}_master_mixed.wav"
        current_dir = os.path.dirname(os.path.abspath(__file__))
        full_bg_path = os.path.join(os.path.dirname(current_dir), self.style["music"])
        if not os.path.exists(full_bg_path):
            full_bg_path = os.path.join(current_dir, self.style["music"])

        tts_wav_ok = os.path.exists(master_tts_wav) and os.path.getsize(master_tts_wav) > 0
        if tts_wav_ok and os.path.exists(full_bg_path):
            mix_res = subprocess.run([
                FFMPEG_BIN, '-y', '-i', os.path.basename(master_tts_wav),
                '-stream_loop', '-1', '-i', full_bg_path,
                '-filter_complex', '[1:a]volume=0.08[bg];[0:a][bg]amix=inputs=2:duration=first[a]',
                '-map', '[a]', os.path.basename(master_mixed_wav)
            ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120)
            if mix_res.returncode != 0:
                print("⚠️  BG music mixing failed, using TTS-only audio.")
                print(mix_res.stderr.decode('utf-8', errors='ignore'))
                shutil.copy(master_tts_wav, master_mixed_wav)
        elif tts_wav_ok:
            shutil.copy(master_tts_wav, master_mixed_wav)
        else:
            print("⚠️  master_tts_wav missing or empty — audio concat likely failed.")

        if not os.path.exists(master_mixed_wav) or os.path.getsize(master_mixed_wav) == 0:
            print("❌ master_mixed_wav not created. Aborting render.")
            return False, []

        # 8. Preprocess each visual clip in parallel (Crop & Resize to 720x1280 at 24fps)
        print("⚡ Preprocessing visual clips at 720p safe-zone...")
        prepped_clips = [f"{prefix}_prep_{idx}.mp4" for idx in range(len(visual_requests))]

        def preprocess_clip_worker(idx):
            self._raise_if_cancelled("preprocess_clip")
            req = visual_requests[idx]
            out_clip = prepped_clips[idx]
            in_file = req["file_path"]
            dur = req["duration"]

            FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
            if in_file and os.path.exists(in_file):
                res = subprocess.run([
                    FFMPEG_BIN, '-y', '-stream_loop', '-1', '-i', os.path.basename(in_file),
                    '-t', f"{dur:.3f}",
                    '-vf', "scale='iw*max(720/iw,1280/ih)':'ih*max(720/iw,1280/ih)',crop=720:1280:(in_w-720)/2:(in_h-1280)/2,fps=24,setsar=1",
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-crf', '28', '-pix_fmt', 'yuv420p', '-an',
                    os.path.basename(out_clip)
                ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=240)

                if res.returncode != 0 or not os.path.exists(os.path.join(tmp_dir, os.path.basename(out_clip))):
                    print("⚠️ FFMPEG PREPROCESS ERROR (Real Clip):")
                    print(res.stderr.decode('utf-8', errors='ignore'))
                    in_file = None

            if not in_file or not os.path.exists(in_file):
                fb_res = subprocess.run([
                    FFMPEG_BIN, '-y', '-f', 'lavfi', '-i', f'color=c=black:s=720x1280:d={dur:.3f}',
                    '-vf', 'fps=24,setsar=1',
                    '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-crf', '28', '-pix_fmt', 'yuv420p', '-an',
                    os.path.basename(out_clip)
                ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=60)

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
        with open(concat_video_txt, "w") as f:
            for clip in prepped_clips:
                clip_path = os.path.join(tmp_dir, os.path.basename(clip))
                if not os.path.exists(clip_path) or os.path.getsize(clip_path) == 0:
                    raise Exception(f"❌ Invalid or missing clip detected before concat: {clip}")
                f.write(f"file '{os.path.basename(clip)}'\n")

        # 10. Write clean word wrapped subtitles ASS file
        subs_ass = f"{prefix}_subs.ass"
        current_time = 0.0

        def s_to_ass_time(seconds):
            h = int(seconds // 3600)
            m = int((seconds % 3600) // 60)
            s = seconds % 60
            cs = int((s - int(s)) * 100)
            return f"{h}:{m:02d}:{int(s):02d}.{cs:02d}"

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
                f.write("Style: Watermark,Arial,30,&HB0FFFFFF,&H00000000,&HB0000000,&H00000000,1,0,0,0,100,100,0,0,1,1,1,7,0,0,0,1\n")
            f.write("\n")

            f.write("[Events]\n")
            f.write("Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")

            for i, s in enumerate(segments):
                dur = raw_durations[i]

                # Split this segment's text into small chunks of 3 words (dynamic/modern look)
                words = s["text"].upper().split()
                chunks = []
                chunk_size = 3
                for idx in range(0, len(words), chunk_size):
                    chunks.append(" ".join(words[idx:idx+chunk_size]))

                total_chars = sum(len(c) for c in chunks) or 1
                segment_start = current_time
                for chunk in chunks:
                    chunk_dur = (len(chunk) / total_chars) * dur
                    start_str = s_to_ass_time(current_time)
                    end_str = s_to_ass_time(current_time + chunk_dur)
                    f.write(f"Dialogue: 0,{start_str},{end_str},Default,,0,0,0,,{chunk}\n")
                    current_time += chunk_dur

                current_time = segment_start + dur + pause_dur
                segment_durations.append(dur + pause_dur)

            if self.watermark:
                col_w, row_h = 230, 185
                for row_i, y in enumerate(range(60, 1280, row_h)):
                    x_offset = (row_i % 2) * (col_w // 2)
                    for x in range(-30 + x_offset, 750, col_w):
                        f.write(f"Dialogue: 0,0:00:00.00,1:00:00.00,Watermark,,0,0,0,,{{\\pos({x},{y})}}FREE TRIAL\n")

        # 11. Compile Final Video (Concatenate videos + Overlay mixed audio + Burn ASS Subtitles)
        print("🎬 Rendering Final Video via FFMPEG (LightSpeed)...")
        self._raise_if_cancelled("pre_render")

        vf_filter = f"subtitles={os.path.basename(subs_ass)}"
        if self.watermark:
            print("🔖 Applying FREE TRIAL watermark overlay (via ASS subtitles)...")

        FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
        res = subprocess.run([
            FFMPEG_BIN, '-y', '-f', 'concat', '-safe', '0',
            '-i', os.path.basename(concat_video_txt),
            '-i', os.path.basename(master_mixed_wav),
            '-vf', vf_filter,
            '-c:v', 'libx264', '-preset', 'ultrafast', '-threads', '1', '-crf', '28', '-c:a', 'aac', '-shortest',
            os.path.abspath(output_path)
        ], cwd=tmp_dir, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=600)

        if res.returncode != 0:
            print("❌ FFMPEG CONCAT ERROR:")
            print(res.stderr.decode('utf-8', errors='ignore'))
            return False, []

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
            try:
                pipe = redis_client.pipeline()
                pipe.hset(f"job:{job_id}", "progress", 50)
                pipe.hincrby(f"job:{job_id}", "version", 1)
                pipe.execute()
            except Exception: pass

        self._raise_if_cancelled("pre_assemble", content_hash=content_hash)
        success, durations = self.assemble_video(data["segments"], video_p, idx, v_tmp)
        if success:
            self._raise_if_cancelled("post_assemble", content_hash=content_hash)
            if job_id:
                try:
                    pipe = redis_client.pipeline()
                    pipe.hset(f"job:{job_id}", "progress", 90)
                    pipe.hincrby(f"job:{job_id}", "version", 1)
                    pipe.execute()
                except Exception: pass
            if self.extra_languages: self.add_extra_audio_tracks(vdir, data["segments"], self.extra_languages, v_tmp, durations)

            # Save metadata file
            with open(os.path.join(vdir, f"metadata_{idx}.txt"), "w") as f:
                f.write(f"Title: {title}\n\n")
                f.write(f"Description:\n{description}\n")
            return "success"
        else:
            # If rendering fails, we should delete the reserved record in Supabase so it can be generated next time
            try:
                supabase.table("videos").delete().eq("content_hash", content_hash).execute()
            except Exception as clean_err:
                print(f"⚠️ Failed to clean up reserved duplicate record: {clean_err}")
        return "failed"

    def run_single_video(self, topic, job_id=None, user_id=None):
        if job_id:
            self.job_id = job_id
        if job_id:
            try: redis_client.hset(f"job:{job_id}", "progress", 5)
            except Exception: pass

        self._raise_if_cancelled("start")

        niche_map = {
            "money": "money",
            "creepy_story_telling": "creepy",
            "healthy_foods": "health"
        }
        niche_prefix = niche_map.get(self.niche, self.niche)
        timestamp = datetime.now().strftime("%d-%m_%H-%M-%S")
        niche_dir = os.path.abspath(f"{self.output_base}/{niche_prefix}_{timestamp}")
        tmp_dir = os.path.abspath(f"{self.output_base}/tmp_{job_id}")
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
            try: redis_client.hset(f"job:{job_id}", "progress", 25)
            except Exception: pass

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
            if job_id:
                t_start_upload = time.time()
                mp4_files = sorted(glob.glob(os.path.join(niche_dir, "*.mp4")))
                if not mp4_files:
                    err_msg = f"No MP4 output found in {niche_dir}."
                    print(f"❌ [Storage] {err_msg}")
                    _log_event("storage_mp4_missing", job_id=job_id, error=err_msg)
                    try:
                        supabase.table("jobs").update({"status": "failed", "error": err_msg, "progress": 0}).eq("id", job_id).execute()
                        redis_client.hset(f"job:{job_id}", mapping={"status": "error", "error": err_msg})
                    except Exception as update_err:
                        print(f"⚠️ [Storage] Failed to persist MP4 missing error: {update_err}")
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
                    try:
                        supabase.table("jobs").update({"status": "failed", "error": "Failed to upload MP4 to cloud storage. Check backend credentials.", "progress": 0}).eq("id", job_id).execute()
                        redis_client.hset(f"job:{job_id}", mapping={"status": "error", "error": "Failed to upload MP4 to cloud storage."})
                    except Exception as update_err:
                        print(f"⚠️ [Storage] Failed to persist MP4 upload error: {update_err}")
                    return
                t_upload = time.time() - t_start_upload
                self._raise_if_cancelled("post_upload")
                try:
                    supabase.table("jobs").update(
                        {
                            "status": "done",
                            "progress": 100,
                            "zip_url": s3_key,
                            "youtube_status": "ready_for_approval",
                            "youtube_ready_at": datetime.utcnow().isoformat(),
                            "youtube_error": None,
                        }
                    ).eq("id", job_id).execute()
                except Exception as update_err:
                    _log_event("youtube_status_update_failed", job_id=job_id, error=str(update_err))
                    supabase.table("jobs").update(
                        {"status": "done", "progress": 100, "zip_url": s3_key}
                    ).eq("id", job_id).execute()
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
            if job_id:
                supabase.table("jobs").update(
                    {"status": "failed", "progress": 0}
                ).eq("id", job_id).execute()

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
