"""Lightweight FFmpeg + NumPy stock clip motion and clarity analyzer (Phase 13C).

Design goals:
- Minimal CPU, memory (~86 KB per probe), and latency (samples <= 4.0s at 160x90).
- Pure stdlib + bundled `imageio-ffmpeg` + already-installed `numpy` (zero new deps).
- Never falsely fails renders: analysis errors/timeouts degrade to neutral fallback,
  and callers can always keep the highest-scoring valid clip when no better option exists.
- Does NOT perform perceptual cross-CDN duplicate hashing.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import Optional

import imageio_ffmpeg
import numpy as np

SAMPLE_WIDTH = 160
SAMPLE_HEIGHT = 90
SAMPLE_FPS = 1.5
SAMPLE_SECONDS = 4.0
MAX_SAMPLE_FRAMES = 6
PROBE_TIMEOUT_SECONDS = 12.0

# Thresholds tuned on 160x90 uint8 grayscale frames
STATIC_FRAME_DIFF_THRESHOLD = 1.2     # consecutive frame mean abs diff below this ~= static
GOOD_MOTION_DIFF_THRESHOLD = 2.5      # clear/subtle visual motion (accepts slow pans w/o waste)
GOOD_STATIC_RATIO_MAX = 0.50          # at most half of frame pairs nearly static
MIN_SHARPNESS_LAPLACIAN = 25.0        # below this ~= heavily blurry / flat out-of-focus
GOOD_SHARPNESS_LAPLACIAN = 80.0       # crisp stock footage clarity


@dataclass(frozen=True)
class ClipQualityResult:
    readable: bool
    analysis_ok: bool
    frames_sampled: int
    mean_frame_diff: float
    near_static_ratio: float
    laplacian_var: float
    is_near_static: bool
    is_blurry: bool
    is_good: bool
    score: float
    elapsed_ms: int
    reason: str = ""


def _laplacian_variance(frame: np.ndarray) -> float:
    """Compute discrete 2D Laplacian variance on a float32 grayscale frame."""
    if frame.shape[0] < 3 or frame.shape[1] < 3:
        return 0.0
    lap = (
        -4.0 * frame[1:-1, 1:-1]
        + frame[:-2, 1:-1]
        + frame[2:, 1:-1]
        + frame[1:-1, :-2]
        + frame[1:-1, 2:]
    )
    return float(np.var(lap))


def _compute_score(mean_diff: float, static_ratio: float, sharpness: float) -> float:
    """Combine motion (0..55), non-static consistency (0..20), and clarity (0..25)."""
    motion_pts = min(1.0, mean_diff / 12.0) * 55.0
    consistency_pts = max(0.0, 1.0 - static_ratio) * 20.0
    clarity_pts = min(1.0, sharpness / 300.0) * 25.0
    return round(motion_pts + consistency_pts + clarity_pts, 2)


def analyze_clip_quality(
    clip_path: str,
    *,
    ffmpeg_bin: Optional[str] = None,
    sample_seconds: float = SAMPLE_SECONDS,
    sample_fps: float = SAMPLE_FPS,
    timeout_seconds: float = PROBE_TIMEOUT_SECONDS,
) -> ClipQualityResult:
    """Sample a small set of grayscale frames and evaluate motion + basic sharpness."""
    t0 = time.monotonic()

    def _elapsed() -> int:
        return int((time.monotonic() - t0) * 1000)

    if not clip_path or not os.path.isfile(clip_path) or os.path.getsize(clip_path) == 0:
        return ClipQualityResult(
            readable=False,
            analysis_ok=False,
            frames_sampled=0,
            mean_frame_diff=0.0,
            near_static_ratio=1.0,
            laplacian_var=0.0,
            is_near_static=True,
            is_blurry=True,
            is_good=False,
            score=0.0,
            elapsed_ms=_elapsed(),
            reason="missing_or_empty",
        )

    binary = ffmpeg_bin or imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [
        binary,
        "-hide_banner",
        "-v", "error",
        "-t", f"{sample_seconds:.2f}",
        "-i", clip_path,
        "-vf", f"fps={sample_fps:.2f},scale={SAMPLE_WIDTH}:{SAMPLE_HEIGHT},format=gray",
        "-frames:v", str(MAX_SAMPLE_FRAMES),
        "-f", "rawvideo",
        "-pix_fmt", "gray",
        "pipe:1",
    ]

    try:
        res = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return ClipQualityResult(
            readable=True,
            analysis_ok=False,
            frames_sampled=0,
            mean_frame_diff=0.0,
            near_static_ratio=0.0,
            laplacian_var=0.0,
            is_near_static=False,
            is_blurry=False,
            is_good=True,
            score=50.0,
            elapsed_ms=_elapsed(),
            reason="probe_timeout_fallback",
        )
    except Exception as exc:
        return ClipQualityResult(
            readable=True,
            analysis_ok=False,
            frames_sampled=0,
            mean_frame_diff=0.0,
            near_static_ratio=0.0,
            laplacian_var=0.0,
            is_near_static=False,
            is_blurry=False,
            is_good=True,
            score=50.0,
            elapsed_ms=_elapsed(),
            reason=f"probe_error_fallback:{type(exc).__name__}",
        )

    frame_bytes = SAMPLE_WIDTH * SAMPLE_HEIGHT
    raw = res.stdout or b""
    num_frames = len(raw) // frame_bytes

    if res.returncode != 0 or num_frames == 0:
        return ClipQualityResult(
            readable=False,
            analysis_ok=True,
            frames_sampled=0,
            mean_frame_diff=0.0,
            near_static_ratio=1.0,
            laplacian_var=0.0,
            is_near_static=True,
            is_blurry=True,
            is_good=False,
            score=0.0,
            elapsed_ms=_elapsed(),
            reason="corrupt_or_unreadable",
        )

    usable = raw[: num_frames * frame_bytes]
    frames = np.frombuffer(usable, dtype=np.uint8).reshape((num_frames, SAMPLE_HEIGHT, SAMPLE_WIDTH)).astype(np.float32)

    sharpness_vals = [_laplacian_variance(frames[i]) for i in range(num_frames)]
    avg_sharpness = float(np.mean(sharpness_vals))

    if num_frames >= 2:
        diffs = [float(np.mean(np.abs(frames[i + 1] - frames[i]))) for i in range(num_frames - 1)]
        mean_diff = float(np.mean(diffs))
        static_count = sum(1 for d in diffs if d < STATIC_FRAME_DIFF_THRESHOLD)
        static_ratio = static_count / float(len(diffs))
    else:
        # Single-frame clip has no measurable motion between frames.
        mean_diff = 0.0
        static_ratio = 1.0

    is_near_static = (mean_diff < STATIC_FRAME_DIFF_THRESHOLD) or (static_ratio >= 0.75)
    is_blurry = avg_sharpness < MIN_SHARPNESS_LAPLACIAN
    is_good = (
        (not is_near_static)
        and (not is_blurry)
        and (mean_diff >= GOOD_MOTION_DIFF_THRESHOLD)
        and (static_ratio <= GOOD_STATIC_RATIO_MAX)
        and (avg_sharpness >= GOOD_SHARPNESS_LAPLACIAN)
    )
    score = _compute_score(mean_diff, static_ratio, avg_sharpness)

    reasons: list[str] = []
    if is_near_static:
        reasons.append(f"near_static(diff={mean_diff:.2f},ratio={static_ratio:.2f})")
    if is_blurry:
        reasons.append(f"blurry(sharp={avg_sharpness:.1f})")
    if not reasons and not is_good:
        reasons.append(f"borderline(diff={mean_diff:.2f},sharp={avg_sharpness:.1f})")

    return ClipQualityResult(
        readable=True,
        analysis_ok=True,
        frames_sampled=num_frames,
        mean_frame_diff=round(mean_diff, 3),
        near_static_ratio=round(static_ratio, 3),
        laplacian_var=round(avg_sharpness, 2),
        is_near_static=is_near_static,
        is_blurry=is_blurry,
        is_good=is_good,
        score=score,
        elapsed_ms=_elapsed(),
        reason=",".join(reasons) if reasons else "good",
    )
