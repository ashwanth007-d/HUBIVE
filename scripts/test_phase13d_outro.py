"""Phase 13D focused mocked tests for intelligent closing-scene selection.

Zero live API calls, zero modifications to existing videos, databases, or configs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import wave
from collections import deque
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import imageio_ffmpeg  # noqa: E402
from engines.base import BaseShortsEngine  # noqa: E402
from engines.media_providers import pick_next_candidate  # noqa: E402

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()


def _assert(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def _cand(provider: str, raw_id: str, url: str) -> dict:
    return {
        "provider": provider,
        "id": f"{provider}:{raw_id}",
        "url": url,
        "width": 720,
        "height": 1280,
        "duration": 6.0,
        "is_vertical": True,
    }


def _make_static_clip(path: Path) -> None:
    subprocess.run(
        [
            FFMPEG, "-hide_banner", "-y",
            "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=24:duration=3",
            "-vf", "trim=end_frame=1,loop=loop=71:size=1:start=0,setpts=N/24/TB",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(path),
        ],
        check=True, capture_output=True, timeout=30,
    )


def _make_wav(path: Path, dur: float = 1.0) -> None:
    import math
    import struct
    sr = 44100
    n = int(dur * sr)
    buf = bytearray()
    for i in range(n):
        s = int(0.15 * 32767 * math.sin(2.0 * math.pi * 330.0 * i / sr))
        buf += struct.pack("<hh", s, s)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="hubive_p13d_"))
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

    try:
        # 1. Motivational closing narration
        def test_motivational_outro():
            eng = BaseShortsEngine(niche="custom", skip_legacy_upload=True)
            eng.output_base = str(tmp / "out1")
            os.makedirs(eng.output_base, exist_ok=True)
            q = eng.get_outro_query(
                final_text="Small steps matter. Stay consistent and build the future you believe in!",
                raw_keyword="subscribe",
            )
            print(f"    motivational query: {q!r}")
            _assert("mountain" in q or "sunrise" in q, f"expected motivational closing visual, got {q!r}")

        run_test("1. Motivational closing narration maps to strong sunrise/mountain concept", test_motivational_outro)

        # 2. Financial closing narration
        def test_financial_outro():
            eng = BaseShortsEngine(niche="money", skip_legacy_upload=True)
            eng.output_base = str(tmp / "out2")
            os.makedirs(eng.output_base, exist_ok=True)
            q = eng.get_outro_query(
                final_text="Track every rupee. Compounding builds true wealth and freedom over time!",
                raw_keyword="growth",
            )
            print(f"    financial query: {q!r}")
            _assert("skyline" in q or "sunset" in q, f"expected financial closing visual, got {q!r}")

        run_test("2. Financial closing narration maps to city skyline/success concept", test_financial_outro)

        # 3. Generic CTA falls back cleanly to niche cinematic visual (never vague 'favorite'/'comment')
        def test_generic_cta():
            eng_m = BaseShortsEngine(niche="money", skip_legacy_upload=True)
            eng_m.output_base = str(tmp / "out3m")
            os.makedirs(eng_m.output_base, exist_ok=True)
            qm = eng_m.get_outro_query(final_text="Drop your favorite below and subscribe!", raw_keyword="favorite")
            print(f"    generic CTA (money): {qm!r}")
            _assert("favorite" not in qm and "subscribe" not in qm and "comment" not in qm, f"CTA word leaked into query: {qm!r}")
            _assert("skyline" in qm, f"expected money fallback skyline query, got {qm!r}")

            eng_h = BaseShortsEngine(niche="healthy_foods", skip_legacy_upload=True)
            eng_h.output_base = str(tmp / "out3h")
            os.makedirs(eng_h.output_base, exist_ok=True)
            qh = eng_h.get_outro_query(final_text="Save this and follow for more tips!", raw_keyword="follow")
            print(f"    generic CTA (health): {qh!r}")
            _assert("follow" not in qh and "save" not in qh and "healthy" in qh, f"expected healthy fallback, got {qh!r}")

        run_test("3. Generic CTA strips filler and selects strong niche closing fallback", test_generic_cta)

        # 4. Duplicate candidate rejection on closing scene (Phase 13B preserved)
        def test_duplicate_rejected_outro():
            eng = BaseShortsEngine(niche="money", skip_legacy_upload=True)
            eng.output_base = str(tmp / "out4")
            os.makedirs(eng.output_base, exist_ok=True)
            dup = _cand("coverr", "used1", "https://cdn.example/city_used.mp4?tok=1")
            fresh = _cand("coverr", "fresh2", "https://cdn.example/sunset_fresh.mp4?tok=2")
            with patch("engines.media_providers._PROVIDER_FUNCS", {
                "coverr": lambda q, per_page=15: [dup, fresh],
                "pixabay": lambda q, per_page=15: [],
                "pexels": lambda q, per_page=15: [],
            }):
                used = {"id:coverr:used1", "url:https://cdn.example/city_used.mp4"}
                _, cands = eng.fetch_visual_candidates(
                    "favorite",
                    is_outro=True,
                    exclude_keys=used,
                    final_text="Drop your favorite tip below!",
                )
                picked = pick_next_candidate(cands, deque(maxlen=15), used_keys=set(used))
            _assert(picked is not None and picked["id"] == "coverr:fresh2", f"expected fresh2, got {picked}")

        run_test("4. Closing scene skips already-used assets (Phase 13B dedupe preserved)", test_duplicate_rejected_outro)

        # 5. Weak closing footage still succeeds via .best fallback (Phase 13C) inside real assemble_video()
        def test_weak_outro_fallback_assemble():
            static_clip = tmp / "static_outro.mp4"
            _make_static_clip(static_clip)
            eng = BaseShortsEngine(niche="money", skip_legacy_upload=True, job_id="p13d-fb")
            eng.output_base = str(tmp / "out5")
            os.makedirs(eng.output_base, exist_ok=True)
            eng._pick_local_visual = lambda: None
            eng.generate_voice = lambda text, out_path, lang=None: (_make_wav(Path(out_path), dur=1.2) or True)

            only_static = [_cand("coverr", "st1", "https://cdn.example/static_only.mp4")]
            seen_outro_flags = []

            orig_fetch = eng.fetch_visual_candidates
            def _spy_fetch(query, is_hook=False, is_outro=False, exclude_keys=None, final_text=""):
                seen_outro_flags.append((is_hook, is_outro))
                return "money city skyline sunset", only_static

            def _fake_dl(u, dest, **kw):
                shutil.copy2(static_clip, dest)
                return True, ""

            with patch.object(eng, "fetch_visual_candidates", side_effect=_spy_fetch), \
                 patch("engines.base.download_video_file", side_effect=_fake_dl):
                out_mp4 = tmp / "p13d_outro_fallback.mp4"
                segs = [
                    {"text": "First hook sentence.", "keyword": "wallet"},
                    {"text": "Drop your favorite below!", "keyword": "favorite"},
                ]
                ok, durs = eng.assemble_video(segs, str(out_mp4), "p13d_vid", str(tmp / "work5"))
            _assert(ok and out_mp4.is_file() and out_mp4.stat().st_size > 5000, f"assemble failed: ok={ok}")
            _assert((True, False) in seen_outro_flags and (False, True) in seen_outro_flags, f"missing hook/outro flags: {seen_outro_flags}")
            print(f"    real assemble_video() outro fallback MP4: {out_mp4.stat().st_size} bytes, flags={seen_outro_flags}")

        run_test("5. Weak closing footage falls back safely inside real assemble_video()", test_weak_outro_fallback_assemble)

        # 6. Provider failure -> closing scene query falls back safely without crashing
        def test_provider_failure_safe():
            eng = BaseShortsEngine(niche="money", skip_legacy_upload=True)
            eng.output_base = str(tmp / "out6")
            os.makedirs(eng.output_base, exist_ok=True)
            calls = []
            def _empty(q, per_page=15):
                calls.append(q)
                return []
            with patch("engines.media_providers._PROVIDER_FUNCS", {
                "coverr": _empty,
                "pixabay": _empty,
                "pexels": _empty,
            }):
                fq, cands = eng.fetch_visual_candidates(
                    "subscribe",
                    is_outro=True,
                    final_text="Stay consistent and subscribe!",
                )
            _assert(cands == [] and len(calls) >= 1 and fq, f"unexpected provider failure behavior: {fq}, {cands}, {calls}")

        run_test("6. Provider failure returns gracefully without crashing generation", test_provider_failure_safe)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\nPhase 13D tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
