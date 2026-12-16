from collections import deque
import json
from unittest.mock import MagicMock, patch
import pytest
import anthropic
import groq
import httpx
from copilot.services import cover_note
from copilot.services.cover_note import (
    generate_cover_note,
    validate_note,
    CoverNoteError,
    SYSTEM_PROMPT,
)
from .factories import CandidateProfileFactory, JobFactory


@pytest.fixture
def sample_data(db):
    profile = CandidateProfileFactory(
        full_name="Jane Doe",
        headline="Staff Platform Engineer",
        resume_text="Jane Doe. 8 years architecting distributed Kubernetes and Python clusters.",
    )
    job = JobFactory(
        title="Senior Infrastructure Engineer",
        company="NexTech Global",
        description="Looking for an engineer to lead our Kubernetes and Python infrastructure.",
    )
    return profile, job


@pytest.fixture
def groq_transport(settings, monkeypatch):
    settings.LLM_PROVIDER = "groq"
    settings.GROQ_API_KEY = "gsk_mocked_key_only_for_tests"
    requests, responses = [], deque()

    def handle(request):
        requests.append(json.loads(request.content))
        note = responses.popleft()
        if note is None:
            return httpx.Response(429, headers={"Retry-After": "30"}, json={"error": {"message": "Rate limit"}})
        return httpx.Response(200, json={
            "id": "mock-id", "object": "chat.completion", "created": 1, "model": settings.GROQ_MODEL,
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": note}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 10, "total_tokens": 110},
        })

    with groq.Groq(
        api_key="mock", base_url="https://groq.invalid/openai/v1/", max_retries=1,
        http_client=groq.DefaultHttpxClient(
            transport=httpx.MockTransport(handle),
            event_hooks={"response": [cover_note._disable_groq_rate_limit_retry]},
        ),
    ) as client:
        monkeypatch.setattr(cover_note, "_get_groq_client", lambda key: client)
        monkeypatch.setattr(cover_note, "_groq_usage", deque())
        monkeypatch.setattr(cover_note, "_groq_cooldown_until", 0.0)
        yield requests, responses


def test_groq_retries_invalid_note_without_sending_resume_contacts(sample_data, groq_transport):
    profile, job = sample_data
    requests, responses = groq_transport
    profile.resume_text += " Email jane@example.com, phone +1 202-555-0113, website https://example.com/jane."
    responses.extend(["Dear [Company]", "I am applying to NexTech Global with Kubernetes and Python experience."])

    note, model = generate_cover_note(job, profile)

    assert model == "openai/gpt-oss-120b"
    assert "NexTech" in note
    assert len(requests) == 2
    assert requests[0]["model"] == model
    assert requests[0]["max_tokens"] == 1024
    assert "output_config" not in requests[0]
    assert "CRITICAL" in requests[1]["messages"][-1]["content"]
    assert all(contact not in json.dumps(requests) for contact in ("jane@example.com", "555-0113", "example.com/jane"))


def test_groq_429_uses_template_and_skips_retry(sample_data, groq_transport):
    profile, job = sample_data
    requests, responses = groq_transport
    responses.append(None)

    for _ in range(2):
        note, model = generate_cover_note(job, profile)
        assert model == "deterministic-fallback"
        assert job.company in note
    assert len(requests) == 1


def test_groq_parallelism_is_capped_at_two(sample_data, settings):
    profile, job = sample_data
    settings.LLM_PROVIDER = "groq"
    settings.AI_MAX_PARALLEL_CALLS = 8
    with patch.object(cover_note, "ThreadPoolExecutor") as pool:
        pool.return_value.__enter__.return_value.map.return_value = []
        cover_note.generate_cover_notes([(job, profile)] * 5)
    pool.assert_called_once_with(max_workers=2, thread_name_prefix="cover-note")


def test_groq_connection_is_reused(settings, monkeypatch):
    monkeypatch.setattr(cover_note, "_groq_client", None)
    monkeypatch.setattr(cover_note, "_groq_client_config", None)
    settings.GROQ_TIMEOUT_SECONDS = 20
    with patch("groq.Groq") as constructor:
        first = cover_note._get_groq_client("gsk_mocked_key_only_for_tests")
        assert cover_note._get_groq_client("gsk_mocked_key_only_for_tests") is first
    constructor.assert_called_once()
    assert constructor.call_args.kwargs["max_retries"] == 1
    assert constructor.call_args.kwargs["timeout"] == 20


def test_validate_note():
    profile = CandidateProfileFactory.build()

    # Valid note
    valid = "Dear NexTech team, I was thrilled to see your opening for Senior Infrastructure Engineer. Alex Candidate"
    assert validate_note(valid, profile)

    # Brackets / placeholders rejected
    assert not validate_note("Dear [Company] team, I am applying for [Role].", profile)

    # Lorem ipsum rejected
    assert not validate_note("Lorem ipsum dolor sit amet, consectetur adipiscing elit.", profile)

    # Overly long note (> 1400 chars) rejected
    assert not validate_note("A" * 1401, profile)

    # Empty note rejected
    assert not validate_note("", profile)


def test_generate_cover_note_happy_path(sample_data, settings):
    profile, job = sample_data
    settings.ANTHROPIC_API_KEY = "sk-ant-test-key"
    settings.ANTHROPIC_MODEL = "claude-sonnet-5-5"

    mock_client = MagicMock()
    mock_resp = MagicMock(stop_reason="end_turn")
    content_mock = MagicMock(type="text")
    content_mock.text = (
        "Dear NexTech Global team,\n\n"
        "I was excited to see your Senior Infrastructure Engineer opening. At TechCorp, I architected "
        "asynchronous distributed systems and led database optimizations that cut query latency by 40%. "
        "My deep background in Python, PostgreSQL, and scalable microservices aligns closely with the goals "
        "of your infrastructure group. I look forward to contributing to your engineering initiatives.\n\n"
        "Jane Doe"
    )
    mock_resp.content = [content_mock]
    mock_client.beta.messages.create.return_value = mock_resp

    with patch("copilot.services.cover_note._get_client", return_value=mock_client):
        note, model = generate_cover_note(job, profile)

    assert model == "claude-sonnet-5-5"
    assert "NexTech Global" in note
    assert "Jane Doe" in note

    # Check the call arguments
    mock_client.beta.messages.create.assert_called_once()
    call_kwargs = mock_client.beta.messages.create.call_args[1]
    assert call_kwargs["model"] == "claude-sonnet-5-5"
    assert call_kwargs["system"] == SYSTEM_PROMPT
    assert call_kwargs["output_config"] == {"effort": "low"}
    assert call_kwargs["fallbacks"] == "default"
    assert "temperature" not in call_kwargs

    user_content = call_kwargs["messages"][0]["content"]
    assert "<job>" in user_content
    assert "<candidate>" in user_content
    assert "Senior Infrastructure Engineer" in user_content
    assert "NexTech Global" in user_content
    assert "Jane Doe" in user_content


def test_generate_cover_note_retry_on_invalid_output(sample_data, settings):
    profile, job = sample_data
    settings.ANTHROPIC_API_KEY = "sk-ant-test-key"

    mock_client = MagicMock()
    # First response contains placeholder [Company]
    resp_invalid = MagicMock(stop_reason="end_turn")
    item_invalid = MagicMock(type="text")
    item_invalid.text = "Dear Hiring Manager at [Company], I want to apply."
    resp_invalid.content = [item_invalid]

    # Second response is valid
    resp_valid = MagicMock(stop_reason="end_turn")
    item_valid = MagicMock(type="text")
    item_valid.text = "Dear NexTech Global, I am excited about the Senior Infrastructure Engineer role. Jane Doe"
    resp_valid.content = [item_valid]

    mock_client.beta.messages.create.side_effect = [resp_invalid, resp_valid]

    with patch("copilot.services.cover_note._get_client", return_value=mock_client):
        note, model = generate_cover_note(job, profile)

    assert note == "Dear NexTech Global, I am excited about the Senior Infrastructure Engineer role. Jane Doe"
    assert mock_client.beta.messages.create.call_count == 2


def test_generate_cover_note_raises_on_persistent_failure(sample_data, settings):
    profile, job = sample_data
    settings.ANTHROPIC_API_KEY = "sk-ant-test-key"

    mock_client = MagicMock()
    # Always returns placeholder
    resp_invalid = MagicMock(stop_reason="end_turn")
    item_invalid = MagicMock(type="text")
    item_invalid.text = "Hello [Company], please hire me."
    resp_invalid.content = [item_invalid]
    mock_client.beta.messages.create.return_value = resp_invalid

    with patch("copilot.services.cover_note._get_client", return_value=mock_client):
        with pytest.raises(CoverNoteError):
            generate_cover_note(job, profile)


def test_refusal_is_treated_as_invalid_output(sample_data, settings):
    profile, job = sample_data
    settings.ANTHROPIC_API_KEY = "sk-ant-test-key"
    mock_client = MagicMock()
    refused = MagicMock(stop_reason="refusal", content=[])
    mock_client.beta.messages.create.return_value = refused
    with patch("copilot.services.cover_note._get_client", return_value=mock_client):
        with pytest.raises(CoverNoteError):
            generate_cover_note(job, profile)


def test_generate_cover_notes_keeps_order_and_isolates_errors(sample_data):
    from copilot.services import cover_note
    profile, job = sample_data
    jobs = [JobFactory(title=f"Role {i}") for i in range(4)]

    def fake(job_arg, _profile):
        if job_arg.title == "Role 2":
            raise CoverNoteError("bad")
        return f"note for {job_arg.title}", "m"

    with patch.object(cover_note, "generate_cover_note", side_effect=fake):
        results = cover_note.generate_cover_notes((j, profile) for j in jobs)

    assert results[0] == ("note for Role 0", "m")
    assert isinstance(results[2], CoverNoteError)
    assert results[3] == ("note for Role 3", "m")


def test_client_is_reused_across_calls(settings):
    from copilot.services import cover_note
    cover_note._clients.clear()
    with patch("anthropic.Anthropic") as ctor:
        a = cover_note._get_client("k1")
        b = cover_note._get_client("k1")
    assert a is b and ctor.call_count == 1
    assert ctor.call_args.kwargs["max_retries"] == 1
    cover_note._clients.clear()
