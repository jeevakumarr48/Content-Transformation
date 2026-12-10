"""Large-document infrastructure tests (deterministic mock provider).

The mock echoes each chunk back unchanged, so after reconstruction the output
must equal the input word-for-word. That proves every chunk was processed and
reassembled in order with nothing dropped or duplicated. These tests do NOT
prove AI output quality; see test_live_providers.py for real-provider runs.
"""
import asyncio
import io
import json

import pytest

from backend.engine import modes as M
from backend.engine import exporter
from backend.engine.chunking import normalise

from .docgen import make_text


def run_job(state, text, **opts):
    async def go():
        options = M.TransformOptions(**opts)
        job, _ = state.engine.create_job(text, options, "client-hash")
        await state.engine.start(job["id"])
        return state.store.get_job(job["id"])
    return asyncio.run(go())


@pytest.mark.parametrize("words", [5_000, 10_000, 25_000, 50_000])
def test_per_chunk_transformation_processes_every_chunk(state, mock, words):
    text = make_text(words)
    job = run_job(state, text, mode="paraphrase")
    assert job["status"] == "completed", job["error"]
    chunks = state.store.get_chunks(job["id"], "map")
    assert len(chunks) == job["total_chunks"] == job["completed_chunks"]
    assert all(c["status"] == "completed" and c["output"] for c in chunks)
    assert [c["idx"] for c in chunks] == list(range(len(chunks)))
    if words > 5_000:
        assert len(chunks) > 1
    # mock echoes input: output must reproduce the document exactly (order, completeness, no duplicates)
    assert normalise(job["generated_text"]) == normalise(text)
    assert job["output_words"] == job["input_words"]
    assert job["processed_words"] == sum(c["words"] for c in chunks)
    # analysis call + one call per chunk, nothing extra
    assert mock.calls == len(chunks) + (1 if len(chunks) > 1 else 0)
    quality = json.loads(job["quality"])
    assert quality["checks"][0]["status"] == "pass"


def test_context_is_passed_to_every_chunk_without_resending_document(state, mock):
    text = make_text(10_000)
    job = run_job(state, text, mode="academic")
    chunk_prompts = [p for p in mock.prompts if "<text_to_transform" in p]
    assert len(chunk_prompts) == job["total_chunks"]
    for prompt in chunk_prompts:
        assert "<context>" in prompt and "Key terms" in prompt and "Current section" in prompt
        assert len(prompt) < len(text) / 2  # never the whole document
    assert sum("<previous_text>" in p for p in chunk_prompts) == job["total_chunks"] - 1
    ctx = json.loads(job["doc_context"])
    assert ctx["outline"][0] == "Energy Transition Research Report" and ctx["source"] == "ai+heuristic"


def test_map_reduce_summary_of_50k_words(state, mock):
    text = make_text(50_000)
    job = run_job(state, text, mode="summarize", length="medium")
    assert job["status"] == "completed", job["error"]
    assert job["strategy"] == "map_reduce"
    maps = state.store.get_chunks(job["id"], "map")
    reduce = state.store.get_chunks(job["id"], "reduce")
    assert all(c["status"] == "completed" for c in maps) and reduce[0]["status"] == "completed"
    # every section heading reached the final stage, i.e. the whole document was covered
    for section in range(1, 6):
        assert f"Section {section}:" in job["generated_text"]
    last_section = text.rsplit("## Section ", 1)[1].split(":")[0]
    assert f"Section {last_section}:" in job["generated_text"]


def test_rate_limits_are_absorbed(state, mock):
    mock.rate_limit_next = state.settings.max_retries  # every retry budget used, still succeeds
    job = run_job(state, make_text(6_000), mode="simplify")
    assert job["status"] == "completed"
    assert job["ai_calls"] == job["total_chunks"] + 1
    assert mock.calls == job["ai_calls"] + state.settings.max_retries


def test_failed_chunks_are_isolated_and_recovered_without_rebilling(state, mock):
    text = make_text(10_000)
    mock.fail_on_marker = "Section 3:"
    job = run_job(state, text, mode="grammar")
    assert job["status"] == "failed"
    chunks = state.store.get_chunks(job["id"], "map")
    failed = [c for c in chunks if c["status"] == "failed"]
    done = [c for c in chunks if c["status"] == "completed"]
    assert failed and done and job["failed_chunks"] == len(failed)
    assert "retry" in job["error"].lower()

    mock.fail_on_marker = None
    calls_before = mock.calls

    async def retry():
        state.engine.retry_failed(job["id"])
        await state.engine.tasks[job["id"]]
    asyncio.run(retry())
    job = state.store.get_job(job["id"])
    assert job["status"] == "completed"
    assert mock.calls - calls_before == len(failed), "only failed chunks may be re-processed"
    assert normalise(job["generated_text"]) == normalise(text)


def test_interrupted_job_resumes_from_saved_chunks(state, mock):
    text = make_text(12_000)
    mock.delay = 0.02

    async def start_and_crash():
        job, _ = state.engine.create_job(text, M.TransformOptions(mode="paraphrase"), "client-hash")
        task = state.engine.start(job["id"])
        while state.store.get_job(job["id"])["completed_chunks"] < 3:
            await asyncio.sleep(0.01)
        task.cancel()  # simulate the server process dying mid-job
        try:
            await task
        except asyncio.CancelledError:
            pass
        return job["id"]
    job_id = asyncio.run(start_and_crash())
    job = state.store.get_job(job_id)
    assert job["status"] == "processing"
    completed_before = [c["idx"] for c in state.store.get_chunks(job_id, "map") if c["status"] == "completed"]
    assert completed_before

    mock.delay = 0
    prompts_before = len(mock.prompts)

    async def resume():
        assert job_id in state.engine.resume_incomplete()
        await state.engine.tasks[job_id]
    asyncio.run(resume())
    job = state.store.get_job(job_id)
    assert job["status"] == "completed"
    reprocessed = mock.prompts[prompts_before:]
    assert len(reprocessed) == job["total_chunks"] - len(completed_before)
    assert normalise(job["generated_text"]) == normalise(text)


def test_output_limit_triggers_split_not_truncation(state, mock):
    text = make_text(3_000)
    mock.max_tokens_marker = "Section 2:"
    job = run_job(state, text, mode="paraphrase")
    assert job["status"] == "completed"
    assert normalise(job["generated_text"]) == normalise(text)


def test_large_export_is_complete(state, mock):
    text = make_text(25_000)
    job = run_job(state, text, mode="paraphrase")
    words = exporter.plain_words(job["generated_text"])
    from docx import Document
    doc = Document(io.BytesIO(exporter.to_docx(job["generated_text"])))
    assert exporter.plain_words("\n".join(p.text for p in doc.paragraphs)) == words
    import pdfplumber, re
    with pdfplumber.open(io.BytesIO(exporter.to_pdf(job["generated_text"]))) as pdf:
        pages = len(pdf.pages)
        pdf_text = "\n".join(p.extract_text() or "" for p in pdf.pages)
    pdf_text = re.sub(r"^Page \d+$", "", pdf_text, flags=re.M)
    assert pages > 20
    assert exporter.plain_words(pdf_text) == words
    assert exporter.to_txt(job["generated_text"]).decode() == job["generated_text"]


def test_headings_are_restored_when_model_drops_them(state):
    chunks = [{"idx": 0, "text": "# Title\n\nAlpha text.", "output": "Alpha rewritten."},
              {"idx": 1, "text": "## Part Two\n\nBeta text.", "output": "Beta rewritten."}]
    out = state.engine._reconstruct(chunks, M.TransformOptions())
    assert out == "# Title\n\nAlpha rewritten.\n\n## Part Two\n\nBeta rewritten."


def test_boundary_repetition_is_removed(state):
    chunks = [{"idx": 0, "text": "A.", "output": "First para.\n\nShared closing paragraph here."},
              {"idx": 1, "text": "B.", "output": "Shared closing paragraph here.\n\nNew content."}]
    out = state.engine._reconstruct(chunks, M.TransformOptions())
    assert out.count("Shared closing paragraph here.") == 1 and out.endswith("New content.")
