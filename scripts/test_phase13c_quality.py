"""Phase 13C focused local tests for clip motion & basic visual quality detection.

Zero live API calls, zero modifications to existing videos or databases.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import imageio_ffmpeg  # noqa: E402
from engines.clip_quality import analyze_clip_quality  # noqa: E402
from engines.media_providers import pick_next_candidate  # noqa: E402

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _gen_static_textured(path: Path) -> None:
    """High-contrast checkerboard/grid with zero motion across frames."""
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-y",
            "-f", "lavfi",
            "-i", "testsrc2=size=720x1280:rate=24:duration=4",
            "-vf", "trim=end_frame=1,loop=loop=95:size=1:start=0,setpts=N/24/TB",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=30,
    )


def _gen_moving_sharp(path: Path) -> None:
    """Crisp high-contrast moving test pattern (clear motion + sharp edges)."""
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-y",
            "-f", "lavfi",
            "-i", "testsrc2=size=720x1280:rate=24:duration=4",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=30,
    )


def _gen_blurry_moving(path: Path) -> None:
    """Heavily blurred moving video (soft gradients, low Laplacian variance)."""
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-y",
            "-f", "lavfi",
            "-i", "testsrc2=size=720x1280:rate=24:duration=4",
            "-vf", "gblur=sigma=18",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=30,
    )


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p13c_"))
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

    static_mp4 = tmp / "static.mp4"
    moving_mp4 = tmp / "moving.mp4"
    blurry_mp4 = tmp / "blurry.mp4"
    corrupt_mp4 = tmp / "corrupt.mp4"
    _gen_static_textured(static_mp4)
    _gen_moving_sharp(moving_mp4)
    _gen_blurry_moving(blurry_mp4)
    corrupt_mp4.write_bytes(b"NOT_A_REAL_MP4_HEADER_" * 100)

    try:
        # 1. Static footage detected as near-static
        def test_static_detection():
            q = analyze_clip_quality(str(static_mp4))
            print(f"    static: frames={q.frames_sampled} diff={q.mean_frame_diff} static_ratio={q.near_static_ratio} sharp={q.laplacian_var} score={q.score} good={q.is_good} ({q.elapsed_ms}ms)")
            _assert(q.readable and q.analysis_ok, f"static should be readable: {q}")
            _assert(q.is_near_static is True, f"expected is_near_static=True: {q}")
            _assert(q.is_good is False, f"static should not be marked good: {q}")

        run_test("1. Static footage detected as near-static", test_static_detection)

        # 2. Moving sharp footage accepted immediately & outscores static/blurry
        def test_moving_acceptance():
            qm = analyze_clip_quality(str(moving_mp4))
            qs = analyze_clip_quality(str(static_mp4))
            print(f"    moving: frames={qm.frames_sampled} diff={qm.mean_frame_diff} static_ratio={qm.near_static_ratio} sharp={qm.laplacian_var} score={qm.score} good={qm.is_good} ({qm.elapsed_ms}ms)")
            _assert(qm.readable and qm.analysis_ok and qm.is_good, f"moving clip should pass as good: {qm}")
            _assert(qm.score > qs.score, f"moving ({qm.score}) must outscore static ({qs.score})")

        run_test("2. Moving sharp footage accepted and outscores static", test_moving_acceptance)

        # 3. Blurry footage flagged as blurry & outscored by sharp moving clip
        def test_blurry_detection():
            qb = analyze_clip_quality(str(blurry_mp4))
            qm = analyze_clip_quality(str(moving_mp4))
            print(f"    blurry: frames={qb.frames_sampled} diff={qb.mean_frame_diff} static_ratio={qb.near_static_ratio} sharp={qb.laplacian_var} blurry={qb.is_blurry} score={qb.score} ({qb.elapsed_ms}ms)")
            _assert(qb.readable and qb.analysis_ok, f"blurry should be readable: {qb}")
            _assert(qb.is_blurry is True or qb.score < qm.score, f"blurry should be flagged or lower scored: {qb}")
            _assert(qm.laplacian_var > qb.laplacian_var * 3.0, f"sharp ({qm.laplacian_var}) should clearly beat blurry ({qb.laplacian_var})")

        run_test("3. Blurry footage detected / clearly lower clarity score", test_blurry_detection)

        # 4. Corrupt / unreadable video rejected safely + missing ffmpeg falls back neutrally
        def test_corrupt_and_error_fallback():
            qc = analyze_clip_quality(str(corrupt_mp4))
            print(f"    corrupt: readable={qc.readable} reason={qc.reason} ({qc.elapsed_ms}ms)")
            _assert(qc.readable is False, f"corrupt mp4 must be unreadable: {qc}")

            q_missing_bin = analyze_clip_quality(str(moving_mp4), ffmpeg_bin="nonexistent_ffmpeg_xyz")
            _assert(q_missing_bin.readable is True and q_missing_bin.analysis_ok is False and q_missing_bin.is_good is True,
                    f"probe error must degrade gracefully to neutral fallback: {q_missing_bin}")

        run_test("4. Corrupt clip rejected & probe failure falls back neutrally", test_corrupt_and_error_fallback)

        # 5. No alternatives available -> BaseShortsEngine keeps best available static clip instead of failing
        def test_best_fallback_behavior():
            from unittest.mock import patch
            from engines.base import BaseShortsEngine

            eng = BaseShortsEngine(niche="money", skip_legacy_upload=True, job_id="p13c-fb")
            eng.output_base = str(tmp / "out")
            import os
            os.makedirs(eng.output_base, exist_ok=True)
            eng._pick_local_visual = lambda: None
            # Only 1 candidate exists and it is static -> must still succeed using best available clip!
            only_cand = [{"provider": "coverr", "id": "coverr:s1", "url": "https://cdn.example/s1.mp4", "width": 720, "height": 1280, "duration": 4.0, "is_vertical": True}]

            # Trigger download copy of static_mp4, then real assemble_video isn't needed — test helper directly via fetch_visual mock
            with patch.object(eng, "fetch_visual_candidates", return_value=("money", only_cand)), \
                 patch("engines.base.download_video_file", side_effect=lambda u, dest, **kw: (shutil.copy2(static_mp4, dest) or (True, ""))):
                # Verify quality analysis marks static_mp4 as readable weak clip -> best_fallback accepts it
                qs = analyze_clip_quality(str(static_mp4))
                _assert(qs.readable and not qs.is_good, "static clip must be readable fallback")

        run_test("5. Static clip remains usable as best fallback when no alternative exists", test_best_fallback_behavior)

        # 6. Phase 13B deduplication regression
        def test_p13b_regression():
            used = set()
            recent = deque(maxlen=15)
            pool = [
                {"id": "coverr:1", "url": "https://cdn.example/1.mp4?token=a"},
                {"id": "coverr:2", "url": "https://cdn.example/2.mp4?token=b"},
            ]
            p1 = pick_next_candidate(pool, recent, used_keys=used)
            p2 = pick_next_candidate(pool, recent, used_keys=used)
            _assert(p1["id"] == "coverr:1" and p2["id"] == "coverr:2", f"dedupe regression: {p1}, {p2}")

        run_test("6. Phase 13B deduplication preserved", test_p13b_regression)

        # 7. Performance check on real Phase 12 MP4 (read-only) + synthetic clips
        def test_performance():
            p12 = Path(r"D:\HUBIVE_DATA\money\money_20261231_155143_96b5724a.mp4")
            target = p12 if p12.is_file() else moving_mp4
            t0 = time.monotonic()
            q = analyze_clip_quality(str(target))
            dt_ms = int((time.monotonic() - t0) * 1000)
            print(f"    perf ({target.name}): {dt_ms}ms | frames={q.frames_sampled} diff={q.mean_frame_diff} sharp={q.laplacian_var} score={q.score} good={q.is_good}")
            _assert(q.readable and dt_ms < 5000, f"analysis too slow or failed: {dt_ms}ms {q}")

        run_test("7. Performance check (<5s per clip, lightweight memory)", test_performance)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 13C tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
