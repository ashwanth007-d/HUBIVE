#!/usr/bin/env python3
"""Automated unit tests for engines/media_providers.py using mocked API responses.

No network access, real API keys, Redis server, or Supabase credentials required.
Run with:
    python scripts/test_media_providers.py
"""

import json
import os
import sys
import tempfile
import threading
import unittest
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import importlib.util
import requests

_MP_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "engines",
    "media_providers.py",
)
_spec = importlib.util.spec_from_file_location("media_providers", _MP_PATH)
mp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mp)


class FakeResponse:
    def __init__(self, status_code=200, json_data=None, headers=None, chunks=None):
        self.status_code = status_code
        self._json_data = json_data if json_data is not None else {}
        self.headers = headers or {}
        self._chunks = chunks if chunks is not None else []

    def json(self):
        return self._json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"HTTP {self.status_code}")
            err.response = self
            raise err

    def iter_content(self, chunk_size=1024):
        for ch in self._chunks:
            yield ch


class FakeRedis:
    def __init__(self):
        self.store = {}
        self.ttls = {}

    def get(self, key):
        return self.store.get(key)

    def setex(self, key, ttl, val):
        self.store[key] = val
        self.ttls[key] = ttl

    def delete(self, key):
        self.store.pop(key, None)
        self.ttls.pop(key, None)


class TestEnvParsing(unittest.TestCase):
    def test_parse_csv_and_braces_and_numbered_prefix(self):
        with patch.dict(os.environ, {"TEST_KEY": "{k1, k2 , k3}"}, clear=False):
            self.assertEqual(mp.parse_env_pool("TEST_KEY"), ["k1", "k2", "k3"])

        with patch.dict(os.environ, {"TEST_KEY": "", "TEST_KEY1": "a", "TEST_KEY2": "b"}, clear=False):
            self.assertEqual(mp.parse_env_pool("TEST_KEY", fallback_prefix="TEST_KEY"), ["a", "b"])


class TestNormalization(unittest.TestCase):
    def test_coverr_normalization_prefers_mp4_download_and_skips_missing_urls(self):
        data = {
            "hits": [
                {
                    "id": "S1YbPl1NfI",
                    "duration": 10,
                    "is_vertical": True,
                    "aspect_ratio": "9:16",
                    "urls": {
                        "mp4": "https://storage.coverr.co/stream.mp4?token=abc",
                        "mp4_download": "https://storage.coverr.co/dl.mp4?token=abc",
                    },
                },
                {"id": "no-urls-id", "duration": 8},
                {
                    "id": "land1",
                    "duration": 12,
                    "is_vertical": False,
                    "urls": {"mp4": "https://storage.coverr.co/land.mp4?token=xyz"},
                },
            ]
        }
        cands = mp.parse_coverr_response(data)
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["id"], "coverr:S1YbPl1NfI")
        self.assertEqual(cands[0]["url"], "https://storage.coverr.co/dl.mp4?token=abc")
        self.assertTrue(cands[0]["is_vertical"])
        self.assertEqual(cands[1]["id"], "coverr:land1")
        self.assertFalse(cands[1]["is_vertical"])

    def test_pixabay_normalization_prefers_portrait_then_720p(self):
        data = {
            "hits": [
                {
                    "id": 1001,
                    "duration": 15,
                    "videos": {
                        "large": {"url": "https://cdn.pixabay.com/land_1080.mp4", "width": 1920, "height": 1080},
                        "medium": {"url": "https://cdn.pixabay.com/land_720.mp4", "width": 1280, "height": 720},
                    },
                },
                {
                    "id": 1002,
                    "duration": 9,
                    "videos": {
                        "medium": {"url": "https://cdn.pixabay.com/port_720.mp4", "width": 720, "height": 1280},
                        "tiny": {"url": "https://cdn.pixabay.com/port_360.mp4", "width": 360, "height": 640},
                    },
                },
            ]
        }
        cands = mp.parse_pixabay_response(data)
        self.assertEqual(len(cands), 2)
        self.assertEqual(cands[0]["id"], "pixabay:1002")
        self.assertEqual(cands[0]["url"], "https://cdn.pixabay.com/port_720.mp4")
        self.assertTrue(cands[0]["is_vertical"])
        self.assertEqual(cands[1]["id"], "pixabay:1001")
        self.assertEqual(cands[1]["url"], "https://cdn.pixabay.com/land_720.mp4")

    def test_pexels_normalization_prefixes_id_and_picks_closest_720(self):
        data = {
            "videos": [
                {
                    "id": 1001,
                    "duration": 11,
                    "video_files": [
                        {"link": "https://videos.pexels.com/1080.mp4", "width": 1080, "height": 1920},
                        {"link": "https://videos.pexels.com/720.mp4", "width": 720, "height": 1280},
                    ],
                }
            ]
        }
        cands = mp.parse_pexels_response(data)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["id"], "pexels:1001")
        self.assertEqual(cands[0]["url"], "https://videos.pexels.com/720.mp4")
        self.assertTrue(cands[0]["is_vertical"])


class TestFallbackAndCache(unittest.TestCase):
    def test_coverr_vertical_empty_retries_general_and_uses_urls_true(self):
        calls = []

        def fake_get(url, headers=None, params=None, timeout=None):
            calls.append((url, headers, dict(params or {})))
            if params.get("filter") == "is_vertical:true":
                return FakeResponse(200, {"hits": []})
            return FakeResponse(
                200,
                {"hits": [{"id": "gen1", "urls": {"mp4": "https://storage.coverr.co/gen1.mp4?token=1"}}]},
            )

        with patch.object(mp.requests, "get", side_effect=fake_get):
            cands = mp.search_coverr("money cash", api_keys=["coverr-test-key"])

        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["id"], "coverr:gen1")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][1], {"x-api-key": "coverr-test-key"})
        self.assertEqual(calls[0][2]["urls"], "true")
        self.assertEqual(calls[0][2]["filter"], "is_vertical:true")
        self.assertNotIn("filter", calls[1][2])

    def test_provider_priority_coverr_then_pixabay_then_pexels_and_cache_ttls(self):
        fake_redis = FakeRedis()

        def fake_get(url, headers=None, params=None, timeout=None):
            if url == mp.COVERR_SEARCH_URL:
                return FakeResponse(429, {})
            if url == mp.PIXABAY_SEARCH_URL:
                return FakeResponse(
                    200,
                    {
                        "hits": [
                            {
                                "id": 55,
                                "duration": 10,
                                "videos": {
                                    "medium": {"url": "https://cdn.pixabay.com/55.mp4", "width": 720, "height": 1280}
                                },
                            }
                        ]
                    },
                )
            if url == mp.PEXELS_SEARCH_URL:
                return FakeResponse(
                    200,
                    {
                        "videos": [
                            {
                                "id": 99,
                                "duration": 10,
                                "video_files": [{"link": "https://videos.pexels.com/99.mp4", "width": 720, "height": 1280}],
                            }
                        ]
                    },
                )
            raise AssertionError(f"Unexpected URL: {url}")

        env = {
            "COVERR_API_KEY": "c-key",
            "PIXABAY_API_KEY": "px-key",
            "PEXELS": "p-key",
        }
        with patch.dict(os.environ, env, clear=False), patch.object(mp.requests, "get", side_effect=fake_get):
            cands = mp.fetch_stock_video_candidates("money cash", redis_client=fake_redis)

        providers = [c["provider"] for c in cands]
        self.assertEqual(providers, ["pixabay", "pexels"])
        self.assertEqual(fake_redis.ttls[mp.build_cache_key("pixabay", "money cash")], 86400)
        self.assertEqual(fake_redis.ttls[mp.build_cache_key("pexels", "money cash")], 86400)

    def test_coverr_cache_uses_short_ttl_and_preserves_dedup_list(self):
        fake_redis = FakeRedis()
        coverr_payload = {
            "hits": [
                {"id": "c1", "is_vertical": True, "urls": {"mp4": "https://storage.coverr.co/1.mp4?token=a"}},
                {"id": "c2", "is_vertical": True, "urls": {"mp4": "https://storage.coverr.co/2.mp4?token=b"}},
            ]
        }
        get_mock = MagicMock(return_value=FakeResponse(200, coverr_payload))
        with patch.dict(os.environ, {"COVERR_API_KEY": "c-key", "PIXABAY_API_KEY": "", "PEXELS": ""}, clear=False), \
             patch.object(mp.requests, "get", get_mock):
            first = mp.fetch_stock_video_candidates("dark forest", redis_client=fake_redis)
            second = mp.fetch_stock_video_candidates("dark forest", redis_client=fake_redis)

        self.assertEqual(get_mock.call_count, 1)
        self.assertEqual(fake_redis.ttls[mp.build_cache_key("coverr", "dark forest")], 3600)
        self.assertEqual([c["id"] for c in first], ["coverr:c1", "coverr:c2"])
        self.assertEqual([c["id"] for c in second], ["coverr:c1", "coverr:c2"])

    def test_thread_safe_dedup_assigns_unique_candidates_across_threads(self):
        candidates = [
            {"provider": "coverr", "id": f"coverr:{i}", "url": f"https://example.com/{i}.mp4"}
            for i in range(6)
        ]
        recent = deque(maxlen=15)
        lock = threading.Lock()

        with ThreadPoolExecutor(max_workers=4) as ex:
            picks = list(ex.map(lambda _: mp.pick_next_candidate(candidates, recent, lock), range(6)))

        picked_ids = [p["id"] for p in picks if p is not None]
        self.assertEqual(len(picked_ids), 6)
        self.assertEqual(len(set(picked_ids)), 6)

    def test_all_providers_missing_returns_empty_list(self):
        with patch.dict(os.environ, {"COVERR_API_KEY": "", "PIXABAY_API_KEY": "", "PEXELS": ""}, clear=False):
            cands = mp.fetch_stock_video_candidates("healthy food", redis_client=None)
        self.assertEqual(cands, [])


class TestDownloadValidation(unittest.TestCase):
    def test_rejects_html_content_type(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "clip.mp4")
            resp = FakeResponse(200, headers={"Content-Type": "text/html"}, chunks=[b"x" * 20000])
            with patch.object(mp.requests, "get", return_value=resp):
                ok, reason = mp.download_video_file("https://example.com/clip.mp4", dest)
            self.assertFalse(ok)
            self.assertIn("Content-Type", reason)
            self.assertFalse(os.path.exists(dest))

    def test_rejects_tiny_file_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "tiny.mp4")
            resp = FakeResponse(200, headers={"Content-Type": "video/mp4"}, chunks=[b"short"])
            with patch.object(mp.requests, "get", return_value=resp):
                ok, reason = mp.download_video_file("https://example.com/tiny.mp4", dest)
            self.assertFalse(ok)
            self.assertIn("too small", reason)
            self.assertFalse(os.path.exists(dest))

    def test_rejects_http_403_and_cleans_up(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "forbidden.mp4")
            resp = FakeResponse(403, headers={"Content-Type": "video/mp4"})
            with patch.object(mp.requests, "get", return_value=resp):
                with self.assertRaises(requests.HTTPError):
                    mp.download_video_file("https://example.com/forbidden.mp4", dest)
            self.assertFalse(os.path.exists(dest))

    def test_accepts_valid_video_stream(self):
        with tempfile.TemporaryDirectory() as td:
            dest = os.path.join(td, "ok.mp4")
            data = b"\x00" * 15000
            resp = FakeResponse(200, headers={"Content-Type": "video/mp4"}, chunks=[data])
            with patch.object(mp.requests, "get", return_value=resp):
                ok, reason = mp.download_video_file("https://example.com/ok.mp4", dest)
            self.assertTrue(ok)
            self.assertEqual(reason, "")
            self.assertEqual(os.path.getsize(dest), 15000)


if __name__ == "__main__":
    unittest.main(verbosity=2)
