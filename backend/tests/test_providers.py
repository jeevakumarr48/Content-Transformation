import asyncio
import json

import httpx
import pytest

from backend.engine import providers as P
from backend.engine.config import load_settings


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret-abcdefghijkl")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaTestSecretKeyXYZ1234")
    monkeypatch.setenv("AI_MAX_RETRIES", "2")
    return load_settings()


REAL_ASYNC_CLIENT = httpx.AsyncClient


def install_transport(monkeypatch, handler):
    real = REAL_ASYNC_CLIENT

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real(*args, **kwargs)
    monkeypatch.setattr(P.httpx, "AsyncClient", factory)


def openai_ok(text="Rewritten text.", status="completed", reason=None):
    body = {"id": "resp_1", "model": "gpt-test", "status": status,
            "output": [{"type": "reasoning", "summary": []},
                       {"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": 12, "output_tokens": 5}}
    if reason:
        body["incomplete_details"] = {"reason": reason}
    return httpx.Response(200, json=body)


def gemini_ok(text="Gemini text.", finish="STOP"):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True},
                                                                            {"text": text}]}, "finishReason": finish}],
                                     "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3},
                                     "modelVersion": "gemini-test"})


def run(coro):
    return asyncio.run(coro)


def test_openai_success_parses_text_and_usage(settings, monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return openai_ok()
    install_transport(monkeypatch, handler)
    router = P.ProviderRouter(settings)
    result = run(router.generate("sys", "user", 500))
    assert result.text == "Rewritten text."
    assert (result.provider, result.input_tokens, result.output_tokens) == ("openai", 12, 5)
    assert seen["url"].endswith("/responses")
    assert seen["body"]["instructions"] == "sys" and seen["body"]["max_output_tokens"] == 500
    assert seen["body"]["model"] == settings.openai_model


def test_rate_limit_is_retried_with_retry_after(settings, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, json={"error": {"message": "slow down"}})
        return openai_ok()
    install_transport(monkeypatch, handler)
    router = P.ProviderRouter(settings)
    result = run(router.generate("s", "u", 100))
    assert result.text == "Rewritten text." and calls["n"] == 2 and result.fallback_used is False


def test_auth_failure_falls_back_to_gemini(settings, monkeypatch):
    def handler(request):
        if "openai" in str(request.url):
            return httpx.Response(401, json={"error": {"message": "Incorrect API key sk-test-secret-abcdefghijkl"}})
        assert request.headers["x-goog-api-key"] == settings.gemini_api_key
        assert "key=" not in str(request.url)
        return gemini_ok()
    install_transport(monkeypatch, handler)
    router = P.ProviderRouter(settings)
    result = run(router.generate("s", "u", 100))
    assert result.provider == "gemini" and result.fallback_used and result.text == "Gemini text."
    assert all("abcdefghijkl" not in e for e in result.errors)


def test_timeouts_retry_then_fallback(settings, monkeypatch):
    def handler(request):
        if "openai" in str(request.url):
            raise httpx.ReadTimeout("timeout", request=request)
        return gemini_ok()
    install_transport(monkeypatch, handler)
    router = P.ProviderRouter(settings)
    router.backoff_base = 0.001
    result = run(router.generate("s", "u", 100))
    assert result.provider == "gemini" and result.attempts == settings.max_retries + 2


def test_all_providers_failing_raises_clear_error(settings, monkeypatch):
    install_transport(monkeypatch, lambda r: httpx.Response(503, json={"error": {"message": "overloaded"}}))
    router = P.ProviderRouter(settings)
    router.backoff_base = 0.001
    with pytest.raises(P.AllProvidersFailed) as info:
        run(router.generate("s", "u", 100))
    assert "503" in str(info.value)


def test_incomplete_outputs_are_not_treated_as_success(settings, monkeypatch):
    install_transport(monkeypatch, lambda r: openai_ok("partial", status="incomplete", reason="max_output_tokens"))
    with pytest.raises(P.IncompleteOutputError):
        run(P.ProviderRouter(settings).generate("s", "u", 100))
    install_transport(monkeypatch, lambda r: gemini_ok("partial", finish="MAX_TOKENS"))
    with pytest.raises(P.IncompleteOutputError):
        run(P.GeminiProvider(settings).generate("s", "u", 100))


def test_gemini_skips_thought_parts(settings, monkeypatch):
    install_transport(monkeypatch, lambda r: gemini_ok("Answer"))
    result = run(P.GeminiProvider(settings).generate("s", "u", 100))
    assert result.text == "Answer" and result.output_tokens == 3


def test_empty_response_is_retried(settings, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return openai_ok("" if calls["n"] == 1 else "Now with text")
    install_transport(monkeypatch, handler)
    result = run(P.ProviderRouter(settings).generate("s", "u", 100))
    assert result.text == "Now with text"


def test_no_provider_configured(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("AI_PROVIDER", "openai")
    with pytest.raises(P.NoProviderConfigured):
        run(P.ProviderRouter(load_settings()).generate("s", "u", 10))


def test_clean_model_output_strips_wrappers():
    assert P.clean_model_output("```markdown\n# Hi\n\nText\n```") == "# Hi\n\nText"
    assert P.clean_model_output("Here is the rewritten text:\n\nBody.") == "Body."
    assert P.clean_model_output("<text_to_transform>Body</text_to_transform>") == "Body"
    assert P.parse_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_gemini_retry_delay_in_body_is_honoured(settings, monkeypatch):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": {"code": 429, "message": "Resource exhausted", "details": [
                {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "0s"}]}})
        return gemini_ok()
    install_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    result = run(P.ProviderRouter(settings).generate("s", "u", 100))
    assert result.provider == "gemini" and calls["n"] == 2


def test_exhausted_daily_quota_is_not_retried_but_falls_back(settings, monkeypatch):
    calls = {"gemini": 0}

    def handler(request):
        if "googleapis" in str(request.url):
            calls["gemini"] += 1
            return httpx.Response(429, json={"error": {"message": "Quota exceeded for metric generate_content_free_tier_requests, quotaId GenerateRequestsPerDayPerProjectPerModel-FreeTier"}})
        return openai_ok()
    install_transport(monkeypatch, handler)
    monkeypatch.setattr(settings, "ai_provider", "gemini")
    result = run(P.ProviderRouter(settings).generate("s", "u", 100))
    assert calls["gemini"] == 1 and result.provider == "openai" and result.fallback_used


def test_clean_model_output_uses_plain_spaces_and_hyphens():
    assert P.clean_model_output("grew 42 % to 12 GWh in 2021‑2024") == "grew 42% to 12 GWh in 2021-2024"
