"""Isolated Phase 5 verification tests for the OpenRouter AI provider.

Uses mocked httpx transports ONLY — ZERO real HTTP, OpenRouter, Groq, Supabase,
Redis, or S3 calls are made.
"""

from __future__ import annotations

import json
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from backend.ai_provider import (
    AIAuthError,
    AIConfigError,
    AIProviderError,
    AIRateLimitError,
    AITimeoutError,
    OpenRouterProvider,
    generate_text,
    record_ai_usage_to_db,
    redact_secrets,
    strip_json_fences,
)
from backend.db import build_engine, init_db
from backend.models import AIUsageLog


FAKE_KEY = "sk-or-v1-supersecretkey1234567890"


def _make_success_body(content: str, *, model: str = "openai/gpt-4o-mini", cost: float = 0.00042) -> dict:
    return {
        "id": "gen-test-123",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": 240,
            "total_tokens": 360,
            "cost": cost,
        },
    }


def main() -> None:
    # 1. Provider initialization
    p_init = OpenRouterProvider(api_key=FAKE_KEY, model="openai/gpt-4o-mini", max_retries=2, timeout_seconds=30)
    assert p_init.is_configured is True
    assert p_init.base_url == "https://openrouter.ai/api/v1"
    print("TEST_1_PROVIDER_INIT=PASS")

    # 2. Missing API key raises AIConfigError & generate_text falls back safely
    p_empty = OpenRouterProvider(api_key="", model="openai/gpt-4o-mini")
    assert p_empty.is_configured is False
    raised_cfg = False
    try:
        p_empty.complete("hi")
    except AIConfigError:
        raised_cfg = True
    assert raised_cfg is True
    assert generate_text("hi", provider=p_empty) is None
    fb_called = []
    fb_out = generate_text(
        "hi",
        provider=p_empty,
        fallback_fn=lambda pr, jm, sm: (fb_called.append((pr, jm, sm)) or "LEGACY_GROQ_OK"),
    )
    assert fb_out == "LEGACY_GROQ_OK" and fb_called == [("hi", True, None)]
    print("TEST_2_MISSING_KEY_AND_FALLBACK=PASS")

    # 3. Successful completion response (JSON fenced + plain text) + token usage extraction
    seen_headers = {}
    seen_body = {}
    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        seen_body.update(json.loads(request.content.decode("utf-8")))
        fenced = '```json\n{"videos":[{"topic":"t","title":"T","description":"D","segments":[]}]}\n```'
        return httpx.Response(200, json=_make_success_body(fenced))

    p_ok = OpenRouterProvider(api_key=FAKE_KEY, model="openai/gpt-4o-mini", transport=httpx.MockTransport(ok_handler))
    resp = p_ok.complete("Generate money script", json_mode=True, system_message="JSON only")
    assert seen_headers.get("authorization") == f"Bearer {FAKE_KEY}"
    assert seen_body["response_format"] == {"type": "json_object"}
    assert seen_body["messages"][0]["role"] == "system"
    parsed = json.loads(resp.content)
    assert "videos" in parsed
    assert resp.prompt_tokens == 120 and resp.completion_tokens == 240 and resp.total_tokens == 360
    assert resp.estimated_cost_usd == 0.00042
    assert resp.finish_reason == "stop"
    assert strip_json_fences('```json\n{"a": 1}\n```') == '{"a": 1}'
    print("TEST_3_SUCCESS_JSON_AND_USAGE=PASS")

    # 4. Invalid / malformed API responses
    for label, reply in [
        ("bad_json", httpx.Response(200, text="NOT JSON AT ALL")),
        ("empty_choices", httpx.Response(200, json={"choices": []})),
        ("empty_content", httpx.Response(200, json={"choices": [{"message": {"content": "   "}}]})),
    ]:
        p_bad = OpenRouterProvider(
            api_key=FAKE_KEY,
            model="openai/gpt-4o-mini",
            max_retries=0,
            transport=httpx.MockTransport(lambda _r, rep=reply: rep),
        )
        failed = False
        try:
            p_bad.complete("hi", json_mode=False)
        except AIProviderError:
            failed = True
        assert failed is True, label
    print("TEST_4_MALFORMED_RESPONSES=PASS")

    # 5. Timeout with controlled retry -> raises AITimeoutError
    to_calls = {"n": 0}
    sleeps = []
    def timeout_handler(_req: httpx.Request) -> httpx.Response:
        to_calls["n"] += 1
        raise httpx.ReadTimeout("timed out")
    p_to = OpenRouterProvider(
        api_key=FAKE_KEY,
        model="openai/gpt-4o-mini",
        max_retries=2,
        sleep_fn=sleeps.append,
        transport=httpx.MockTransport(timeout_handler),
    )
    raised_to = False
    try:
        p_to.complete("hi", json_mode=False)
    except AITimeoutError:
        raised_to = True
    assert raised_to is True and to_calls["n"] == 3 and len(sleeps) == 2
    print("TEST_5_TIMEOUT_AND_RETRIES=PASS")

    # 6. HTTP 401 -> raises AIAuthError immediately (no retry!) and redacts key
    auth_calls = {"n": 0}
    def auth_handler(_req: httpx.Request) -> httpx.Response:
        auth_calls["n"] += 1
        return httpx.Response(401, json={"error": {"message": f"bad key {FAKE_KEY}"}})
    p_auth = OpenRouterProvider(
        api_key=FAKE_KEY,
        model="openai/gpt-4o-mini",
        max_retries=2,
        sleep_fn=lambda _s: None,
        transport=httpx.MockTransport(auth_handler),
    )
    buf = StringIO()
    with redirect_stdout(buf):
        raised_auth = False
        try:
            p_auth.complete("hi", json_mode=False)
        except AIAuthError as exc:
            raised_auth = True
            assert FAKE_KEY not in str(exc)
    assert raised_auth is True and auth_calls["n"] == 1
    assert FAKE_KEY not in buf.getvalue()
    print("TEST_6_HTTP_401_NO_RETRY_REDACTED=PASS")

    # 7. HTTP 429 retry recovers on attempt 2, and exhausts cleanly when persistent
    rl_calls = {"n": 0}
    rl_sleeps = []
    def rl_recover_handler(_req: httpx.Request) -> httpx.Response:
        rl_calls["n"] += 1
        if rl_calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"}, text="rate limited")
        return httpx.Response(200, json=_make_success_body("Recovered!"))
    p_rl = OpenRouterProvider(
        api_key=FAKE_KEY,
        model="openai/gpt-4o-mini",
        max_retries=2,
        sleep_fn=rl_sleeps.append,
        transport=httpx.MockTransport(rl_recover_handler),
    )
    r_rl = p_rl.complete("hi", json_mode=False)
    assert r_rl.content == "Recovered!" and rl_calls["n"] == 2 and rl_sleeps == [1.0]

    p_rl_fail = OpenRouterProvider(
        api_key=FAKE_KEY,
        model="openai/gpt-4o-mini",
        max_retries=1,
        sleep_fn=lambda _s: None,
        transport=httpx.MockTransport(lambda _r: httpx.Response(429, text="still limited")),
    )
    raised_rl = False
    try:
        p_rl_fail.complete("hi", json_mode=False)
    except AIRateLimitError:
        raised_rl = True
    assert raised_rl is True
    print("TEST_7_HTTP_429_RETRY_AND_EXHAUST=PASS")

    # 8. Secret redaction helper
    raw_leak = f"Authorization: Bearer {FAKE_KEY} and gsk_abcdef1234567890"
    redacted = redact_secrets(raw_leak, (FAKE_KEY,))
    assert FAKE_KEY not in redacted and "gsk_abcdef1234567890" not in redacted
    print("TEST_8_SECRET_REDACTION=PASS")

    # 9. Token usage persistence into isolated temp SQLite ai_usage_logs table
    with tempfile.TemporaryDirectory() as tmp:
        eng = build_engine(f"sqlite:///{(Path(tmp) / 'usage.db').resolve().as_posix()}")
        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        try:
            init_db(eng)
            p_db = OpenRouterProvider(
                api_key=FAKE_KEY,
                model="openai/gpt-4o-mini",
                transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=_make_success_body("DB logged"))),
                usage_recorder=lambda **kw: record_ai_usage_to_db(factory, **kw),
            )
            p_db.complete("track me", json_mode=False)
            with factory() as s:
                logs = s.scalars(select(AIUsageLog)).all()
                assert len(logs) == 1
                assert logs[0].provider == "openrouter"
                assert logs[0].total_tokens == 360
                assert logs[0].estimated_cost_usd == 0.00042
                assert logs[0].status == "ok"
        finally:
            eng.dispose()
    print("TEST_9_USAGE_DB_PERSISTENCE=PASS")

    # 10. Compatibility check with existing niche-generation adapter contract (4 niches)
    for niche in ("money", "healthy_foods", "creepy_story_telling", "custom"):
        out = generate_text(
            f"Generate script for {niche}",
            json_mode=True,
            provider=p_ok,
            fallback_fn=lambda *_a: "SHOULD_NOT_CALL_FALLBACK",
        )
        assert out is not None and "videos" in json.loads(out)
    # Fallback engages when OpenRouter fails
    out_fb = generate_text(
        "money script",
        json_mode=True,
        provider=p_auth,
        fallback_fn=lambda *_a: '{"videos": []}',
    )
    assert out_fb == '{"videos": []}'
    print("TEST_10_NICHE_COMPAT_AND_ADAPTER=PASS")

    print("ALL_PHASE5_OPENROUTER_TESTS=PASS")


if __name__ == "__main__":
    main()
