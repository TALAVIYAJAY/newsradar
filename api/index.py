import os
import sys
from collections import Counter
from typing import Optional

_API_DIR = os.path.dirname(os.path.abspath(__file__))
if _API_DIR not in sys.path:
    sys.path.insert(0, _API_DIR)

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from db import (
    acquire_ingestion_lock,
    execute_write,
    fetch_all,
    get_db_mode,
    get_lock_status,
    init_db,
    release_ingestion_lock,
)
from ingestor import (
    analyze_single_youtube_url,
    record_manual_run_summary,
    run_ingestion_cycle,
    run_single_language_step,
)

load_dotenv(".env.local")
load_dotenv()

app = FastAPI(
    title="NewsRadar API",
    description=(
        "24/7 Multilingual News Monitoring Platform with smart upsert deduplication, "
        "DB lock protection, real-time step streaming, and SQLite/Neon auto-switching."
    ),
    version="1.1.0",
    docs_url="/api/py/docs",
    openapi_url="/api/py/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    if isinstance(exc, HTTPException):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
    return JSONResponse(
        status_code=500,
        content={"detail": f"Server error: {type(exc).__name__}: {str(exc)[:300]}"},
    )


class AlertStatusRequest(BaseModel):
    alert_status: str = Field(..., pattern=r"^(OPEN|ACKNOWLEDGED|ESCALATED)$")


class FinalizeRunRequest(BaseModel):
    fetched_count: int = Field(default=0, ge=0)
    new_count: int = Field(default=0, ge=0)
    updated_count: int = Field(default=0, ge=0)
    skipped_count: int = Field(default=0, ge=0)
    alert_count: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=0, ge=0)


class AnalyzeYouTubeRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=300)
    language: str = Field(default="en", pattern=r"^(en|hi|ta|pa)$")


@app.get("/api/py/health")
def health_check():
    return {
        "status": "healthy",
        "service": "NewsRadar",
        "version": "1.1.0",
        "db_mode": get_db_mode(),
        "has_gemini_key": bool(os.getenv("GEMINI_API_KEY")),
        "languages": ["en", "hi", "ta", "pa"],
    }


@app.post("/api/py/ingest/run")
def trigger_ingestion(
    per_feed: int = Query(default=4, ge=1, le=10),
    source: str = Query(default="manual", pattern=r"^(cron|manual)$"),
):
    """Atomic full ingestion cycle across EN/HI/TA/PA with DB lock & smart upsert."""
    result = run_ingestion_cycle(per_feed=per_feed, trigger_source=source)
    if result.get("status") == "LOCKED":
        return JSONResponse(status_code=409, content=result)
    return result


@app.post("/api/py/ingest/lock/acquire")
def lock_acquire(source: str = Query(default="manual", pattern=r"^(cron|manual)$")):
    if not acquire_ingestion_lock(source):
        return JSONResponse(
            status_code=409,
            content={"acquired": False, "detail": "Another ingestion run is currently active."},
        )
    return {"acquired": True, "source": source}


@app.post("/api/py/ingest/step")
def ingest_language_step(
    language: str = Query(..., pattern=r"^(en|hi|ta|pa)$"),
    per_feed: int = Query(default=4, ge=1, le=10),
):
    """Single language step powering the real-time live demo progress bar."""
    return run_single_language_step(language=language, per_feed=per_feed)


@app.post("/api/py/ingest/finalize")
def ingest_finalize(payload: FinalizeRunRequest):
    """Logs the completed manual step-by-step run and releases the DB lock."""
    try:
        run = record_manual_run_summary(
            fetched_count=payload.fetched_count,
            new_count=payload.new_count,
            updated_count=payload.updated_count,
            skipped_count=payload.skipped_count,
            alert_count=payload.alert_count,
            duration_ms=payload.duration_ms,
            trigger_source="manual",
        )
        return {"recorded": True, "run": run}
    finally:
        release_ingestion_lock()


@app.get("/api/py/ingest/runs")
def list_ingestion_runs():
    runs = fetch_all(
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, languages, duration_ms, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 20;
        """,
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, languages, duration_ms, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 20;
        """,
    )
    return {"runs": runs, "lock": get_lock_status()}


@app.post("/api/py/youtube/analyze")
def youtube_analyze(payload: AnalyzeYouTubeRequest):
    """Analyzes any public YouTube video URL (oEmbed + transcript-with-fallback + Gemini)."""
    try:
        return analyze_single_youtube_url(url=payload.url, language=payload.language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/py/articles")
def list_articles(
    language: Optional[str] = Query(default=None),
    department: Optional[str] = Query(default=None),
    urgency: Optional[str] = Query(default=None),
    sentiment: Optional[str] = Query(default=None),
    source_type: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
):
    rows = fetch_all(
        "SELECT * FROM articles ORDER BY id DESC LIMIT 250;",
        "SELECT * FROM articles ORDER BY id DESC LIMIT 250;",
    )
    if language:
        rows = [r for r in rows if (r.get("language") or "").lower() == language.lower()]
    if department:
        rows = [r for r in rows if (r.get("department") or "").lower() == department.lower()]
    if urgency:
        rows = [r for r in rows if (r.get("urgency") or "").upper() == urgency.upper()]
    if sentiment:
        rows = [r for r in rows if (r.get("sentiment") or "").upper() == sentiment.upper()]
    if source_type:
        rows = [r for r in rows if (r.get("source_type") or "NEWS_RSS").upper() == source_type.upper()]
    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            r
            for r in rows
            if needle in (r.get("english_title") or "").lower()
            or needle in (r.get("original_title") or "").lower()
            or needle in (r.get("summary") or "").lower()
            or needle in (r.get("source") or "").lower()
            or needle in (r.get("department") or "").lower()
        ]
    return {"articles": rows[:limit], "total": len(rows)}


@app.get("/api/py/alerts")
def list_alerts():
    rows = fetch_all(
        "SELECT * FROM articles WHERE urgency IN ('HIGH', 'CRITICAL') ORDER BY id DESC LIMIT 100;",
        "SELECT * FROM articles WHERE urgency IN ('HIGH', 'CRITICAL') ORDER BY id DESC LIMIT 100;",
    )
    return {"alerts": rows}


@app.post("/api/py/articles/{article_id}/status")
def update_alert_status(article_id: int, payload: AlertStatusRequest):
    init_db()
    rows = fetch_all(
        "SELECT id FROM articles WHERE id = %s LIMIT 1;",
        "SELECT id FROM articles WHERE id = ? LIMIT 1;",
        (article_id,),
    )
    if not rows:
        raise HTTPException(status_code=404, detail=f"Article #{article_id} not found.")
    execute_write(
        "UPDATE articles SET alert_status = %s WHERE id = %s;",
        "UPDATE articles SET alert_status = ? WHERE id = ?;",
        (payload.alert_status, article_id),
    )
    return {"id": article_id, "alert_status": payload.alert_status}


@app.get("/api/py/stats")
def get_stats():
    rows = fetch_all(
        "SELECT language, sentiment, urgency, department, alert_status, source_type FROM articles;",
        "SELECT language, sentiment, urgency, department, alert_status, source_type FROM articles;",
    )
    runs = fetch_all(
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, duration_ms, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 8;
        """,
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, duration_ms, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 8;
        """,
    )
    by_lang = dict(Counter(r.get("language") or "en" for r in rows))
    by_sentiment = dict(Counter(r.get("sentiment") or "NEUTRAL" for r in rows))
    by_department = dict(Counter(r.get("department") or "Governance" for r in rows))
    by_source_type = dict(Counter(r.get("source_type") or "NEWS_RSS" for r in rows))
    open_alerts = sum(
        1
        for r in rows
        if r.get("urgency") in ("HIGH", "CRITICAL") and (r.get("alert_status") or "OPEN") == "OPEN"
    )
    return {
        "total_articles": len(rows),
        "open_alerts": open_alerts,
        "by_language": by_lang,
        "by_sentiment": by_sentiment,
        "by_department": by_department,
        "by_source_type": by_source_type,
        "recent_runs": list(reversed(runs)),
        "last_run": runs[0] if runs else None,
        "lock": get_lock_status(),
        "db_mode": get_db_mode(),
    }
