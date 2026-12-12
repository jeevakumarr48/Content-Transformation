"""Request-driven job runner used on serverless hosts (Vercel): the browser calls
POST /api/jobs/{id}/work repeatedly; each call works for a bounded time and saves progress."""
import asyncio

import pytest

from .conftest import make_state
from .docgen import make_text


@pytest.fixture
def rstate(tmp_path):
    return make_state(tmp_path, JOB_RUNNER="request", WORK_BUDGET_SECONDS="5", AI_MAX_CONCURRENCY="2",
                      CHUNK_TARGET_TOKENS="400")


@pytest.fixture
def rclient(rstate):
    from fastapi.testclient import TestClient
    from backend import main
    from backend.engine import api as api_module
    api_module.limiter.hits.clear()
    previous = main.app.state.ct
    main.app.state.ct = rstate
    main.engine_state = rstate
    with TestClient(main.app, headers={"X-Client-Id": "test-client-serverless-01"}) as c:
        yield c
    main.app.state.ct = previous
    main.engine_state = previous


def test_vercel_defaults(monkeypatch, tmp_path):
    from backend.engine.config import ConfigError, load_settings
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_for_config_only")
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ConfigError, match="Postgres"):
        load_settings()
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host/db")
    s = load_settings()
    assert s.job_runner == "request" and s.max_upload_mb == 4 and s.is_production
    assert s.public_summary()["job_runner"] == "request"


def test_job_waits_for_the_browser_then_completes_across_calls(rclient, rstate):
    mock = rstate.router.providers["mock"]
    mock.delay = 0.05
    text = make_text(3_000)
    job = rclient.post("/api/transform", json={"text": text, "mode": "paraphrase"}).json()
    assert job["total_chunks"] > 4
    # nothing runs in the background on a serverless host
    assert rclient.get(f"/api/jobs/{job['id']}").json()["status"] == "queued"
    rstate.settings.work_budget_s = 0.12  # force several invocations
    calls, outcome = 0, None
    while calls < 100:
        calls += 1
        data = rclient.post(f"/api/jobs/{job['id']}/work").json()
        outcome = data["work"]
        if outcome != "paused":
            break
    assert data["runner"] == "request"
    assert outcome == "done" and data["status"] == "completed" and calls > 2
    assert data["completed_chunks"] == data["total_chunks"]
    # every chunk processed exactly once despite the pauses
    assert mock.calls <= data["total_chunks"] + 2


def test_map_reduce_pauses_before_combining_and_finishes(rclient, rstate):
    rstate.router.providers["mock"].delay = 0.05
    job = rclient.post("/api/transform", json={"text": make_text(3_000), "mode": "summarize"}).json()
    rstate.settings.work_budget_s = 0.1
    for _ in range(100):
        data = rclient.post(f"/api/jobs/{job['id']}/work").json()
        if data["work"] != "paused":
            break
    assert data["status"] == "completed" and data["generated_text"]


def test_second_concurrent_worker_is_refused(rstate):
    store = rstate.store
    job_id = "00000000-0000-0000-0000-000000000001"
    assert store.acquire_lease(job_id, "a", 30)
    assert not store.acquire_lease(job_id, "b", 30)
    store.release_lease(job_id, "a")
    assert store.acquire_lease(job_id, "b", 30)
    # an expired lease can be taken over (crashed invocation)
    assert store.acquire_lease("job-2", "x", -1)
    assert store.acquire_lease("job-2", "y", 30)


def test_work_on_finished_job_is_idle(rclient, rstate):
    job = rclient.post("/api/transform", json={"text": "A short paragraph to rewrite. It has two sentences."}).json()
    first = rclient.post(f"/api/jobs/{job['id']}/work").json()
    assert first["status"] == "completed"
    assert rclient.post(f"/api/jobs/{job['id']}/work").json()["work"] == "idle"


def test_background_runner_reports_itself(client):
    job = client.post("/api/transform", json={"text": "Rewrite this sentence please. And this one."}).json()
    data = client.post(f"/api/jobs/{job['id']}/work").json()
    assert data["runner"] == "background" and data["work"] == "background"


def test_vercel_entrypoint_explains_startup_errors(tmp_path):
    """A bad environment shows a readable 503 instead of Vercel's opaque crash page."""
    import os
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "APP_ENV", "AI_PROVIDER")}
    env["GROQ_API_KEY"] = "gsk_placeholder_for_startup_test"
    env.update(VERCEL="1", LEGACY_DATA_DIR=str(tmp_path))
    code = ("from fastapi.testclient import TestClient\n"
            "from backend.vercel_app import app\n"
            "r = TestClient(app).get('/api/health'); print(r.status_code, r.json()['detail'])\n"
            "print(TestClient(app).get('/').status_code)")
    out = subprocess.run([sys.executable, "-c", code], cwd=root, env=env, capture_output=True, text=True, timeout=60)
    assert "503 The server could not start. ConfigError: On Vercel, set DATABASE_URL" in out.stdout, out.stderr[-2000:]
    assert out.stdout.strip().endswith("503")


def test_missing_secret_key_is_generated_once_and_kept_in_the_database(monkeypatch, tmp_path):
    from backend.engine import build_state
    from backend.engine.config import ConfigError, load_settings
    from backend.engine.store import Store
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_key_for_config_only")
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ConfigError, match="SECRET_KEY"):
        load_settings()  # SQLite in production: nowhere safe to keep a generated key
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host/db")
    settings = load_settings()
    assert settings.secret_key_auto and settings.secret_key == ""
    store = Store(f"sqlite:///{tmp_path}/k.db")
    first = build_state(settings, store).settings.secret_key
    settings2 = load_settings()
    assert len(first) == 64 and build_state(settings2, store).settings.secret_key == first
