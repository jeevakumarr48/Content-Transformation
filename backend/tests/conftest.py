"""Shared fixtures. Tests use the deterministic mock provider and a temporary database.

The mock provider is for infrastructure tests only; live provider calls are in
test_live_providers.py and run only when real API keys are present.
"""
import os
import sys

import pytest

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("AI_PROVIDER", "mock")
os.environ.setdefault("SECRET_KEY", "test-secret-key-test-secret-key-0000")
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "0")
os.environ.setdefault("AUTO_RETRY_DELAY_SECONDS", "0.01")
os.environ.setdefault("GROQ_TOKENS_PER_MINUTE", "0")  # pacing is tested explicitly

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backend.engine import build_state  # noqa: E402
from backend.engine.config import load_settings  # noqa: E402
from backend.engine.store import Store  # noqa: E402


def make_state(tmp_path, **env):
    old = {}
    for key, value in env.items():
        old[key] = os.environ.get(key)
        os.environ[key] = str(value)
    try:
        settings = load_settings()
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    pg = os.getenv("TEST_DATABASE_URL")
    if pg:  # run the suite against PostgreSQL: fresh schema per test
        from backend.engine.store import metadata
        store = Store(pg)
        metadata.drop_all(store.engine)
        metadata.create_all(store.engine)
    else:
        store = Store(f"sqlite:///{tmp_path}/test.db")
    state = build_state(settings, store)
    state.router.backoff_base = 0.001
    return state


@pytest.fixture
def state(tmp_path):
    return make_state(tmp_path)


@pytest.fixture
def mock(state):
    return state.router.providers["mock"]


@pytest.fixture
def client(state):
    from fastapi.testclient import TestClient
    from backend import main
    from backend.engine import api as api_module
    api_module.limiter.hits.clear()
    previous = main.app.state.ct
    main.app.state.ct = state
    main.engine_state = state
    with TestClient(main.app, headers={"X-Client-Id": "test-client-0000000001"}) as c:
        yield c
    main.app.state.ct = previous
    main.engine_state = previous


_REAL_KEYS = ("OPENAI_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY")


@pytest.fixture(autouse=True)
def _no_real_keys_outside_live_tests(request, monkeypatch):
    """Keys in the developer's or CI's environment must not change what offline tests see."""
    if request.node.get_closest_marker("live"):
        return
    for key in _REAL_KEYS:
        monkeypatch.delenv(key, raising=False)
