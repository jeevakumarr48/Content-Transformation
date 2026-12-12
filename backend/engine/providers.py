"""AI provider integrations with retry, timeout, rate-limit handling and fallback.

Providers:
  * OpenAI  (Responses API, preferred)
  * Gemini  (generateContent)
  * Groq    (OpenAI-compatible Chat Completions)
  * Mock    (deterministic, for automated tests and local development only;
             refused when APP_ENV=production)

API keys are only ever placed in request headers. They are never logged and
never included in error messages returned to clients.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field

import httpx

from .config import Settings

log = logging.getLogger("engine.providers")


# --------------------------------------------------------------------------- errors
class ProviderError(Exception):
    """A provider call failed. `retryable` tells the router whether to try again."""

    def __init__(self, message: str, *, provider: str = "", status: int | None = None,
                 retryable: bool = False, retry_after: float | None = None):
        super().__init__(message)
        self.provider = provider
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


class IncompleteOutputError(ProviderError):
    """The model stopped because it hit the output-token limit."""


class NoProviderConfigured(ProviderError):
    pass


class AllProvidersFailed(ProviderError):
    pass


@dataclass
class GenerationResult:
    text: str
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    finish_reason: str = "stop"
    attempts: int = 1
    fallback_used: bool = False
    errors: list[str] = field(default_factory=list)


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _scrub(message: str) -> str:
    """Remove anything that looks like a credential from provider error text."""
    message = re.sub(r"(sk-[A-Za-z0-9_\-]{6})[A-Za-z0-9_\-]+", r"\1…", message)
    message = re.sub(r"(AIza[0-9A-Za-z_\-]{4})[0-9A-Za-z_\-]+", r"\1…", message)
    message = re.sub(r"(key=)[^&\s]+", r"\1…", message)
    return message[:400]


def _http_error(provider: str, response: httpx.Response) -> ProviderError:
    status = response.status_code
    try:
        body = response.json()
        detail = body.get("error", {}).get("message") if isinstance(body.get("error"), dict) else str(body)[:200]
    except Exception:
        detail = response.text[:200]
    detail = _scrub(detail or "")
    retryable = status in (408, 409, 425, 429) or status >= 500
    retry_after = _retry_after(response)
    if status == 429:
        raw = response.text[:4000]
        # Gemini puts the wait in the body: "retryDelay": "17s"
        delay = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', raw)
        if delay and retry_after is None:
            retry_after = float(delay.group(1))
        # A spent daily quota will not recover by retrying, even though Gemini still
        # sends a retryDelay with it. A per-minute quota (same message, PerMinute id) will.
        daily = re.search(r"PerDay|per day|insufficient_quota", raw, re.I)
        if daily or (re.search(r"exceeded your current quota", raw, re.I) and not delay):
            return ProviderError(f"{provider}: HTTP 429 — quota exhausted for now (daily or account quota). {detail}".strip(),
                                 provider=provider, status=status, retryable=False)
    hint = {
        401: "authentication failed (check the API key)",
        403: "access denied for this key or model",
        404: "model or endpoint not found (check the model name)",
        429: "rate limit or quota exceeded",
        503: "provider overloaded or unavailable",
    }.get(status, "request failed")
    return ProviderError(f"{provider}: HTTP {status} — {hint}. {detail}".strip(), provider=provider,
                         status=status, retryable=retryable, retry_after=retry_after)


# --------------------------------------------------------------------------- providers
class BaseProvider:
    name = "base"

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def model(self) -> str:
        return self.settings.model_for(self.name)

    async def generate(self, system: str, user: str, max_output_tokens: int, *, json_mode: bool = False) -> GenerationResult:
        raise NotImplementedError


class OpenAIProvider(BaseProvider):
    name = "openai"

    async def generate(self, system, user, max_output_tokens, *, json_mode=False):
        s = self.settings
        payload: dict = {
            "model": self.model,
            "instructions": system,
            "input": user,
            "max_output_tokens": max_output_tokens,
            "store": False,
        }
        if s.openai_reasoning_effort:
            payload["reasoning"] = {"effort": s.openai_reasoning_effort}
        if json_mode:
            payload["text"] = {"format": {"type": "json_object"}}
        headers = {"Authorization": f"Bearer {s.openai_api_key}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(s.request_timeout_s, connect=15.0)) as client:
                response = await client.post(f"{s.openai_base_url}/responses", headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError("openai: request timed out", provider=self.name, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"openai: network error ({type(exc).__name__})", provider=self.name, retryable=True) from exc
        if response.status_code >= 400:
            raise _http_error(self.name, response)
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError("openai: response was not valid JSON", provider=self.name, retryable=True) from exc

        text_parts = []
        for item in data.get("output") or []:
            if item.get("type") != "message":
                continue
            for part in item.get("content") or []:
                if part.get("type") == "output_text" and part.get("text"):
                    text_parts.append(part["text"])
                elif part.get("type") == "refusal":
                    raise ProviderError("openai: the model refused this request", provider=self.name)
        text = "".join(text_parts) or (data.get("output_text") or "")
        usage = data.get("usage") or {}
        status = data.get("status", "completed")
        reason = (data.get("incomplete_details") or {}).get("reason", "")
        if status == "incomplete":
            if reason == "max_output_tokens":
                raise IncompleteOutputError("openai: output hit the max_output_tokens limit", provider=self.name)
            raise ProviderError(f"openai: incomplete response ({reason or 'unknown reason'})", provider=self.name,
                                retryable=reason != "content_filter")
        if status == "failed":
            err = (data.get("error") or {}).get("message", "unknown error")
            raise ProviderError(f"openai: generation failed: {_scrub(err)}", provider=self.name, retryable=True)
        return GenerationResult(text=text, provider=self.name, model=data.get("model") or self.model,
                                input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                                finish_reason="stop")


class GeminiProvider(BaseProvider):
    name = "gemini"

    async def generate(self, system, user, max_output_tokens, *, json_mode=False):
        s = self.settings
        payload: dict = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            # Thinking tokens count against maxOutputTokens: add a separate allowance for them.
            "generationConfig": {"maxOutputTokens": min(65_536, max_output_tokens + s.gemini_thinking_allowance)},
        }
        if s.gemini_thinking_level and self.model.startswith("gemini-3"):
            payload["generationConfig"]["thinkingConfig"] = {"thinkingLevel": s.gemini_thinking_level}
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        headers = {"x-goog-api-key": s.gemini_api_key, "Content-Type": "application/json"}
        url = f"{s.gemini_base_url}/models/{self.model}:generateContent"
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(s.request_timeout_s, connect=15.0)) as client:
                response = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError("gemini: request timed out", provider=self.name, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"gemini: network error ({type(exc).__name__})", provider=self.name, retryable=True) from exc
        if response.status_code >= 400:
            raise _http_error(self.name, response)
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderError("gemini: response was not valid JSON", provider=self.name, retryable=True) from exc

        feedback = data.get("promptFeedback") or {}
        if feedback.get("blockReason"):
            raise ProviderError(f"gemini: prompt blocked ({feedback['blockReason']})", provider=self.name)
        candidates = data.get("candidates") or []
        if not candidates:
            raise ProviderError("gemini: no candidates returned", provider=self.name, retryable=True)
        candidate = candidates[0]
        finish = candidate.get("finishReason", "STOP")
        parts = (candidate.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if finish == "MAX_TOKENS":
            thoughts = (data.get("usageMetadata") or {}).get("thoughtsTokenCount") or 0
            raise IncompleteOutputError(
                f"gemini: output hit the maxOutputTokens limit ({thoughts} of them spent on thinking)", provider=self.name)
        if finish in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"):
            raise ProviderError(f"gemini: response blocked ({finish})", provider=self.name)
        usage = data.get("usageMetadata") or {}
        return GenerationResult(text=text, provider=self.name, model=data.get("modelVersion") or self.model,
                                input_tokens=usage.get("promptTokenCount"),
                                output_tokens=usage.get("candidatesTokenCount"), finish_reason=finish.lower())


class GroqProvider(BaseProvider):
    """Groq's OpenAI-compatible Chat Completions API (free tier available)."""
    name = "groq"

    async def generate(self, system, user, max_output_tokens, *, json_mode=False):
        s = self.settings
        payload: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_completion_tokens": max_output_tokens,
            "temperature": 0.4,
        }
        if self.model.startswith("openai/gpt-oss"):
            # gpt-oss reasons before answering and those tokens count against max_completion_tokens;
            # keep reasoning short so the rewritten chunk fits inside the free-tier output cap.
            payload["reasoning_effort"] = "low"
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Authorization": f"Bearer {s.groq_api_key}", "Content-Type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(s.request_timeout_s, connect=15.0)) as client:
                response = await client.post(f"{s.groq_base_url}/chat/completions", headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError("groq: request timed out", provider=self.name, retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"groq: network error ({type(exc).__name__})", provider=self.name, retryable=True) from exc
        if response.status_code == 413:
            raise ProviderError("groq: request is larger than this key's tokens-per-minute limit", provider=self.name, status=413)
        if response.status_code >= 400:
            raise _http_error(self.name, response)
        try:
            data = response.json()
            choice = data["choices"][0]
        except (ValueError, KeyError, IndexError) as exc:
            raise ProviderError("groq: malformed response", provider=self.name, retryable=True) from exc
        text = (choice.get("message") or {}).get("content") or ""
        if choice.get("finish_reason") == "length":
            raise IncompleteOutputError("groq: output hit the max_completion_tokens limit", provider=self.name)
        usage = data.get("usage") or {}
        return GenerationResult(text=text, provider=self.name, model=data.get("model") or self.model,
                                input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                                finish_reason=choice.get("finish_reason") or "stop")


class MockProvider(BaseProvider):
    """Deterministic provider for infrastructure tests. Never used in production.

    - transform prompts: returns the text to transform unchanged (so tests can
      verify that every chunk was processed and reassembled in order)
    - digest prompts: returns the first sentence of each paragraph
    - analysis prompts: returns heuristic JSON
    Failure injection hooks let tests simulate rate limits and outages.
    """
    name = "mock"

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.calls = 0
        self.fail_next = 0             # number of upcoming calls that raise a retryable 503
        self.rate_limit_next = 0       # number of upcoming calls that raise 429
        self.fail_permanently = False  # every call raises a non-retryable error
        self.fail_on_marker: str | None = None  # raise for prompts containing this text
        self.max_tokens_marker: str | None = None  # raise IncompleteOutputError for prompts containing it
        self.delay = 0.0
        self.prompts: list[str] = []

    async def generate(self, system, user, max_output_tokens, *, json_mode=False):
        self.calls += 1
        self.prompts.append(user)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail_permanently:
            raise ProviderError("mock: permanent failure", provider=self.name, status=401)
        if self.rate_limit_next > 0:
            self.rate_limit_next -= 1
            raise ProviderError("mock: HTTP 429 — rate limit", provider=self.name, status=429,
                                retryable=True, retry_after=0.01)
        if self.fail_next > 0:
            self.fail_next -= 1
            raise ProviderError("mock: HTTP 503 — unavailable", provider=self.name, status=503, retryable=True)
        if self.fail_on_marker and self.fail_on_marker in user:
            raise ProviderError("mock: injected failure", provider=self.name, status=500, retryable=True)
        match = re.search(r"<text_to_transform[^>]*>\n(.*)\n</text_to_transform>", user, re.S)
        body = match.group(1) if match else user
        if self.max_tokens_marker and self.max_tokens_marker in body and len(body.split()) > 60:
            raise IncompleteOutputError("mock: output hit the token limit", provider=self.name)
        if json_mode:
            words = re.findall(r"[A-Z][a-zA-Z]{3,}", body)
            text = json.dumps({"topic": " ".join(words[:3]) or "Document", "summary": body[:300],
                               "document_type": "document", "key_terms": sorted(set(words))[:10], "entities": []})
        elif "dense factual digest" in system or "still too long" in system:
            out = []
            bullet_no = 0
            for para in re.split(r"\n\s*\n", body):
                para = para.strip()
                if not para:
                    continue
                if para.startswith("#"):
                    out.append(para)
                elif para.startswith("- "):
                    bullet_no += 1  # already a digest: keep every other bullet to condense further
                    if bullet_no % 2:
                        out.append(para)
                else:
                    first = re.split(r"(?<=[.!?])\s", para, maxsplit=1)[0]
                    out.append(f"- {first}")
            text = "\n\n".join(out)
        else:
            text = body
        return GenerationResult(text=text, provider=self.name, model="mock-echo-1",
                                input_tokens=len(user) // 4, output_tokens=len(text) // 4)


# --------------------------------------------------------------------------- router
class TokenRateLimiter:
    """Sliding one-minute token budget, so we wait locally instead of tripping a provider's TPM limit."""

    def __init__(self, tokens_per_minute: int):
        self.limit = tokens_per_minute
        self._events: list[tuple[float, int]] = []
        self._lock = asyncio.Lock()

    def _used(self, now: float) -> int:
        self._events = [(t, n) for t, n in self._events if now - t < 60.0]
        return sum(n for _, n in self._events)

    def wait_time(self, tokens: int) -> float:
        now = time.monotonic()
        tokens = min(tokens, self.limit)
        used = self._used(now)
        if used + tokens <= self.limit:
            return 0.0
        freed = 0
        for t, n in self._events:
            freed += n
            if used - freed + tokens <= self.limit:
                return max(0.0, 60.0 - (now - t)) + 0.05
        return 60.0

    async def acquire(self, tokens: int) -> None:
        async with self._lock:
            while (wait := self.wait_time(tokens)) > 0:
                await asyncio.sleep(wait)
            self._events.append((time.monotonic(), min(tokens, self.limit)))


class ProviderRouter:
    """Routes each call through the provider chain (e.g. Gemini -> Groq -> OpenAI).

    Seamless fallback, decided per call (so per chunk, mid-job):
      * transient errors (timeouts, 5xx, short rate limits) are retried with backoff
      * a long rate-limit wait, an exhausted quota, a bad key or a missing model
        moves straight to the next provider
      * providers that failed that way are skipped by later calls for a while
        (circuit breaker) instead of being tried and failing on every chunk
      * an output cut off by one provider's token limit is retried on the next
    """

    LONG_WAIT_S = 15.0
    QUOTA_COOLDOWN_S = 15 * 60
    AUTH_COOLDOWN_S = 60 * 60
    OVERLOAD_COOLDOWN_S = 60.0
    RATE_WAIT_BUDGET_S = 180.0  # per call and provider: short announced rate-limit waits

    def __init__(self, settings: Settings, providers: dict[str, BaseProvider] | None = None):
        self.settings = settings
        self.providers: dict[str, BaseProvider] = providers or {
            "openai": OpenAIProvider(settings),
            "gemini": GeminiProvider(settings),
            "groq": GroqProvider(settings),
            "mock": MockProvider(settings),
        }
        self.backoff_base = 1.0
        self.max_backoff = 30.0
        self._cooldown: dict[str, float] = {}       # short rate-limit pauses
        self._disabled: dict[str, tuple[float, str]] = {}  # quota/auth/model problems
        self._semaphore = asyncio.Semaphore(settings.max_concurrency)
        self._limiters: dict[str, TokenRateLimiter] = {}
        if settings.groq_tokens_per_minute > 0:
            self._limiters["groq"] = TokenRateLimiter(settings.groq_tokens_per_minute)

    def order(self) -> list[str]:
        usable = self.settings.usable_providers()
        if self.settings.ai_provider == "mock" and self.settings.is_production:
            return []
        return [p for p in usable if p in self.providers]

    def status(self) -> dict:
        now = time.monotonic()
        return {name: {"available_in_s": round(max(0.0, until - now)), "reason": reason}
                for name, (until, reason) in self._disabled.items() if until > now}

    def _available_at(self, name: str) -> float:
        disabled = self._disabled.get(name, (0.0, ""))[0]
        return max(disabled, self._cooldown.get(name, 0.0))

    def _plan(self, order: list[str]) -> list[str]:
        """Providers that are usable now keep their order; benched ones go last."""
        now = time.monotonic()
        ready = [n for n in order if self._available_at(n) <= now]
        benched = sorted((n for n in order if self._available_at(n) > now), key=self._available_at)
        return ready + benched

    def _bench(self, name: str, seconds: float, reason: str) -> None:
        until = time.monotonic() + seconds
        if until > self._disabled.get(name, (0.0, ""))[0]:
            self._disabled[name] = (until, reason)

    def _ready_after(self, names: list[str], seconds: float) -> bool:
        """Is any of these providers usable within `seconds`? Benched ones (spent quota,
        bad key) are not worth leaving a merely rate-limited provider for."""
        limit = time.monotonic() + seconds
        return any(self._available_at(n) <= limit for n in names)

    def reset(self) -> None:
        """Forget benched providers (e.g. when the user asks to retry)."""
        self._disabled.clear()
        self._cooldown.clear()

    def _cap(self, name: str, requested: int) -> int:
        if name == "groq":
            return min(requested, self.settings.groq_max_output_tokens)
        return requested

    async def generate(self, system: str, user: str, max_output_tokens: int, *, json_mode: bool = False) -> GenerationResult:
        order = self.order()
        if not order:
            raise NoProviderConfigured(
                "No AI provider is configured. Set GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY on the server.")
        plan = self._plan(order)
        errors: list[str] = []
        attempts = 0
        incomplete: IncompleteOutputError | None = None
        for index, name in enumerate(plan):
            provider = self.providers[name]
            # Skip a benched provider while others remain. As the last option it is tried
            # anyway, after at most a short rate-limit pause.
            wait_here = self._available_at(name) - time.monotonic()
            if wait_here > 0:
                if self._ready_after(plan[index + 1:], wait_here - 0.001):
                    continue  # a later provider is usable sooner
                pause = self._cooldown.get(name, 0.0) - time.monotonic()
                if pause > 0:
                    await asyncio.sleep(min(60.0, pause))
            attempt = 0
            rate_waited = 0.0
            while attempt <= self.settings.max_retries:
                # Another call just hit this provider's rate limit: wait it out instead of
                # sending a request that is certain to be refused (free tiers have small
                # tokens-per-minute budgets that concurrent chunks share).
                pause = self._cooldown.get(name, 0.0) - time.monotonic()
                if pause > 0:
                    await asyncio.sleep(min(self.LONG_WAIT_S, pause))
                attempts += 1
                try:
                    cap = self._cap(name, max_output_tokens)
                    limiter = self._limiters.get(name)
                    if limiter is not None:
                        # providers count input plus the requested output against the per-minute budget
                        await limiter.acquire(_estimate_request_tokens(system, user) + cap)
                    async with self._semaphore:
                        result = await provider.generate(system, user, cap, json_mode=json_mode)
                except IncompleteOutputError as exc:
                    errors.append(str(exc))
                    log.warning("provider %s hit its output limit: %s", name, exc)
                    incomplete = exc
                    break  # another provider may allow a longer output
                except ProviderError as exc:
                    errors.append(str(exc))
                    log.warning("provider %s call %d failed: %s", name, attempts, exc)
                    if exc.status in (401, 403):
                        self._bench(name, self.AUTH_COOLDOWN_S, "authentication failed")
                        break
                    if exc.status == 404:
                        self._bench(name, self.AUTH_COOLDOWN_S, "model not found")
                        break
                    if exc.status == 429 and not exc.retryable:
                        self._bench(name, self.QUOTA_COOLDOWN_S, "quota exhausted")
                        break
                    if not exc.retryable or attempt >= self.settings.max_retries:
                        if exc.retryable and (exc.status or 0) >= 500 and self._ready_after(plan[index + 1:], 0.0):
                            # Overloaded ("high demand") for every retry: let later chunks go
                            # straight to the next provider for a minute instead of each one
                            # spending its whole retry budget here first.
                            self._bench(name, self.OVERLOAD_COOLDOWN_S, "overloaded")
                        break
                    wait = exc.retry_after if exc.retry_after is not None else \
                        min(self.max_backoff, self.backoff_base * (2 ** attempt)) * (0.75 + random.random() * 0.5)
                    if exc.status == 429:
                        self._cooldown[name] = max(self._cooldown.get(name, 0.0), time.monotonic() + min(wait, 120.0))
                        if wait > self.LONG_WAIT_S and self._ready_after(plan[index + 1:], wait):
                            break  # don't stall the job: hand over to the next provider now
                        if exc.retry_after is not None and wait <= self.LONG_WAIT_S \
                                and rate_waited + wait <= self.RATE_WAIT_BUDGET_S:
                            # A short, provider-announced wait (e.g. Groq's per-minute token
                            # budget) is pacing, not failure: it does not use up a retry.
                            rate_waited += wait
                            await asyncio.sleep(wait)
                            continue
                    attempt += 1
                    await asyncio.sleep(min(wait, 60.0))
                    continue
                if not result.text or not result.text.strip():
                    errors.append(f"{name}: empty response")
                    attempt += 1
                    continue
                result.attempts = attempts
                result.fallback_used = name != order[0]
                result.errors = errors
                return result
        if incomplete is not None:
            raise IncompleteOutputError("Every available provider hit its output-token limit for this text.",
                                        provider=incomplete.provider)
        raise AllProvidersFailed("All configured AI providers failed. " + " | ".join(errors[-3:]),
                                 retryable=True)


_PLAIN_CHARS = str.maketrans({"\u202f": " ", "\u00a0": " ", "\u2007": " ", "\u2009": " ",
                              "\u2011": "-", "\u2010": "-"})
_FENCE_RE = re.compile(r"^```[a-zA-Z]*\n(.*)\n```\s*$", re.S)
_PREAMBLE_RE = re.compile(r"^(?:sure[,!.]?\s*)?(?:here(?:'s| is| are)\b[^\n]{0,120}:\s*\n+)", re.I)


def _estimate_request_tokens(system: str, user: str) -> int:
    from .tokens import estimate_tokens
    return estimate_tokens(system) + estimate_tokens(user) + 20


def clean_model_output(text: str) -> str:
    """Strip wrapping code fences and chatty preambles; reject leaked prompt tags."""
    # Some models (gpt-oss) write narrow/no-break spaces and hyphens ("42\u202f%", "2021\u20112024");
    # use plain characters so numbers stay searchable and exports render with any font.
    text = re.sub(r"(\d)[\u202f\u00a0]%", r"\1%", text or "")
    text = text.translate(_PLAIN_CHARS).strip()
    fence = _FENCE_RE.match(text)
    if fence:
        text = fence.group(1).strip()
    text = _PREAMBLE_RE.sub("", text, count=1).strip()
    text = re.sub(r"</?(?:text_to_transform|previous_text|context)[^>]*>", "", text).strip()
    return text


def parse_json_object(text: str) -> dict:
    text = clean_model_output(text)
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            raise
        value = json.loads(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value
