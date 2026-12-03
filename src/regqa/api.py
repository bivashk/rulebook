import hashlib
import html
import json
import logging
import time
from contextlib import asynccontextmanager
from importlib.resources import files
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict

from regqa.agent import AgentTurn, AgentUnavailable, run_turn
from regqa.config import get_settings
from regqa.db import close_pool, connection
from regqa.embeddings import SemanticUnavailable, index_status
from regqa.feed import FeedRequest, recommendations
from regqa.migrate import LATEST_VERSION
from regqa.placements import Candidate, match_jobs
from regqa.search import Question, answer, history

log = logging.getLogger("regqa")


@asynccontextmanager
async def lifespan(app):
    logging.basicConfig(level=get_settings().log_level, format="%(message)s")
    yield
    close_pool()


app = FastAPI(title="Rulebook", version="0.3.0", lifespan=lifespan)
static = files("regqa").joinpath("static")
app.mount("/static", StaticFiles(directory=str(static)), name="static")


@app.middleware("http")
async def access_log(request: Request, call_next):
    started = time.perf_counter()
    request.state.request_id = str(uuid4())
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    # FastAPI's generated documentation uses its own CDN assets/initialization.
    # Keep the product UI strict without blocking the supplied documentation.
    if request.url.path not in ("/docs", "/docs/oauth2-redirect", "/redoc"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
    log.info(
        json.dumps(
            {
                "event": "request",
                "request_id": request.state.request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            }
        )
    )
    return response


@app.exception_handler(PoolTimeout)
@app.exception_handler(psycopg.OperationalError)
def unavailable(request, exc):
    return JSONResponse({"detail": "Database unavailable. Please try again shortly."}, 503)


@app.exception_handler(SemanticUnavailable)
def semantic_unavailable(request, exc):
    return JSONResponse({"detail": str(exc)}, 503)


@app.get("/", response_class=HTMLResponse)
def index():
    return static.joinpath("index.html").read_text()


@app.get("/healthz")
def health():
    return {"status": "ok"}


@app.get("/readyz")
def ready():
    try:
        with connection() as conn:
            row = conn.execute("SELECT max(version) AS version FROM schema_migration").fetchone()
            if row["version"] != LATEST_VERSION:
                return JSONResponse({"status": "unready"}, 503)
    except (PoolTimeout, psycopg.Error):
        return JSONResponse({"status": "unready"}, 503)
    return {"status": "ready"}


@app.get("/api/corpora")
def corpora():
    with connection() as conn:
        return conn.execute("""SELECT c.*,
            (SELECT count(*) FROM source_document d WHERE d.corpus_id=c.id) AS source_count,
            (SELECT count(*) FROM policy_rule r WHERE r.corpus_id=c.id) AS rule_count,
            (SELECT count(*) FROM policy_rule r WHERE r.corpus_id=c.id
             AND precision='exact' AND reviewed_by IS NOT NULL) AS reviewed_rule_count
            FROM corpus c ORDER BY c.is_demo,c.title""").fetchall()


@app.get("/api/retrieval-status")
def retrieval_status(corpus: str = Query(pattern=r"^[a-z0-9-]+$", max_length=100)):
    with connection() as conn:
        if not conn.execute("SELECT 1 FROM corpus WHERE id=%s", (corpus,)).fetchone():
            raise HTTPException(404, "Unknown corpus")
    return index_status(corpus)


@app.post("/api/ask")
def ask(question: Question, request: Request):
    try:
        result = answer(question)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    record_result(result, question.corpus, request.state.request_id)
    return result


def record_result(result, corpus, request_id):
    result["request_id"] = request_id
    with connection() as conn:
        conn.execute(
            "INSERT INTO query_event (id,corpus_id,status,duration_ms) VALUES (%s,%s,%s,%s)",
            (result["request_id"], corpus, result["status"], result["duration_ms"]),
        )


@app.get("/api/history")
def rule_history(
    corpus: str = Query(pattern=r"^[a-z0-9-]+$", max_length=100),
    rule_key: str = Query(pattern=r"^[a-z0-9.-]+$", max_length=100),
):
    return history(corpus, rule_key)


class Feedback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    category: Literal["helpful", "wrong_source", "missing_rule", "unclear"]


@app.post("/api/feedback", status_code=201)
def feedback(value: Feedback):
    try:
        with connection() as conn:
            conn.execute(
                "INSERT INTO feedback (request_id,helpful,category) VALUES (%s,%s,%s)",
                (value.request_id, value.category == "helpful", value.category),
            )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(409, "Feedback was already recorded for this result") from exc
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(404, "Unknown result") from exc
    return {"recorded": True}


@app.get("/source/{source_id}", response_class=HTMLResponse)
def source_page(source_id: str, page: int = Query(default=1, ge=1)):
    with connection() as conn:
        row = conn.execute(
            """SELECT d.*,p.text,p.text_source,c.is_demo
            FROM source_document d JOIN document_page p ON p.source_id=d.id
            JOIN corpus c ON c.id=d.corpus_id WHERE d.id=%s AND p.page_number=%s""",
            (source_id, page),
        ).fetchone()
    if not row:
        raise HTTPException(404, "Source page not found")
    title = html.escape(row["title"])
    text = html.escape(row["text"])
    note = "Synthetic demonstration document" if row["is_demo"] else "Extracted source text"
    link = (
        ""
        if row["is_demo"]
        else (
            f'<a href="/api/sources/{html.escape(source_id)}/pdf#page={page}">'
            "Open preserved PDF</a>"
        )
    )
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>{title} · Page {page}</title><link rel="stylesheet" href="/static/style.css">
        </head><body><main class="source-page"><a href="/">← Rulebook</a><p class="eyebrow">
        {note} · Physical PDF page {page} · {html.escape(row["text_source"])}</p>
        <h1>{title}</h1>{link}<pre>{text}</pre></main></body></html>""")


@app.get("/api/sources/{source_id}/pdf")
def source_pdf(source_id: str):
    with connection() as conn:
        row = conn.execute(
            """SELECT raw.* FROM raw_document raw
            JOIN source_document d ON d.sha256=raw.sha256 WHERE d.id=%s""",
            (source_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "No preserved PDF for this source")
    path = Path(row["stored_path"]).resolve()
    if not path.is_relative_to(get_settings().raw_data_dir.resolve()) or not path.is_file():
        raise HTTPException(404, "Preserved PDF unavailable")
    if hashlib.sha256(path.read_bytes()).hexdigest() != row["sha256"]:
        raise HTTPException(409, "Preserved PDF failed its integrity check")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=f"{source_id}.pdf",
        content_disposition_type="inline",
    )


@app.post("/api/changes")
def changes(profile: FeedRequest):
    try:
        return recommendations(profile)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/agent")
def agent(turn: AgentTurn, request: Request):
    try:
        result = run_turn(turn)
    except AgentUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    if "lookup" in result:
        record_result(result["lookup"], turn.corpus, request.state.request_id)
    return result


@app.get("/api/placement-catalogs")
def placement_catalogs():
    with connection() as conn:
        return [
            r["catalog"]
            for r in conn.execute(
                "SELECT DISTINCT catalog FROM placement_job ORDER BY catalog"
            ).fetchall()
        ]


@app.post("/api/placements")
def placements(candidate: Candidate):
    return match_jobs(candidate)
