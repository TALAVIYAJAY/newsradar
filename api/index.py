import json
import os
import sys
from collections import Counter
from typing import Any, Dict, List, Optional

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
    get_storage_counts,
    init_db,
    release_ingestion_lock,
)
from ingestor import (
    analyze_single_youtube_url,
    extract_domain,
    get_configured_sources,
    record_manual_run_summary,
    run_ingestion_cycle,
    run_single_language_step,
)
from webhooks import dispatch_alert_webhook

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
    details: List[Dict[str, Any]] = Field(default_factory=list)


class AnalyzeYouTubeRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=300)
    language: str = Field(default="en", pattern=r"^(en|hi|ta|pa)$")


class TranscriptIngestRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=300)
    transcript: str = Field(..., min_length=2, max_length=10000)
    language: str = Field(default="en", pattern=r"^(en|hi|ta|pa)$")
    source: str = Field(default="TinyASR Worker", max_length=120)
    url: Optional[str] = Field(default=None, max_length=500)
    session_id: Optional[str] = Field(default=None, max_length=64)


class WorkerStreamRequest(BaseModel):
    stream_url: str = Field(..., min_length=8, max_length=500)
    language: str = Field(default="en", pattern=r"^(en|hi|ta|pa)$")
    title: str = Field(default="Live Broadcast Clip", min_length=2, max_length=200)
    duration_sec: int = Field(default=25, ge=10, le=60)


class TestWebhookRequest(BaseModel):
    target_url: Optional[str] = Field(default=None, max_length=400)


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
    per_feed: int = Query(default=2, ge=1, le=10),
    source: str = Query(default="manual", pattern=r"^(cron|manual)$"),
):
    """Atomic full ingestion cycle across EN/HI/TA/PA with DB lock, minimal load & auto-pruning."""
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
    per_feed: int = Query(default=2, ge=1, le=10),
    source: str = Query(default="manual", pattern=r"^(cron|manual)$"),
):
    """Single language step powering the real-time live demo progress bar."""
    return run_single_language_step(
        language=language, per_feed=per_feed, yt_per_feed=1, trigger_source=source
    )


@app.post("/api/py/ingest/finalize")
def ingest_finalize(payload: FinalizeRunRequest):
    """Logs the completed manual step-by-step run, enforces retention cap, and releases DB lock."""
    try:
        run = record_manual_run_summary(
            fetched_count=payload.fetched_count,
            new_count=payload.new_count,
            updated_count=payload.updated_count,
            skipped_count=payload.skipped_count,
            alert_count=payload.alert_count,
            duration_ms=payload.duration_ms,
            trigger_source="manual",
            details=payload.details,
        )
        return {"recorded": True, "run": run}
    finally:
        release_ingestion_lock()


@app.get("/api/py/sources")
def list_sources():
    """Returns all 8 configured RSS/YouTube feeds plus live publisher domains saved in DB."""
    rows = fetch_all(
        "SELECT language, source, source_type, url FROM articles;",
        "SELECT language, source, source_type, url FROM articles;",
    )
    domain_counts = Counter(extract_domain(r.get("url") or "") for r in rows)
    source_counts = Counter(r.get("source") or "Unknown" for r in rows)
    lang_type_counts = Counter((r.get("language") or "en", r.get("source_type") or "NEWS_RSS") for r in rows)

    feeds = []
    for f in get_configured_sources():
        feeds.append(
            {
                **f,
                "saved_count": lang_type_counts.get((f["language"], f["source_type"]), 0),
            }
        )

    domains = [
        {"domain": dom, "count": cnt}
        for dom, cnt in domain_counts.most_common(20)
    ]
    publishers = [
        {"source": src, "count": cnt}
        for src, cnt in source_counts.most_common(20)
    ]
    return {
        "feeds": feeds,
        "domains": domains,
        "publishers": publishers,
        "total_saved": len(rows),
        "storage": get_storage_counts(),
    }


@app.get("/api/py/ingest/runs")
def list_ingestion_runs():
    rows = fetch_all(
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, languages, duration_ms, details_json, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 30;
        """,
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, languages, duration_ms, details_json, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 30;
        """,
    )
    runs = []
    for r in rows:
        item = dict(r)
        raw = item.pop("details_json", "[]") or "[]"
        try:
            parsed = json.loads(raw)
            item["details"] = parsed if isinstance(parsed, list) else []
        except Exception:
            item["details"] = []
        runs.append(item)
    return {"runs": runs, "lock": get_lock_status(), "storage": get_storage_counts()}


@app.post("/api/py/youtube/analyze")
def youtube_analyze(payload: AnalyzeYouTubeRequest):
    """Analyzes any public YouTube video URL (oEmbed + transcript-with-fallback + Gemini)."""
    try:
        return analyze_single_youtube_url(url=payload.url, language=payload.language)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/py/worker/stream")
def proxy_worker_stream(payload: WorkerStreamRequest):
    """
    Calls the free Hugging Face Spaces ffmpeg + TinyASR worker directly from Vercel
    so users never have to leave newsradar-beta.vercel.app for live stream transcription.
    """
    import httpx

    base = os.getenv(
        "HF_WORKER_URL",
        "https://streak7744-newsradar-worker.hf.space",
    ).rstrip("/")
    headers = {"Content-Type": "application/json"}
    hf_token = os.getenv("HF_TOKEN")
    if hf_token:
        headers["X-HF-Authorization"] = f"Bearer {hf_token}"

    try:
        with httpx.Client(timeout=120.0) as client:
            start_resp = client.post(
                f"{base}/gradio_api/call/v2/transcribe_stream",
                headers=headers,
                json={
                    "stream_url": payload.stream_url.strip(),
                    "language": payload.language,
                    "title": payload.title.strip(),
                    "duration_sec": payload.duration_sec,
                },
            )
            if start_resp.status_code >= 400:
                raise HTTPException(
                    status_code=502,
                    detail=f"Worker start failed ({start_resp.status_code}): {start_resp.text[:220]}",
                )
            event_id = (start_resp.json() or {}).get("event_id")
            if not event_id:
                raise HTTPException(status_code=502, detail="Worker did not return an event_id.")

            event_name = ""
            final_data = None
            with client.stream(
                "GET",
                f"{base}/gradio_api/call/transcribe_stream/{event_id}",
                headers=headers,
                timeout=120.0,
            ) as sse:
                for line in sse.iter_lines():
                    if not line:
                        continue
                    if line.startswith("event:"):
                        event_name = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        raw = line.split(":", 1)[1].strip()
                        if event_name == "error":
                            raise HTTPException(status_code=502, detail=f"TinyASR worker error: {raw[:240]}")
                        if event_name == "complete":
                            final_data = json.loads(raw)
                            break

        if not final_data or not isinstance(final_data, list):
            raise HTTPException(status_code=502, detail="Worker finished without returning transcript data.")

        transcript_text = str(final_data[0] or "")
        saved_meta = {}
        if len(final_data) > 1 and final_data[1]:
            try:
                saved_meta = json.loads(final_data[1]) if isinstance(final_data[1], str) else final_data[1]
            except Exception:
                saved_meta = {}

        if not saved_meta and ("error" in transcript_text.lower() or "no speech" in transcript_text.lower()):
            raise HTTPException(status_code=502, detail=transcript_text[:280])

        return {
            "status": "OK",
            "worker": base,
            "transcript": transcript_text[:2000],
            "saved": saved_meta,
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Worker connection error: {type(exc).__name__}: {str(exc)[:220]}",
        )


@app.post("/api/py/ingest/transcript")
def ingest_worker_transcript(payload: TranscriptIngestRequest):
    """
    Receives audio/live-stream transcripts from the Docker ffmpeg + TinyASR worker
    (Hugging Face Spaces / Azure Container Apps / local), enriches with Gemini,
    and saves into Neon Postgres/SQLite with trigger_source='worker'.
    """
    from ingestor import _smart_upsert_items, analyze_items_with_gemini, content_hash, normalize_title, url_hash

    init_db()
    clean_url = (payload.url or "").strip() or f"worker://tinyasr/{url_hash(payload.title + payload.transcript[:80])}"
    dedupe_key = f"{clean_url}#session={payload.session_id.strip()}" if payload.session_id and payload.session_id.strip() else clean_url
    transcript_capped = payload.transcript.strip()[:4000]
    item = {
        "url_hash": url_hash(dedupe_key),
        "content_hash": content_hash(payload.title, transcript_capped[:300]),
        "norm_title": normalize_title(payload.title),
        "source": payload.source[:120],
        "language": payload.language,
        "original_title": payload.title[:300],
        "description": transcript_capped[:400],
        "url": clean_url,
        "published_at": "",
        "source_type": "AUDIO_STREAM",
        "transcript_status": "FULL_TRANSCRIPT",
        "transcript_text": transcript_capped,
    }
    res = _smart_upsert_items([item], payload.language, trigger_source="worker")
    enriched = res["enriched_items"][0] if res.get("enriched_items") else analyze_items_with_gemini([item])[0]
    return {
        "status": "SAVED",
        "trigger_source": "worker",
        "source_type": "AUDIO_STREAM",
        "title": enriched["english_title"],
        "summary": enriched["summary"],
        "urgency": enriched["urgency"],
        "department": enriched["department"],
        "location": enriched.get("location", "India"),
        "transcript_chars": len(transcript_capped),
        "action": "NEW" if res["new_count"] else ("UPDATED" if res["updated_count"] else "UNCHANGED"),
    }


@app.get("/api/py/articles")
def list_articles(
    language: Optional[str] = Query(default=None),
    department: Optional[str] = Query(default=None),
    urgency: Optional[str] = Query(default=None),
    sentiment: Optional[str] = Query(default=None),
    source_type: Optional[str] = Query(default=None),
    trigger_source: Optional[str] = Query(default=None),
    location: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
):
    """
    Queries articles with native SQL filtering and PostgreSQL Full-Text Search
    (tsvector + GIN index + ts_rank) when running on Neon Postgres.
    Falls back to parameterized SQL LIKE search on SQLite locally.
    """
    where_pg = ["1=1"]
    where_sq = ["1=1"]
    params_pg = []
    params_sq = []

    if language:
        where_pg.append("LOWER(language) = LOWER(%s)")
        where_sq.append("LOWER(language) = LOWER(?)")
        params_pg.append(language)
        params_sq.append(language)
    if department:
        where_pg.append("LOWER(department) = LOWER(%s)")
        where_sq.append("LOWER(department) = LOWER(?)")
        params_pg.append(department)
        params_sq.append(department)
    if urgency:
        where_pg.append("UPPER(urgency) = UPPER(%s)")
        where_sq.append("UPPER(urgency) = UPPER(?)")
        params_pg.append(urgency)
        params_sq.append(urgency)
    if sentiment:
        where_pg.append("UPPER(sentiment) = UPPER(%s)")
        where_sq.append("UPPER(sentiment) = UPPER(?)")
        params_pg.append(sentiment)
        params_sq.append(sentiment)
    if source_type:
        where_pg.append("UPPER(source_type) = UPPER(%s)")
        where_sq.append("UPPER(source_type) = UPPER(?)")
        params_pg.append(source_type)
        params_sq.append(source_type)
    if trigger_source:
        where_pg.append("LOWER(trigger_source) = LOWER(%s)")
        where_sq.append("LOWER(trigger_source) = LOWER(?)")
        params_pg.append(trigger_source)
        params_sq.append(trigger_source)
    if location:
        where_pg.append("LOWER(location) = LOWER(%s)")
        where_sq.append("LOWER(location) = LOWER(?)")
        params_pg.append(location)
        params_sq.append(location)

    order_pg = "id DESC"
    search_mode = "sql_filter"
    if q and q.strip():
        needle = q.strip()
        fts_expr = (
            "to_tsvector('english', coalesce(english_title,'') || ' ' || coalesce(original_title,'') || ' ' || "
            "coalesce(summary,'') || ' ' || coalesce(transcript_text,'') || ' ' || "
            "coalesce(location,'') || ' ' || coalesce(entities,'') || ' ' || coalesce(department,''))"
        )
        where_pg.append(f"({fts_expr} @@ plainto_tsquery('english', %s) OR LOWER(original_title) LIKE LOWER(%s))")
        params_pg.extend([needle, f"%{needle}%"])
        order_pg = f"ts_rank({fts_expr}, plainto_tsquery('english', %s)) DESC, id DESC"
        params_pg.append(needle)

        like_val = f"%{needle}%"
        where_sq.append(
            "(LOWER(english_title) LIKE LOWER(?) OR LOWER(original_title) LIKE LOWER(?) OR "
            "LOWER(summary) LIKE LOWER(?) OR LOWER(transcript_text) LIKE LOWER(?) OR "
            "LOWER(location) LIKE LOWER(?) OR LOWER(entities) LIKE LOWER(?) OR "
            "LOWER(source) LIKE LOWER(?) OR LOWER(department) LIKE LOWER(?))"
        )
        params_sq.extend([like_val] * 8)
        search_mode = "postgres_fts" if get_db_mode() == "postgres" else "sqlite_like"

    sql_pg = f"SELECT * FROM articles WHERE {' AND '.join(where_pg)} ORDER BY {order_pg} LIMIT %s;"
    sql_sq = f"SELECT * FROM articles WHERE {' AND '.join(where_sq)} ORDER BY id DESC LIMIT ?;"
    rows = fetch_all(sql_pg, sql_sq, (*params_pg, limit) if get_db_mode() == "postgres" else (*params_sq, limit))
    return {"articles": rows, "total": len(rows), "search_mode": search_mode}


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


@app.post("/api/py/alerts/test-webhook")
def test_alert_webhook(payload: TestWebhookRequest):
    """Triggers a signed HMAC-SHA256 alert webhook (or simulated preview if URL unset)."""
    sample = fetch_all(
        "SELECT * FROM articles ORDER BY CASE WHEN urgency='CRITICAL' THEN 0 WHEN urgency='HIGH' THEN 1 ELSE 2 END, id DESC LIMIT 1;",
        "SELECT * FROM articles ORDER BY CASE WHEN urgency='CRITICAL' THEN 0 WHEN urgency='HIGH' THEN 1 ELSE 2 END, id DESC LIMIT 1;",
    )
    article = sample[0] if sample else {
        "id": 0,
        "english_title": "Test Alert: Severe flooding warning issued in Chennai",
        "language": "en",
        "source": "NewsRadar Simulator",
        "source_type": "NEWS_RSS",
        "urgency": "CRITICAL",
        "sentiment": "NEGATIVE",
        "department": "Infrastructure",
        "location": "Chennai",
        "alert_reason": "Manual webhook pipeline test",
        "url": "https://newsradar-beta.vercel.app",
    }
    return dispatch_alert_webhook(article, event_type="WEBHOOK_TEST", target_url=payload.target_url)


@app.get("/api/py/alerts/webhooks")
def list_webhook_logs():
    logs = fetch_all(
        "SELECT * FROM webhook_logs ORDER BY id DESC LIMIT 20;",
        "SELECT * FROM webhook_logs ORDER BY id DESC LIMIT 20;",
    )
    return {"webhooks": logs}


@app.get("/api/py/stats")
def get_stats():
    rows = fetch_all(
        "SELECT language, sentiment, urgency, department, alert_status, source_type, trigger_source, location, url, source, transcript_text, updated_at FROM articles;",
        "SELECT language, sentiment, urgency, department, alert_status, source_type, trigger_source, location, url, source, transcript_text, updated_at FROM articles;",
    )
    runs = fetch_all(
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, duration_ms, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 12;
        """,
        """
        SELECT id, status, trigger_source, fetched_count, new_count, updated_count,
               skipped_count, alert_count, duration_ms, created_at
        FROM ingestion_runs
        ORDER BY id DESC
        LIMIT 12;
        """,
    )
    by_lang = dict(Counter(r.get("language") or "en" for r in rows))
    by_sentiment = dict(Counter(r.get("sentiment") or "NEUTRAL" for r in rows))
    by_urgency = dict(Counter(r.get("urgency") or "LOW" for r in rows))
    by_department = dict(Counter(r.get("department") or "Governance" for r in rows))
    by_source_type = dict(Counter(r.get("source_type") or "NEWS_RSS" for r in rows))
    by_trigger = dict(Counter((r.get("trigger_source") or "cron").lower() for r in rows))
    by_location = dict(Counter(r.get("location") or "India" for r in rows))
    by_domain = dict(Counter(extract_domain(r.get("url") or "") for r in rows).most_common(8))
    worker_rows = [r for r in rows if (r.get("trigger_source") or "").lower() == "worker"]
    worker_rows_sorted = sorted(worker_rows, key=lambda r: str(r.get("updated_at") or ""), reverse=True)
    worker_stats = {
        "total_sessions": len(worker_rows),
        "total_chars": sum(len(r.get("transcript_text") or "") for r in worker_rows),
        "by_language": dict(Counter(r.get("language") or "en" for r in worker_rows)),
        "last_session_at": worker_rows_sorted[0].get("updated_at") if worker_rows_sorted else None,
        "last_source": worker_rows_sorted[0].get("source") if worker_rows_sorted else None,
    }
    total_fetched = sum(int(r.get("fetched_count") or 0) for r in runs)
    total_skipped = sum(int(r.get("skipped_count") or 0) for r in runs)
    duplicate_rate_pct = round((total_skipped / total_fetched) * 100) if total_fetched > 0 else 0
    open_alerts = sum(
        1
        for r in rows
        if r.get("urgency") in ("HIGH", "CRITICAL") and (r.get("alert_status") or "OPEN") == "OPEN"
    )
    return {
        "total_articles": len(rows),
        "open_alerts": open_alerts,
        "duplicate_rate_pct": duplicate_rate_pct,
        "by_language": by_lang,
        "by_sentiment": by_sentiment,
        "by_urgency": by_urgency,
        "by_department": by_department,
        "by_source_type": by_source_type,
        "by_trigger": by_trigger,
        "by_location": by_location,
        "by_domain": by_domain,
        "worker_stats": worker_stats,
        "storage": get_storage_counts(),
        "recent_runs": list(reversed(runs)),
        "last_run": runs[0] if runs else None,
        "lock": get_lock_status(),
        "db_mode": get_db_mode(),
    }
