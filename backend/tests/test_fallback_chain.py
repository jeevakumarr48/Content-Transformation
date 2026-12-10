"""Gemini -> Groq -> OpenAI fallback: per call, mid-job, without user-visible breaks."""
import asyncio
import json
import time

import httpx
import pytest

from backend.engine import build_state
from backend.engine import modes as M
from backend.engine import providers as P
from backend.engine.chunking import normalise
from backend.engine.config import load_settings
from backend.engine.store import Store

from .docgen import make_text
from .test_providers import REAL_ASYNC_CLIENT, gemini_ok, openai_ok


@pytest.fixture
def chain_settings(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaGeminiTestKey000")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_groqtestkey0000000")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openaitestkey00000")
    monkeypatch.setenv("AI_MAX_RETRIES", "2")
    monkeypatch.delenv("AI_FALLBACK_ORDER", raising=False)
    return load_settings()


def groq_ok(text="Groq text.", finish="stop"):
    return httpx.Response(200, json={"model": "llama-test", "choices": [{"message": {"content": text}, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 11, "completion_tokens": 4}})


def route(monkeypatch, gemini, groq, openai):
    calls = {"gemini": 0, "groq": 0, "openai": 0}

    def handler(request):
        url = str(request.url)
        name = "gemini" if "googleapis" in url else "groq" if "groq.com" in url else "openai"
        calls[name] += 1
        return {"gemini": gemini, "groq": groq, "openai": openai}[name](request)

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return REAL_ASYNC_CLIENT(*args, **kwargs)
    monkeypatch.setattr(P.httpx, "AsyncClient", factory)
    return calls


def quota_429(_):
    return httpx.Response(429, json={"error": {"message": "Quota exceeded, quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier"}})


def test_default_order_is_gemini_groq_openai(chain_settings):
    assert chain_settings.provider_order() == ["gemini", "groq", "openai"]
    names = [p["name"] for p in chain_settings.public_summary()["providers"]]
    assert "groq" in names and chain_settings.model_for("groq") == "llama-3.3-70b-versatile"


def test_custom_fallback_order(monkeypatch, chain_settings):
    monkeypatch.setenv("AI_FALLBACK_ORDER", "openai,groq")
    assert load_settings().provider_order() == ["gemini", "openai", "groq"]
    monkeypatch.setenv("AI_FALLBACK_ORDER", "openai,claude")
    with pytest.raises(Exception, match="unknown providers"):
        load_settings()


def test_groq_request_and_parsing(chain_settings, monkeypatch):
    seen = {}

    def groq(request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return groq_ok()
    route(monkeypatch, quota_429, groq, lambda r: openai_ok())
    result = asyncio.run(P.GroqProvider(chain_settings).generate("sys", "user", 9000))
    assert result.text == "Groq text." and result.input_tokens == 11
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["auth"] == "Bearer gsk_groqtestkey0000000"


def test_quota_on_gemini_hands_over_to_groq_and_is_remembered(chain_settings, monkeypatch):
    calls = route(monkeypatch, quota_429, lambda r: groq_ok(), lambda r: openai_ok())
    router = P.ProviderRouter(chain_settings)
    first = asyncio.run(router.generate("s", "u", 500))
    assert first.provider == "groq" and first.fallback_used and calls == {"gemini": 1, "groq": 1, "openai": 0}
    # Circuit breaker: the next calls skip Gemini instead of failing on it again.
    for _ in range(3):
        assert asyncio.run(router.generate("s", "u", 500)).provider == "groq"
    assert calls["gemini"] == 1
    assert "gemini" in router.status()


def test_long_rate_limit_wait_switches_provider_immediately(chain_settings, monkeypatch):
    slow = lambda r: httpx.Response(429, headers={"retry-after": "45"}, json={"error": {"message": "slow down"}})
    calls = route(monkeypatch, slow, lambda r: groq_ok(), lambda r: openai_ok())
    started = time.monotonic()
    result = asyncio.run(P.ProviderRouter(chain_settings).generate("s", "u", 500))
    assert result.provider == "groq" and time.monotonic() - started < 2 and calls["gemini"] == 1


def test_groq_and_gemini_down_falls_through_to_openai(chain_settings, monkeypatch):
    down = lambda r: httpx.Response(401, json={"error": {"message": "invalid key"}})
    route(monkeypatch, down, down, lambda r: openai_ok())
    result = asyncio.run(P.ProviderRouter(chain_settings).generate("s", "u", 500))
    assert result.provider == "openai" and len(result.errors) == 2


def test_output_limit_on_one_provider_tries_the_next(chain_settings, monkeypatch):
    calls = route(monkeypatch, lambda r: gemini_ok("cut", finish="MAX_TOKENS"), lambda r: groq_ok("Full text."), lambda r: openai_ok())
    result = asyncio.run(P.ProviderRouter(chain_settings).generate("s", "u", 20000))
    assert result.provider == "groq" and result.text == "Full text." and calls["groq"] == 1


def test_groq_output_is_capped_to_its_limit(chain_settings, monkeypatch):
    seen = {}

    def groq(request):
        seen["max"] = json.loads(request.content)["max_completion_tokens"]
        return groq_ok()
    route(monkeypatch, quota_429, groq, lambda r: openai_ok())
    asyncio.run(P.ProviderRouter(chain_settings).generate("s", "u", 50_000))
    assert seen["max"] == chain_settings.groq_max_output_tokens


def test_mid_job_failover_completes_the_whole_document(chain_settings, tmp_path):
    """Gemini starts failing part-way through a long job; Groq finishes it seamlessly."""
    gemini = P.MockProvider(chain_settings)
    gemini.name = "gemini"
    groq = P.MockProvider(chain_settings)
    groq.name = "groq"
    router = P.ProviderRouter(chain_settings, providers={"gemini": gemini, "groq": groq})
    router.backoff_base = 0.001
    state = build_state(chain_settings, Store(f"sqlite:///{tmp_path}/chain.db"), router)

    original_generate = gemini.generate

    async def flaky(system, user, max_tokens, *, json_mode=False):
        if gemini.calls >= 4:  # quota runs out after a few chunks
            gemini.calls += 1
            raise P.ProviderError("gemini: HTTP 429 — quota exhausted", provider="gemini", status=429, retryable=False)
        return await original_generate(system, user, max_tokens, json_mode=json_mode)
    gemini.generate = flaky

    text = make_text(15_000)

    async def run():
        job, _ = state.engine.create_job(text, M.TransformOptions(mode="paraphrase"), "client")
        await state.engine.start(job["id"])
        return state.store.get_job(job["id"])
    job = asyncio.run(run())
    assert job["status"] == "completed" and job["failed_chunks"] == 0
    assert normalise(job["generated_text"]) == normalise(text)
    chunks = state.store.get_chunks(job["id"], "map")
    used = {c["provider"] for c in chunks}
    assert used == {"gemini", "groq"} and job["fallback_used"]
    assert gemini.calls == 5, "after the quota error Gemini is benched, not retried for every chunk"
