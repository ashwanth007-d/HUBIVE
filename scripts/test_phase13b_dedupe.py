"""Phase 13B focused mocked tests for per-video duplicate stock footage prevention.

Zero live API calls, zero modifications to existing videos, databases, or configs.
"""

from __future__ import annotations

import os
import sys
import tempfile
import shutil
import threading
import wave
from collections import deque
from pathlib import Path
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from backend.media_cache import SQLiteMediaCache  # noqa: E402
from backend.migrations.runner import run_migrations  # noqa: E402
from engines.base import BaseShortsEngine  # noqa: E402
from engines.media_providers import (  # noqa: E402
    candidate_dedupe_keys,
    canonicalize_video_url,
    fetch_stock_video_candidates,
    pick_next_candidate,
)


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
        "duration": 8.0,
        "is_vertical": True,
    }


def _make_wav(path: Path, dur: float = 0.5) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(44100)
        wf.writeframes(b"\x00" * int(44100 * dur) * 4)


def main() -> None:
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

    # 1. Duplicate asset returned twice by a provider (same ID OR same canonical URL w/ different signed token)
    def test_duplicate_returned_twice():
        c1 = _cand("coverr", "101", "https://cdn.coverr.co/videos/skyline.mp4?token=abc&exp=1")
        c1_dup_token = _cand("coverr", "101", "https://cdn.coverr.co/videos/skyline.mp4?token=xyz&exp=2")
        c1_dup_url = _cand("coverr", "999", "https://cdn.coverr.co/videos/skyline.mp4?token=diff")
        c2 = _cand("coverr", "102", "https://cdn.coverr.co/videos/wallet.mp4?token=1")

        _assert(
            canonicalize_video_url(c1["url"]) == canonicalize_video_url(c1_dup_url["url"]),
            "signed query tokens must canonicalize to the same URL",
        )

        with patch("engines.media_providers._PROVIDER_FUNCS", {
            "coverr": lambda q, per_page=15: [c1, c1_dup_token, c1_dup_url, c2],
            "pixabay": lambda q, per_page=15: [],
            "pexels": lambda q, per_page=15: [],
        }):
            res = fetch_stock_video_candidates("money city", allow_query_fallback=False, use_cache=False)
        _assert([c["id"] for c in res] == ["coverr:101", "coverr:102"], f"unexpected deduped list: {res}")

    run_test("1. Duplicate ID and signed-token URL duplicates removed within provider", test_duplicate_returned_twice)

    # 2. Different assets selected for different scenes (even beyond deque maxlen=15!)
    def test_different_assets_across_scenes():
        recent = deque(maxlen=2)  # Intentionally tiny to prove used_keys protects > maxlen!
        used = set()
        lock = threading.Lock()
        pool = [_cand("coverr", str(i), f"https://cdn.coverr.co/v/{i}.mp4") for i in range(6)]
        chosen_ids = []
        for _ in range(6):
            picked = pick_next_candidate(pool, recent, lock, attempted_ids=set(), used_keys=used)
            _assert(picked is not None, "expected a candidate")
            chosen_ids.append(picked["id"])
        _assert(len(set(chosen_ids)) == 6, f"expected 6 unique scenes, got {chosen_ids}")

    run_test("2. Different assets selected for all scenes even past deque maxlen", test_different_assets_across_scenes)

    # 3. Duplicate detection across provider fallbacks + fallback query expansion when first query only returns used asset
    def test_cross_provider_and_query_fallback():
        shared_url = "https://cdn.shared.example/clip/city.mp4"
        coverr_clip = _cand("coverr", "c1", f"{shared_url}?sig=aaa")
        pixabay_dup = _cand("pixabay", "p1", f"{shared_url}?sig=bbb")
        pexels_fresh = _cand("pexels", "x1", "https://cdn.pexels.example/clip/coins.mp4")

        def _coverr(q, per_page=15):
            return [coverr_clip]

        def _pixabay(q, per_page=15):
            return [pixabay_dup] if "wealth" in q else [pixabay_dup]

        def _pexels(q, per_page=15):
            return [pexels_fresh] if q == "money wealth" else []

        with patch("engines.media_providers._PROVIDER_FUNCS", {
            "coverr": _coverr,
            "pixabay": _pixabay,
            "pexels": _pexels,
        }):
            # Specific query only returns already-used coverr_clip (and pixabay mirror with same canonical URL);
            # broader fallback query "money wealth" returns fresh pexels_fresh!
            exclude = candidate_dedupe_keys(coverr_clip)
            res = fetch_stock_video_candidates(
                "money wealth skyline",
                allow_query_fallback=True,
                use_cache=False,
                exclude_keys=exclude,
            )
            picked = pick_next_candidate(res, deque(maxlen=15), threading.Lock(), used_keys=set(exclude))
        _assert(picked is not None and picked["id"] == "pexels:x1", f"expected fresh pexels:x1, got {picked}")

    run_test("3. Cross-provider canonical URL dedupe + broader query fallback for fresh asset", test_cross_provider_and_query_fallback)

    # 4. No alternative footage available -> gracefully allows reuse instead of failing
    def test_reuse_when_exhausted():
        only = _cand("coverr", "only1", "https://cdn.coverr.co/only1.mp4")
        recent = deque(maxlen=15)
        used = set()
        lock = threading.Lock()
        first = pick_next_candidate([only], recent, lock, attempted_ids=set(), used_keys=used)
        second = pick_next_candidate([only], recent, lock, attempted_ids=set(), used_keys=used)
        _assert(first is not None and second is not None, "must allow reuse when no alternatives exist")
        _assert(first["id"] == second["id"] == "coverr:only1", f"unexpected reuse result: {first}, {second}")

    run_test("4. Graceful reuse when no alternative footage exists", test_reuse_when_exhausted)

    # 5. Provider failure and fallback order preserved (Coverr -> Pixabay -> Pexels)
    def test_provider_order_and_failure():
        calls = []
        def _coverr_fail(q, per_page=15):
            calls.append("coverr")
            return []  # simulates failure/empty
        def _pixabay_ok(q, per_page=15):
            calls.append("pixabay")
            return [_cand("pixabay", "77", "https://cdn.pixabay.example/77.mp4")]
        def _pexels_ok(q, per_page=15):
            calls.append("pexels")
            return [_cand("pexels", "88", "https://cdn.pexels.example/88.mp4")]

        with patch("engines.media_providers._PROVIDER_FUNCS", {
            "coverr": _coverr_fail,
            "pixabay": _pixabay_ok,
            "pexels": _pexels_ok,
        }):
            res = fetch_stock_video_candidates("healthy salad", allow_query_fallback=False, use_cache=False)
        _assert(calls == ["coverr", "pixabay", "pexels"], f"provider order broken: {calls}")
        _assert([c["id"] for c in res] == ["pixabay:77", "pexels:88"], f"unexpected fallback results: {res}")

    run_test("5. Provider fallback order (Coverr -> Pixabay -> Pexels) preserved", test_provider_order_and_failure)

    # 6. SQLite media cache regression: cached raw list intact & dedupe happens cleanly at selection time
    def test_media_cache_regression():
        tmp = Path(tempfile.mkdtemp(prefix="hubive_p13b_"))
        db_file = tmp / "cache.db"
        eng_db = create_engine(f"sqlite:///{db_file.as_posix()}", future=True)
        run_migrations(eng_db)
        fac = sessionmaker(bind=eng_db, expire_on_commit=False)
        cache = SQLiteMediaCache(fac)

        call_count = {"coverr": 0}
        pool = [
            _cand("coverr", "a1", "https://cdn.coverr.co/a1.mp4"),
            _cand("coverr", "a2", "https://cdn.coverr.co/a2.mp4"),
        ]

        def _coverr(q, per_page=15):
            call_count["coverr"] += 1
            return pool

        try:
            with patch("engines.media_providers._PROVIDER_FUNCS", {
                "coverr": _coverr,
                "pixabay": lambda q, per_page=15: [],
                "pexels": lambda q, per_page=15: [],
            }):
                # First video populates cache and uses a1
                r1 = fetch_stock_video_candidates("finance", redis_client=cache, allow_query_fallback=False)
                _assert(call_count["coverr"] == 1 and len(r1) == 2, f"unexpected first fetch: {call_count}, {r1}")
                used_job1 = set()
                p1 = pick_next_candidate(r1, deque(maxlen=15), used_keys=used_job1)
                # Second scene in SAME video hits cache (no extra API call) and skips a1 -> gets a2!
                r2 = fetch_stock_video_candidates("finance", redis_client=cache, allow_query_fallback=False, exclude_keys=used_job1)
                _assert(call_count["coverr"] == 1, "should reuse SQLite media cache!")
                p2 = pick_next_candidate(r2, deque(maxlen=15), used_keys=used_job1)
                _assert(p1["id"] == "coverr:a1" and p2["id"] == "coverr:a2", f"expected a1 then a2, got {p1}, {p2}")

                # A DIFFERENT job starts with empty used_keys -> cache still serves a1 (NOT globally blocked!)
                used_job2 = set()
                r3 = fetch_stock_video_candidates("finance", redis_client=cache, allow_query_fallback=False, exclude_keys=used_job2)
                p3 = pick_next_candidate(r3, deque(maxlen=15), used_keys=used_job2)
                _assert(p3["id"] == "coverr:a1", f"different job should still be allowed to use a1, got {p3}")
        finally:
            eng_db.dispose()
            shutil.rmtree(tmp, ignore_errors=True)

    run_test("6. SQLite media cache preserved & dedupe stays strictly per-video (not global)", test_media_cache_regression)

    print(f"\nPhase 13B tests: {passed} passed, {failed} failed")
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
