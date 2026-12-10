import io
import re

import pytest

from backend.engine.exporter import plain_words

from .docgen import make_docx, make_pdf, make_text
from .helpers import wait_for_job

SAMPLE = ("# Quarterly Update\n\nRevenue grew 18% to $4.2 million in Q3 2025. The team shipped 3 major releases.\n\n"
          "## Risks\n\nSupplier delays could affect delivery in 2026. Mitigation plans are in place.")


def transform(client, text=SAMPLE, **opts):
    body = {"text": text, "mode": "paraphrase", "tone": "professional", "output_format": "auto", "length": "medium"}
    body.update(opts)
    return client.post("/api/transform", json=body)


def test_health_reports_status_without_secrets(client):
    data = client.get("/api/health").json()
    assert data["status"] == "ok" and data["database"] == "ok" and data["ai_ready"] is True
    assert data["config"]["mock_provider_active"] is True
    assert "test-secret-key" not in str(data)


def test_catalog_lists_all_modes_tones_formats(client):
    data = client.get("/api/catalog").json()
    assert len(data["modes"]) == 15 and len(data["tones"]) == 10
    assert len([f for f in data["formats"] if f["key"] != "auto"]) == 10


@pytest.mark.parametrize("body,fragment", [
    ({"text": "   "}, "empty"),
    ({"text": "hello", "mode": "nonsense"}, "Unknown transformation mode"),
    ({"text": "hello", "tone": "angry"}, "Unknown tone"),
    ({"text": "hello", "output_format": "haiku"}, "Unknown output format"),
    ({"text": "hello", "length": "huge"}, "Unknown length"),
    ({"text": "hello", "mode": "custom"}, "custom instructions"),
    ({}, "text"),
])
def test_request_validation(client, body, fragment):
    response = client.post("/api/transform", json=body)
    assert response.status_code == 422
    assert fragment.lower() in response.json()["detail"].lower()


def test_successful_transformation_and_history(client, mock):
    response = transform(client)
    assert response.status_code in (200, 202)
    job = wait_for_job(client, response.json()["id"])
    assert job["status"] == "completed", job
    assert job["generated_text"].strip() and job["provider"] == "mock"
    assert job["completed_chunks"] == job["total_chunks"] == 1
    assert job["quality"]["method"] == "heuristic"
    assert {c["id"] for c in job["quality"]["checks"]} >= {"completeness", "meaning", "facts", "length", "structure", "grammar"}
    # system prompt contains mode/tone instructions; user prompt contains the text
    assert "Revenue grew 18%" in mock.prompts[-1]

    listing = client.get("/api/history").json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == job["id"]
    full = client.get(f"/api/history/{job['id']}").json()
    assert full["original_text"] == SAMPLE and full["mode"] == "paraphrase" and full["tone"] == "professional"
    assert full["created_at"]


def test_history_is_scoped_per_client(client):
    job = wait_for_job(client, transform(client).json()["id"])
    other = {"X-Client-Id": "another-client-000000002"}
    assert client.get("/api/history", headers=other).json()["total"] == 0
    assert client.get(f"/api/history/{job['id']}", headers=other).status_code == 404


def test_edit_regenerate_variation_delete(client, mock):
    job = wait_for_job(client, transform(client).json()["id"])
    edited = client.patch(f"/api/history/{job['id']}", json={"edited_text": "My edited version."}).json()
    assert edited["edited_text"] == "My edited version." and edited["edited"] is True

    calls = mock.calls
    regen = client.post(f"/api/history/{job['id']}/regenerate", json={"variation": False})
    assert regen.status_code == 202
    regen_job = wait_for_job(client, regen.json()["id"])
    assert regen_job["parent_id"] == job["id"] and regen_job["status"] == "completed"
    assert mock.calls > calls, "regenerate must make a fresh AI call, not reuse the cache"

    var = wait_for_job(client, client.post(f"/api/history/{job['id']}/regenerate", json={"variation": True}).json()["id"])
    assert var["options"]["variation"] >= 1
    assert "alternative version" in "".join(mock.prompts[-1:]) or var["status"] == "completed"

    assert client.delete(f"/api/history/{job['id']}").status_code == 200
    assert client.get(f"/api/history/{job['id']}").status_code == 404
    cleared = client.delete("/api/history").json()
    assert cleared["deleted"] == 2
    assert client.get("/api/history").json()["total"] == 0


def test_identical_running_job_is_not_duplicated(client, mock):
    mock.delay = 0.3
    first = transform(client).json()
    second = transform(client).json()
    assert second["id"] == first["id"] and second["duplicate"] is True
    wait_for_job(client, first["id"])


def test_identical_completed_job_reuses_cached_results(client, mock):
    wait_for_job(client, transform(client).json()["id"])
    calls = mock.calls
    job = wait_for_job(client, transform(client).json()["id"])
    assert job["status"] == "completed" and mock.calls == calls
    assert job["usage"]["cached_calls"] == 1


def test_provider_failure_is_reported_and_retry_recovers(client, mock):
    mock.fail_permanently = True
    job = wait_for_job(client, transform(client, text="Unique text for failure test. " * 5).json()["id"])
    assert job["status"] == "failed" and "failed" in job["error"].lower()
    assert job["failed_chunks"] == 1
    mock.fail_permanently = False
    assert client.post(f"/api/jobs/{job['id']}/retry").status_code == 200
    job = wait_for_job(client, job["id"])
    assert job["status"] == "completed"


def test_no_provider_returns_503(client, state, monkeypatch):
    monkeypatch.setattr(state.router, "order", lambda: [])
    response = transform(client)
    assert response.status_code == 503 and "OPENAI_API_KEY" in response.json()["detail"]


def test_over_capacity_input_is_rejected(client, state):
    state.settings.max_input_words = 100
    response = transform(client, text="word " * 500)
    assert response.status_code == 422 and "MAX_INPUT_WORDS" in response.json()["detail"]


def test_estimate_reports_counts_and_chunks(client):
    text = make_text(12_000)
    data = client.post("/api/estimate", json={"text": text, "mode": "paraphrase"}).json()
    assert data["words"] >= 12_000 and data["chunk_count"] > 1 and data["strategy"] == "per_chunk"
    assert data["estimated_tokens"] > data["words"]
    assert data["size_class"]["key"] == "extended"
    summary = client.post("/api/estimate", json={"text": text, "mode": "summarize"}).json()
    assert summary["strategy"] == "map_reduce"


def test_upload_txt_pdf_docx(client):
    text = make_text(1_500)
    for name, data, mime in [("a.txt", text.encode(), "text/plain"),
                             ("a.pdf", make_pdf(text), "application/pdf"),
                             ("a.docx", make_docx(text), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")]:
        response = client.post("/api/upload", files={"file": (name, data, mime)})
        assert response.status_code == 200, (name, response.text)
        body = response.json()
        assert body["stats"]["words"] > 1_400 and "Finding 1 shows" in body["text"]
    bad = client.post("/api/upload", files={"file": ("a.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 415
    corrupt = client.post("/api/upload", files={"file": ("a.pdf", b"%PDF-1.7 broken", "application/pdf")})
    assert corrupt.status_code == 422 and "corrupted" in corrupt.json()["detail"]


def test_upload_size_limit(client, state):
    state.settings.max_upload_mb = 1
    response = client.post("/api/upload", files={"file": ("big.txt", b"a " * (700 * 1024), "text/plain")})
    assert response.status_code == 413


@pytest.mark.parametrize("fmt", ["txt", "pdf", "docx"])
def test_export_contains_generated_content(client, fmt):
    job = wait_for_job(client, transform(client).json()["id"])
    response = client.post("/api/export", json={"job_id": job["id"], "format": fmt})
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert int(response.headers["x-export-words"]) == len(job["generated_text"].split())
    expected = plain_words(job["generated_text"])
    assert read_export(fmt, response.content) == expected


def read_export(fmt, data):
    if fmt == "txt":
        return plain_words(data.decode("utf-8"))
    if fmt == "docx":
        from docx import Document
        doc = Document(io.BytesIO(data))
        return plain_words("\n".join(p.text for p in doc.paragraphs))
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    text = re.sub(r"^Page \d+$", "", text, flags=re.M)
    return plain_words(text.replace("•", ""))


def test_export_of_raw_content_and_validation(client):
    response = client.post("/api/export", json={"content": "# Title\n\n- a point\n\nBody **bold**.", "format": "docx"})
    assert response.status_code == 200
    assert client.post("/api/export", json={"content": "x", "format": "exe"}).status_code == 422
    assert client.post("/api/export", json={"content": "   ", "format": "txt"}).status_code == 422


def test_usage_reflects_real_jobs(client):
    wait_for_job(client, transform(client).json()["id"])
    usage = client.get("/api/usage").json()
    assert usage["transformations"] == 1 and usage["by_status"] == {"completed": 1}
    assert usage["input_words"] == len(SAMPLE.split()) and usage["ai_calls"] == 1


def test_rate_limit(client, state):
    state.settings.rate_limit_per_minute = 2
    codes = [transform(client, text=f"Different text {i}.").status_code for i in range(3)]
    assert codes[-1] == 429


def test_complete_workflow_upload_transform_history_export(client):
    """User input -> backend -> AI provider -> result -> history -> export."""
    text = make_text(2_000)
    uploaded = client.post("/api/upload", files={"file": ("report.docx", make_docx(text), "")}).json()
    response = client.post("/api/transform", json={"text": uploaded["text"], "mode": "professional", "tone": "formal",
                                                  "output_format": "report", "length": "detailed",
                                                  "source_name": "report.docx"})
    job = wait_for_job(client, response.json()["id"])
    assert job["status"] == "completed" and job["source_name"] == "report.docx"
    assert client.get("/api/history").json()["items"][0]["id"] == job["id"]
    pdf = client.post("/api/export", json={"job_id": job["id"], "format": "pdf"})
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
