"""Content transformation engine: AI providers, chunking, jobs, history and export."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from .config import Settings, get_settings
from .pipeline import TransformationEngine
from .providers import ProviderRouter
from .store import Store


@dataclass
class EngineState:
    settings: Settings
    store: Store
    router: ProviderRouter
    engine: TransformationEngine


def build_state(settings: Settings | None = None, store: Store | None = None,
                router: ProviderRouter | None = None) -> EngineState:
    settings = settings or get_settings()
    store = store or Store(settings.database_url or None)
    if settings.secret_key_auto and not settings.secret_key:
        import secrets
        settings.secret_key = store.get_or_create_setting("secret_key", lambda: secrets.token_hex(32))
    router = router or ProviderRouter(settings)
    return EngineState(settings, store, router, TransformationEngine(settings, store, router))


class _RedactKeys(logging.Filter):
    """Belt-and-braces: never let an API key reach the logs."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s and len(s) > 8]

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secrets:
            message = record.getMessage()
            if any(s in message for s in self.secrets):
                for s in self.secrets:
                    message = message.replace(s, "[REDACTED]")
                record.msg, record.args = message, ()
        return True


def install_log_redaction(settings: Settings) -> None:
    redactor = _RedactKeys([settings.openai_api_key, settings.gemini_api_key, settings.groq_api_key, settings.secret_key])
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "engine", "httpx"):
        logging.getLogger(name).addFilter(redactor)
    # httpx logs full request URLs at INFO; keep it quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
