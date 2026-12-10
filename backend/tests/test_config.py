import os

import pytest

from backend.engine.config import ConfigError, load_settings


def _load(monkeypatch, **env):
    for key in ["APP_ENV", "AI_PROVIDER", "OPENAI_API_KEY", "GEMINI_API_KEY", "SECRET_KEY", "AI_MODEL",
                "AI_CONTEXT_WINDOW", "AI_MAX_OUTPUT_TOKENS", "CORS_ORIGINS", "AI_MAX_RETRIES"]:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return load_settings()


def test_development_defaults_warn_without_keys(monkeypatch):
    s = _load(monkeypatch)
    assert s.ai_provider == "openai"
    assert any("No API key" in w for w in s.warnings)
    assert any("SECRET_KEY" in w for w in s.warnings)
    assert s.usable_providers() == []


def test_production_requires_secret_key(monkeypatch):
    with pytest.raises(ConfigError, match="SECRET_KEY"):
        _load(monkeypatch, APP_ENV="production", OPENAI_API_KEY="sk-test")


def test_production_requires_an_ai_key(monkeypatch):
    with pytest.raises(ConfigError, match="GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY"):
        _load(monkeypatch, APP_ENV="production", SECRET_KEY="x" * 40)


def test_mock_provider_refused_in_production(monkeypatch):
    with pytest.raises(ConfigError, match="mock"):
        _load(monkeypatch, APP_ENV="production", SECRET_KEY="x" * 40, AI_PROVIDER="mock", OPENAI_API_KEY="sk-a")


def test_wildcard_cors_refused_in_production(monkeypatch):
    with pytest.raises(ConfigError, match="CORS"):
        _load(monkeypatch, APP_ENV="production", SECRET_KEY="x" * 40, OPENAI_API_KEY="sk-a", CORS_ORIGINS="*")


def test_invalid_values_are_rejected(monkeypatch):
    with pytest.raises(ConfigError, match="AI_PROVIDER"):
        _load(monkeypatch, AI_PROVIDER="claude-ish")
    with pytest.raises(ConfigError, match="integer"):
        _load(monkeypatch, AI_CONTEXT_WINDOW="lots")
    with pytest.raises(ConfigError, match="smaller"):
        _load(monkeypatch, AI_CONTEXT_WINDOW="8000", AI_MAX_OUTPUT_TOKENS="9000")
    with pytest.raises(ConfigError, match="<= 8"):
        _load(monkeypatch, AI_MAX_RETRIES="50")


def test_fallback_order_and_model_override(monkeypatch):
    s = _load(monkeypatch, OPENAI_API_KEY="sk-a", GEMINI_API_KEY="g-b", AI_MODEL="custom-model")
    assert s.provider_order() == ["openai", "gemini"]
    assert s.model_for("openai") == "custom-model"
    assert s.model_for("gemini") == s.gemini_model
    s = _load(monkeypatch, AI_PROVIDER="openai", GEMINI_API_KEY="g-b")
    assert s.usable_providers() == ["gemini"]
    assert any("will use gemini" in w for w in s.warnings)


def test_public_summary_never_contains_keys(monkeypatch):
    s = _load(monkeypatch, OPENAI_API_KEY="sk-supersecretvalue123", GEMINI_API_KEY="AIzaSecretGeminiKey999",
              SECRET_KEY="y" * 40)
    dumped = str(s.public_summary())
    assert "supersecret" not in dumped and "SecretGemini" not in dumped and "yyyy" not in dumped


def test_production_sqlite_warns_about_persistence(monkeypatch):
    s = _load(monkeypatch, APP_ENV="production", SECRET_KEY="x" * 40, GEMINI_API_KEY="g", AI_PROVIDER="gemini")
    assert any("persistent disk" in w for w in s.warnings)


def test_postgres_urls_are_normalised():
    from backend.engine.store import normalise_database_url
    assert normalise_database_url("postgres://u:p@h/db?sslmode=require") == "postgresql+psycopg://u:p@h/db?sslmode=require"
    assert normalise_database_url("postgresql://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert normalise_database_url("sqlite:///x.db") == "sqlite:///x.db"
