"""Multi-stage transformation pipeline and background job runner.

Stages
  1. ingest         – statistics, token estimate, heading detection
  2. analysis       – document-level context (heuristic + one bounded AI call)
  3. segmentation   – context-aware chunks with overlap (persisted)
  4. processing     – controlled-concurrency AI calls per chunk, with retries,
                      fallback, output-limit splitting and a result cache
  5. reconstruction – ordered reassembly, boundary de-duplication, headings
  6. validation     – coverage checks + heuristic quality assessment
  7. final output   – stored on the job, ready for history and export

Jobs run as asyncio tasks inside the API process. Every chunk result is
persisted as soon as it completes, so a crash or restart resumes from the
first unfinished chunk without re-billing completed ones.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from collections import Counter

from . import modes as M
from .chunking import HEADING_RE, chunk_text, normalise, split_sentences
from .config import Settings
from .providers import (AllProvidersFailed, IncompleteOutputError, NoProviderConfigured, ProviderError,
                        ProviderRouter, clean_model_output, parse_json_object)
from .quality import assess
from .store import Store, now
from .tokens import count_words, estimate_tokens, text_stats

log = logging.getLogger("engine.pipeline")

SYSTEM_OVERHEAD_TOKENS = 1_500   # system prompt + tags
CONTEXT_BUDGET_TOKENS = 700      # document-level context passed with every chunk
DIGEST_RATIO = 0.35


# Modes whose output mirrors the source's section structure.
HEADING_PRESERVING_MODES = frozenset({
    "paraphrase", "expand", "simplify", "grammar", "professional", "academic", "bullets", "notes"})


class CapacityError(ValueError):
    pass


class WorkPaused(Exception):
    """The serverless time budget for this invocation ran out; progress is saved."""


def _fingerprint(client_hash: str, text: str, options: dict) -> str:
    payload = json.dumps({"c": client_hash, "t": text, "o": options}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class TransformationEngine:
    def __init__(self, settings: Settings, store: Store, router: ProviderRouter):
        self.settings = settings
        self.store = store
        self.router = router
        self.tasks: dict[str, asyncio.Task] = {}
        self._cancel_requested: set[str] = set()
        self._deadlines: dict[str, float] = {}   # request mode: stop taking new work after this

    # ------------------------------------------------------------------ planning
    def chunk_budget(self, options: M.TransformOptions, strategy_hint: str = "per_chunk") -> int:
        s = self.settings
        ratio = DIGEST_RATIO if strategy_hint == "map_reduce" else max(0.3, M.output_ratio(options))
        by_output = int(s.max_output_tokens * 0.75 / ratio)
        by_context = s.context_window - s.max_output_tokens - SYSTEM_OVERHEAD_TOKENS - CONTEXT_BUDGET_TOKENS - s.chunk_overlap_tokens
        return max(250, min(s.chunk_target_tokens, by_output, by_context))

    def _strategy_hint(self, options: M.TransformOptions) -> str:
        return "map_reduce" if (M.MODES[options.mode].strategy == "map_reduce"
                                or M.FORMATS[options.output_format].whole_document) else "per_chunk"

    def single_call_fits(self, text: str, options: M.TransformOptions) -> bool:
        tokens = estimate_tokens(text)
        out_needed = tokens * M.output_ratio(options) if self._strategy_hint(options) == "per_chunk" else 3_000
        return (tokens <= self.chunk_budget(options, "per_chunk")
                and tokens + out_needed + SYSTEM_OVERHEAD_TOKENS < self.settings.context_window
                and out_needed < self.settings.max_output_tokens * 0.8)

    def plan(self, text: str, options: M.TransformOptions) -> dict:
        stats = text_stats(text)
        hint = self._strategy_hint(options)
        if self.single_call_fits(text, options):
            chunk_count, budget = (1 if text.strip() else 0), self.chunk_budget(options, hint)
        else:
            budget = self.chunk_budget(options, hint)
            chunk_count = len(chunk_text(text, budget, self.settings.chunk_overlap_tokens))
        strategy = M.strategy_for(options, chunk_count)
        calls = chunk_count + (1 if strategy == "map_reduce" else 0) + (1 if chunk_count > 1 else 0)
        warnings, over = [], False
        if stats["words"] > self.settings.max_input_words:
            over = True
            warnings.append(f"This input has {stats['words']:,} words; the server is configured for up to "
                            f"{self.settings.max_input_words:,} words per transformation (MAX_INPUT_WORDS).")
        if chunk_count > self.settings.max_chunks_per_job:
            over = True
            warnings.append(f"This input needs {chunk_count} chunks; the limit is {self.settings.max_chunks_per_job} (MAX_CHUNKS_PER_JOB).")
        if strategy == "map_reduce" and chunk_count > 1:
            warnings.append("This mode produces one combined result, so the document is first condensed section by section "
                            "and then written as a whole.")
        est_out = int(stats["estimated_tokens"] * (DIGEST_RATIO if strategy == "map_reduce" else M.output_ratio(options))) + \
            (3_000 if strategy == "map_reduce" else 0)
        cost = None
        if self.settings.price_input_per_1m or self.settings.price_output_per_1m:
            in_tokens = stats["estimated_tokens"] + calls * (SYSTEM_OVERHEAD_TOKENS + CONTEXT_BUDGET_TOKENS)
            cost = round(in_tokens / 1e6 * self.settings.price_input_per_1m + est_out / 1e6 * self.settings.price_output_per_1m, 4)
        return {**stats, "strategy": strategy, "chunk_count": chunk_count, "chunk_target_tokens": budget,
                "estimated_ai_calls": calls, "estimated_output_tokens": est_out, "estimated_cost_usd": cost,
                "over_capacity": over, "warnings": warnings,
                "concurrency": self.settings.max_concurrency}

    # ------------------------------------------------------------------ job lifecycle
    def create_job(self, text: str, options: M.TransformOptions, client_hash: str, *, source_name: str | None = None,
                   parent_id: str | None = None, force: bool = False) -> tuple[dict, bool]:
        options.validate()
        if not text or not text.strip():
            raise CapacityError("Input text is empty.")
        if not self.router.order():
            raise NoProviderConfigured("No AI provider is configured. Set GEMINI_API_KEY, GROQ_API_KEY or OPENAI_API_KEY on the server.")
        plan = self.plan(text, options)
        if plan["over_capacity"]:
            raise CapacityError(" ".join(plan["warnings"][:2]))
        opts = options.as_dict()
        fingerprint = _fingerprint(client_hash, text, opts)
        if not force:
            existing = self.store.find_active_duplicate(client_hash, fingerprint)
            if existing:
                return existing, True
        job_id = str(uuid.uuid4())
        self.store.create_job({
            "id": job_id, "client_hash": client_hash, "fingerprint": fingerprint, "parent_id": parent_id,
            "status": "queued", "stage": "queued", "mode": options.mode, "tone": options.tone,
            "output_format": options.output_format, "length": options.length, "options": json.dumps(opts),
            "source_name": (source_name or "")[:255] or None, "original_text": text,
            "input_words": plan["words"], "input_chars": plan["characters"], "estimated_tokens": plan["estimated_tokens"],
            "total_chunks": plan["chunk_count"], "strategy": plan["strategy"],
            "warnings": json.dumps(plan["warnings"]),
        })
        return self.store.get_job(job_id), False

    def kick(self, job_id: str) -> None:
        """Begin processing a new or retried job. In request mode the browser drives it via work()."""
        if self.settings.job_runner == "background":
            self.start(job_id)

    def _out_of_time(self, job_id: str) -> bool:
        deadline = self._deadlines.get(job_id)
        return deadline is not None and time.monotonic() >= deadline

    async def work(self, job_id: str, budget_s: float | None = None) -> str:
        """Process a job for up to budget_s seconds inside the current request (serverless hosts).

        Returns "done", "paused" (more work left; call again), "busy" (another
        invocation holds the job) or "idle" (nothing to do)."""
        job = self.store.get_job(job_id)
        if not job or job["status"] not in ("queued", "processing"):
            return "idle"
        budget = self.settings.work_budget_s if budget_s is None else budget_s
        owner = uuid.uuid4().hex
        # lease outlives the budget by the hard-stop margin so a crashed invocation frees it later
        if not self.store.acquire_lease(job_id, owner, budget + 90):
            return "busy"
        try:
            self.store.reset_interrupted_chunks(job_id)  # left by an invocation that was killed
            self._deadlines[job_id] = time.monotonic() + budget
            task = self.start(job_id)
            # soft deadline: no new chunks start after `budget`; in-flight ones get up to 60 s more
            done, _ = await asyncio.wait({task}, timeout=budget + 60)
            if not done:
                task.cancel()
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
                self.store.reset_interrupted_chunks(job_id)
            job = self.store.get_job(job_id)
            return "paused" if job and job["status"] in ("queued", "processing") else "done"
        finally:
            self._deadlines.pop(job_id, None)
            self.store.release_lease(job_id, owner)

    def start(self, job_id: str) -> asyncio.Task:
        task = self.tasks.get(job_id)
        if task and not task.done():
            return task
        task = asyncio.create_task(self._run(job_id), name=f"job-{job_id}")
        self.tasks[job_id] = task
        task.add_done_callback(lambda _t, jid=job_id: self.tasks.pop(jid, None) if self.tasks.get(jid) is _t else None)
        return task

    async def wait(self, job_id: str, timeout: float) -> None:
        task = self.tasks.get(job_id)
        if task and timeout > 0:
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout)
            except asyncio.TimeoutError:
                pass

    def resume_incomplete(self) -> list[str]:
        """Restart jobs that were queued or mid-processing when the server stopped."""
        resumed = []
        if self.settings.job_runner != "background":
            return resumed  # serverless: the browser resumes jobs through work()
        for job_id in self.store.incomplete_job_ids():
            if job_id in self.tasks:
                continue
            self.store.reset_interrupted_chunks(job_id)
            self.store.update_job(job_id, status="queued", stage="resuming")
            self.start(job_id)
            resumed.append(job_id)
        return resumed

    def retry_failed(self, job_id: str) -> int:
        self.router.reset()
        reset = self.store.reset_failed_chunks(job_id)
        job = self.store.get_job(job_id)
        self.store.update_job(job_id, status="queued", stage="retrying", error=None,
                              failed_chunks=0, completed_at=None)
        if job and job["strategy"] == "map_reduce":
            self.store.delete_chunks(job_id, "reduce")
        self.start(job_id)
        return reset

    async def cancel(self, job_id: str) -> bool:
        task = self.tasks.get(job_id)
        self._cancel_requested.add(job_id)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        job = self.store.get_job(job_id)
        if job and job["status"] in ("queued", "processing"):
            self.store.reset_interrupted_chunks(job_id)
            self.store.update_job(job_id, status="cancelled", stage="cancelled", error="Cancelled by user.")
        return True

    async def shutdown(self) -> None:
        """Stop tasks without marking jobs failed; they resume on next start."""
        for task in list(self.tasks.values()):
            task.cancel()
        for task in list(self.tasks.values()):
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # ------------------------------------------------------------------ runner
    async def _run(self, job_id: str) -> None:
        started = time.monotonic()
        job = self.store.get_job(job_id)
        if not job:
            return
        options = M.TransformOptions(**json.loads(job["options"]))
        try:
            self.store.update_job(job_id, status="processing", stage="segmenting")
            map_chunks = self._ensure_chunks(job, options)
            job = self.store.get_job(job_id)
            strategy = job["strategy"]

            self.store.update_job(job_id, stage="analyzing")
            doc_context = await self._ensure_context(job, map_chunks)

            self.store.update_job(job_id, stage="processing")
            await self._process_map_chunks(job_id, options, strategy, doc_context)
            map_chunks = self.store.get_chunks(job_id, "map")
            failed = [c for c in map_chunks if c["status"] == "failed"]
            # Self-healing: give failed chunks another go after a pause (quotas and
            # rate limits often clear), before involving the user.
            for _round in range(self.settings.auto_retry_rounds):
                if not failed:
                    break
                self._check_time(job_id)
                self.store.update_job(job_id, stage="retrying")
                await asyncio.sleep(self.settings.auto_retry_delay_s)
                self.store.reset_failed_chunks(job_id)
                self.store.update_job(job_id, stage="processing")
                await self._process_map_chunks(job_id, options, strategy, doc_context)
                map_chunks = self.store.get_chunks(job_id, "map")
                failed = [c for c in map_chunks if c["status"] == "failed"]
            if failed:
                self._fail(job_id, f"{len(failed)} of {len(map_chunks)} chunks failed after retries and fallback. "
                                   f"Completed chunks are saved; retry to process only the failed ones. "
                                   f"Last error: {failed[-1]['error']}", failed=len(failed))
                return

            if strategy == "map_reduce":
                self._check_time(job_id)
                self.store.update_job(job_id, stage="combining")
                final_text = await self._reduce(job_id, options, map_chunks, doc_context)
            else:
                self.store.update_job(job_id, stage="reconstructing")
                final_text = self._reconstruct(map_chunks, options)

            self.store.update_job(job_id, stage="validating")
            job = self.store.get_job(job_id)
            coverage_ok = all(c["status"] == "completed" and (c["output"] or "").strip() for c in map_chunks)
            if not coverage_ok or not final_text.strip():
                self._fail(job_id, "Validation failed: one or more chunks have no output.")
                return
            quality = assess(job["original_text"], final_text, options.as_dict(), total_chunks=len(map_chunks),
                             completed_chunks=len(map_chunks), failed_chunks=0, strategy=strategy)
            self.store.update_job(job_id, status="completed", stage="completed", generated_text=final_text,
                                  output_words=count_words(final_text), quality=json.dumps(quality), error=None,
                                  completed_at=now(), duration_s=round(time.monotonic() - started, 2),
                                  completed_chunks=len(map_chunks), failed_chunks=0)
        except WorkPaused:
            self.store.update_job(job_id, status="processing")
            return
        except asyncio.CancelledError:
            if job_id in self._cancel_requested:
                self._cancel_requested.discard(job_id)
            raise
        except NoProviderConfigured as exc:
            self._fail(job_id, str(exc))
        except (AllProvidersFailed, ProviderError) as exc:
            self._fail(job_id, str(exc))
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("job %s crashed", job_id)
            self._fail(job_id, f"Unexpected processing error ({type(exc).__name__}). Completed chunks are saved; you can retry.")

    def _check_time(self, job_id: str) -> None:
        if self._out_of_time(job_id):
            raise WorkPaused()

    def _fail(self, job_id: str, message: str, failed: int | None = None) -> None:
        values = {"status": "failed", "stage": "failed", "error": message[:2000]}
        if failed is not None:
            values["failed_chunks"] = failed
        self.store.update_job(job_id, **values)

    # ------------------------------------------------------------------ stage 1+3
    def _ensure_chunks(self, job: dict, options: M.TransformOptions) -> list[dict]:
        existing = self.store.get_chunks(job["id"], "map")
        if existing:
            return existing
        text = job["original_text"]
        hint = self._strategy_hint(options)
        if self.single_call_fits(text, options):
            from .chunking import Chunk
            pieces = [Chunk(index=0, uid="c0000-" + hashlib.sha1(text.encode()).hexdigest()[:8], text=text.strip(),
                            words=count_words(text), est_tokens=estimate_tokens(text))]
        else:
            pieces = chunk_text(text, self.chunk_budget(options, hint), self.settings.chunk_overlap_tokens)
        strategy = M.strategy_for(options, len(pieces))
        self.store.add_chunks(job["id"], "map", [p.as_dict() for p in pieces])
        self.store.update_job(job["id"], total_chunks=len(pieces), strategy=strategy)
        return self.store.get_chunks(job["id"], "map")

    # ------------------------------------------------------------------ stage 2
    async def _ensure_context(self, job: dict, chunks: list[dict]) -> dict:
        if job.get("doc_context"):
            return json.loads(job["doc_context"])
        text = job["original_text"]
        headings = [HEADING_RE.match(l.strip()).group(2) for l in text.splitlines() if HEADING_RE.match(l.strip())]
        caps = Counter(m for m in re.findall(r"\b(?:[A-Z][a-zA-Z0-9\-]+(?:\s+[A-Z][a-zA-Z0-9\-]+)*|[A-Z]{2,}[a-z]?)\b", text)
                       if len(m) > 2)
        heuristic_terms = [t for t, n in caps.most_common(40) if n >= 2 and t.lower() not in ("the", "this", "these", "when", "what")][:20]
        context = {"title": headings[0] if headings else None, "outline": headings[:40],
                   "key_terms": heuristic_terms, "topic": None, "summary": None, "source": "heuristic"}
        warnings = json.loads(job.get("warnings") or "[]")
        if len(chunks) > 1:
            # One bounded AI call over an outline + section openings, never the whole document.
            sample, budget = [], 2_500
            for chunk in chunks:
                opening = " ".join(chunk["text"].split()[:90])
                t = estimate_tokens(opening)
                if budget - t < 0:
                    break
                sample.append(opening)
                budget -= t
            user = ("Outline:\n" + "\n".join(f"- {h}" for h in headings[:60]) + "\n\nSection openings:\n" +
                    "\n\n".join(sample))
            try:
                result = await self.router.generate(M.ANALYSIS_SYSTEM, user, 1_500, json_mode=True)
                self._record_usage(job["id"], result, cached=False)
                data = parse_json_object(result.text)
                context.update({
                    "topic": str(data.get("topic") or "")[:200] or None,
                    "summary": str(data.get("summary") or "")[:1200] or None,
                    "document_type": str(data.get("document_type") or "")[:80] or None,
                    "key_terms": list(dict.fromkeys([str(t)[:60] for t in (data.get("key_terms") or [])][:20] + heuristic_terms))[:25],
                    "source": "ai+heuristic",
                })
            except IncompleteOutputError:
                warnings.append("Document analysis response was cut off; using heuristic context only.")
            except (ProviderError, ValueError, json.JSONDecodeError) as exc:
                if isinstance(exc, NoProviderConfigured):
                    raise
                warnings.append("Document-level AI analysis failed; continuing with heuristic context "
                                f"({str(exc)[:120]}).")
        self.store.update_job(job["id"], doc_context=json.dumps(context), warnings=json.dumps(warnings))
        return context

    def _context_text(self, context: dict, heading_path: list[str]) -> str:
        lines = []
        if context.get("topic") or context.get("title"):
            lines.append(f"Document: {context.get('topic') or context.get('title')}")
        lines.append("Current section: " + (" > ".join(heading_path) if heading_path else "start of document"))
        if context.get("key_terms"):
            lines.append("Key terms (keep spelling exact): " + ", ".join(context["key_terms"][:25]))
        text = "\n".join(lines)
        if context.get("summary"):
            # The summary goes last so it is what gets trimmed if the budget is tight.
            room = (CONTEXT_BUDGET_TOKENS - estimate_tokens(text)) * 3
            if room > 120:
                text += "\nDocument summary: " + context["summary"][:room]
        return text

    # ------------------------------------------------------------------ stage 4
    def _cache_key(self, system: str, user: str, max_tokens: int) -> str:
        return hashlib.sha256(json.dumps([system, user, max_tokens]).encode("utf-8")).hexdigest()

    def _record_usage(self, job_id: str, result, cached: bool) -> None:
        if cached:
            self.store.increment_job(job_id, cached_calls=1)
            return
        self.store.increment_job(job_id, ai_calls=1, input_tokens=result.input_tokens or 0,
                                 output_tokens=result.output_tokens or 0)
        values = {"provider": result.provider, "model": result.model}
        if result.fallback_used:
            values["fallback_used"] = True
        self.store.update_job(job_id, **values)

    async def _call(self, job_id: str, system: str, user: str, max_tokens: int, *, use_cache: bool) -> tuple[str, dict]:
        key = self._cache_key(system, user, max_tokens)
        if use_cache:
            hit = self.store.cache_get(key)
            if hit:
                self._record_usage(job_id, None, cached=True)
                return hit["output"], {"provider": hit["provider"], "model": hit["model"], "cached": True}
        result = await self.router.generate(system, user, max_tokens)
        text = clean_model_output(result.text)
        if not text:
            raise ProviderError("The model returned an empty response.", retryable=True)
        self._record_usage(job_id, result, cached=False)
        self.store.cache_put(key, text, result.provider, result.model)
        return text, {"provider": result.provider, "model": result.model, "cached": False,
                      "input_tokens": result.input_tokens, "output_tokens": result.output_tokens}

    def _max_tokens_for(self, text: str, ratio: float) -> int:
        need = int(estimate_tokens(text) * ratio * 1.6) + 400
        return max(1_024, min(self.settings.max_output_tokens, need))

    async def _transform_piece(self, job_id: str, system: str, text: str, *, index: int, total: int,
                               context_text: str, previous: str, ratio: float, use_cache: bool, depth: int = 0) -> tuple[str, dict]:
        user = M.build_chunk_user_prompt(text, index=index, total=total, doc_context=context_text, previous_text=previous)
        try:
            return await self._call(job_id, system, user, self._max_tokens_for(text, ratio), use_cache=use_cache)
        except IncompleteOutputError:
            # Output limit hit: never accept a truncated result. Split and process the halves.
            if depth >= 3:
                raise ProviderError("Output repeatedly exceeded the model's output-token limit, even after splitting.")
            halves = _split_in_two(text)
            if len(halves) < 2:
                raise ProviderError("Output exceeded the model's output-token limit and the text cannot be split further.")
            outputs, meta = [], {}
            prev = previous
            for half in halves:
                out, meta = await self._transform_piece(job_id, system, half, index=index, total=total, context_text=context_text,
                                                        previous=prev, ratio=ratio, use_cache=use_cache, depth=depth + 1)
                outputs.append(out)
                prev = " ".join(split_sentences(half)[-2:])
            return "\n\n".join(outputs), {**meta, "split": True}

    async def _process_map_chunks(self, job_id: str, options: M.TransformOptions, strategy: str, context: dict) -> None:
        chunks = self.store.get_chunks(job_id, "map")
        total = len(chunks)
        done = [c for c in chunks if c["status"] == "completed"]
        self.store.update_job(job_id, completed_chunks=len(done), processed_words=sum(c["words"] for c in done), failed_chunks=0)
        pending = [c for c in chunks if c["status"] != "completed"]
        if not pending:
            return
        # Regenerations and variations (jobs with a parent) must produce fresh output,
        # so they bypass the cache. Resumed or retried jobs still reuse it.
        use_cache = not self.store.get_job(job_id).get("parent_id")

        if strategy == "map_reduce":
            system = M.DIGEST_SYSTEM
            ratio = DIGEST_RATIO
        else:
            system = M.build_system_prompt(options, whole_document=total == 1, part_of_many=total > 1,
                                           input_words=chunks[0]["words"] if total == 1 else None)
            ratio = M.output_ratio(options)

        async def run(chunk: dict):
            self.store.update_chunk(chunk["id"], status="processing", attempts=chunk["attempts"] + 1)
            context_text = self._context_text(context, chunk["heading_path"]) if total > 1 else ""
            try:
                output, meta = await self._transform_piece(
                    job_id, system, chunk["text"], index=chunk["idx"], total=total, context_text=context_text,
                    previous=chunk["previous_text"] or "", ratio=ratio, use_cache=use_cache)
            except NoProviderConfigured:
                self.store.update_chunk(chunk["id"], status="pending")
                raise
            except ProviderError as exc:
                self.store.update_chunk(chunk["id"], status="failed", error=str(exc)[:1000])
                self.store.increment_job(job_id, failed_chunks=1)
                return
            self.store.update_chunk(chunk["id"], status="completed", output=output, error=None,
                                    provider=meta.get("provider"), model=meta.get("model"),
                                    cached=bool(meta.get("cached")), input_tokens=meta.get("input_tokens"),
                                    output_tokens=meta.get("output_tokens"))
            self.store.increment_job(job_id, completed_chunks=1, processed_words=chunk["words"])

        queue = list(pending)

        async def worker():
            while queue:
                if self._out_of_time(job_id):
                    return  # leave the rest pending for the next invocation
                await run(queue.pop(0))

        await asyncio.gather(*(worker() for _ in range(min(len(queue), self.settings.max_concurrency))))
        self._check_time(job_id)

    # ------------------------------------------------------------------ stage 5 (map-reduce)
    async def _reduce(self, job_id: str, options: M.TransformOptions, map_chunks: list[dict], context: dict) -> str:
        existing = self.store.get_chunks(job_id, "reduce")
        if existing and existing[0]["status"] == "completed":
            return existing[0]["output"]
        use_cache = not self.store.get_job(job_id).get("parent_id")
        digests = [c["output"] for c in sorted(map_chunks, key=lambda c: c["idx"])]
        context_text = self._context_text(context, [])
        # Condense further in ordered groups until the digest fits one call.
        hard_budget = self.settings.context_window - self.settings.max_output_tokens - SYSTEM_OVERHEAD_TOKENS - CONTEXT_BUDGET_TOKENS
        hard_budget = min(hard_budget, max(4_000, self.settings.chunk_target_tokens * 6))
        lo, hi = M.REDUCE_TARGET_WORDS[options.length]
        max_tokens = min(self.settings.max_output_tokens, max(2_000, int(hi * 1.35 * 2)))
        budget = hard_budget
        if "groq" in self.router.order():
            # Prefer a final call small enough for Groq's free tokens-per-minute limit so a fallback can
            # take it. This is a preference only: fact-dense documents cannot always be condensed that far,
            # and the primary provider must not fail because of the fallback's limits.
            budget = min(budget, max(1_500, self.settings.groq_max_request_tokens
                                     - min(max_tokens, self.settings.groq_max_output_tokens) - SYSTEM_OVERHEAD_TOKENS))
        level = 0
        size = estimate_tokens("\n\n".join(digests))
        while size > budget:
            level += 1
            if level > 4:
                if size <= hard_budget:
                    break
                raise ProviderError("The document could not be condensed enough to fit the model's context window.")
            groups, current, gsize = [], [], 0
            for d in digests:
                t = estimate_tokens(d)
                if current and gsize + t > budget // 2:
                    groups.append("\n\n".join(current))
                    current, gsize = [], 0
                current.append(d)
                gsize += t
            if current:
                groups.append("\n\n".join(current))
            # First pass keeps every figure; later passes may merge and drop minor detail, otherwise a
            # digest of hundreds of distinct figures never gets smaller.
            system = M.DIGEST_SYSTEM if level == 1 else M.RECONDENSE_SYSTEM
            results = await asyncio.gather(*(self._transform_piece(job_id, system, g, index=i, total=len(groups),
                                                                   context_text=context_text, previous="", ratio=DIGEST_RATIO,
                                                                   use_cache=use_cache) for i, g in enumerate(groups)))
            digests = [r[0] for r in results]
            new_size = estimate_tokens("\n\n".join(digests))
            if new_size > size * 0.9 and new_size <= hard_budget:
                break  # condensing has stopped helping and the primary provider can take it as is
            size = new_size
        system, user = M.build_reduce_prompt(options, "\n\n".join(digests), context_text,
                                             input_words=self.store.get_job(job_id).get("input_words"))
        self.store.delete_chunks(job_id, "reduce")
        self.store.add_chunks(job_id, "reduce", [{"index": 0, "uid": "reduce-final", "text": "\n\n".join(digests),
                                                  "words": count_words("\n\n".join(digests))}])
        reduce_row = self.store.get_chunks(job_id, "reduce")[0]
        try:
            output, meta = await self._call(job_id, system, user, max_tokens, use_cache=use_cache)
        except IncompleteOutputError as exc:
            self.store.update_chunk(reduce_row["id"], status="failed", error=str(exc))
            raise ProviderError("The final combined output exceeded the model's output-token limit. "
                                "Choose a shorter length or raise AI_MAX_OUTPUT_TOKENS.") from exc
        except ProviderError as exc:
            self.store.update_chunk(reduce_row["id"], status="failed", error=str(exc)[:1000])
            raise
        self.store.update_chunk(reduce_row["id"], status="completed", output=output,
                                provider=meta.get("provider"), model=meta.get("model"), cached=bool(meta.get("cached")))
        return output

    # ------------------------------------------------------------------ stage 5 (per-chunk)
    def _reconstruct(self, map_chunks: list[dict], options: M.TransformOptions) -> str:
        ordered = sorted(map_chunks, key=lambda c: c["idx"])
        parts: list[str] = []
        for chunk in ordered:
            out = chunk["output"].strip()
            # Restore a section heading the model dropped at the start of a chunk. Only for
            # modes that rewrite the source section by section; generative modes (article,
            # technical docs, email, custom...) write their own titles, and re-adding the
            # source heading stacked two titles on top of each other.
            first_line = chunk["text"].strip().split("\n", 1)[0]
            match = HEADING_RE.match(first_line)
            if match and options.mode in HEADING_PRESERVING_MODES and not HEADING_RE.match(out.split("\n", 1)[0].strip()) \
                    and match.group(2).strip().lower() not in out.lower()[:400]:
                out = f"{first_line}\n\n{out}"
            if parts:
                prev_paras = [p for p in re.split(r"\n\s*\n", parts[-1]) if p.strip()]
                cur_paras = [p for p in re.split(r"\n\s*\n", out) if p.strip()]
                # Drop paragraphs at the boundary that repeat the end of the previous chunk.
                while cur_paras and prev_paras and normalise(cur_paras[0]).lower() in {normalise(p).lower() for p in prev_paras[-2:]}:
                    cur_paras.pop(0)
                if cur_paras and prev_paras:
                    prev_last = split_sentences(prev_paras[-1])[-1:] if prev_paras else []
                    first_sents = split_sentences(cur_paras[0])
                    if prev_last and first_sents and normalise(first_sents[0]).lower() == normalise(prev_last[0]).lower() \
                            and len(first_sents) > 1:
                        cur_paras[0] = " ".join(first_sents[1:])
                out = "\n\n".join(cur_paras)
            if out:
                parts.append(out)
        return "\n\n".join(parts).strip()


def _split_in_two(text: str) -> list[str]:
    paragraphs = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    if len(paragraphs) >= 2:
        mid = len(paragraphs) // 2
        return ["\n\n".join(paragraphs[:mid]), "\n\n".join(paragraphs[mid:])]
    sentences = split_sentences(text)
    if len(sentences) >= 2:
        mid = len(sentences) // 2
        return [" ".join(sentences[:mid]), " ".join(sentences[mid:])]
    words = text.split()
    if len(words) >= 2:
        mid = len(words) // 2
        return [" ".join(words[:mid]), " ".join(words[mid:])]
    return [text]
