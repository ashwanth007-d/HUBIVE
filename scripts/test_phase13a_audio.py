"""Phase 13A focused tests for two-pass FFmpeg narration loudness normalization.

All tests run in an isolated temporary directory and do NOT modify or delete
any existing videos in D:\\HUBIVE_DATA or touch auth/DB/queue/billing/OpenRouter.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import imageio_ffmpeg  # noqa: E402
from engines.base import (  # noqa: E402
    BaseShortsEngine,
    NARRATION_MAX_TRUE_PEAK_DB,
    NARRATION_TARGET_LUFS,
)

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _measure_lufs(wav_or_mp4: Path) -> dict[str, float]:
    r = subprocess.run(
        [
            FFMPEG, "-hide_banner", "-y",
            "-i", str(wav_or_mp4),
            "-af", "loudnorm=I=-16:TP=-1.0:LRA=11:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=60,
    )
    _assert(r.returncode == 0, f"measure failed: {r.stderr[-300:]}")
    m = re.search(r'\{[^{}]*"input_i"[^{}]*\}', r.stderr, re.DOTALL)
    _assert(m is not None, f"no loudnorm json in stderr: {r.stderr[-300:]}")
    d = json.loads(m.group(0))
    return {
        "input_i": float(d["input_i"]),
        "input_tp": float(d["input_tp"]),
        "input_lra": float(d["input_lra"]),
    }


def _wav_info(path: Path) -> tuple[int, int, float]:
    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        dur = wf.getnframes() / float(sr)
    return sr, ch, dur


def _make_speech_like_wav(path: Path, amplitude: float, duration_sec: float = 5.0) -> None:
    """Create a stereo 44.1 kHz WAV with modulated bursts mimicking speech cadence."""
    sr = 44100
    n = int(duration_sec * sr)
    buf = bytearray()
    for i in range(n):
        t = i / sr
        # Syllabic envelope so loudnorm has realistic dynamics
        env = 0.25 + 0.75 * abs(math.sin(2.0 * math.pi * 2.5 * t))
        sig = amplitude * env * (
            0.6 * math.sin(2.0 * math.pi * 220.0 * t)
            + 0.3 * math.sin(2.0 * math.pi * 440.0 * t)
            + 0.1 * math.sin(2.0 * math.pi * 880.0 * t)
        )
        sample = max(-32767, min(32767, int(sig * 32767)))
        buf += struct.pack("<hh", sample, sample)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p13a_"))
    passed = 0
    failed = 0

    def run_test(name: str, fn) -> None:
        nonlocal passed, failed
        try:
            fn()
            print(f"[PASS] {name}")
            passed += 1
        except Exception as exc:
            print(f"[FAIL] {name}: {exc}")
            failed += 1

    eng = BaseShortsEngine(niche="money", skip_legacy_upload=True, job_id="p13a-test")
    # Ensure test never touches D:\HUBIVE_DATA
    eng.output_base = str(tmp / "out")
    os.makedirs(eng.output_base, exist_ok=True)

    try:
        # 1. Quiet narration normalized accurately to -16 LUFS, TP <= -1.0 dBTP
        def test_quiet_normalization():
            raw = tmp / "quiet.wav"
            norm = tmp / "quiet_norm.wav"
            _make_speech_like_wav(raw, amplitude=0.08, duration_sec=5.0)
            before = _measure_lufs(raw)
            sr_b, ch_b, dur_b = _wav_info(raw)

            ok = eng._normalize_narration_audio(str(raw), str(norm), str(tmp), FFMPEG)
            _assert(ok and norm.is_file() and norm.stat().st_size > 0, "loudnorm returned False")

            after = _measure_lufs(norm)
            sr_a, ch_a, dur_a = _wav_info(norm)
            print(f"    quiet: {before['input_i']:.2f} LUFS (TP {before['input_tp']:.2f}) -> {after['input_i']:.2f} LUFS (TP {after['input_tp']:.2f}) | {sr_a}Hz {ch_a}ch dur={dur_a:.3f}s")
            _assert(sr_a == 44100 and ch_a == 2, f"expected 44100Hz stereo, got {sr_a}Hz {ch_a}ch")
            _assert(abs(dur_a - dur_b) < 0.05, f"duration drift too high: {dur_b:.3f} -> {dur_a:.3f}")
            _assert(abs(after["input_i"] - NARRATION_TARGET_LUFS) <= 1.0, f"integrated LUFS off target: {after['input_i']:.2f}")
            _assert(after["input_tp"] <= NARRATION_MAX_TRUE_PEAK_DB + 0.2, f"true peak exceeded: {after['input_tp']:.2f}")

        run_test("1. Quiet narration normalized to -16 LUFS / <= -1.0 dBTP (44.1kHz stereo)", test_quiet_normalization)

        # 2. Loud narration attenuated cleanly without clipping
        def test_loud_normalization():
            raw = tmp / "loud.wav"
            norm = tmp / "loud_norm.wav"
            _make_speech_like_wav(raw, amplitude=0.95, duration_sec=5.0)
            before = _measure_lufs(raw)
            ok = eng._normalize_narration_audio(str(raw), str(norm), str(tmp), FFMPEG)
            _assert(ok, "loudnorm returned False for loud audio")
            after = _measure_lufs(norm)
            print(f"    loud:  {before['input_i']:.2f} LUFS (TP {before['input_tp']:.2f}) -> {after['input_i']:.2f} LUFS (TP {after['input_tp']:.2f})")
            _assert(abs(after["input_i"] - NARRATION_TARGET_LUFS) <= 1.0, f"LUFS off target: {after['input_i']:.2f}")
            _assert(after["input_tp"] <= NARRATION_MAX_TRUE_PEAK_DB + 0.2, f"true peak exceeded: {after['input_tp']:.2f}")

        run_test("2. Loud narration attenuated safely without clipping", test_loud_normalization)

        # 3. Real Phase 12 video audio track measurement (read-only copy to temp wav!)
        def test_phase12_audio_before_after():
            p12_mp4 = Path(r"D:\HUBIVE_DATA\money\money_20261231_155143_96b5724a.mp4")
            if not p12_mp4.is_file():
                print("    SKIPPED (Phase 12 file not present)")
                return
            ext_wav = tmp / "p12_raw.wav"
            norm_wav = tmp / "p12_norm.wav"
            subprocess.run(
                [FFMPEG, "-hide_banner", "-y", "-i", str(p12_mp4), "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(ext_wav)],
                check=True, capture_output=True, timeout=60,
            )
            before = _measure_lufs(ext_wav)
            ok = eng._normalize_narration_audio(str(ext_wav), str(norm_wav), str(tmp), FFMPEG)
            _assert(ok, "loudnorm failed on real Phase 12 narration")
            after = _measure_lufs(norm_wav)
            print(f"    REAL P12 audio: {before['input_i']:.2f} LUFS (TP {before['input_tp']:.2f}) -> {after['input_i']:.2f} LUFS (TP {after['input_tp']:.2f})")
            _assert(abs(after["input_i"] - NARRATION_TARGET_LUFS) <= 1.0, f"P12 LUFS off target: {after['input_i']:.2f}")
            _assert(after["input_tp"] <= NARRATION_MAX_TRUE_PEAK_DB + 0.2, f"P12 TP exceeded: {after['input_tp']:.2f}")

        run_test("3. Real Phase 12 narration audio normalized cleanly (non-destructive temp copy)", test_phase12_audio_before_after)

        # 4. Safe guards: missing file, pure silence, bad ffmpeg binary
        def test_safe_fallbacks():
            _assert(eng._normalize_narration_audio(str(tmp / "missing.wav"), str(tmp / "m_out.wav"), str(tmp), FFMPEG) is False, "missing should return False")

            sil = tmp / "silence.wav"
            with wave.open(str(sil), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(44100)
                wf.writeframes(b"\x00" * 44100 * 4 * 2)
            _assert(eng._normalize_narration_audio(str(sil), str(tmp / "s_out.wav"), str(tmp), FFMPEG) is False, "silence should safely skip")

            valid = tmp / "quiet.wav"
            _assert(eng._normalize_narration_audio(str(valid), str(tmp / "bad_out.wav"), str(tmp), "nonexistent_ffmpeg_bin") is False, "bad binary should return False")

        run_test("4. Missing audio, pure silence & FFmpeg errors handled safely", test_safe_fallbacks)

        # 5. Full assemble_video() integration -> MP4 keeps 720x1280, 24fps, h264, aac 44.1kHz stereo, normalized loudness!
        def test_full_assemble_mp4():
            sample_clip = tmp / "clip.mp4"
            subprocess.run(
                [
                    FFMPEG, "-hide_banner", "-y",
                    "-f", "lavfi", "-i", "color=c=0x1e293b:s=720x1280:d=5:r=24",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    str(sample_clip),
                ],
                check=True, capture_output=True, timeout=30,
            )

            # Stub only network steps (TTS wav synthesis & stock clip copy) -> run REAL assemble_video()!
            eng.generate_voice = lambda text, out_path, lang=None: (_make_speech_like_wav(Path(out_path), amplitude=0.07, duration_sec=2.5) or True)
            eng._pick_local_visual = lambda: f"local://{sample_clip}"

            out_mp4 = tmp / "phase13a_test.mp4"
            segs = [
                {"text": "Testing narration loudness target.", "keyword": "money"},
                {"text": "Audio stays clear and balanced.", "keyword": "finance"},
            ]
            ok, durs = eng.assemble_video(segs, str(out_mp4), "p13a_mp4", str(tmp / "work"))
            _assert(ok and out_mp4.is_file() and out_mp4.stat().st_size > 10000, f"assemble_video failed: ok={ok}")

            # Verify video + audio stream specs
            pr = subprocess.run([FFMPEG, "-hide_banner", "-i", str(out_mp4)], capture_output=True, text=True, timeout=30)
            info = pr.stderr
            _assert("h264" in info and "720x1280" in info and "24 fps" in info, f"video spec mismatch:\n{info}")
            _assert("aac" in info and "44100 Hz" in info and "stereo" in info, f"audio spec mismatch:\n{info}")

            mp4_lufs = _measure_lufs(out_mp4)
            print(f"    NEW MP4 ({out_mp4.stat().st_size} bytes): {mp4_lufs['input_i']:.2f} LUFS (TP {mp4_lufs['input_tp']:.2f} dBTP) | durs={[round(d, 2) for d in durs]}")
            _assert(abs(mp4_lufs["input_i"] - NARRATION_TARGET_LUFS) <= 1.2, f"MP4 LUFS off target: {mp4_lufs['input_i']:.2f}")
            _assert(mp4_lufs["input_tp"] <= NARRATION_MAX_TRUE_PEAK_DB + 0.3, f"MP4 TP exceeded: {mp4_lufs['input_tp']:.2f}")

        run_test("5. Full assemble_video() -> 720x1280 24fps H.264/AAC 44.1kHz stereo normalized MP4", test_full_assemble_mp4)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 13A tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
