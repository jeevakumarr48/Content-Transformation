"""Server-side configuration and environment validation.

All secrets are read from the environment only. Nothing in this module is ever
sent to the client except through `Settings.public_summary()`, which strips
credentials.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache

APP_VERSION = "2.0.0"

# Defaults are current model families at the time of writing (Dec 2026). They are
# only defaults: set AI_MODEL / OPENAI_MODEL / GEMINI_MODEL to override without a
# code change.
DEFAULT_OPENAI_MODEL = "gpt-6-luna"
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_FALLBACK_ORDER = ("gemini", "groq", "openai")

VALID_PROVIDERS = ("openai", "gemini", "groq", "mock")
REAL_PROVIDERS = ("openai", "gemini", "groq")


class ConfigError(ValueError):
    """Raised when the environment is invalid for the requested APP_ENV."""


def _int(name: str, default: int, minimum: int | None = None, maximum: int | None = None) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{name} must be <= {maximum}")
    return value


def _float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}")
    return value


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


@dataclass
class Settings:
    app_env: str = "development"
    secret_key: str = ""
    secret_key_auto: bool = False   # generated once and kept in the database
    database_url: str = ""
    cors_origins: list[str] = field(default_factory=list)

    ai_provider: str = "openai"
    ai_model: str = ""
    openai_api_key: str = ""
    openai_model: str = DEFAULT_OPENAI_MODEL
    openai_base_url: str = "https://api.openai.com/v1"
    openai_reasoning_effort: str = ""
    gemini_api_key: str = ""
    gemini_model: str = DEFAULT_GEMINI_MODEL
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    # Gemini 3 models think before answering and those tokens count against
    # maxOutputTokens. Keep thinking low and give it its own allowance on top of
    # the output budget, or short rewrites end with MAX_TOKENS and no text.
    gemini_thinking_level: str = "low"
    gemini_thinking_allowance: int = 4_096
    groq_api_key: str = ""
    groq_model: str = DEFAULT_GROQ_MODEL
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_max_output_tokens: int = 4_096
    groq_max_request_tokens: int = 7_000
    groq_tokens_per_minute: int = 7_500
    enable_fallback: bool = True
    fallback_order: tuple = DEFAULT_FALLBACK_ORDER
    auto_retry_delay_s: float = 20.0
    auto_retry_rounds: int = 1
    # "background": jobs run as asyncio tasks in a long-lived server (Docker, Render).
    # "request": serverless hosts (Vercel) — the browser drives a job through
    # POST /api/jobs/{id}/work calls, each doing up to work_budget_s of processing.
    job_runner: str = "background"
    work_budget_s: float = 200.0
    on_vercel: bool = False

    # Model limits (tokens). Configurable because providers change them.
    context_window: int = 128_000
    max_output_tokens: int = 16_000

    request_timeout_s: float = 90.0
    max_retries: int = 3
    max_concurrency: int = 3
    chunk_target_tokens: int = 2_000
    chunk_overlap_tokens: int = 150

    max_input_words: int = 250_000
    max_chunks_per_job: int = 600
    max_upload_mb: int = 25
    sync_wait_s: float = 0.0

    rate_limit_per_minute: int = 30
    price_input_per_1m: float = 0.0
    price_output_per_1m: float = 0.0

    warnings: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ helpers
    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def model_for(self, provider: str) -> str:
        if provider == self.ai_provider and self.ai_model:
            return self.ai_model
        if provider == "openai":
            return self.openai_model
        if provider == "gemini":
            return self.gemini_model
        if provider == "groq":
            return self.groq_model
        return "mock-echo-1"

    def provider_order(self) -> list[str]:
        """Primary first, then the configured fallback (if any)."""
        order = [self.ai_provider]
        if self.enable_fallback and self.ai_provider != "mock":
            for name in self.fallback_order:
                if name not in order and self.has_key(name):
                    order.append(name)
        return order

    def has_key(self, provider: str) -> bool:
        if provider == "openai":
            return bool(self.openai_api_key)
        if provider == "gemini":
            return bool(self.gemini_api_key)
        if provider == "groq":
            return bool(self.groq_api_key)
        return provider == "mock"

    def usable_providers(self) -> list[str]:
        return [p for p in self.provider_order() if self.has_key(p)]

    def public_summary(self) -> dict:
        """Safe to return to the browser: no keys, no URLs with credentials."""
        providers = []
        for name in REAL_PROVIDERS:
            providers.append({
                "name": name,
                "configured": self.has_key(name),
                "model": self.model_for(name),
                "primary": self.ai_provider == name,
                "in_fallback_chain": name in self.provider_order(),
            })
        if self.ai_provider == "mock":
            providers.append({"name": "mock", "configured": True, "model": "mock-echo-1",
                              "primary": True, "in_fallback_chain": True})
        return {
            "environment": self.app_env,
            "primary_provider": self.ai_provider,
            "fallback_enabled": self.enable_fallback,
            "fallback_order": [p for p in self.provider_order()],
            "providers": providers,
            "mock_provider_active": self.ai_provider == "mock",
            "job_runner": self.job_runner,
            "limits": {
                "max_input_words": self.max_input_words,
                "max_upload_mb": self.max_upload_mb,
                "max_chunks_per_job": self.max_chunks_per_job,
                "context_window_tokens": self.context_window,
                "max_output_tokens": self.max_output_tokens,
                "chunk_target_tokens": self.chunk_target_tokens,
                "max_concurrency": self.max_concurrency,
                "request_timeout_s": self.request_timeout_s,
                "max_retries": self.max_retries,
            },
            "pricing_configured": bool(self.price_input_per_1m or self.price_output_per_1m),
            "warnings": list(self.warnings),
        }


def load_settings() -> Settings:
    """Read and validate the environment. Raises ConfigError on fatal problems."""
    s = Settings()
    # Vercel sets VERCEL=1; deployments there are production unless APP_ENV says otherwise
    s.app_env = (os.getenv("APP_ENV") or ("production" if os.getenv("VERCEL") else "development")).strip().lower()
    if s.app_env not in ("development", "production", "test"):
        raise ConfigError("APP_ENV must be development, production or test")

    s.secret_key = os.getenv("SECRET_KEY", "")
    s.database_url = os.getenv("DATABASE_URL", "").strip()
    origins = os.getenv("CORS_ORIGINS") or os.getenv("FRONTEND_ORIGINS") or \
        "http://localhost:5174,http://127.0.0.1:5174,http://localhost:4173"
    s.cors_origins = [o.strip().rstrip("/") for o in origins.split(",") if o.strip()]

    s.ai_provider = (os.getenv("AI_PROVIDER") or "openai").strip().lower()
    if s.ai_provider not in VALID_PROVIDERS:
        raise ConfigError(f"AI_PROVIDER must be one of {', '.join(VALID_PROVIDERS)}")
    s.ai_model = (os.getenv("AI_MODEL") or "").strip()
    s.openai_api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    s.openai_model = (os.getenv("OPENAI_MODEL") or DEFAULT_OPENAI_MODEL).strip()
    s.openai_base_url = (os.getenv("OPENAI_BASE_URL") or s.openai_base_url).rstrip("/")
    s.openai_reasoning_effort = (os.getenv("OPENAI_REASONING_EFFORT") or "").strip().lower()
    s.gemini_api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    s.gemini_model = (os.getenv("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
    s.gemini_base_url = (os.getenv("GEMINI_BASE_URL") or s.gemini_base_url).rstrip("/")
    s.gemini_thinking_level = (os.getenv("GEMINI_THINKING_LEVEL") or "low").strip().lower()
    if s.gemini_thinking_level in ("off", "none", "default"):
        s.gemini_thinking_level = ""
    if s.gemini_thinking_level and s.gemini_thinking_level not in ("minimal", "low", "medium", "high"):
        raise ConfigError("GEMINI_THINKING_LEVEL must be minimal, low, medium, high or off")
    s.gemini_thinking_allowance = _int("GEMINI_THINKING_ALLOWANCE", 4_096, minimum=0, maximum=32_768)
    s.groq_api_key = (os.getenv("GROQ_API_KEY") or "").strip()
    s.groq_model = (os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL).strip()
    s.groq_base_url = (os.getenv("GROQ_BASE_URL") or s.groq_base_url).rstrip("/")
    s.groq_max_output_tokens = _int("GROQ_MAX_OUTPUT_TOKENS", 4_096, minimum=256)
    s.groq_max_request_tokens = _int("GROQ_MAX_REQUEST_TOKENS", 7_000, minimum=2_000)
    s.groq_tokens_per_minute = _int("GROQ_TOKENS_PER_MINUTE", 7_500, minimum=0)  # 0 = no local throttle
    s.enable_fallback = _bool("AI_ENABLE_FALLBACK", True)
    raw_order = [p.strip().lower() for p in (os.getenv("AI_FALLBACK_ORDER") or "").split(",") if p.strip()]
    if raw_order:
        bad = [p for p in raw_order if p not in REAL_PROVIDERS]
        if bad:
            raise ConfigError(f"AI_FALLBACK_ORDER has unknown providers: {', '.join(bad)}")
        s.fallback_order = tuple(raw_order)
    s.auto_retry_delay_s = _float("AUTO_RETRY_DELAY_SECONDS", 20.0)
    s.auto_retry_rounds = _int("AUTO_RETRY_ROUNDS", 1, minimum=0, maximum=5)
    s.on_vercel = bool(os.getenv("VERCEL"))
    s.job_runner = (os.getenv("JOB_RUNNER") or ("request" if s.on_vercel else "background")).strip().lower()
    if s.job_runner not in ("background", "request"):
        raise ConfigError("JOB_RUNNER must be background or request")
    s.work_budget_s = _float("WORK_BUDGET_SECONDS", 200.0, minimum=5.0)

    s.context_window = _int("AI_CONTEXT_WINDOW", 128_000, minimum=4_000)
    s.max_output_tokens = _int("AI_MAX_OUTPUT_TOKENS", 16_000, minimum=512)
    s.request_timeout_s = _float("AI_TIMEOUT_SECONDS", 90.0, minimum=1.0)
    s.max_retries = _int("AI_MAX_RETRIES", 3, minimum=0, maximum=8)
    s.max_concurrency = _int("AI_MAX_CONCURRENCY", 3, minimum=1, maximum=32)
    s.chunk_target_tokens = _int("CHUNK_TARGET_TOKENS", 2_000, minimum=200)
    s.chunk_overlap_tokens = _int("CHUNK_OVERLAP_TOKENS", 150, minimum=0, maximum=2_000)
    s.max_input_words = _int("MAX_INPUT_WORDS", 250_000, minimum=100)
    s.max_chunks_per_job = _int("MAX_CHUNKS_PER_JOB", 600, minimum=1)
    # Vercel functions accept request bodies up to 4.5 MB
    s.max_upload_mb = _int("MAX_UPLOAD_MB", 4 if s.on_vercel else 25, minimum=1, maximum=500)
    s.sync_wait_s = _float("TRANSFORM_SYNC_WAIT_SECONDS", 0.0)
    s.rate_limit_per_minute = _int("RATE_LIMIT_PER_MINUTE", 30, minimum=0)
    s.price_input_per_1m = _float("AI_PRICE_INPUT_PER_1M", 0.0)
    s.price_output_per_1m = _float("AI_PRICE_OUTPUT_PER_1M", 0.0)

    if s.max_output_tokens >= s.context_window:
        raise ConfigError("AI_MAX_OUTPUT_TOKENS must be smaller than AI_CONTEXT_WINDOW")

    # ---- environment-specific validation
    if s.ai_provider == "mock" and s.is_production:
        raise ConfigError("AI_PROVIDER=mock is not allowed when APP_ENV=production")
    if s.is_production:
        if len(s.secret_key) < 32:
            if s.database_url and not s.database_url.startswith("sqlite"):
                # A persistent database can hold a generated key, so the app still starts.
                if s.secret_key:
                    s.warnings.append("SECRET_KEY is shorter than 32 characters; using a generated key stored in the database instead.")
                s.secret_key, s.secret_key_auto = "", True
            else:
                raise ConfigError("SECRET_KEY must be set to at least 32 characters in production")
        if not (s.openai_api_key or s.gemini_api_key or s.groq_api_key):
            raise ConfigError("Production needs at least one of GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY")
        if any(o == "*" for o in s.cors_origins):
            raise ConfigError("CORS_ORIGINS may not contain '*' in production")
    else:
        if not s.secret_key:
            s.secret_key = "dev-only-insecure-secret-key-change-me"
            s.warnings.append("SECRET_KEY is not set; using an insecure development key.")

    if s.on_vercel and (not s.database_url or s.database_url.startswith("sqlite")):
        raise ConfigError("On Vercel, set DATABASE_URL to a Postgres database (for example Neon). "
                          "Vercel's filesystem is temporary, so SQLite would lose every job and history entry.")
    if s.is_production and (not s.database_url or s.database_url.startswith("sqlite")):
        s.warnings.append("Using SQLite in production: history is only kept if the database file is on a persistent disk. "
                          "On hosts with an ephemeral filesystem (e.g. Render free), set DATABASE_URL to a Postgres database.")
    if s.ai_provider != "mock" and not s.has_key(s.ai_provider):
        others = [p for p in s.fallback_order if p != s.ai_provider and s.has_key(p)]
        if others and s.enable_fallback:
            s.warnings.append(
                f"AI_PROVIDER={s.ai_provider} has no API key; requests will use {others[0]} instead.")
        else:
            s.warnings.append(
                f"No API key for AI_PROVIDER={s.ai_provider}. Transformations will fail until "
                f"{s.ai_provider.upper()}_API_KEY is set.")
    if s.ai_provider == "mock":
        s.warnings.append("Mock provider is active: outputs are deterministic test text, not AI-generated.")
    return s


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return load_settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()
