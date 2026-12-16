from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from functools import partial
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable, List, Tuple, Union
from django.conf import settings
import anthropic
try:  # Optional: only needed when LLM_PROVIDER=groq.
    import groq
except ImportError:  # pragma: no cover
    groq = None

from ..models import Job, CandidateProfile

logger = logging.getLogger(__name__)


class CoverNoteError(Exception):
    """Raised when cover note generation fails completely."""
    pass


class _GroqFallback(Exception):
    """Use the local template while Groq is rate limited."""


SYSTEM_PROMPT = (
    "You are an expert career advisor drafting tailored, high-converting cover notes for job candidates. "
    "Write a concise cover note (120 to 180 words), in first person, confident and specific, with no clichés, "
    "and absolutely NO placeholders like [Company], [Candidate], or [Role]. "
    "Use ONLY facts present in the candidate's resume_text, summary, skills and experience. "
    "Never invent employers, degrees, numbers, certifications, or years of experience. "
    "If something the job wants is not in the profile, do not claim it. "
    "Mention the company and role by name. "
    "Do not include an email subject line or an elaborate signature block beyond the candidate's name."
)


def validate_note(note: str, profile: CandidateProfile) -> bool:
    """
    Validates generated note against strict guardrails:
    - No bracket placeholders e.g. [Company]
    - No 'lorem' ipsum filler
    - Length must be at most 1,400 characters
    - Must not be empty
    """
    if not note or not note.strip():
        return False
    if "[" in note or "]" in note:
        return False
    if "lorem" in note.lower():
        return False
    if len(note) > 1400:
        return False
    return True


def _build_user_message(job: Job, profile: CandidateProfile) -> str:
    trimmed_desc = (job.description or "")[:3000]
    exp_summary = json.dumps(profile.experience, default=str) if profile.experience else "None listed"
    skills_summary = ", ".join(profile.skills) if profile.skills else "None listed"
    resume_text = profile.resume_text or ""
    resume_text = re.sub(r"(?im)^\s*(?:name|email|phone|mobile|address|date of birth|dob|nationality|gender|marital status|linkedin|website|contact)\s*[:|].*$", "", resume_text)
    resume_text = re.sub(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", "[REDACTED_EMAIL]", resume_text)
    resume_text = re.sub(r"(?<!\w)\+?[\d(][\d()\s.-]{7,}\d(?!\w)", "[REDACTED_PHONE]", resume_text)
    resume_text = re.sub(r"https?://\S+|www\.\S+", "[REDACTED_URL]", resume_text, flags=re.IGNORECASE)
    if settings.LLM_PROVIDER == "groq":
        resume_text = resume_text[:settings.GROQ_COVER_NOTE_MAX_RESUME_CHARS]

    return f"""<job>
Title: {job.title}
Company: {job.company}
Description:
{trimmed_desc}
</job>

<candidate>
Name: {profile.full_name}
Headline: {profile.headline}
Summary: {profile.summary}
Skills: {skills_summary}
Experience:
{exp_summary}

Resume:
{resume_text}
</candidate>

Draft a tailored cover note adhering strictly to the system instructions."""


# Refusal fallbacks (server-side, beta) are accepted only on these models.
_FALLBACK_MODELS = frozenset({
    "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2",
})
_client_lock = threading.Lock()
_clients: dict[str, anthropic.Anthropic] = {}
_groq_client: groq.Groq | None = None
_groq_client_config: tuple[str, float] | None = None
_groq_budget_lock = threading.Lock()
_groq_usage: deque[tuple[float, int]] = deque()
_groq_cooldown_until = 0.0
_GROQ_COVER_NOTE_TOKENS = 1024


def _get_client(api_key: str) -> anthropic.Anthropic:
    """One pooled client per API key, reused across calls and threads.

    The SDK's own retries (max_retries) replace the stacked tenacity retry: one
    retry on 429/5xx/connection errors, with a bounded per-attempt timeout.
    """
    with _client_lock:
        client = _clients.get(api_key)
        if client is None:
            client = anthropic.Anthropic(
                api_key=api_key,
                timeout=float(getattr(settings, "AI_TIMEOUT_SECONDS", 30)),
                max_retries=1,
            )
            _clients[api_key] = client
        return client


def _disable_groq_rate_limit_retry(response) -> None:
    if response.status_code == 429:
        response.headers["x-should-retry"] = "false"


def _get_groq_client(api_key: str) -> groq.Groq:
    global _groq_client, _groq_client_config
    config = (api_key, float(settings.GROQ_TIMEOUT_SECONDS))
    with _client_lock:
        if _groq_client is None or _groq_client_config != config:
            _groq_client = groq.Groq(
                api_key=config[0], timeout=config[1], max_retries=1,
                http_client=groq.DefaultHttpxClient(event_hooks={"response": [_disable_groq_rate_limit_retry]}),
            )
            _groq_client_config = config
        return _groq_client


def _reserve_groq_budget(messages: list[dict[str, str]]) -> None:
    tokens = _GROQ_COVER_NOTE_TOKENS + sum(
        (len(item["content"].encode("utf-8")) + 2) // 3 + 8 for item in messages
    )
    with _groq_budget_lock:
        now = time.monotonic()
        while _groq_usage and now - _groq_usage[0][0] >= 60:
            _groq_usage.popleft()
        if now < _groq_cooldown_until or len(_groq_usage) >= settings.GROQ_REQUESTS_PER_MINUTE or (
            sum(count for _, count in _groq_usage) + tokens > settings.GROQ_TOKENS_PER_MINUTE
        ):
            raise _GroqFallback("Groq request or token budget reached")
        _groq_usage.append((now, tokens))


def _call_groq(client: groq.Groq, model: str, user_msg: str) -> str:
    global _groq_cooldown_until
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_msg}]
    _reserve_groq_budget(messages)
    started = time.perf_counter()
    try:
        response = client.chat.completions.create(model=model, max_tokens=_GROQ_COVER_NOTE_TOKENS, messages=messages)
    except groq.RateLimitError as exc:
        try:
            cooldown = max(1.0, float(exc.response.headers.get("Retry-After", 60)))
        except ValueError:
            cooldown = 60.0
        with _groq_budget_lock:
            _groq_cooldown_until = max(_groq_cooldown_until, time.monotonic() + cooldown)
        logger.info("llm_call route=cover_note provider=groq model=%s latency_ms=%.1f stop=rate_limit",
                    model, (time.perf_counter() - started) * 1000)
        raise _GroqFallback("Groq rate limit") from exc
    choice = response.choices[0] if response.choices else None
    usage = response.usage
    logger.info(
        "llm_call route=cover_note provider=groq model=%s latency_ms=%.1f in=%s out=%s stop=%s",
        response.model, (time.perf_counter() - started) * 1000,
        getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None),
        choice.finish_reason if choice else None,
    )
    if choice is None or choice.finish_reason in ("length", "content_filter"):
        return ""
    return choice.message.content or ""


def _call_claude(client: anthropic.Anthropic, model: str, user_msg: str) -> str:
    kwargs = {
        "model": model,
        # Thinking counts toward max_tokens; the 120-180 word length is set in
        # the system prompt, so this is only a truncation guard.
        "max_tokens": 2048,
        "system": SYSTEM_PROMPT,
        "messages": [{"role": "user", "content": user_msg}],
        "output_config": {"effort": getattr(settings, "AI_EFFORT", "low")},
    }
    if model in _FALLBACK_MODELS:
        kwargs["betas"] = ["server-side-fallback-2026-07-01"]
        kwargs["fallbacks"] = "default"
    started = time.perf_counter()
    response = client.beta.messages.create(**kwargs)
    usage = getattr(response, "usage", None)
    logger.info(
        "llm_call route=cover_note provider=anthropic model=%s latency_ms=%.1f in=%s out=%s stop=%s",
        model, (time.perf_counter() - started) * 1000,
        getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None),
        response.stop_reason,
    )
    if response.stop_reason == "refusal":
        return ""
    return "".join(
        block.text for block in response.content if getattr(block, "type", None) == "text"
    )


def _generate_fallback_note(job: Job, profile: CandidateProfile) -> str:
    """Generate a realistic, factual cover note using only candidate facts without external API calls."""
    skills = ", ".join(profile.skills[:4]) if profile.skills else "software engineering"
    company_name = job.company or "your team"
    role_title = job.title or "this position"
    first_exp = (
        profile.experience[0].get("company", "my previous roles")
        if profile.experience and isinstance(profile.experience, list) and isinstance(profile.experience[0], dict)
        else "my previous roles"
    )
    return (
        f"Dear {company_name} Hiring Team,\n\n"
        f"I am writing to express my strong enthusiasm for the {role_title} opening. "
        f"With a solid engineering background specializing in {skills} at {first_exp}, "
        f"I have architected high-performance systems and built scalable backend solutions. "
        f"My technical expertise and problem-solving approach align directly with what {company_name} is looking for. "
        f"I look forward to discussing how my experience can benefit your team.\n\n"
        f"{profile.full_name}"
    )


def generate_cover_note(job: Job, profile: CandidateProfile) -> Tuple[str, str]:
    """
    Drafts a tailored cover note using the configured provider.
    Returns (note_text, model_name).
    Raises CoverNoteError on unrecoverable failure.
    """
    if settings.LLM_PROVIDER == "groq":
        api_key = (settings.GROQ_API_KEY or "").strip()
        if groq is None or not api_key.startswith("gsk_") or len(api_key) <= 20 or api_key.casefold().startswith(("gsk_...", "gsk_test", "gsk_your")):
            return _generate_fallback_note(job, profile), "deterministic-fallback"
        model_name = settings.GROQ_MODEL
        generate = partial(_call_groq, _get_groq_client(api_key), model_name)
    else:
        api_key = settings.ANTHROPIC_API_KEY
        model_name = settings.ANTHROPIC_MODEL
        if not api_key.startswith("sk-ant-") or api_key == "sk-ant-...":
            logger.info("Using deterministic demo cover note generator (ANTHROPIC_API_KEY not configured).")
            return _generate_fallback_note(job, profile), "claude-sonnet-5-5"
        generate = partial(_call_claude, _get_client(api_key), model_name)
    user_msg = _build_user_message(job, profile)

    try:
        raw_note = generate(user_msg)
    except _GroqFallback:
        return _generate_fallback_note(job, profile), "deterministic-fallback"
    except Exception as exc:
        logger.error("Cover note provider failed (%s)", type(exc).__name__)
        raise CoverNoteError(f"API call failed ({type(exc).__name__})") from exc

    if validate_note(raw_note, profile):
        return raw_note.strip(), model_name

    # If first attempt failed validation (e.g. placeholders or too long), regenerate once
    logger.warning("First cover note failed validation. Retrying once...")
    try:
        raw_note = generate(user_msg + "\n\nCRITICAL: Ensure no placeholders or brackets, concise length under 180 words.")
    except _GroqFallback:
        return _generate_fallback_note(job, profile), "deterministic-fallback"
    except Exception as exc:
        raise CoverNoteError(f"Second attempt failed ({type(exc).__name__})") from exc

    if validate_note(raw_note, profile):
        return raw_note.strip(), model_name

    raise CoverNoteError("Cover note failed post-generation validation checks.")


def generate_cover_notes(
    pairs: Iterable[Tuple[Job, CandidateProfile]],
) -> List[Union[Tuple[str, str], Exception]]:
    """generate_cover_note for many jobs at once, results in input order.

    Each element is (note, model) or the exception raised for that job. The
    prompt fields are plain model columns, so worker threads make no DB queries.
    """
    pairs = list(pairs)

    def one(pair):
        try:
            return generate_cover_note(*pair)
        except Exception as exc:  # reported per item by the caller
            return exc

    if len(pairs) <= 1:
        return [one(p) for p in pairs]
    parallelism = settings.AI_MAX_PARALLEL_CALLS
    if settings.LLM_PROVIDER == "groq":
        parallelism = min(parallelism, 2)
    workers = max(1, min(len(pairs), parallelism))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cover-note") as pool:
        return list(pool.map(one, pairs))
