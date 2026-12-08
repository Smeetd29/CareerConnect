"""Provider selection, pooled clients and completion validation for the backend."""
from __future__ import annotations

from collections import deque
import json
import logging
import threading
import time
from typing import Any, Optional, Type, TypeVar

import anthropic
try:  # Optional: only needed when LLM_PROVIDER=groq.
    import groq
except ImportError:  # pragma: no cover - exercised by test_llm_optional_import
    groq = None
from django.conf import settings
from pydantic import BaseModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

# Server-side refusal fallback (beta). Only sent for models that accept it.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
_FALLBACK_MODELS = frozenset({
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
    "claude-fable-5-1",
    "claude-fable-5-2",
})
# `speed: "fast"` is GA (no beta flag) only on these models.
_FAST_MODE_MODELS = frozenset({"claude-opus-5-5", "claude-fable-5-2"})
_PLACEHOLDER_KEYS = ("sk-ant-...", "sk-ant-test", "change_me")

_client_lock = threading.Lock()
_client: Optional[anthropic.Anthropic] = None
_client_key: Optional[str] = None
_groq_client: groq.Groq | None = None
_groq_client_config: tuple[str, float] | None = None
_groq_budget_lock = threading.Lock()
_groq_usage: deque[tuple[float, int]] = deque()
_groq_cooldown_until = 0.0


class LLMUnavailable(Exception):
    """The model returned no usable output (refusal, truncation, empty text)."""


ClaudeUnavailable = LLMUnavailable


def selected_model() -> str:
    if settings.LLM_PROVIDER == "groq":
        return settings.GROQ_MODEL
    return settings.ANTHROPIC_MODEL


def is_configured() -> bool:
    """Check the selected provider's key without making a request."""
    if settings.LLM_PROVIDER == "groq":
        if groq is None:
            return False
        key = (settings.GROQ_API_KEY or "").strip()
        return key.startswith("gsk_") and len(key) > 20 and not key.casefold().startswith(("gsk_...", "gsk_test", "gsk_your"))
    key = (getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip()
    return key.startswith("sk-ant-") and len(key) > 20 and not key.casefold().startswith(_PLACEHOLDER_KEYS)


def get_client() -> anthropic.Anthropic:
    """Process-wide client; rebuilt only if the API key changes."""
    global _client, _client_key
    key = settings.ANTHROPIC_API_KEY
    with _client_lock:
        if _client is None or _client_key != key:
            _client = anthropic.Anthropic(
                api_key=key,
                timeout=float(settings.AI_DEFAULT_TIMEOUT_SECONDS),
                max_retries=1,
            )
            _client_key = key
    return _client


def _disable_groq_rate_limit_retry(response) -> None:
    if response.status_code == 429:
        response.headers["x-should-retry"] = "false"


def _get_groq_client() -> groq.Groq:
    global _groq_client, _groq_client_config
    if groq is None:
        raise LLMUnavailable("LLM_PROVIDER=groq but the groq package is not installed")
    config = (settings.GROQ_API_KEY.strip(), float(settings.GROQ_TIMEOUT_SECONDS))
    with _client_lock:
        if _groq_client is None or _groq_client_config != config:
            _groq_client = groq.Groq(
                api_key=config[0], timeout=config[1], max_retries=1,
                http_client=groq.DefaultHttpxClient(event_hooks={"response": [_disable_groq_rate_limit_retry]}),
            )
            _groq_client_config = config
        return _groq_client


def _reserve_groq_budget(messages: list[dict[str, str]], max_tokens: int) -> None:
    # Estimate input conservatively and reserve the full possible output before sending.
    tokens = max_tokens + sum((len(item["content"].encode("utf-8")) + 2) // 3 + 8 for item in messages)
    with _groq_budget_lock:
        now = time.monotonic()
        while _groq_usage and now - _groq_usage[0][0] >= 60:
            _groq_usage.popleft()
        if now < _groq_cooldown_until:
            raise LLMUnavailable("Groq rate limit cooldown")
        if len(_groq_usage) >= settings.GROQ_REQUESTS_PER_MINUTE or (
            sum(count for _, count in _groq_usage) + tokens > settings.GROQ_TOKENS_PER_MINUTE
        ):
            raise LLMUnavailable("Groq request or token budget reached")
        _groq_usage.append((now, tokens))


def _start_groq_cooldown(response) -> None:
    global _groq_cooldown_until
    try:
        cooldown = max(1.0, float(response.headers.get("Retry-After", 60)))
    except ValueError:
        cooldown = 60.0
    with _groq_budget_lock:
        _groq_cooldown_until = max(_groq_cooldown_until, time.monotonic() + cooldown)


def _groq_completion(prompt, *, route, system, max_tokens, timeout, output_schema=None):
    if not is_configured():
        raise LLMUnavailable("Groq API key is unavailable")
    kwargs = {"model": settings.GROQ_MODEL, "max_tokens": max_tokens}
    if output_schema is not None:
        schema_text = json.dumps(output_schema, ensure_ascii=False, separators=(",", ":"))
        schema_instruction = f"Return only a JSON object matching this schema: {schema_text}"
        system = f"{system}\n\n{schema_instruction}" if system else schema_instruction
        kwargs["response_format"] = {"type": "json_object"}
    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": prompt})
    kwargs["messages"] = messages
    _reserve_groq_budget(messages, max_tokens)

    started = time.perf_counter()
    client = _get_groq_client()
    if timeout is not None:
        client = client.with_options(timeout=min(float(timeout), settings.GROQ_TIMEOUT_SECONDS))
    try:
        response = client.chat.completions.create(**kwargs)
    except groq.APIError as exc:
        if isinstance(exc, groq.RateLimitError):
            _start_groq_cooldown(exc.response)
        logger.info(
            "llm_call route=%s provider=groq model=%s latency_ms=%.1f in=unknown out=unknown error=%s",
            route, settings.GROQ_MODEL, (time.perf_counter() - started) * 1000, type(exc).__name__,
        )
        raise LLMUnavailable(f"Groq request failed ({type(exc).__name__})") from exc
    metrics = _log_call(route, started, response, provider="groq")
    choice = response.choices[0] if response.choices else None
    text = (choice.message.content or "").strip() if choice else ""
    if not text or choice.finish_reason in ("length", "content_filter"):
        raise LLMUnavailable(f"No usable Groq output (stop_reason={metrics['stop_reason']})")
    return text, metrics


def _trim_json_value(value, schema, definitions):
    if "$ref" in schema:
        name = schema["$ref"].removeprefix("#/$defs/").replace("~1", "/").replace("~0", "~")
        schema = definitions.get(name, schema)
    if isinstance(value, str):
        kind = "string"
    elif isinstance(value, list):
        kind = "array"
    elif isinstance(value, dict):
        kind = "object"
    else:
        return value

    for option in schema.get("anyOf", schema.get("oneOf", [])):
        if option.get("type") == kind or (kind == "object" and "$ref" in option):
            return _trim_json_value(value, option, definitions)
    if kind == "string":
        return value[:schema.get("maxLength")]
    if kind == "array":
        return [_trim_json_value(item, schema.get("items", {}), definitions) for item in value[:schema.get("maxItems")]]
    properties = schema.get("properties", {})
    extra = schema.get("additionalProperties", {})
    return {
        key: _trim_json_value(item, properties.get(key, extra if isinstance(extra, dict) else {}), definitions)
        for key, item in value.items()
    }


def _request_options(effort: Optional[str]) -> dict[str, Any]:
    model = settings.ANTHROPIC_MODEL
    options: dict[str, Any] = {
        "model": model,
        "output_config": {"effort": effort or settings.AI_EFFORT},
    }
    betas: list[str] = []
    if model in _FALLBACK_MODELS:
        betas.append(_FALLBACK_BETA)
        options["fallbacks"] = "default"
    if settings.AI_FAST_MODE and model in _FAST_MODE_MODELS:
        options["speed"] = "fast"  # premium pricing; opt-in via AI_FAST_MODE
    if betas:
        options["betas"] = betas
    return options


def _log_call(route: str, started: float, response: Any, *, provider: str = "anthropic") -> dict[str, Any]:
    usage = getattr(response, "usage", None)
    if provider == "groq":
        input_tokens = getattr(usage, "prompt_tokens", 0)
        output_tokens = getattr(usage, "completion_tokens", 0)
        stop_reason = response.choices[0].finish_reason if response.choices else None
    else:
        input_tokens = getattr(usage, "input_tokens", 0)
        output_tokens = getattr(usage, "output_tokens", 0)
        stop_reason = getattr(response, "stop_reason", None)
    metrics = {
        "provider": provider,
        "latency_ms": round((time.perf_counter() - started) * 1000, 1),
        "input_tokens": int(input_tokens or 0),
        "output_tokens": int(output_tokens or 0),
        "cache_read_input_tokens": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
        "stop_reason": stop_reason,
        "model": getattr(response, "model", None),
    }
    logger.info(
        "llm_call route=%s provider=%s model=%s latency_ms=%s in=%s out=%s stop=%s",
        route, provider, metrics["model"], metrics["latency_ms"], metrics["input_tokens"],
        metrics["output_tokens"], metrics["stop_reason"],
        extra={"llm_route": route, **{f"llm_{k}": v for k, v in metrics.items()}},
    )
    return metrics


def _client_for(timeout: Optional[float]) -> anthropic.Anthropic:
    client = get_client()
    return client.with_options(timeout=float(timeout)) if timeout else client


def generate_text(
    prompt: str,
    *,
    route: str,
    system: Optional[str] = None,
    max_tokens: int = 2048,
    effort: Optional[str] = None,
    timeout: Optional[float] = None,
) -> tuple[str, dict[str, Any]]:
    """Plain-text completion. Raises anthropic.APIError or ClaudeUnavailable.

    max_tokens is a ceiling, not a target: with thinking always on, a tight cap
    can be consumed by thinking and truncate the answer, so length is set in
    the prompt instead.
    """
    if settings.LLM_PROVIDER == "groq":
        return _groq_completion(prompt, route=route, system=system, max_tokens=max_tokens, timeout=timeout)
    started = time.perf_counter()
    kwargs: dict[str, Any] = {
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": prompt}],
        **_request_options(effort),
    }
    if system:
        kwargs["system"] = system
    response = _client_for(timeout).beta.messages.create(**kwargs)
    metrics = _log_call(route, started, response)
    if response.stop_reason == "refusal":
        raise ClaudeUnavailable("refusal")
    text = "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    ).strip()
    if not text:
        raise ClaudeUnavailable(f"empty response (stop_reason={response.stop_reason})")
    return text, metrics


def generate_parsed(
    output_model: Type[T],
    prompt: str,
    *,
    route: str,
    system: Optional[str] = None,
    max_tokens: int | None = None,
    effort: Optional[str] = None,
    timeout: Optional[float] = None,
) -> tuple[T, dict[str, Any]]:
    """Structured output validated against `output_model`.

    Raises anthropic.APIError, pydantic.ValidationError or ClaudeUnavailable.
    """
    if settings.LLM_PROVIDER == "groq":
        schema = output_model.model_json_schema()
        text, metrics = _groq_completion(
            prompt, route=route, system=system, max_tokens=2048 if max_tokens is None else max_tokens,
            timeout=timeout, output_schema=schema,
        )
        try:
            value = _trim_json_value(json.loads(text), schema, schema.get("$defs", {}))
            return output_model.model_validate_json(json.dumps(value, ensure_ascii=False)), metrics
        except ValueError as exc:
            raise LLMUnavailable("Groq structured output failed validation") from exc

    started = time.perf_counter()
    kwargs: dict[str, Any] = {
        "max_tokens": 8000 if max_tokens is None else max_tokens,
        "messages": [{"role": "user", "content": prompt}],
        "output_format": output_model,
        **_request_options(effort),
    }
    if system:
        kwargs["system"] = system
    response = _client_for(timeout).beta.messages.parse(**kwargs)
    metrics = _log_call(route, started, response)
    if response.stop_reason == "refusal":
        raise ClaudeUnavailable("refusal")
    parsed = getattr(response, "parsed_output", None)
    if parsed is None:
        raise ClaudeUnavailable(f"no parsed output (stop_reason={response.stop_reason})")
    return parsed, metrics
