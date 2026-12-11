"""Vercel entrypoint.

Imports the real app. If startup fails (usually a missing or invalid environment
variable), serve a short explanation on every route instead of Vercel's opaque
"500 FUNCTION_INVOCATION_FAILED", so the problem can be fixed from the dashboard.
"""
import logging
import re

try:
    from backend.main import app  # noqa: F401
except Exception as exc:  # pragma: no cover - exercised in test_vercel_entrypoint
    logging.getLogger("startup").exception("Content Transformer failed to start")
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, JSONResponse

    # never echo credentials embedded in connection strings
    _detail = re.sub(r"://[^/@\s]+@", "://***@", f"{type(exc).__name__}: {exc}")[:600]
    _hint = ("Check the environment variables in Vercel (Project → Settings → Environment Variables): "
             "DATABASE_URL (Postgres), SECRET_KEY (32+ characters) and GEMINI_API_KEY or GROQ_API_KEY, "
             "then redeploy.")
    app = FastAPI(docs_url=None, redoc_url=None)

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    async def startup_failed(path: str):
        if path.startswith("api/"):
            return JSONResponse({"status": "error", "detail": "The server could not start. " + _detail, "hint": _hint},
                                status_code=503)
        from html import escape
        return HTMLResponse(f"<!doctype html><title>Content Transformer – setup needed</title>"
                            f"<body style='font-family:system-ui;max-width:40rem;margin:4rem auto;line-height:1.5'>"
                            f"<h1>The app could not start</h1><p>{escape(_hint)}</p>"
                            f"<pre style='white-space:pre-wrap;background:#f3f3f3;padding:1rem'>{escape(_detail)}</pre>",
                            status_code=503)
