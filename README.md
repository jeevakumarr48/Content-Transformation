# Content Transformer

AI-powered content transformation: paste text or upload a TXT, PDF or DOCX file, choose one of 15 transformation modes, a tone, an output format and a length, and get a rewritten document. Long documents (tested up to 50,000 words) are split into context-aware chunks, processed in the background with live progress, reassembled in order and checked before you see them. Every run is saved to history and can be edited, regenerated, compared and exported as TXT, PDF or DOCX.

- **Frontend:** React 19, Vite, TypeScript, Tailwind CSS 4, React Router
- **Backend:** FastAPI (Python 3.12+), SQLAlchemy Core (SQLite by default, PostgreSQL-ready)
- **AI providers:** Google Gemini and Groq (both with free tiers) and OpenAI (Responses API, optional), with automatic per-chunk fallback in the order Gemini → Groq → OpenAI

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
  │   ├── providers.py           Gemini / Groq / OpenAI / mock, retries, timeouts, 429 handling, fallback chain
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

### Provider fallback

Every AI call (so every chunk) goes through the chain **Gemini → Groq → OpenAI** (only providers with a key take part; order set by `AI_FALLBACK_ORDER`):

- Timeouts, server errors and short rate limits are retried with backoff on the same provider.
- A long rate-limit wait, an exhausted quota, an invalid key, a missing model, or an output cut off by that provider's token limit hands the call to the next provider straight away.
- A provider that failed for quota, key or model reasons is skipped by later chunks for a while (15 min for quota, 1 h for key/model) instead of failing on every chunk; it is still used as a last resort.
- If chunks still fail, the job waits `AUTO_RETRY_DELAY_SECONDS` and retries just those chunks (`AUTO_RETRY_ROUNDS`) before reporting anything. Only then does the user see "Retry failed chunks", and completed chunks are kept.

A job that starts on Gemini and runs out of quota halfway finishes on Groq; the Results page shows which provider produced it.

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
| `DATABASE_URL` | `sqlite:///backend/content_transformer.db` | SQLite or Postgres; plain `postgres://` / `postgresql://` URLs (Neon, Supabase, Render) are accepted |
| `CORS_ORIGINS` | localhost dev origins | Comma-separated allowed origins when the frontend is on another domain |
| `AI_PROVIDER` | `openai` (`gemini` in `render.yaml`) | `gemini`, `groq`, `openai` or `mock` |
| `AI_MODEL` | | Optional model override for the primary provider |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | `gpt-6-luna` | OpenAI credentials and model |
| `OPENAI_REASONING_EFFORT` | | Optional `low` / `medium` / `high` for reasoning models |
| `GEMINI_API_KEY` / `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini credentials and model |
| `GEMINI_THINKING_LEVEL` | `low` | Thinking level for Gemini 3 models (`low`, `medium`, `high`, `minimal` where supported, or `off`) |
| `GEMINI_THINKING_ALLOWANCE` | `4096` | Extra output tokens reserved for Gemini's thinking, on top of each call's output budget |
| `GROQ_API_KEY` / `GROQ_MODEL` | `openai/gpt-oss-120b` | Groq credentials and model (OpenAI-compatible API) |
| `GROQ_MAX_OUTPUT_TOKENS` | `4096` | Output cap per Groq call, to stay within free-tier tokens-per-minute |
| `GROQ_TOKENS_PER_MINUTE` | `7500` | Local pacing so Groq calls wait instead of hitting its 8,000 TPM free limit (`0` turns it off; raise it on a paid tier) |
| `AI_ENABLE_FALLBACK` / `AI_FALLBACK_ORDER` | `true` / `gemini,groq,openai` | Move to the next provider when one fails |
| `JOB_RUNNER` | `background` (`request` on Vercel) | `background`: jobs run inside a long-lived server. `request`: serverless; the browser drives jobs via `/api/jobs/{id}/work` |
| `WORK_BUDGET_SECONDS` | `200` | Request mode: processing time per `/work` call (keep below the host's function limit) |
| `AUTO_RETRY_ROUNDS` / `AUTO_RETRY_DELAY_SECONDS` | `1` / `20` | Automatic retry of failed chunks before reporting failure |
| `AI_CONTEXT_WINDOW` / `AI_MAX_OUTPUT_TOKENS` | `128000` / `16000` | Model limits used for token budgeting; set to your model's real limits |
| `AI_TIMEOUT_SECONDS` / `AI_MAX_RETRIES` / `AI_MAX_CONCURRENCY` | `90` / `3` / `3` | Per-call timeout, retries, parallel calls |
| `CHUNK_TARGET_TOKENS` / `CHUNK_OVERLAP_TOKENS` | `2000` / `150` | Upper bound for chunk size and context overlap |
| `MAX_INPUT_WORDS` / `MAX_CHUNKS_PER_JOB` / `MAX_UPLOAD_MB` | `250000` / `600` / `25` | Capacity limits (configurable, no small hard-coded cap) |
| `RATE_LIMIT_PER_MINUTE` | `30` | Per-IP limit for transform and upload requests (0 disables) |
| `AI_PRICE_INPUT_PER_1M` / `AI_PRICE_OUTPUT_PER_1M` | | Optional USD prices to show cost estimates |

Free tiers are small (measured live in December 2026): Gemini 3.8 Flash allows 20 requests per day per model on the free tier, and Groq's `openai/gpt-oss-120b` allows 8,000 tokens per minute, so a 10,000-word job (about 13 chunks) takes roughly 2–3 minutes on Groq alone. Gemini also returns HTTP 503 "high demand" at busy times; the router then benches it for a minute and uses Groq.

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
| POST | `/api/jobs/{id}/work` | Serverless hosts: process the job for up to `WORK_BUDGET_SECONDS` in this request (the results page calls it in a loop) |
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
# Backend: 114 tests (mock provider + mocked HTTP for OpenAI/Gemini)
pytest

# Same suite against PostgreSQL
TEST_DATABASE_URL=postgresql://user@host/db pytest

# Live provider tests (real, billable calls; skipped without keys)
GEMINI_API_KEY=… GROQ_API_KEY=… OPENAI_API_KEY=… pytest -m live -s

# Original TransformIQ regression checks
python regression_check.py --skip-server

# Frontend: unit/integration tests, type-check + production build, lint
cd frontend && npm test && npm run build && npm run lint
```

Covered: configuration validation, OpenAI, Gemini and Groq request/response handling, the Gemini → Groq → OpenAI chain (quota, long rate-limit waits, bad keys, output limits, provider benching, and a job whose primary provider runs out of quota mid-document and finishes on the backup), retries, 429 `Retry-After`, timeouts, fallback, incomplete outputs, empty responses; TXT / multi-page PDF / DOCX extraction including corrupted, password-protected, wrong-MIME, empty and oversized files; chunk coverage, sentence boundaries, heading paths, overlap; API validation, transform, history CRUD, client scoping, duplicate-job prevention, caching, export contents for all three formats, usage, rate limiting, the full upload → transform → history → export workflow; **5k, 10k, 25k and 50k-word documents** processed end to end with every chunk verified and the output reconstructed word for word, a 50k-word map-reduce summary, interrupted-job recovery, failed-chunk recovery without rebilling, output-limit splitting, and complete DOCX/PDF exports of a 25k-word result.

The large-document tests use a deterministic mock provider to prove the infrastructure. They do not prove AI output quality on 50k words; that needs a live run with a real key.

## Deployment (free)

Everything runs on your own free accounts, so the app keeps working independently of any AI coding assistant or subscription. You need these free accounts: **GitHub** (code), **Google AI Studio** (Gemini key), **Groq** (backup AI key), **Neon** (database) and **Vercel** or **Render** (hosting). None needs a card for the free tier as of Dec 2026.

### 1. Gemini API key (free)
Create a key at <https://aistudio.google.com/apikey>. No card is needed for the free tier.

### 2. Groq API key (free, backup provider)
Sign up at <https://console.groq.com>, open **API Keys**, create a key. When Gemini hits a limit, chunks continue on Groq automatically.

### 3. Neon Postgres (free)
Sign up at <https://neon.com>, create a project, and copy its connection string (`postgresql://…neon.tech/neondb?sslmode=require`). The app accepts it as-is.

### 4a. Vercel (free Hobby plan)

The whole app (React UI and FastAPI) deploys as one Vercel project: `pyproject.toml` points Vercel at `backend.main:app`, its build script builds the frontend, and `vercel.json` gives the function the Hobby maximum of 300 s.

1. <https://vercel.com/new> → **Import** this GitHub repository. Leave the root directory as the repository root; Vercel detects FastAPI.
2. Before clicking **Deploy**, open **Environment Variables** and add:
   - `GEMINI_API_KEY` and `GROQ_API_KEY`
   - `SECRET_KEY` (optional): random text of 32+ characters. If it's missing or too short, the app generates one on first start and keeps it in the database. Don't change it later; it keys anonymous history.
   - `DATABASE_URL`: your Neon connection string. Alternatively, after the first deploy, add Neon from the project's **Storage** tab, which sets `DATABASE_URL` for you, then redeploy.
3. Deploy. The app is at `https://<project>.vercel.app`.

How long jobs work on Vercel: a serverless function can't keep working after its response, and each request may run at most 300 s on Hobby. So on Vercel (`JOB_RUNNER=request`, set automatically) the results page drives each job: it calls `POST /api/jobs/{id}/work` one call at a time, each call processes chunks for up to `WORK_BUDGET_SECONDS` (200) and saves them, and the next call carries on. **Keep the results page open while a long job runs.** If you close it, nothing is lost: the job continues from the last saved chunk when you open that result again.

Other Vercel limits: uploads are capped at 4 MB (Vercel's 4.5 MB request limit; paste larger text instead), the filesystem is temporary so `DATABASE_URL` must be Postgres (the app refuses to start on SQLite there), and the Hobby plan is for personal, non-commercial use.

### 4b. Render web service (free)
1. Render dashboard → **New → Blueprint** → connect this repository. Render reads `render.yaml`.
2. Paste `GEMINI_API_KEY`, `GROQ_API_KEY` and `DATABASE_URL` (Neon) when prompted. `SECRET_KEY` is generated. `OPENAI_API_KEY` is optional.
3. Apply. The first build takes a few minutes; the app is then at `https://<service>.onrender.com`.

The Docker image builds the React app and FastAPI serves it on the same origin, so there is no CORS or API-URL setup.

### What the free tiers mean in practice

| Service | Free-tier behaviour (checked Dec 2026) | Effect on the app |
|---|---|---|
| Render web service | Sleeps after 15 min without traffic; the next visit wakes it in about a minute. 750 instance hours a month (sleeping time is not counted). No persistent disk; the service may restart at any time. | First page load after a quiet period is slow. A running job keeps the service awake while the results page is open; if you close the tab and it sleeps, the job **resumes from the last finished chunk** the next time the app is opened. |
| Neon Postgres | 1 GB storage, 100 compute-hours a month, compute sleeps after 5 min idle and wakes on the next query. Neon says it does not pause free projects for inactivity (data stays in storage). | History persists across restarts and long gaps between uses. 1 GB holds a very large number of transformations. |
| Gemini API free tier | Free input and output for Flash models, with per-minute and per-day request limits (see your limits in AI Studio). **Google may use free-tier prompts and outputs to improve its products.** Free limits are per model and can be small (a test key in Dec 2026 got 20 requests a day on the newest Flash model), so the default is `gemini-3.5-flash-lite`. | Long documents are slower (2 parallel calls, automatic waits). When the quota runs out, chunks move to Groq automatically. Don't upload confidential documents on the free tier. |
| Groq free tier | Free, with per-model limits on requests and tokens per minute and per day (see console.groq.com/settings/limits). | Used as the backup; each call is capped at 4,096 output tokens to fit the per-minute token limit. If both Gemini and Groq quotas are spent, the job pauses with "Retry failed chunks" and keeps its progress. |

Policies change; check each provider's current terms. To remove the slow first load you can upgrade the Render instance; nothing else in the app changes.

### Other options

- **Any Docker host:**
  ```bash
  docker build -t content-transformer .
  docker run -p 8000:8000 -v ct-data:/data \
    -e SECRET_KEY="$(openssl rand -hex 32)" -e AI_PROVIDER=gemini -e GEMINI_API_KEY=… -e GROQ_API_KEY=… content-transformer
  ```
  Without `DATABASE_URL` it uses SQLite at `/data` (mount a volume to keep it).
- **Frontend on Vercel, backend elsewhere:** set the Vercel root directory to `frontend` and `VITE_API_BASE_URL=https://<backend-host>`, and on the backend set `CORS_ORIGINS=https://<vercel-domain>`. `frontend/vercel.json` handles SPA routing.

### Scaling notes

Background jobs run inside the API process, so run **one** worker (the Dockerfile does). For multiple instances, move the job runner to a queue (e.g. Arq/RQ/Celery with Redis); the job and chunk tables already hold all the state needed.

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
