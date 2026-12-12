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
    assert "groq" in names and chain_settings.model_for("groq") == "openai/gpt-oss-120b"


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


def test_gemini_daily_quota_with_retry_delay_is_treated_as_exhausted(chain_settings, monkeypatch):
    # Shape of a real free-tier 429: a PerDay quota id *and* a retryDelay.
    body = {"error": {"code": 429, "message": "You exceeded your current quota, please check your plan and billing details.",
                      "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                   "violations": [{"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                                                   "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
                                  {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "35s"}]}}
    calls = route(monkeypatch, lambda r: httpx.Response(429, json=body), lambda r: groq_ok(), lambda r: openai_ok())
    router = P.ProviderRouter(chain_settings)
    assert asyncio.run(router.generate("s", "u", 500)).provider == "groq"
    assert router.status()["gemini"]["reason"] == "quota exhausted"
    assert calls["gemini"] == 1


def test_overloaded_provider_is_benched_after_its_retries(chain_settings, monkeypatch):
    busy = lambda r: httpx.Response(503, json={"error": {"message": "This model is currently experiencing high demand."}})
    calls = route(monkeypatch, busy, lambda r: groq_ok(), lambda r: openai_ok())
    router = P.ProviderRouter(chain_settings)
    router.backoff_base = 0.001
    assert asyncio.run(router.generate("s", "u", 500)).provider == "groq"
    assert calls["gemini"] == 3  # 1 try + AI_MAX_RETRIES=2
    for _ in range(3):
        assert asyncio.run(router.generate("s", "u", 500)).provider == "groq"
    assert calls["gemini"] == 3 and router.status()["gemini"]["reason"] == "overloaded"


def test_gemini_3_gets_low_thinking_and_a_separate_thinking_allowance(chain_settings, monkeypatch):
    seen = {}

    def gemini(request):
        seen["body"] = json.loads(request.content)
        return gemini_ok()
    route(monkeypatch, gemini, lambda r: groq_ok(), lambda r: openai_ok())
    asyncio.run(P.ProviderRouter(chain_settings).generate("s", "u", 1_024))
    config = seen["body"]["generationConfig"]
    assert config["thinkingConfig"] == {"thinkingLevel": "low"}
    assert config["maxOutputTokens"] == 1_024 + chain_settings.gemini_thinking_allowance


def test_gemini_max_tokens_from_thinking_falls_back(chain_settings, monkeypatch):
    def thought_out(_):
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "Short"}]}, "finishReason": "MAX_TOKENS"}],
                                         "usageMetadata": {"thoughtsTokenCount": 983, "candidatesTokenCount": 37}})
    route(monkeypatch, thought_out, lambda r: groq_ok(), lambda r: openai_ok())
    assert asyncio.run(P.ProviderRouter(chain_settings).generate("s", "u", 500)).provider == "groq"


def test_short_announced_rate_limits_do_not_use_up_retries(chain_settings, monkeypatch):
    # Free-tier tokens-per-minute limits: several short 429s in a row, then success.
    state = {"n": 0}

    def groq(_):
        state["n"] += 1
        if state["n"] <= 5:  # more 429s than AI_MAX_RETRIES=2 allows
            return httpx.Response(429, headers={"retry-after": "0.01"}, json={"error": {"message": "TPM limit"}})
        return groq_ok()
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.setenv("AI_ENABLE_FALLBACK", "false")
    route(monkeypatch, lambda r: gemini_ok(), groq, lambda r: openai_ok())
    result = asyncio.run(P.ProviderRouter(load_settings()).generate("s", "u", 500))
    assert result.provider == "groq" and state["n"] == 6


def test_rate_limited_provider_is_waited_for_when_the_rest_are_benched(chain_settings, monkeypatch):
    # Gemini's daily quota is spent; Groq asks for a 16s pause. Waiting for Groq is the only way forward.
    state = {"n": 0}

    def groq(_):
        state["n"] += 1
        if state["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "16"}, json={"error": {"message": "TPM"}})
        return groq_ok()
    monkeypatch.setenv("AI_FALLBACK_ORDER", "gemini,groq")
    monkeypatch.delenv("OPENAI_API_KEY")
    settings = load_settings()
    calls = route(monkeypatch, quota_429, groq, lambda r: openai_ok())
    router = P.ProviderRouter(settings)
    router.LONG_WAIT_S = 15.0
    slept = []

    async def fake_sleep(s):
        slept.append(s)
    monkeypatch.setattr(P.asyncio, "sleep", fake_sleep)
    asyncio.run(router.generate("s", "u", 500))          # benches gemini (quota)
    state["n"] = 0
    result = asyncio.run(router.generate("s", "u", 500))
    assert result.provider == "groq" and state["n"] == 2 and calls["gemini"] == 1


def test_token_rate_limiter_waits_instead_of_tripping_tpm(monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr(P.time, "monotonic", lambda: clock["t"])
    limiter = P.TokenRateLimiter(8000)

    async def scenario():
        await limiter.acquire(3000)
        await limiter.acquire(3000)
        assert limiter.wait_time(3000) > 59  # a third request would exceed 8000 within the minute
        clock["t"] += 61
        assert limiter.wait_time(3000) == 0
    asyncio.run(scenario())


def test_groq_limiter_is_used_by_router(chain_settings, monkeypatch):
    monkeypatch.setenv("GROQ_TOKENS_PER_MINUTE", "7500")
    settings = load_settings()
    router = P.ProviderRouter(settings)
    assert router._limiters["groq"].limit == 7500 and "gemini" not in router._limiters


def test_dense_digest_that_cannot_fit_groq_budget_still_completes_on_primary(chain_settings, tmp_path):
    """Live bug: a 10k-word, fact-dense summary failed with 'could not be condensed enough' because
    the digest could not shrink below Groq's per-minute budget, although Gemini could take it."""
    gemini = P.MockProvider(chain_settings)
    gemini.name = "gemini"
    groq = P.MockProvider(chain_settings)
    groq.name = "groq"
    router = P.ProviderRouter(chain_settings, providers={"gemini": gemini, "groq": groq})
    state = build_state(chain_settings, Store(f"sqlite:///{tmp_path}/dense.db"), router)
    original_generate = gemini.generate

    async def stubborn(system, user, max_tokens, *, json_mode=False):
        if "still too long" in system or "dense factual digest" in system:  # every figure matters: no shrink
            gemini.calls += 1
            return P.GenerationResult(text=user.split("<text_to_transform", 1)[1].split(">", 1)[1]
                                      .rsplit("</text_to_transform>", 1)[0].strip(),
                                      provider="gemini", model="mock", input_tokens=1, output_tokens=1)
        return await original_generate(system, user, max_tokens, json_mode=json_mode)
    gemini.generate = stubborn

    async def run():
        job, _ = state.engine.create_job(make_text(4_000), M.TransformOptions(mode="summarize"), "client")
        await state.engine.start(job["id"])
        return state.store.get_job(job["id"])
    job = asyncio.run(run())
    assert job["status"] == "completed", job["error"]
    assert gemini.calls < 40, "condensing stops once it no longer helps"


def test_short_source_gets_a_proportional_length_target():
    """Live bug: a 130-word text summarised to 145 words because the target was 400-800 words."""
    system = M.build_system_prompt(M.TransformOptions(mode="summarize"), whole_document=True, part_of_many=False,
                                   input_words=130)
    assert "400-800" not in system and "Aim for roughly" in system
    long_doc = M.build_system_prompt(M.TransformOptions(mode="summarize"), whole_document=True, part_of_many=False,
                                     input_words=10_000)
    assert "400-800" in long_doc


def test_generative_modes_do_not_get_the_source_title_stacked_on_theirs(chain_settings, tmp_path):
    """Live bug: article/technical output began with the source heading followed by the model's own title."""
    state = build_state(chain_settings, Store(f"sqlite:///{tmp_path}/titles.db"), P.ProviderRouter(chain_settings))
    chunk = {"idx": 0, "text": "# Battery storage in 2024\n\nCapacity reached 12 GWh.",
             "output": "# Grid-Scale Battery Storage Technical Documentation\n\n## Overview\nCapacity: 12 GWh."}
    out = state.engine._reconstruct([chunk], M.TransformOptions(mode="technical"))
    assert out.startswith("# Grid-Scale") and "Battery storage in 2024" not in out
    dropped = dict(chunk, output="Capacity grew to 12 GWh.")
    assert state.engine._reconstruct([dropped], M.TransformOptions(mode="paraphrase")).startswith("# Battery storage in 2024")
