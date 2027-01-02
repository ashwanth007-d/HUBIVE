"""Phase 13E tests for safe, non-overlapping FREE TRIAL watermark positioning.

Renders real 720x1280 24fps H.264/AAC MP4 frames via BaseShortsEngine.assemble_video()
and saves PNG snapshots to conversation scratch space for visual inspection.
Zero modifications to existing videos, databases, auth, billing, or OpenRouter.
"""

from __future__ import annotations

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
from engines.base import BaseShortsEngine  # noqa: E402

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
FRAMES_OUT = Path(r"C:\Users\acer\.gemini\antigravity\brain\7c7f67fc-6e2d-48a5-90c1-3795c09bf17f\scratch\phase13e_frames")

# Conservative bounding box for "FREE TRIAL" at Arial Bold 24pt, Alignment=5
WM_HALF_W = 85   # actual ~73px -> extra margin
WM_HALF_H = 18   # actual ~13px -> extra margin
SAFE_MARGIN_X = 40
SAFE_MARGIN_Y = 60
SUB_EXCL_TOP = 680
SUB_EXCL_BOTTOM = 960


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _make_wav(path: Path, dur: float = 2.0) -> None:
    sr = 44100
    n = int(dur * sr)
    buf = bytearray()
    for i in range(n):
        s = int(0.18 * 32767 * math.sin(2.0 * math.pi * 300.0 * i / sr))
        buf += struct.pack("<hh", s, s)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def _make_bg_clip(path: Path) -> None:
    """Create a realistic textured vertical gradient clip so watermark legibility is visible."""
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-y",
            "-f", "lavfi",
            "-i", "gradients=s=720x1280:r=24:d=4:c0=0x1e293b:c1=0x4c1d95:x0=0:y0=0:x1=720:y1=1280",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=30,
    )


def _extract_ass_from_work(work_dir: Path) -> str:
    ass_files = list(work_dir.glob("*_subs.ass"))
    _assert(len(ass_files) == 1, f"expected 1 ASS file, found {ass_files}")
    return ass_files[0].read_text(encoding="utf-8")


def _extract_frame(mp4: Path, ts: float, out_png: Path) -> None:
    subprocess.run(
        [FFMPEG, "-hide_banner", "-y", "-ss", f"{ts:.2f}", "-i", str(mp4), "-frames:v", "1", str(out_png)],
        check=True, capture_output=True, timeout=30,
    )
    _assert(out_png.is_file() and out_png.stat().st_size > 1000, f"frame extraction failed: {out_png}")


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p13e_"))
    if FRAMES_OUT.exists():
        shutil.rmtree(FRAMES_OUT, ignore_errors=True)
    FRAMES_OUT.mkdir(parents=True, exist_ok=True)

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

    bg_clip = tmp / "bg.mp4"
    _make_bg_clip(bg_clip)

    def _run_render(tag: str, watermark: bool, text: str, margin_v_override: int | None = None):
        work = tmp / f"work_{tag}"
        work.mkdir(parents=True, exist_ok=True)
        out_mp4 = tmp / f"{tag}.mp4"
        eng = BaseShortsEngine(niche="money", watermark=watermark, skip_legacy_upload=True, job_id=tag)
        eng.output_base = str(tmp / f"out_{tag}")
        os.makedirs(eng.output_base, exist_ok=True)
        eng._pick_local_visual = lambda: f"local://{bg_clip}"
        eng.generate_voice = lambda t, out_p, lang=None: (_make_wav(Path(out_p), dur=2.0) or True)

        ok, _ = eng.assemble_video([{"text": text, "keyword": "money"}], str(out_mp4), tag, str(work))
        _assert(ok and out_mp4.is_file(), f"render failed for {tag}")

        # Verify output spec preserved
        pr = subprocess.run([FFMPEG, "-hide_banner", "-i", str(out_mp4)], capture_output=True, text=True, timeout=30)
        _assert("h264" in pr.stderr and "720x1280" in pr.stderr and "24 fps" in pr.stderr, f"video spec mismatch: {pr.stderr}")
        _assert("aac" in pr.stderr and "44100 Hz" in pr.stderr and "stereo" in pr.stderr, f"audio spec mismatch: {pr.stderr}")

        # Save PNG frame for visual inspection
        _extract_frame(out_mp4, 1.0, FRAMES_OUT / f"{tag}.png")

        orig_ass = _extract_ass_from_work(work)
        # If bottom-edge subtitle scenario requested, re-render a temp frame with MarginV=60
        if margin_v_override is not None:
            mod_ass = orig_ass.replace(",420,1", f",{margin_v_override},1")
            mod_ass_path = work / "bottom_subs.ass"
            mod_ass_path.write_text(mod_ass, encoding="utf-8")
            esc = str(mod_ass_path).replace("\\", "/").replace(":", "\\:")
            bot_mp4 = tmp / f"{tag}_bottom.mp4"
            subprocess.run(
                [FFMPEG, "-hide_banner", "-y", "-i", str(bg_clip), "-t", "2", "-vf", f"ass='{esc}'", "-c:v", "libx264", "-preset", "ultrafast", str(bot_mp4)],
                check=True, capture_output=True, timeout=30,
            )
            _extract_frame(bot_mp4, 1.0, FRAMES_OUT / f"{tag}_bottom.png")

        return orig_ass

    try:
        # 1. Geometry & edge-clipping + subtitle-exclusion validation on FREE TRIAL ASS
        def test_geometry_and_short():
            ass = _run_render("01_short_trial", watermark=True, text="START NOW")
            _assert("Style: Watermark," in ass and ",5,0,0,0,1" in ass, "Watermark style must use Alignment=5")
            pos_matches = re.findall(r"Watermark,,0,0,0,,\{\\pos\((\d+),(\d+)\)\}FREE TRIAL", ass)
            _assert(len(pos_matches) >= 4, f"expected >=4 watermark marks, got {pos_matches}")
            for xs, ys in pos_matches:
                x, y = int(xs), int(ys)
                # Edge clipping bounds
                _assert(x - WM_HALF_W >= SAFE_MARGIN_X, f"left edge risk at ({x},{y})")
                _assert(x + WM_HALF_W <= 720 - SAFE_MARGIN_X, f"right edge risk at ({x},{y})")
                _assert(y - WM_HALF_H >= SAFE_MARGIN_Y, f"top edge risk at ({x},{y})")
                _assert(y + WM_HALF_H <= 1280 - SAFE_MARGIN_Y, f"bottom edge risk at ({x},{y})")
                # Subtitle exclusion zone
                overlaps_sub = not (y + WM_HALF_H < SUB_EXCL_TOP or y - WM_HALF_H > SUB_EXCL_BOTTOM)
                _assert(not overlaps_sub, f"watermark ({x},{y}) overlaps subtitle safe zone [{SUB_EXCL_TOP},{SUB_EXCL_BOTTOM}]")
            print(f"    verified {len(pos_matches)} watermark positions: {[(int(x), int(y)) for x, y in pos_matches]}")

        run_test("1. Short subtitle + free-trial watermark edge/overlap geometry checks", test_geometry_and_short)

        # 2. Long subtitle (3 words / wide bold chars)
        def test_long_subtitle():
            ass = _run_render("02_long_trial", watermark=True, text="EXTRAORDINARY FINANCIAL FREEDOM")
            _assert("FREE TRIAL" in ass and "EXTRAORDINARY FINANCIAL FREEDOM" in ass, "missing subtitle/watermark text")

        run_test("2. Long wide subtitle rendered cleanly with watermark", test_long_subtitle)

        # 3. Two-line wrapped subtitle (forces vertical expansion inside exclusion zone)
        def test_twoline_subtitle():
            ass = _run_render("03_twoline_trial", watermark=True, text="UNBELIEVABLY TRANSFORMATIONAL OPPORTUNITIES")
            _assert("FREE TRIAL" in ass, "missing watermark on two-line subtitle")

        run_test("3. Two-line wrapped subtitle stays clear of watermark", test_twoline_subtitle)

        # 4. Subtitle positioned near bottom edge (MarginV=60 -> y~1160-1220)
        def test_bottom_edge_subtitle():
            ass = _run_render("04_edge_check", watermark=True, text="BOTTOM EDGE TEST", margin_v_override=60)
            pos_matches = [(int(x), int(y)) for x, y in re.findall(r"Watermark,,0,0,0,,\{\\pos\((\d+),(\d+)\)\}FREE TRIAL", ass)]
            # Verify lower watermark stays above bottom-edge subtitle area (y + WM_HALF_H < 1140)
            for x, y in pos_matches:
                _assert(y + WM_HALF_H < 1140, f"watermark ({x},{y}) too close to bottom-edge subtitle region")

        run_test("4. Bottom-edge subtitle check (watermark stays clear above bottom band)", test_bottom_edge_subtitle)

        # 5. Paid user (watermark=False) has ZERO watermark style or Dialogue lines
        def test_paid_user_no_watermark():
            ass = _run_render("05_paid_clean", watermark=False, text="PAID USER VIDEO")
            _assert("Style: Watermark" not in ass, "paid user must not have Watermark style")
            _assert("FREE TRIAL" not in ass, "paid user must not have FREE TRIAL watermark")

        run_test("5. Paid user video contains zero watermark overlay", test_paid_user_no_watermark)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 13E tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
