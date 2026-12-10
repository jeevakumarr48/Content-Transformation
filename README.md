# Content Transformer

AI-powered content transformation: paste text or upload a TXT, PDF or DOCX file, choose one of 15 transformation modes, a tone, an output format and a length, and get a rewritten document. Long documents (tested up to 50,000 words) are split into context-aware chunks, processed in the background with live progress, reassembled in order and checked before you see them. Every run is saved to history and can be edited, regenerated, compared and exported as TXT, PDF or DOCX.

- **Frontend:** React 19, Vite, TypeScript, Tailwind CSS 4, React Router
- **Backend:** FastAPI (Python 3.12+), SQLAlchemy Core (SQLite by default, PostgreSQL-ready)
- **AI providers:** OpenAI (Responses API, preferred) and Google Gemini (secondary), with automatic fallback

---

## Architecture

```
Browser (React SPA)
  │  /api/*  (X-Client-Id: anonymous per-browser id)
  ▼
FastAPI  backend/main.py
  ├── backend/engine/            ← transformation platform (this README)
  │   ├── api.py                 HTTP routes, validation, rate limiting
  │   ├── config.py              environment loading + validation (fails fast)
  │   ├── providers.py           OpenAI / Gemini / mock, retries, timeouts, 429 handling, fallback
  │   ├── modes.py               15 modes, 10 tones, 10 formats, structured prompts
  │   ├── extraction.py          TXT / PDF / DOCX → structured text (in memory, no temp files)
  │   ├── chunking.py            paragraph/sentence-aware chunking with overlap + heading paths
  │   ├── pipeline.py            multi-stage pipeline + background job runner
  │   ├── quality.py             transparent heuristic quality checks
  │   ├── exporter.py            TXT / DOCX / PDF export
  │   ├── store.py               jobs, chunks, cache, history, usage (SQLAlchemy Core)
  │   └── tokens.py              token estimates and text statistics
  ├── backend/ai_services/, database.py   ← original TransformIQ modules (kept, see "Legacy")
  └── serves frontend/dist when it exists (single-origin deployment)
```

### Processing pipeline

| Stage | What happens |
|---|---|
| 1. Ingestion | Text extracted, words / characters / estimated tokens counted, headings detected |
| 2. Analysis | Heuristic outline and key terms, plus **one** bounded AI call over the outline and section openings (never the whole document) that returns topic, summary and terminology |
| 3. Segmentation | Chunks sized from the token budget (context window, output limit, mode's expected output ratio). Splits at paragraphs, then sentences; never mid-sentence; prefers section starts; never ends on a heading. Each chunk has a unique id, heading path and a sentence-aligned overlap from the previous chunk |
| 4. Processing | Chunks run concurrently up to `AI_MAX_CONCURRENCY`. Each call gets the document context, its section path and the previous chunk's tail as read-only context. Retries with backoff, honours `Retry-After`, shares a cooldown after a 429, falls back to the secondary provider. A response cut off by the output limit is **never accepted**: the chunk is split in two and reprocessed. Results are saved per chunk and cached by prompt hash |
| 5. Reconstruction | Per-chunk modes: outputs joined in source order, boundary repetition removed, dropped section headings restored. Whole-document modes (summary, blog, email, social, article, or any whole-document format): chunks are condensed into factual digests, recursively condensed if needed, then written as one piece |
| 6. Validation | Every chunk must have output; heuristic checks for meaning, facts and figures, length, structure, readability and repetition |
| 7. Output | Stored on the job; available in Results, History and exports |

Jobs run as asyncio tasks in the API process. Completed chunks survive restarts: on startup, unfinished jobs resume from the first incomplete chunk without re-billing completed ones. Failed chunks can be retried on their own. An identical request while the first is still running returns the running job rather than starting a duplicate.

---

## Features

**Workspace:** large editor, drag-and-drop or browse upload (TXT, PDF, DOCX), extracted text shown for review and editing, live word / character / token counts, size tier, planned chunks and strategy, capacity warnings, 15 modes, 10 tones, 10 formats + auto, short / medium / detailed or custom length, preservation toggles (meaning, facts and figures, terminology), custom instructions.

**Results:** live progress (chunks done / total, processed and remaining words, failed chunks, per-chunk status map, stage), side-by-side original and output, highlighted differences, edit and save, revert to AI output, copy, download TXT / PDF / DOCX, regenerate, new variations (linked as versions), word / character / reading-time comparison, quality checks, provider / model / tokens / calls / duration.

**History:** search, filter by mode, reopen, copy, download, delete one, delete all.

**Settings:** light / dark / system theme, default transformation settings, provider status and models, "Test connection" (one tiny real request per configured provider), processing limits, usage totals, privacy controls.

**Dashboard:** quick start, usage statistics from real data, recent transformations, all transformation tools.

### Modes, tones, formats

- **Modes:** paraphrasing, summarization, content expansion, simplification, grammar correction, professional rewriting, academic rewriting, blog generation, email conversion, social media content, article generation, technical documentation, bullet-point conversion, structured notes, custom transformation. Each has its own system instruction in `backend/engine/modes.py`.
- **Tones:** professional, academic, casual, conversational, formal, friendly, persuasive, creative, technical, neutral.
- **Formats:** paragraph, bullet points, numbered list, blog article, email, report, social media post, executive summary, technical document, study notes (plus "auto").

### Quality checks

Rule-based and fully explained in the UI: chunk completeness, key-term retention (a proxy for meaning), facts and figures carried over (and figures that appear only in the output), length against the mode's target, format structure (bullets, numbering, subject line, kept headings), Flesch reading ease, and repetition / casing signals. **These are not accuracy scores** and the UI says so.

---

## Running locally

```bash
# Backend (from the repository root)
python -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-dev.txt
cp backend/.env.example backend/.env        # add OPENAI_API_KEY and/or GEMINI_API_KEY
uvicorn backend.main:app --port 8003 --reload

# Frontend
cd frontend
npm install
npm run dev                                  # http://localhost:5174, proxies /api to :8003
```

No API key yet? `AI_PROVIDER=mock` runs the whole app with a deterministic mock that echoes the input. The UI shows a banner that outputs are **not AI-generated**, and the mock is refused when `APP_ENV=production`.

Windows users can still use `start-transformiq.bat` / `stop-transformiq.bat`.

## Environment variables

All are read by the backend only; nothing secret reaches the browser. See `backend/.env.example`.

| Variable | Default | Purpose |
|---|---|---|
| `APP_ENV` | `development` | `production` enforces `SECRET_KEY`, an AI key, no mock provider and no `*` CORS |
| `SECRET_KEY` | dev placeholder | HMAC key for anonymous history ids; 32+ chars required in production |
| `DATABASE_URL` | `sqlite:///backend/content_transformer.db` | Any SQLAlchemy URL, e.g. `postgresql+psycopg://…` (install `psycopg[binary]`) |
| `CORS_ORIGINS` | localhost dev origins | Comma-separated allowed origins when the frontend is on another domain |
| `AI_PROVIDER` | `openai` | `openai`, `gemini` or `mock` |
| `AI_MODEL` | | Optional model override for the primary provider |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | `gpt-6-luna` | OpenAI credentials and model |
| `OPENAI_REASONING_EFFORT` | | Optional `low` / `medium` / `high` for reasoning models |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini credentials and model |
| `AI_ENABLE_FALLBACK` | `true` | Use the other provider when the primary fails |
| `AI_CONTEXT_WINDOW` / `AI_MAX_OUTPUT_TOKENS` | `128000` / `16000` | Model limits used for token budgeting; set to your model's real limits |
| `AI_TIMEOUT_SECONDS` / `AI_MAX_RETRIES` / `AI_MAX_CONCURRENCY` | `90` / `3` / `3` | Per-call timeout, retries, parallel calls |
| `CHUNK_TARGET_TOKENS` / `CHUNK_OVERLAP_TOKENS` | `2000` / `150` | Upper bound for chunk size and context overlap |
| `MAX_INPUT_WORDS` / `MAX_CHUNKS_PER_JOB` / `MAX_UPLOAD_MB` | `250000` / `600` / `25` | Capacity limits (configurable, no small hard-coded cap) |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-IP limit for transform and upload requests (0 disables) |
| `AI_PRICE_INPUT_PER_1M` / `AI_PRICE_OUTPUT_PER_1M` | | Optional USD prices to show cost estimates |

Model defaults reflect the providers' model lists in December 2026; check your account's available models and override with `OPENAI_MODEL` / `GEMINI_MODEL` if needed. Use Settings → Test connection to verify.

## API

| Method | Path | Description |
|---|---|---|
| GET | `/api/health` | Status, database, provider order, public config (no secrets) |
| GET | `/api/catalog` | Modes, tones, formats, lengths |
| POST | `/api/providers/check` | One tiny real call per configured provider |
| POST | `/api/estimate` | Word / char / token counts, chunk plan, strategy, capacity warnings |
| POST | `/api/upload` | Multipart `file` (TXT/PDF/DOCX) → extracted text and stats |
| POST | `/api/transform` | Start a transformation → job (202) |
| GET | `/api/jobs/{id}` | Progress with per-chunk status; full result once completed |
| POST | `/api/jobs/{id}/retry` | Re-run failed chunks only |
| POST | `/api/jobs/{id}/cancel` | Cancel a running job |
| GET | `/api/history` | List (`limit`, `offset`, `mode`, `q`, `root`) |
| GET | `/api/history/{id}` | Full record: original, output, edits, settings, quality |
| PATCH | `/api/history/{id}` | Save edited output (`{"edited_text": null}` reverts) |
| POST | `/api/history/{id}/regenerate` | New run of the same input (`{"variation": true}` for an alternative version) |
| DELETE | `/api/history/{id}` | Delete one |
| DELETE | `/api/history` | Delete all finished items for this browser |
| GET | `/api/usage` | Totals from stored jobs (words, provider-reported tokens, calls, cache hits) |
| POST | `/api/export` | `{format: txt|pdf|docx, job_id}` or `{format, content}` → file download |

`POST /api/transform` body:

```json
{
  "text": "…", "mode": "summarize", "tone": "professional", "output_format": "executive_summary",
  "length": "medium", "custom_length": "", "custom_instructions": "",
  "preserve_meaning": true, "preserve_facts": true, "preserve_terminology": true, "source_name": "report.pdf"
}
```

Interactive docs at `/docs` when `APP_ENV` is not production.

## Tests

```bash
# Backend: 85 tests (mock provider + mocked HTTP for OpenAI/Gemini)
pytest

# Live provider tests (real, billable calls; skipped without keys)
OPENAI_API_KEY=… GEMINI_API_KEY=… pytest -m live -s

# Original TransformIQ regression checks
python regression_check.py --skip-server

# Frontend: unit/integration tests, type-check + production build, lint
cd frontend && npm test && npm run build && npm run lint
```

Covered: configuration validation, OpenAI and Gemini request/response handling, retries, 429 `Retry-After`, timeouts, fallback, incomplete outputs, empty responses; TXT / multi-page PDF / DOCX extraction including corrupted, password-protected, wrong-MIME, empty and oversized files; chunk coverage, sentence boundaries, heading paths, overlap; API validation, transform, history CRUD, client scoping, duplicate-job prevention, caching, export contents for all three formats, usage, rate limiting, the full upload → transform → history → export workflow; **5k, 10k, 25k and 50k-word documents** processed end to end with every chunk verified and the output reconstructed word for word, a 50k-word map-reduce summary, interrupted-job recovery, failed-chunk recovery without rebilling, output-limit splitting, and complete DOCX/PDF exports of a 25k-word result.

The large-document tests use a deterministic mock provider to prove the infrastructure. They do not prove AI output quality on 50k words; that needs a live run with a real key.

## Deployment

The frontend and backend can ship as **one service** (recommended): the Docker image builds the React app and FastAPI serves it on the same origin, so there is no CORS or API-URL configuration.

### Render (backend + frontend, persistent SQLite)

1. Render dashboard → New → Blueprint → select this repository (`render.yaml`).
2. Enter `OPENAI_API_KEY` and/or `GEMINI_API_KEY` when prompted (`SECRET_KEY` is generated).
3. Deploy. `/api/health` is the health check; the app is served at the service URL.

A persistent disk (`/data`) keeps the SQLite database across deploys; it requires a paid instance. For PostgreSQL instead, set `DATABASE_URL` and add `psycopg[binary]` to `backend/requirements.txt`.

### Any Docker host

```bash
docker build -t content-transformer .
docker run -p 8000:8000 -v ct-data:/data \
  -e SECRET_KEY="$(openssl rand -hex 32)" -e OPENAI_API_KEY=… -e GEMINI_API_KEY=… content-transformer
```

### Keeping the frontend on Vercel

Vercel hosts static files and short-lived functions, which do not suit background jobs, long documents or a writable database, so the backend must run elsewhere (Render above). Then:

1. In the Vercel project, set the root directory to `frontend` and add `VITE_API_BASE_URL=https://<your-backend-host>`.
2. On the backend, set `CORS_ORIGINS=https://<your-vercel-domain>`.
3. Redeploy both. `frontend/vercel.json` handles SPA routing.

### Scaling notes

Background jobs run inside the API process, so run **one** worker per database (the Dockerfile does). For multiple instances, move the job runner to a queue (e.g. Celery/RQ/Arq with Redis) and use PostgreSQL; the job and chunk tables already hold all state needed to do that.

## Security notes

- API keys only in server environment variables; never logged (log redaction filter), never stored, never returned by any endpoint, never in the frontend bundle.
- Input validation with Pydantic, prompt-tag and control-character sanitisation, upload type / MIME / magic-byte checks, size limits, in-memory extraction (no temp files).
- Parameterised queries through SQLAlchemy; per-IP rate limiting; strict CORS in production; security headers; generic 500 responses.
- Production config is validated at startup and the process refuses to start if it is unsafe.

**Not yet production-grade:** there is no user authentication. History is scoped to an anonymous id stored in the browser, which separates users but is not access control. Rate limiting is in-memory and per process. Add real authentication before storing sensitive documents.

## Known limitations

- Token counts before a call are estimates (characters/3.6 vs words×1.35, whichever is larger); actual usage comes from the provider.
- Scanned PDFs without a text layer are reported, not OCR'd, by the new upload endpoint.
- Whole-document modes on very long inputs write from condensed digests, so fine detail from a 50k-word source is necessarily summarised.
- Heuristic quality checks flag likely problems; they cannot confirm meaning was preserved.

## Legacy TransformIQ studio

The original TransformIQ modules (Content DNA, claims, knowledge map, storyboard, assistant) remain in `backend/ai_services/` with their endpoints. Two paths moved because the new API uses them: `POST /api/transform` → `POST /api/legacy/transform` and `POST /api/export` → `POST /api/legacy/export`. The old UI is available at `/legacy`; its outputs are template-based, not AI-generated, when no `AI_API_KEY` is set.
