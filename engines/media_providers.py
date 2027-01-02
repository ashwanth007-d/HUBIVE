"""Stock video provider abstraction for Hubive.

Provider priority (migration setup):
  1. Local asset pool (handled by caller)
  2. Coverr  (primary API provider)
  3. Pixabay (secondary API fallback)
  4. Pexels  (temporary third API fallback during migration)

All API keys are read from environment variables via `parse_env_pool` and are
never hardcoded. Redis caches store JSON arrays of normalized candidate dicts
so deduplication still works on cache hits.
"""

from __future__ import annotations

import json
import os
import re
import threading
from collections import deque
from typing import Callable, Iterable, Optional
from urllib.parse import urlsplit

import requests

COVERR_SEARCH_URL = "https://api.coverr.co/videos"
PIXABAY_SEARCH_URL = "https://pixabay.com/api/videos/"
PEXELS_SEARCH_URL = "https://api.pexels.com/videos/search"

# Coverr URLs include signed ?token=... params, so use a shorter TTL than 24h.
COVERR_CACHE_TTL_SECONDS = 3600
PIXABAY_CACHE_TTL_SECONDS = 86400
PEXELS_CACHE_TTL_SECONDS = 86400

DEFAULT_PROVIDER_ORDER = ("coverr", "pixabay", "pexels")
MIN_VALID_VIDEO_BYTES = 10 * 1024  # 10 KB floor to reject empty/error payloads

_REJECTED_CONTENT_TYPE_PREFIXES = ("text/", "application/json", "application/xml")


def parse_env_pool(env_name: str, fallback_prefix: Optional[str] = None) -> list[str]:
    """Parse a comma-separated (or {a,b}) env var, falling back to PREFIX1..PREFIX9."""
    val = os.getenv(env_name)
    keys: list[str] = []
    if val:
        val = val.strip()
        if val.startswith("{") and val.endswith("}"):
            val = val[1:-1]
        keys = [k.strip() for k in val.split(",") if k.strip()]

    if not keys and fallback_prefix:
        keys = [
            k.strip()
            for k in (os.getenv(f"{fallback_prefix}{i}") for i in range(1, 10))
            if k and k.strip()
        ]
    return keys


def get_coverr_keys() -> list[str]:
    return parse_env_pool("COVERR_API_KEY", fallback_prefix="COVERR_API_KEY")


def get_pixabay_keys() -> list[str]:
    return parse_env_pool("PIXABAY_API_KEY", fallback_prefix="PIXABAY_API_KEY")


def get_pexels_keys() -> list[str]:
    return parse_env_pool("PEXELS", fallback_prefix="PEXELS")


def _normalize_query(query: str) -> str:
    return re.sub(r"\s+", " ", str(query or "").strip().lower())


def build_cache_key(provider: str, query: str) -> str:
    norm = _normalize_query(query).replace(" ", "_")
    return f"cache:stock:{provider}:{norm}"


def _cache_ttl_for(provider: str) -> int:
    if provider == "coverr":
        return COVERR_CACHE_TTL_SECONDS
    if provider == "pixabay":
        return PIXABAY_CACHE_TTL_SECONDS
    return PEXELS_CACHE_TTL_SECONDS


def _make_candidate(
    provider: str,
    raw_id: object,
    url: str,
    width: Optional[int] = None,
    height: Optional[int] = None,
    duration: Optional[float] = None,
    is_vertical: Optional[bool] = None,
) -> Optional[dict]:
    if not url or not str(url).startswith(("http://", "https://")):
        return None
    if raw_id is None or str(raw_id).strip() == "":
        return None

    w = int(width) if width is not None else None
    h = int(height) if height is not None else None
    if is_vertical is None:
        is_vertical = bool(w and h and h > w)

    return {
        "provider": provider,
        "id": f"{provider}:{str(raw_id).strip()}",
        "url": str(url).strip(),
        "width": w,
        "height": h,
        "duration": float(duration) if duration is not None else None,
        "is_vertical": bool(is_vertical),
    }


def parse_coverr_response(data: dict) -> list[dict]:
    """Normalize a Coverr /videos JSON response."""
    hits = data.get("hits") if isinstance(data, dict) else None
    if not isinstance(hits, list):
        return []

    results: list[dict] = []
    for item in hits:
        if not isinstance(item, dict):
            continue
        urls = item.get("urls")
        if not isinstance(urls, dict):
            continue
        link = urls.get("mp4_download") or urls.get("mp4") or ""
        if not link:
            continue

        aspect = str(item.get("aspect_ratio") or "")
        is_vert = item.get("is_vertical")
        if is_vert is None and aspect == "9:16":
            is_vert = True

        cand = _make_candidate(
            provider="coverr",
            raw_id=item.get("id"),
            url=link,
            width=item.get("width"),
            height=item.get("height"),
            duration=item.get("duration"),
            is_vertical=bool(is_vert) if is_vert is not None else None,
        )
        if cand:
            results.append(cand)

    results.sort(key=lambda c: (not c["is_vertical"]))
    return results


def parse_pixabay_response(data: dict) -> list[dict]:
    """Normalize a Pixabay /api/videos/ JSON response."""
    hits = data.get("hits") if isinstance(data, dict) else None
    if not isinstance(hits, list):
        return []

    results: list[dict] = []
    for item in hits:
        if not isinstance(item, dict):
            continue
        videos = item.get("videos")
        if not isinstance(videos, dict):
            continue

        variants = []
        for tier in ("medium", "large", "small", "tiny"):
            vf = videos.get(tier)
            if isinstance(vf, dict) and vf.get("url"):
                variants.append(vf)
        if not variants:
            continue

        def _variant_rank(vf: dict) -> tuple:
            w = int(vf.get("width") or 0)
            h = int(vf.get("height") or 0)
            is_vert = h > w if (w and h) else False
            # Prefer vertical clips first, then resolution closest to 720p target.
            target_diff = abs(w - 720) if is_vert else abs(h - 720)
            if not w and not h:
                target_diff = 9999
            return (not is_vert, target_diff)

        best = min(variants, key=_variant_rank)
        cand = _make_candidate(
            provider="pixabay",
            raw_id=item.get("id"),
            url=best.get("url", ""),
            width=best.get("width"),
            height=best.get("height"),
            duration=item.get("duration"),
        )
        if cand:
            results.append(cand)

    results.sort(key=lambda c: (not c["is_vertical"]))
    return results


def parse_pexels_response(data: dict) -> list[dict]:
    """Normalize a Pexels /videos/search JSON response (temporary fallback)."""
    videos = data.get("videos") if isinstance(data, dict) else None
    if not isinstance(videos, list):
        return []

    results: list[dict] = []
    for item in videos:
        if not isinstance(item, dict):
            continue
        files = item.get("video_files")
        if not isinstance(files, list):
            continue
        valid_files = [f for f in files if isinstance(f, dict) and f.get("link")]
        if not valid_files:
            continue

        best = min(
            valid_files,
            key=lambda x: abs(int(x.get("width") or 0) - 720) if x.get("width") else 9999,
        )
        cand = _make_candidate(
            provider="pexels",
            raw_id=item.get("id"),
            url=best.get("link", ""),
            width=best.get("width"),
            height=best.get("height"),
            duration=item.get("duration"),
        )
        if cand:
            results.append(cand)

    return results


def search_coverr(
    query: str,
    per_page: int = 15,
    api_keys: Optional[Iterable[str]] = None,
    timeout: int = 20,
) -> list[dict]:
    keys = list(api_keys) if api_keys is not None else get_coverr_keys()
    if not keys:
        return []

    q = str(query or "").strip()
    if not q:
        return []

    param_attempts = [
        {"query": q, "filter": "is_vertical:true", "urls": "true", "page_size": per_page},
        {"query": q, "urls": "true", "page_size": per_page},
    ]

    for key in keys:
        headers = {"x-api-key": key}
        key_failed_hard = False
        for params in param_attempts:
            try:
                resp = requests.get(COVERR_SEARCH_URL, headers=headers, params=params, timeout=timeout)
                if resp.status_code in (401, 403, 429):
                    print(f"⚠️ [Coverr] HTTP {resp.status_code} for query='{q}' — rotating key / falling back.")
                    key_failed_hard = True
                    break
                if resp.status_code >= 400:
                    print(f"⚠️ [Coverr] HTTP {resp.status_code} for query='{q}'.")
                    continue
                candidates = parse_coverr_response(resp.json())
                if candidates:
                    return candidates
            except (requests.RequestException, ValueError) as err:
                print(f"⚠️ [Coverr] Request failed for query='{q}': {err}")
                key_failed_hard = True
                break
        if key_failed_hard:
            continue
        # Key responded cleanly with 0 results for both vertical and general search.
        return []
    return []


def search_pixabay(
    query: str,
    per_page: int = 15,
    api_keys: Optional[Iterable[str]] = None,
    timeout: int = 20,
) -> list[dict]:
    keys = list(api_keys) if api_keys is not None else get_pixabay_keys()
    if not keys:
        return []

    q = str(query or "").strip()
    if not q:
        return []

    clamped_per_page = max(3, min(200, int(per_page)))
    for key in keys:
        params = {
            "key": key,
            "q": q,
            "video_type": "film",
            "safesearch": "true",
            "per_page": clamped_per_page,
        }
        try:
            resp = requests.get(PIXABAY_SEARCH_URL, params=params, timeout=timeout)
            if resp.status_code in (400, 401, 403, 429):
                print(f"⚠️ [Pixabay] HTTP {resp.status_code} for query='{q}' — rotating key / falling back.")
                continue
            if resp.status_code >= 400:
                print(f"⚠️ [Pixabay] HTTP {resp.status_code} for query='{q}'.")
                continue
            return parse_pixabay_response(resp.json())
        except (requests.RequestException, ValueError) as err:
            print(f"⚠️ [Pixabay] Request failed for query='{q}': {err}")
            continue
    return []


def search_pexels(
    query: str,
    per_page: int = 15,
    api_keys: Optional[Iterable[str]] = None,
    timeout: int = 20,
) -> list[dict]:
    keys = list(api_keys) if api_keys is not None else get_pexels_keys()
    if not keys:
        return []

    q = str(query or "").strip()
    if not q:
        return []

    for key in keys:
        headers = {"Authorization": key}
        params = {"query": q, "per_page": per_page, "orientation": "portrait"}
        try:
            resp = requests.get(PEXELS_SEARCH_URL, headers=headers, params=params, timeout=timeout)
            if resp.status_code in (401, 403, 429):
                print(f"⚠️ [Pexels] HTTP {resp.status_code} for query='{q}' — rotating key / falling back.")
                continue
            if resp.status_code >= 400:
                print(f"⚠️ [Pexels] HTTP {resp.status_code} for query='{q}'.")
                continue
            return parse_pexels_response(resp.json())
        except (requests.RequestException, ValueError) as err:
            print(f"⚠️ [Pexels] Request failed for query='{q}': {err}")
            continue
    return []


_PROVIDER_FUNCS = {
    "coverr": search_coverr,
    "pixabay": search_pixabay,
    "pexels": search_pexels,
}


def _cache_get_candidates(redis_client, provider: str, query: str) -> Optional[list[dict]]:
    if not redis_client:
        return None
    cache_key = build_cache_key(provider, query)
    try:
        raw = redis_client.get(cache_key)
        if not raw:
            return None
        parsed = json.loads(raw)
        if isinstance(parsed, list) and all(isinstance(x, dict) and x.get("url") and x.get("id") for x in parsed):
            return parsed
    except Exception:
        return None
    return None


def _cache_set_candidates(redis_client, provider: str, query: str, candidates: list[dict]) -> None:
    if not redis_client or not candidates:
        return
    cache_key = build_cache_key(provider, query)
    try:
        redis_client.setex(cache_key, _cache_ttl_for(provider), json.dumps(candidates))
    except Exception:
        pass


def invalidate_cached_provider(redis_client, provider: str, query: str) -> None:
    if not redis_client:
        return
    try:
        redis_client.delete(build_cache_key(provider, query))
    except Exception:
        pass


def build_query_variants(query: str) -> list[str]:
    """Return ordered search queries from specific to broader fallback."""
    norm = _normalize_query(query)
    if not norm:
        return []
    variants = [norm]
    words = norm.split()
    if len(words) > 2:
        shorter = " ".join(words[:2])
        if shorter not in variants:
            variants.append(shorter)
        # Also try dropping a leading niche prefix if the tail is meaningful.
        tail = " ".join(words[1:3])
        if tail and tail not in variants:
            variants.append(tail)
    return variants


def fetch_provider_candidates(
    provider: str,
    query: str,
    redis_client=None,
    per_page: int = 15,
    use_cache: bool = True,
) -> list[dict]:
    """Fetch normalized candidates for a single provider, using Redis cache."""
    fn = _PROVIDER_FUNCS.get(provider)
    if not fn:
        return []

    if use_cache:
        cached = _cache_get_candidates(redis_client, provider, query)
        if cached is not None:
            return cached

    candidates = fn(query, per_page=per_page)
    if use_cache and candidates:
        _cache_set_candidates(redis_client, provider, query, candidates)
    return candidates


def canonicalize_video_url(url: str) -> str:
    """Return a stable canonical URL without signed query tokens or fragments."""
    raw = str(url or "").strip()
    if not raw or not raw.startswith(("http://", "https://")):
        return ""
    try:
        parts = urlsplit(raw)
        path = parts.path.rstrip("/")
        return f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}"
    except Exception:
        return raw.split("?", 1)[0].split("#", 1)[0].rstrip("/").lower()


def candidate_dedupe_keys(cand: dict) -> set[str]:
    """Return stable per-video deduplication keys (asset ID + canonical URL)."""
    keys: set[str] = set()
    if not isinstance(cand, dict):
        return keys
    cid = str(cand.get("id") or "").strip().lower()
    if cid:
        keys.add(f"id:{cid}")
    canon = canonicalize_video_url(cand.get("url", ""))
    if canon:
        keys.add(f"url:{canon}")
    return keys


def fetch_stock_video_candidates(
    query: str,
    redis_client=None,
    per_page: int = 15,
    providers: Iterable[str] = DEFAULT_PROVIDER_ORDER,
    allow_query_fallback: bool = True,
    use_cache: bool = True,
    exclude_keys: Optional[set[str]] = None,
) -> list[dict]:
    """Fetch normalized stock candidates across providers in priority order.

    Deduplicates returned candidates by both asset ID and canonical URL while
    leaving the underlying cache entries untouched. When `exclude_keys` is
    provided and the first query variant only returns already-used assets,
    broader fallback query variants are also checked to find fresh footage.
    """
    queries = build_query_variants(query) if allow_query_fallback else [_normalize_query(query)]
    queries = [q for q in queries if q]
    if not queries:
        return []

    excluded = {str(k).strip().lower() for k in (exclude_keys or set()) if k}
    combined: list[dict] = []
    seen_keys: set[str] = set()
    has_fresh = False

    for q in queries:
        for provider in providers:
            cands = fetch_provider_candidates(
                provider=provider,
                query=q,
                redis_client=redis_client,
                per_page=per_page,
                use_cache=use_cache,
            )
            for c in cands:
                keys = candidate_dedupe_keys(c)
                if not keys or (keys & seen_keys):
                    continue
                seen_keys.update(keys)
                combined.append(c)
                if not excluded or not (keys & excluded):
                    has_fresh = True
        if has_fresh:
            break

    return combined


def pick_next_candidate(
    candidates: list[dict],
    recent_visuals: deque,
    visuals_lock: Optional[threading.Lock] = None,
    attempted_ids: Optional[set[str]] = None,
    used_keys: Optional[set[str]] = None,
) -> Optional[dict]:
    """Thread-safely choose and reserve the next unused candidate.

    Uses both `recent_visuals` (legacy deque) and optional unbounded per-video
    `used_keys` (stable asset IDs + canonical URLs). Falls back to reuse only
    when no unused alternative remains among `candidates`.
    """
    attempted = attempted_ids if attempted_ids is not None else set()

    def _reserve(cand: dict, cid: str, keys: set[str]) -> dict:
        recent_visuals.append(cid)
        attempted.add(cid)
        if used_keys is not None:
            used_keys.update(keys)
        return cand

    def _select() -> Optional[dict]:
        # First pass: strictly unused across segment attempts, recent_visuals, and per-video used_keys.
        for cand in candidates:
            cid = cand.get("id")
            if not cid or cid in attempted:
                continue
            keys = candidate_dedupe_keys(cand)
            if cid in recent_visuals:
                continue
            if used_keys is not None and (keys & used_keys):
                continue
            return _reserve(cand, cid, keys)
        # Second pass: allow reuse only if not yet attempted for this segment.
        for cand in candidates:
            cid = cand.get("id")
            if not cid or cid in attempted:
                continue
            keys = candidate_dedupe_keys(cand)
            return _reserve(cand, cid, keys)
        return None

    if visuals_lock is not None:
        with visuals_lock:
            return _select()
    return _select()


def download_video_file(
    url: str,
    dest_path: str,
    timeout: int = 120,
    min_bytes: int = MIN_VALID_VIDEO_BYTES,
    cancel_check: Optional[Callable[[], None]] = None,
) -> tuple[bool, str]:
    """Stream-download an MP4 URL with HTTP, content-type, and size validation."""
    if not url or not str(url).startswith(("http://", "https://")):
        return False, "Invalid URL"

    try:
        resp = requests.get(url, timeout=timeout, stream=True)
        resp.raise_for_status()

        content_type = str(resp.headers.get("Content-Type") or "").lower().split(";")[0].strip()
        if content_type and content_type.startswith(_REJECTED_CONTENT_TYPE_PREFIXES):
            return False, f"Unexpected Content-Type: {content_type}"

        written = 0
        with open(dest_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
                    written += len(chunk)
                    if cancel_check is not None:
                        cancel_check()

        if written < min_bytes:
            if os.path.exists(dest_path):
                os.remove(dest_path)
            return False, f"Downloaded file too small ({written} bytes < {min_bytes} bytes)"

        return True, ""
    except Exception:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        raise
