"""Persistence for transformation jobs, chunks, cache and history.

SQLAlchemy Core with bound parameters throughout. SQLite by default; set
DATABASE_URL=postgresql+psycopg://user:pass@host/db to use PostgreSQL with the
same code. API keys are never stored.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta, timezone

from sqlalchemy import (Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, MetaData, String, Table,
                        Text, create_engine, delete, event, func, select, update)
from sqlalchemy.engine import Engine

metadata = MetaData()

jobs = Table(
    "ct_jobs", metadata,
    Column("id", String(36), primary_key=True),
    Column("client_hash", String(64), nullable=False, index=True),
    Column("fingerprint", String(64), nullable=False, index=True),
    Column("parent_id", String(36), nullable=True, index=True),
    Column("status", String(16), nullable=False, default="queued", index=True),
    Column("stage", String(32), nullable=False, default="queued"),
    Column("mode", String(32), nullable=False),
    Column("tone", String(32), nullable=False),
    Column("output_format", String(32), nullable=False),
    Column("length", String(16), nullable=False),
    Column("options", Text, nullable=False),
    Column("source_name", String(255), nullable=True),
    Column("original_text", Text, nullable=False),
    Column("generated_text", Text, nullable=True),
    Column("edited_text", Text, nullable=True),
    Column("strategy", String(16), nullable=True),
    Column("provider", String(32), nullable=True),
    Column("model", String(128), nullable=True),
    Column("input_words", Integer, nullable=False, default=0),
    Column("input_chars", Integer, nullable=False, default=0),
    Column("estimated_tokens", Integer, nullable=False, default=0),
    Column("output_words", Integer, nullable=True),
    Column("total_chunks", Integer, nullable=False, default=0),
    Column("completed_chunks", Integer, nullable=False, default=0),
    Column("failed_chunks", Integer, nullable=False, default=0),
    Column("processed_words", Integer, nullable=False, default=0),
    Column("doc_context", Text, nullable=True),
    Column("quality", Text, nullable=True),
    Column("warnings", Text, nullable=True),
    Column("error", Text, nullable=True),
    Column("input_tokens", Integer, nullable=False, default=0),
    Column("output_tokens", Integer, nullable=False, default=0),
    Column("ai_calls", Integer, nullable=False, default=0),
    Column("cached_calls", Integer, nullable=False, default=0),
    Column("fallback_used", Boolean, nullable=False, default=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    Column("duration_s", Float, nullable=True),
)

chunks = Table(
    "ct_chunks", metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("job_id", String(36), ForeignKey("ct_jobs.id", ondelete="CASCADE"), nullable=False),
    Column("stage", String(16), nullable=False, default="map"),  # map | reduce
    Column("idx", Integer, nullable=False),
    Column("uid", String(32), nullable=False),
    Column("heading_path", Text, nullable=True),
    Column("text", Text, nullable=False),
    Column("previous_text", Text, nullable=True),
    Column("words", Integer, nullable=False, default=0),
    Column("est_tokens", Integer, nullable=False, default=0),
    Column("status", String(16), nullable=False, default="pending"),
    Column("output", Text, nullable=True),
    Column("provider", String(32), nullable=True),
    Column("model", String(128), nullable=True),
    Column("attempts", Integer, nullable=False, default=0),
    Column("error", Text, nullable=True),
    Column("input_tokens", Integer, nullable=True),
    Column("output_tokens", Integer, nullable=True),
    Column("cached", Boolean, nullable=False, default=False),
    Column("updated_at", DateTime(timezone=True), nullable=True),
)
Index("ix_ct_chunks_job_stage_idx", chunks.c.job_id, chunks.c.stage, chunks.c.idx)

cache = Table(
    "ct_cache", metadata,
    Column("key", String(64), primary_key=True),
    Column("output", Text, nullable=False),
    Column("provider", String(32), nullable=True),
    Column("model", String(128), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

# One row per job while a serverless invocation is working on it, so two
# overlapping /work calls never process the same job at once.
leases = Table(
    "ct_leases", metadata,
    Column("job_id", String(36), primary_key=True),
    Column("owner", String(64), nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False),
)

app_settings = Table(
    "ct_settings", metadata,
    Column("key", String(64), primary_key=True),
    Column("value", Text, nullable=False),
)


def now() -> datetime:
    return datetime.now(timezone.utc)


def _default_url() -> str:
    path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "content_transformer.db")
    return f"sqlite:///{path}"


def normalise_database_url(url: str) -> str:
    """Accept the plain postgres:// URLs that Neon, Render and Supabase hand out."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class Store:
    def __init__(self, url: str | None = None):
        self.url = normalise_database_url(url or _default_url())
        # pool_pre_ping + recycle: serverless Postgres (e.g. Neon) closes idle connections.
        kwargs: dict = {"future": True, "pool_pre_ping": True, "pool_recycle": 280}
        if self.url.startswith("sqlite"):
            kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        self.engine: Engine = create_engine(self.url, **kwargs)
        if self.url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
                cur = dbapi_conn.cursor()
                if ":memory:" not in self.url:
                    cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        self._lock = threading.RLock()
        metadata.create_all(self.engine)

    def ping(self) -> bool:
        with self.engine.connect() as conn:
            conn.execute(select(func.count()).select_from(jobs))
        return True

    # ------------------------------------------------------------------ jobs
    def create_job(self, values: dict) -> None:
        stamp = now()
        with self._lock, self.engine.begin() as conn:
            conn.execute(jobs.insert().values(created_at=stamp, updated_at=stamp, **values))

    def update_job(self, job_id: str, **values) -> None:
        values["updated_at"] = now()
        with self._lock, self.engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.id == job_id).values(**values))

    def increment_job(self, job_id: str, **deltas) -> None:
        values = {name: getattr(jobs.c, name) + amount for name, amount in deltas.items()}
        values["updated_at"] = now()
        with self._lock, self.engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.id == job_id).values(**values))

    def get_job(self, job_id: str, client_hash: str | None = None) -> dict | None:
        query = select(jobs).where(jobs.c.id == job_id)
        if client_hash is not None:
            query = query.where(jobs.c.client_hash == client_hash)
        with self.engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        return dict(row) if row else None

    def find_active_duplicate(self, client_hash: str, fingerprint: str) -> dict | None:
        query = select(jobs).where(jobs.c.client_hash == client_hash, jobs.c.fingerprint == fingerprint,
                                   jobs.c.status.in_(("queued", "processing")))
        with self.engine.connect() as conn:
            row = conn.execute(query).mappings().first()
        return dict(row) if row else None

    def list_jobs(self, client_hash: str, limit: int = 50, offset: int = 0, mode: str | None = None,
                  search: str | None = None, root: str | None = None) -> tuple[list[dict], int]:
        cols = [c for c in jobs.c if c.name not in ("original_text", "generated_text", "edited_text", "doc_context", "quality")]
        preview_src = func.substr(jobs.c.original_text, 1, 220).label("original_preview")
        preview_out = func.substr(func.coalesce(jobs.c.edited_text, jobs.c.generated_text), 1, 220).label("output_preview")
        where = [jobs.c.client_hash == client_hash]
        if mode:
            where.append(jobs.c.mode == mode)
        if root:
            where.append((jobs.c.id == root) | (jobs.c.parent_id == root))
        if search:
            like = f"%{search.lower()}%"
            where.append(func.lower(jobs.c.original_text).like(like) | func.lower(func.coalesce(jobs.c.source_name, "")).like(like))
        with self.engine.connect() as conn:
            total = conn.execute(select(func.count()).select_from(jobs).where(*where)).scalar_one()
            rows = conn.execute(select(*cols, preview_src, preview_out).where(*where)
                                .order_by(jobs.c.created_at.desc()).limit(limit).offset(offset)).mappings().all()
        return [dict(r) for r in rows], total

    def delete_job(self, job_id: str, client_hash: str) -> bool:
        with self._lock, self.engine.begin() as conn:
            conn.execute(delete(chunks).where(chunks.c.job_id.in_(
                select(jobs.c.id).where(jobs.c.id == job_id, jobs.c.client_hash == client_hash))))
            result = conn.execute(delete(jobs).where(jobs.c.id == job_id, jobs.c.client_hash == client_hash))
        return result.rowcount > 0

    def delete_all(self, client_hash: str) -> int:
        with self._lock, self.engine.begin() as conn:
            ids = select(jobs.c.id).where(jobs.c.client_hash == client_hash,
                                          jobs.c.status.notin_(("queued", "processing")))
            conn.execute(delete(chunks).where(chunks.c.job_id.in_(ids)))
            result = conn.execute(delete(jobs).where(jobs.c.client_hash == client_hash,
                                                     jobs.c.status.notin_(("queued", "processing"))))
        return result.rowcount

    def incomplete_job_ids(self) -> list[str]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(jobs.c.id).where(jobs.c.status.in_(("queued", "processing")))
                                .order_by(jobs.c.created_at)).all()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------ chunks
    def add_chunks(self, job_id: str, stage: str, items: list[dict]) -> None:
        if not items:
            return
        with self._lock, self.engine.begin() as conn:
            conn.execute(chunks.insert(), [{
                "job_id": job_id, "stage": stage, "idx": c["index"], "uid": c["uid"],
                "heading_path": json.dumps(c.get("heading_path") or []), "text": c["text"],
                "previous_text": c.get("previous_text") or "", "words": c.get("words", 0),
                "est_tokens": c.get("est_tokens", 0), "status": "pending", "updated_at": now(),
            } for c in items])

    def get_chunks(self, job_id: str, stage: str | None = None) -> list[dict]:
        query = select(chunks).where(chunks.c.job_id == job_id)
        if stage:
            query = query.where(chunks.c.stage == stage)
        with self.engine.connect() as conn:
            rows = conn.execute(query.order_by(chunks.c.stage, chunks.c.idx)).mappings().all()
        out = []
        for r in rows:
            d = dict(r)
            d["heading_path"] = json.loads(d["heading_path"] or "[]")
            out.append(d)
        return out

    def update_chunk(self, chunk_id: int, **values) -> None:
        values["updated_at"] = now()
        with self._lock, self.engine.begin() as conn:
            conn.execute(update(chunks).where(chunks.c.id == chunk_id).values(**values))

    def delete_chunks(self, job_id: str, stage: str) -> None:
        with self._lock, self.engine.begin() as conn:
            conn.execute(delete(chunks).where(chunks.c.job_id == job_id, chunks.c.stage == stage))

    def reset_interrupted_chunks(self, job_id: str) -> None:
        with self._lock, self.engine.begin() as conn:
            conn.execute(update(chunks).where(chunks.c.job_id == job_id, chunks.c.status == "processing")
                         .values(status="pending"))

    def reset_failed_chunks(self, job_id: str) -> int:
        with self._lock, self.engine.begin() as conn:
            result = conn.execute(update(chunks).where(chunks.c.job_id == job_id, chunks.c.status == "failed")
                                  .values(status="pending", error=None))
        return result.rowcount

    # ------------------------------------------------------------------ settings
    def get_or_create_setting(self, key: str, factory) -> str:
        """Return a stored value, creating it once (safe if several instances start together)."""
        from sqlalchemy.exc import IntegrityError
        with self.engine.connect() as conn:
            row = conn.execute(select(app_settings.c.value).where(app_settings.c.key == key)).first()
        if row:
            return row[0]
        try:
            with self._lock, self.engine.begin() as conn:
                conn.execute(app_settings.insert().values(key=key, value=factory()))
        except IntegrityError:
            pass
        with self.engine.connect() as conn:
            return conn.execute(select(app_settings.c.value).where(app_settings.c.key == key)).first()[0]

    # ------------------------------------------------------------------ leases
    def acquire_lease(self, job_id: str, owner: str, seconds: float) -> bool:
        from sqlalchemy.exc import IntegrityError
        expires = now() + timedelta(seconds=seconds)
        with self._lock:
            with self.engine.begin() as conn:
                taken = conn.execute(update(leases).where(leases.c.job_id == job_id, leases.c.expires_at < now())
                                     .values(owner=owner, expires_at=expires)).rowcount
            if taken:
                return True
            try:
                with self.engine.begin() as conn:
                    conn.execute(leases.insert().values(job_id=job_id, owner=owner, expires_at=expires))
                return True
            except IntegrityError:
                return False

    def release_lease(self, job_id: str, owner: str) -> None:
        with self._lock, self.engine.begin() as conn:
            conn.execute(delete(leases).where(leases.c.job_id == job_id, leases.c.owner == owner))

    # ------------------------------------------------------------------ cache
    def cache_get(self, key: str) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(select(cache).where(cache.c.key == key)).mappings().first()
        return dict(row) if row else None

    def cache_put(self, key: str, output: str, provider: str, model: str) -> None:
        with self._lock, self.engine.begin() as conn:
            existing = conn.execute(select(cache.c.key).where(cache.c.key == key)).first()
            if existing:
                conn.execute(update(cache).where(cache.c.key == key).values(output=output, provider=provider,
                                                                            model=model, created_at=now()))
            else:
                conn.execute(cache.insert().values(key=key, output=output, provider=provider, model=model,
                                                   created_at=now()))

    # ------------------------------------------------------------------ usage
    def usage(self, client_hash: str) -> dict:
        with self.engine.connect() as conn:
            base = select(
                func.count().label("transformations"),
                func.coalesce(func.sum(jobs.c.input_words), 0).label("input_words"),
                func.coalesce(func.sum(jobs.c.output_words), 0).label("output_words"),
                func.coalesce(func.sum(jobs.c.input_tokens), 0).label("input_tokens"),
                func.coalesce(func.sum(jobs.c.output_tokens), 0).label("output_tokens"),
                func.coalesce(func.sum(jobs.c.ai_calls), 0).label("ai_calls"),
                func.coalesce(func.sum(jobs.c.cached_calls), 0).label("cached_calls"),
                func.coalesce(func.sum(jobs.c.total_chunks), 0).label("chunks"),
            ).where(jobs.c.client_hash == client_hash)
            totals = dict(conn.execute(base).mappings().one())
            by_status = {r[0]: r[1] for r in conn.execute(
                select(jobs.c.status, func.count()).where(jobs.c.client_hash == client_hash).group_by(jobs.c.status)).all()}
            by_mode = {r[0]: r[1] for r in conn.execute(
                select(jobs.c.mode, func.count()).where(jobs.c.client_hash == client_hash).group_by(jobs.c.mode)).all()}
            by_provider = {r[0]: r[1] for r in conn.execute(
                select(jobs.c.provider, func.count()).where(jobs.c.client_hash == client_hash, jobs.c.provider.isnot(None))
                .group_by(jobs.c.provider)).all()}
        totals = {k: int(v or 0) for k, v in totals.items()}
        return {**totals, "by_status": by_status, "by_mode": by_mode, "by_provider": by_provider}
