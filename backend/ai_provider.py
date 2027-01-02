"""Centralized OpenRouter AI provider for HUBIVE.

Features:
- Reads OPENROUTER_API_KEY exclusively from backend environment/settings.
- Uses httpx with configurable timeouts and controlled retries.
- Redacts API keys and Bearer tokens from all logs and error messages.
- Extracts token usage and cost metadata (when provided by OpenRouter).
- Supports optional SQLite/PostgreSQL usage logging via `ai_usage_logs`.
- Provides `generate_text()` adapter compatible with legacy `call_groq()`
  callers, with optional fallback function during migration.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

import httpx

from backend.config import settings

_BEARER_RE = re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE)
_OPENROUTER_KEY_RE = re.compile(r"sk-or-[A-Za-z0-9_\-]{8,}", re.IGNORECASE)
_GROQ_KEY_RE = re.compile(r"gsk_[A-Za-z0-9]{8,}")

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class AIProviderError(RuntimeError):
    """Base error for AI provider failures."""


class AIConfigError(AIProviderError):
    """Raised when required provider configuration (e.g. API key) is missing."""


class AIAuthError(AIProviderError):
    """Raised on HTTP 401/403 authentication or authorization failures."""


class AIRateLimitError(AIProviderError):
    """Raised when HTTP 429 rate limits persist after retries."""


class AITimeoutError(AIProviderError):
    """Raised when requests time out across all attempts."""


@dataclass(frozen=True)
class AIResponse:
    content: str
    provider: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: Optional[float] = None
    latency_ms: int = 0
    finish_reason: Optional[str] = None


def redact_secrets(text: Any, extra_secrets: tuple[str, ...] = ()) -> str:
    """Mask API keys and Bearer tokens before logging or returning error strings."""
    cleaned = "" if text is None else str(text)
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _BEARER_RE.sub("Bearer [REDACTED]", cleaned)
    cleaned = _OPENROUTER_KEY_RE.sub("sk-or-[REDACTED]", cleaned)
    cleaned = _GROQ_KEY_RE.sub("gsk_[REDACTED]", cleaned)
    return cleaned


def strip_json_fences(content: str) -> str:
    """Strip surrounding ```json ... ``` Markdown fences when present."""
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return text


def _log_ai_event(
    event: str,
    *,
    extra_secrets: tuple[str, ...] = (),
    **fields: Any,
) -> None:
    safe_fields: dict[str, Any] = {
        "event": event,
        "ts": datetime.now(timezone.utc).isoformat(),
    }
    for key, value in fields.items():
        if isinstance(value, str):
            safe_fields[key] = redact_secrets(value, extra_secrets)
        else:
            safe_fields[key] = value
    try:
        print(json.dumps(safe_fields, ensure_ascii=True))
    except Exception:
        print(f"[ai_event] {event}")


def _parse_retry_after(header_value: Optional[str]) -> Optional[float]:
    if not header_value:
        return None
    try:
        delay = float(header_value.strip())
        return min(max(0.0, delay), 10.0)
    except ValueError:
        return None


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def record_ai_usage_to_db(
    session_factory: Any,
    *,
    provider: str,
    model: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    estimated_cost_usd: Optional[float] = None,
    latency_ms: int = 0,
    status: str = "ok",
    error_message: Optional[str] = None,
    job_id: Optional[str] = None,
) -> None:
    """Persist AI usage metadata into `ai_usage_logs` safely without breaking generation."""
    from backend.models import AIUsageLog

    try:
        with session_factory() as session:
            session.add(
                AIUsageLog(
                    job_id=job_id,
                    provider=provider,
                    model=model,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    total_tokens=total_tokens,
                    estimated_cost_usd=estimated_cost_usd,
                    latency_ms=latency_ms,
                    status=status,
                    error_message=redact_secrets(error_message) if error_message else None,
                )
            )
            session.commit()
    except Exception as exc:
        _log_ai_event("ai_usage_log_failed", error=str(exc))


class OpenRouterProvider:
    """HTTP client wrapper for OpenRouter's Chat Completions API."""

    def __init__(
        self,
        *,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        transport: Optional[httpx.BaseTransport] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        usage_recorder: Optional[Callable[..., None]] = None,
    ) -> None:
        self.api_key = (settings.openrouter_api_key if api_key is None else api_key).strip()
        self.model = (settings.openrouter_model if model is None else model).strip()
        self.base_url = (settings.openrouter_base_url if base_url is None else base_url).strip().rstrip("/")
        self.timeout_seconds = float(
            settings.openrouter_timeout_seconds if timeout_seconds is None else timeout_seconds
        )
        self.max_retries = max(
            0,
            int(settings.openrouter_max_retries if max_retries is None else max_retries),
        )
        self._transport = transport
        self._sleep = sleep_fn
        self._usage_recorder = usage_recorder

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key and self.model and self.base_url)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": settings.backend_url or "http://127.0.0.1:8000",
            "X-Title": "HUBIVE",
        }

    def _build_payload(
        self,
        prompt: str,
        *,
        json_mode: bool,
        system_message: Optional[str],
        include_response_format: bool,
        model_override: Optional[str] = None,
    ) -> dict[str, Any]:
        messages: list[dict[str, str]] = []
        if system_message:
            messages.append({"role": "system", "content": system_message})
        messages.append({"role": "user", "content": prompt})

        payload: dict[str, Any] = {
            "model": (model_override or self.model).strip(),
            "messages": messages,
        }
        if json_mode and include_response_format:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _parse_response(self, raw_text: str, *, latency_ms: int, fallback_model: str) -> AIResponse:
        try:
            data = json.loads(raw_text)
        except (ValueError, TypeError) as exc:
            raise AIProviderError(f"OpenRouter returned invalid JSON: {exc}") from exc

        if not isinstance(data, dict):
            raise AIProviderError("OpenRouter returned a non-object JSON response.")

        if "error" in data and not data.get("choices"):
            err_obj = data["error"]
            err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
            raise AIProviderError(
                redact_secrets(f"OpenRouter API error: {err_msg}", (self.api_key,))
            )

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise AIProviderError("OpenRouter response missing choices.")

        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise AIProviderError("OpenRouter response contained empty message content.")

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        prompt_tokens = _safe_int(usage.get("prompt_tokens"))
        completion_tokens = _safe_int(usage.get("completion_tokens"))
        total_tokens = _safe_int(usage.get("total_tokens"), prompt_tokens + completion_tokens)
        estimated_cost = _safe_float(usage.get("cost"))
        finish_reason = first.get("finish_reason")
        model_used = str(data.get("model") or fallback_model)

        return AIResponse(
            content=content,
            provider="openrouter",
            model=model_used,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            estimated_cost_usd=estimated_cost,
            latency_ms=latency_ms,
            finish_reason=str(finish_reason) if finish_reason is not None else None,
        )

    def _emit_usage(
        self,
        *,
        model: str,
        latency_ms: int,
        status: str,
        job_id: Optional[str],
        response: Optional[AIResponse] = None,
        error_message: Optional[str] = None,
    ) -> None:
        if self._usage_recorder is None:
            return
        try:
            self._usage_recorder(
                provider="openrouter",
                model=response.model if response else model,
                prompt_tokens=response.prompt_tokens if response else 0,
                completion_tokens=response.completion_tokens if response else 0,
                total_tokens=response.total_tokens if response else 0,
                estimated_cost_usd=response.estimated_cost_usd if response else None,
                latency_ms=latency_ms,
                status=status,
                error_message=redact_secrets(error_message, (self.api_key,)) if error_message else None,
                job_id=job_id,
            )
        except Exception:
            pass

    def complete(
        self,
        prompt: str,
        *,
        json_mode: bool = True,
        system_message: Optional[str] = None,
        model: Optional[str] = None,
        job_id: Optional[str] = None,
    ) -> AIResponse:
        if not self.api_key:
            raise AIConfigError(
                "OPENROUTER_API_KEY is not configured in the backend environment."
            )
        if not self.model and not model:
            raise AIConfigError("OPENROUTER_MODEL is not configured.")

        endpoint = f"{self.base_url}/chat/completions"
        target_model = (model or self.model).strip()
        include_response_format = bool(json_mode)
        total_attempts = self.max_retries + 1
        last_error: Optional[AIProviderError] = None

        with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
            for attempt in range(1, total_attempts + 1):
                payload = self._build_payload(
                    prompt,
                    json_mode=json_mode,
                    system_message=system_message,
                    include_response_format=include_response_format,
                    model_override=target_model,
                )
                t0 = time.monotonic()
                try:
                    resp = client.post(endpoint, headers=self._headers(), json=payload)
                    latency_ms = int((time.monotonic() - t0) * 1000)
                except httpx.TimeoutException as exc:
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    err_msg = redact_secrets(f"OpenRouter request timed out after {self.timeout_seconds}s: {exc}", (self.api_key,))
                    last_error = AITimeoutError(err_msg)
                    _log_ai_event(
                        "openrouter_timeout",
                        extra_secrets=(self.api_key,),
                        job_id=job_id,
                        model=target_model,
                        attempt=attempt,
                        latency_ms=latency_ms,
                    )
                    if attempt < total_attempts:
                        self._sleep(min(0.5 * (2 ** (attempt - 1)), 5.0))
                        continue
                    self._emit_usage(model=target_model, latency_ms=latency_ms, status="error", job_id=job_id, error_message=err_msg)
                    raise last_error from exc
                except httpx.RequestError as exc:
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    err_msg = redact_secrets(f"OpenRouter connection error: {exc}", (self.api_key,))
                    last_error = AIProviderError(err_msg)
                    _log_ai_event(
                        "openrouter_connection_error",
                        extra_secrets=(self.api_key,),
                        job_id=job_id,
                        model=target_model,
                        attempt=attempt,
                        error=err_msg,
                    )
                    if attempt < total_attempts:
                        self._sleep(min(0.5 * (2 ** (attempt - 1)), 5.0))
                        continue
                    self._emit_usage(model=target_model, latency_ms=latency_ms, status="error", job_id=job_id, error_message=err_msg)
                    raise last_error from exc

                status_code = resp.status_code

                if status_code in (401, 403):
                    err_msg = f"OpenRouter authentication failed (HTTP {status_code}). Check OPENROUTER_API_KEY."
                    _log_ai_event(
                        "openrouter_auth_failed",
                        extra_secrets=(self.api_key,),
                        job_id=job_id,
                        model=target_model,
                        status_code=status_code,
                    )
                    self._emit_usage(model=target_model, latency_ms=latency_ms, status="error", job_id=job_id, error_message=err_msg)
                    raise AIAuthError(err_msg)

                if status_code == 400 and include_response_format and "response_format" in (resp.text or "").lower():
                    # Some OpenRouter models do not support response_format=json_object.
                    include_response_format = False
                    _log_ai_event(
                        "openrouter_retry_without_response_format",
                        extra_secrets=(self.api_key,),
                        job_id=job_id,
                        model=target_model,
                    )
                    if attempt < total_attempts:
                        continue

                if status_code in RETRYABLE_STATUS_CODES:
                    safe_body = redact_secrets((resp.text or "")[:300], (self.api_key,))
                    if status_code == 429:
                        last_error = AIRateLimitError(f"OpenRouter rate limit hit (HTTP 429): {safe_body}")
                    else:
                        last_error = AIProviderError(f"OpenRouter temporary error (HTTP {status_code}): {safe_body}")
                    _log_ai_event(
                        "openrouter_retryable_error",
                        extra_secrets=(self.api_key,),
                        job_id=job_id,
                        model=target_model,
                        attempt=attempt,
                        status_code=status_code,
                    )
                    if attempt < total_attempts:
                        retry_after = _parse_retry_after(resp.headers.get("retry-after"))
                        delay = retry_after if retry_after is not None else min(0.5 * (2 ** (attempt - 1)), 5.0)
                        self._sleep(delay)
                        continue
                    self._emit_usage(model=target_model, latency_ms=latency_ms, status="error", job_id=job_id, error_message=str(last_error))
                    raise last_error

                if status_code < 200 or status_code >= 300:
                    safe_body = redact_secrets((resp.text or "")[:300], (self.api_key,))
                    err_msg = f"OpenRouter request failed (HTTP {status_code}): {safe_body}"
                    self._emit_usage(model=target_model, latency_ms=latency_ms, status="error", job_id=job_id, error_message=err_msg)
                    raise AIProviderError(err_msg)

                try:
                    ai_resp = self._parse_response(
                        resp.text, latency_ms=latency_ms, fallback_model=target_model
                    )
                except AIProviderError as parse_err:
                    self._emit_usage(model=target_model, latency_ms=latency_ms, status="error", job_id=job_id, error_message=str(parse_err))
                    raise

                content = strip_json_fences(ai_resp.content) if json_mode else ai_resp.content
                final_resp = AIResponse(
                    content=content,
                    provider=ai_resp.provider,
                    model=ai_resp.model,
                    prompt_tokens=ai_resp.prompt_tokens,
                    completion_tokens=ai_resp.completion_tokens,
                    total_tokens=ai_resp.total_tokens,
                    estimated_cost_usd=ai_resp.estimated_cost_usd,
                    latency_ms=ai_resp.latency_ms,
                    finish_reason=ai_resp.finish_reason,
                )
                _log_ai_event(
                    "openrouter_completion_ok",
                    extra_secrets=(self.api_key,),
                    job_id=job_id,
                    model=final_resp.model,
                    prompt_tokens=final_resp.prompt_tokens,
                    completion_tokens=final_resp.completion_tokens,
                    total_tokens=final_resp.total_tokens,
                    cost_usd=final_resp.estimated_cost_usd,
                    latency_ms=final_resp.latency_ms,
                    finish_reason=final_resp.finish_reason,
                )
                self._emit_usage(
                    model=final_resp.model,
                    latency_ms=final_resp.latency_ms,
                    status="ok",
                    job_id=job_id,
                    response=final_resp,
                )
                return final_resp

        raise last_error or AIProviderError("OpenRouter completion failed.")


def generate_text(
    prompt: str,
    *,
    json_mode: bool = True,
    system_message: Optional[str] = None,
    job_id: Optional[str] = None,
    provider: Optional[OpenRouterProvider] = None,
    fallback_fn: Optional[Callable[[str, bool, Optional[str]], Optional[str]]] = None,
) -> Optional[str]:
    """Generate text via OpenRouter (default), optionally falling back to legacy Groq."""
    active_provider = provider or OpenRouterProvider()
    if active_provider.is_configured:
        try:
            resp = active_provider.complete(
                prompt,
                json_mode=json_mode,
                system_message=system_message,
                job_id=job_id,
            )
            return resp.content
        except AIProviderError as exc:
            _log_ai_event(
                "openrouter_failed_attempting_fallback",
                extra_secrets=(active_provider.api_key,),
                job_id=job_id,
                error=str(exc),
                has_fallback=bool(fallback_fn),
            )
    else:
        _log_ai_event(
            "openrouter_not_configured",
            job_id=job_id,
            has_fallback=bool(fallback_fn),
        )

    if fallback_fn is not None:
        return fallback_fn(prompt, json_mode, system_message)
    return None
