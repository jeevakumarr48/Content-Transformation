"""HTTP API for the content transformation engine (mounted under /api)."""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from collections import defaultdict, deque

from fastapi import APIRouter, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator

from . import exporter, modes as M
from .config import APP_VERSION
from .extraction import ExtractionError, extract
from .pipeline import CapacityError
from .providers import NoProviderConfigured, ProviderError
from .tokens import count_words, text_stats

router = APIRouter(prefix="/api")
CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9\-]{16,64}$")


# ------------------------------------------------------------------ helpers
def _state(request: Request):
    return request.app.state.ct


def client_hash(request: Request, client_id: str | None) -> str:
    """Scope history to an anonymous browser id, keyed with SECRET_KEY."""
    secret = _state(request).settings.secret_key.encode()
    ident = client_id if client_id and CLIENT_ID_RE.match(client_id) else "anonymous"
    return hmac.new(secret, ident.encode(), hashlib.sha256).hexdigest()


class RateLimiter:
    def __init__(self):
        self.hits: dict[str, deque] = defaultdict(deque)

    def check(self, key: str, limit: int, window: float = 60.0) -> None:
        if limit <= 0:
            return
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            retry = int(window - (now - q[0])) + 1
            raise HTTPException(status_code=429, detail=f"Too many requests. Try again in {retry} seconds.",
                                headers={"Retry-After": str(retry)})
        q.append(now)


limiter = RateLimiter()


def _limit(request: Request, bucket: str, factor: float = 1.0) -> None:
    ip = request.client.host if request.client else "unknown"
    limit = int(_state(request).settings.rate_limit_per_minute * factor)
    limiter.check(f"{bucket}:{ip}", limit)


def _job_public(job: dict, *, full: bool = False, chunks: list[dict] | None = None) -> dict:
    out = {
        "id": job["id"], "status": job["status"], "stage": job["stage"], "mode": job["mode"],
        "mode_label": M.MODES[job["mode"]].label if job["mode"] in M.MODES else job["mode"],
        "tone": job["tone"], "output_format": job["output_format"], "length": job["length"],
        "options": json.loads(job["options"]) if isinstance(job.get("options"), str) else job.get("options"),
        "source_name": job.get("source_name"), "parent_id": job.get("parent_id"), "strategy": job.get("strategy"),
        "provider": job.get("provider"), "model": job.get("model"), "fallback_used": bool(job.get("fallback_used")),
        "input_words": job.get("input_words"), "input_chars": job.get("input_chars"),
        "estimated_tokens": job.get("estimated_tokens"), "output_words": job.get("output_words"),
        "total_chunks": job.get("total_chunks"), "completed_chunks": job.get("completed_chunks"),
        "failed_chunks": job.get("failed_chunks"), "processed_words": job.get("processed_words"),
        "remaining_words": max(0, (job.get("input_words") or 0) - (job.get("processed_words") or 0)),
        "usage": {"input_tokens": job.get("input_tokens"), "output_tokens": job.get("output_tokens"),
                  "ai_calls": job.get("ai_calls"), "cached_calls": job.get("cached_calls")},
        "warnings": json.loads(job["warnings"]) if job.get("warnings") else [],
        "error": job.get("error"),
        "created_at": job["created_at"].isoformat() if job.get("created_at") else None,
        "updated_at": job["updated_at"].isoformat() if job.get("updated_at") else None,
        "completed_at": job["completed_at"].isoformat() if job.get("completed_at") else None,
        "duration_s": job.get("duration_s"),
        "edited": bool(job.get("edited_text")),
    }
    if "original_preview" in job:
        out["original_preview"] = job["original_preview"]
        out["output_preview"] = job.get("output_preview")
    if full:
        out["original_text"] = job["original_text"]
        out["generated_text"] = job.get("generated_text")
        out["edited_text"] = job.get("edited_text")
        out["quality"] = json.loads(job["quality"]) if job.get("quality") else None
        out["doc_context"] = json.loads(job["doc_context"]) if job.get("doc_context") else None
    if chunks is not None:
        out["chunks"] = [{"index": c["idx"], "uid": c["uid"], "stage": c["stage"], "status": c["status"],
                          "words": c["words"], "heading": (c["heading_path"] or [None])[-1] if c["heading_path"] else None,
                          "attempts": c["attempts"], "cached": bool(c["cached"]), "provider": c["provider"],
                          "error": c["error"]} for c in chunks]
    return out


def _get_job_or_404(request: Request, job_id: str, chash: str) -> dict:
    job = _state(request).store.get_job(job_id, chash)
    if not job:
        raise HTTPException(status_code=404, detail="Transformation not found.")
    return job


# ------------------------------------------------------------------ schemas
class OptionsModel(BaseModel):
    mode: str = Field(default="paraphrase", max_length=32)
    tone: str = Field(default="neutral", max_length=32)
    output_format: str = Field(default="auto", max_length=32)
    length: str = Field(default="medium", max_length=16)
    custom_length: str = Field(default="", max_length=300)
    custom_instructions: str = Field(default="", max_length=4000)
    preserve_meaning: bool = True
    preserve_facts: bool = True
    preserve_terminology: bool = True

    def to_options(self, variation: int = 0) -> M.TransformOptions:
        opts = M.TransformOptions(**self.model_dump(include=set(OptionsModel.model_fields)), variation=variation)
        opts.custom_instructions = _sanitize(opts.custom_instructions)
        opts.custom_length = _sanitize(opts.custom_length)
        opts.validate()
        return opts


def _sanitize(text: str) -> str:
    # Strip control characters (keep newlines/tabs) and our own prompt tags.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text or "")
    return re.sub(r"</?(?:text_to_transform|previous_text|context)[^>]*>", "", text)


class EstimateRequest(OptionsModel):
    text: str = Field(default="", max_length=20_000_000)


class TransformRequest(OptionsModel):
    text: str = Field(max_length=20_000_000)
    source_name: str | None = Field(default=None, max_length=255)
    wait: bool = False

    @field_validator("text")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = _sanitize(v)
        if not v.strip():
            raise ValueError("Input text is empty. Paste text or upload a document first.")
        return v


class RegenerateRequest(BaseModel):
    variation: bool = False


class EditRequest(BaseModel):
    edited_text: str | None = Field(default=None, max_length=20_000_000)


class ExportRequest(BaseModel):
    format: str = Field(pattern="^(txt|pdf|docx)$")
    job_id: str | None = Field(default=None, max_length=36)
    content: str | None = Field(default=None, max_length=20_000_000)
    filename: str | None = Field(default=None, max_length=120)
    which: str = Field(default="output", pattern="^(output|original)$")


# ------------------------------------------------------------------ routes
@router.get("/health")
async def health(request: Request):
    st = _state(request)
    db_ok = True
    try:
        st.store.ping()
    except Exception:
        db_ok = False
    order = st.router.order()
    status = "ok" if db_ok and order else "degraded"
    return {"status": status, "version": APP_VERSION, "database": "ok" if db_ok else "error",
            "ai_ready": bool(order), "provider_order": order,
            "active_jobs": len([t for t in st.engine.tasks.values() if not t.done()]),
            "config": st.settings.public_summary()}


@router.get("/catalog")
async def catalog():
    return M.catalog()


@router.post("/providers/check")
async def check_providers(request: Request):
    """Make one tiny real call to each configured provider. Costs a few tokens."""
    _limit(request, "provider-check", factor=0.2)
    st = _state(request)
    results = []
    for name in st.router.order():
        provider = st.router.providers[name]
        started = time.monotonic()
        try:
            result = await provider.generate("Reply with the single word OK.", "Connectivity check.", 512)
            results.append({"provider": name, "model": result.model, "ok": bool(result.text.strip()),
                            "latency_ms": int((time.monotonic() - started) * 1000)})
        except ProviderError as exc:
            results.append({"provider": name, "model": provider.model, "ok": False, "error": str(exc)[:300],
                            "latency_ms": int((time.monotonic() - started) * 1000)})
    return {"results": results, "checked_at": time.time()}


@router.post("/estimate")
async def estimate(body: EstimateRequest, request: Request):
    st = _state(request)
    try:
        options = body.to_options()
    except ValueError as exc:
        if "Custom transformation" in str(exc):
            options = M.TransformOptions(mode="paraphrase")
        else:
            raise HTTPException(status_code=422, detail=str(exc))
    return st.engine.plan(body.text or "", options)


@router.post("/upload")
async def upload(request: Request, file: UploadFile = File(...)):
    _limit(request, "upload")
    st = _state(request)
    max_bytes = st.settings.max_upload_bytes
    data = bytearray()
    while chunk := await file.read(1024 * 1024):
        data.extend(chunk)
        if len(data) > max_bytes:
            raise HTTPException(status_code=413, detail=f"The file is larger than the {st.settings.max_upload_mb} MB limit.")
    try:
        result = extract(file.filename or "", bytes(data), file.content_type, max_bytes)
    except ExtractionError as exc:
        raise HTTPException(status_code=415 if exc.code in ("unsupported_type", "mime_mismatch") else 422,
                            detail=str(exc), headers={"X-Error-Code": exc.code})
    finally:
        await file.close()
        data = bytearray()
    stats = text_stats(result["text"])
    warnings = [result["warning"]] if result.get("warning") else []
    if stats["words"] > st.settings.max_input_words:
        warnings.append(f"This document has {stats['words']:,} words, above the server limit of "
                        f"{st.settings.max_input_words:,} words per transformation.")
    return {"filename": file.filename, "extension": result["extension"], "pages": result["pages"],
            "text": result["text"], "stats": stats, "warnings": warnings}


@router.post("/transform", status_code=202)
async def transform(body: TransformRequest, request: Request, x_client_id: str | None = Header(default=None)):
    _limit(request, "transform")
    st = _state(request)
    chash = client_hash(request, x_client_id)
    try:
        options = body.to_options()
        job, duplicate = st.engine.create_job(body.text, options, chash, source_name=body.source_name)
    except NoProviderConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except (CapacityError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if not duplicate:
        st.engine.kick(job["id"])
    wait = st.settings.sync_wait_s if body.wait else 0
    if wait:
        if st.settings.job_runner == "request":
            await st.engine.work(job["id"], wait)
        else:
            await st.engine.wait(job["id"], wait)
    job = st.store.get_job(job["id"])
    payload = _job_public(job, full=job["status"] == "completed")
    payload["duplicate"] = duplicate
    return JSONResponse(payload, status_code=200 if job["status"] == "completed" else 202)


@router.get("/jobs/{job_id}")
async def job_status(job_id: str, request: Request, include_chunks: bool = True,
                     x_client_id: str | None = Header(default=None)):
    st = _state(request)
    job = _get_job_or_404(request, job_id, client_hash(request, x_client_id))
    chunks = st.store.get_chunks(job_id) if include_chunks else None
    return _job_public(job, full=job["status"] == "completed", chunks=chunks)


@router.post("/jobs/{job_id}/work")
async def work_on_job(job_id: str, request: Request, x_client_id: str | None = Header(default=None)):
    """Serverless hosts: process this job for up to WORK_BUDGET_SECONDS within this request.

    The browser calls this in a loop (one call at a time) while the job is running.
    On a long-running server (job_runner=background) it returns at once."""
    st = _state(request)
    job = _get_job_or_404(request, job_id, client_hash(request, x_client_id))
    if st.settings.job_runner == "request":
        outcome = await st.engine.work(job_id)
    else:
        if job["status"] in ("queued", "processing") and job_id not in st.engine.tasks:
            st.engine.start(job_id)  # e.g. lost after a restart without resume
        outcome = "background"
    job = st.store.get_job(job_id)
    payload = _job_public(job, full=job["status"] == "completed")
    payload["runner"] = st.settings.job_runner
    payload["work"] = outcome
    return payload


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: str, request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    job = _get_job_or_404(request, job_id, client_hash(request, x_client_id))
    if job["status"] in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="This transformation is still running.")
    if job["status"] == "completed":
        raise HTTPException(status_code=409, detail="This transformation already completed. Use regenerate instead.")
    if not st.router.order():
        raise HTTPException(status_code=503, detail="No AI provider is configured.")
    reset = st.engine.retry_failed(job_id)
    return {"id": job_id, "status": "queued", "chunks_reset": reset}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    job = _get_job_or_404(request, job_id, client_hash(request, x_client_id))
    if job["status"] not in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="Only running transformations can be cancelled.")
    await st.engine.cancel(job_id)
    return {"id": job_id, "status": "cancelled"}


@router.get("/history")
async def history(request: Request, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0),
                  mode: str | None = Query(None, max_length=32), q: str | None = Query(None, max_length=200),
                  root: str | None = Query(None, max_length=36),
                  x_client_id: str | None = Header(default=None)):
    st = _state(request)
    rows, total = st.store.list_jobs(client_hash(request, x_client_id), limit, offset, mode, q, root)
    return {"items": [_job_public(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/history/{job_id}")
async def history_item(job_id: str, request: Request, x_client_id: str | None = Header(default=None)):
    job = _get_job_or_404(request, job_id, client_hash(request, x_client_id))
    return _job_public(job, full=True)


@router.patch("/history/{job_id}")
async def edit_history_item(job_id: str, body: EditRequest, request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    job = _get_job_or_404(request, job_id, client_hash(request, x_client_id))
    if job["status"] != "completed":
        raise HTTPException(status_code=409, detail="Only completed transformations can be edited.")
    edited = body.edited_text if body.edited_text and body.edited_text.strip() else None
    st.store.update_job(job_id, edited_text=edited)
    return _job_public(st.store.get_job(job_id), full=True)


@router.post("/history/{job_id}/regenerate", status_code=202)
async def regenerate(job_id: str, body: RegenerateRequest, request: Request, x_client_id: str | None = Header(default=None)):
    _limit(request, "transform")
    st = _state(request)
    chash = client_hash(request, x_client_id)
    job = _get_job_or_404(request, job_id, chash)
    opts = json.loads(job["options"])
    root = job.get("parent_id") or job_id
    if body.variation:
        _, family = st.store.list_jobs(chash, limit=1, root=root)
        opts["variation"] = family  # root + existing children -> next variation number
    else:
        opts["variation"] = 0
    try:
        options = M.TransformOptions(**opts)
        new_job, _ = st.engine.create_job(job["original_text"], options, chash, source_name=job.get("source_name"),
                                          parent_id=root, force=True)
    except NoProviderConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except (CapacityError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    st.engine.kick(new_job["id"])
    return _job_public(new_job)


@router.delete("/history/{job_id}")
async def delete_history_item(job_id: str, request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    chash = client_hash(request, x_client_id)
    job = _get_job_or_404(request, job_id, chash)
    if job["status"] in ("queued", "processing"):
        await st.engine.cancel(job_id)
    st.store.delete_job(job_id, chash)
    return {"deleted": job_id}


@router.delete("/history")
async def clear_history(request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    count = st.store.delete_all(client_hash(request, x_client_id))
    return {"deleted": count}


@router.get("/usage")
async def usage(request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    data = st.store.usage(client_hash(request, x_client_id))
    cost = None
    s = st.settings
    if s.price_input_per_1m or s.price_output_per_1m:
        cost = round(data["input_tokens"] / 1e6 * s.price_input_per_1m + data["output_tokens"] / 1e6 * s.price_output_per_1m, 4)
    data["estimated_cost_usd"] = cost
    data["token_counts_source"] = "provider-reported"
    return data


@router.post("/export")
async def export_file(body: ExportRequest, request: Request, x_client_id: str | None = Header(default=None)):
    st = _state(request)
    title = body.filename or "transformation"
    if body.job_id:
        job = _get_job_or_404(request, body.job_id, client_hash(request, x_client_id))
        if body.which == "original":
            content = job["original_text"]
        else:
            if job["status"] != "completed":
                raise HTTPException(status_code=409, detail="This transformation is not complete, so it cannot be exported yet.")
            content = job.get("edited_text") or job.get("generated_text") or ""
        title = body.filename or f"{M.MODES.get(job['mode']).label if job['mode'] in M.MODES else 'transformation'}"
    else:
        content = body.content or ""
    if not content.strip():
        raise HTTPException(status_code=422, detail="There is no content to export.")
    try:
        data = exporter.export(content, body.format, title)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    filename = exporter.safe_filename(title, body.format)
    return Response(content=data, media_type=exporter.MIME[body.format], headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Export-Words": str(count_words(content)),
        "Access-Control-Expose-Headers": "Content-Disposition, X-Export-Words",
    })
