"""
Auto-switching database layer for NewsRadar.
- Local (no DATABASE_URL): uses SQLite (`newsradar.db`) automatically.
- Live on Vercel (DATABASE_URL injected by Neon): uses Neon Postgres automatically.

Includes:
- Smart upsert fields (`content_hash`, `updated_at`) for duplicate-free fresh news.
- `ingestion_lock` table (90s auto-expiry) so 6-hr Cron and manual Fetch Live Now never clash.
"""

import os
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence

LOCK_TTL_SECONDS = 90.0
MAX_ARTICLES = 200
MAX_ARTICLE_AGE_DAYS = 14
MAX_RUNS = 30
MAX_WEBHOOK_LOGS = 30

try:
    import psycopg
    from psycopg.rows import dict_row
except Exception:
    psycopg = None  # type: ignore[assignment]
    dict_row = None  # type: ignore[assignment]


def get_database_url() -> Optional[str]:
    return (
        os.getenv("DATABASE_URL")
        or os.getenv("POSTGRES_URL")
        or os.getenv("STORAGE_DATABASE_URL")
        or os.getenv("STORAGE_POSTGRES_URL")
    )


def get_db_mode() -> str:
    return "postgres" if get_database_url() else "sqlite"


def get_sqlite_path() -> str:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "newsradar.db")


_initialized_mode: Optional[str] = None


def init_db() -> None:
    """Creates/migrates all tables idempotently in SQLite (local) or Neon Postgres (live)."""
    global _initialized_mode
    mode = get_db_mode()
    if _initialized_mode == mode:
        return

    if mode == "postgres":
        with psycopg.connect(get_database_url()) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS articles (
                        id SERIAL PRIMARY KEY,
                        url_hash TEXT NOT NULL UNIQUE,
                        content_hash TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL,
                        language TEXT NOT NULL DEFAULT 'en',
                        original_title TEXT NOT NULL,
                        english_title TEXT NOT NULL DEFAULT '',
                        summary TEXT NOT NULL DEFAULT '',
                        url TEXT NOT NULL,
                        sentiment TEXT NOT NULL DEFAULT 'NEUTRAL',
                        urgency TEXT NOT NULL DEFAULT 'LOW',
                        department TEXT NOT NULL DEFAULT 'General',
                        alert_reason TEXT NOT NULL DEFAULT '',
                        alert_status TEXT NOT NULL DEFAULT 'OPEN',
                        source_type TEXT NOT NULL DEFAULT 'NEWS_RSS',
                        trigger_source TEXT NOT NULL DEFAULT 'cron',
                        transcript_status TEXT NOT NULL DEFAULT 'NONE',
                        transcript_text TEXT NOT NULL DEFAULT '',
                        location TEXT NOT NULL DEFAULT 'India',
                        entities TEXT NOT NULL DEFAULT '',
                        published_at TEXT NOT NULL DEFAULT '',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )
                for sql in (
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS alert_status TEXT NOT NULL DEFAULT 'OPEN';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS content_hash TEXT NOT NULL DEFAULT '';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW();",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'NEWS_RSS';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS trigger_source TEXT NOT NULL DEFAULT 'cron';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS transcript_status TEXT NOT NULL DEFAULT 'NONE';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS transcript_text TEXT NOT NULL DEFAULT '';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS location TEXT NOT NULL DEFAULT 'India';",
                    "ALTER TABLE articles ADD COLUMN IF NOT EXISTS entities TEXT NOT NULL DEFAULT '';",
                ):
                    cur.execute(sql)

                # PostgreSQL Full-Text Search GIN index across headlines, summaries & transcripts
                cur.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_articles_fts
                    ON articles
                    USING GIN (
                        to_tsvector('english',
                            coalesce(english_title, '') || ' ' ||
                            coalesce(original_title, '') || ' ' ||
                            coalesce(summary, '') || ' ' ||
                            coalesce(transcript_text, '') || ' ' ||
                            coalesce(location, '') || ' ' ||
                            coalesce(entities, '') || ' ' ||
                            coalesce(department, '')
                        )
                    );
                    """
                )

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ingestion_runs (
                        id SERIAL PRIMARY KEY,
                        status TEXT NOT NULL,
                        trigger_source TEXT NOT NULL DEFAULT 'manual',
                        fetched_count INTEGER NOT NULL DEFAULT 0,
                        new_count INTEGER NOT NULL DEFAULT 0,
                        updated_count INTEGER NOT NULL DEFAULT 0,
                        skipped_count INTEGER NOT NULL DEFAULT 0,
                        alert_count INTEGER NOT NULL DEFAULT 0,
                        languages TEXT NOT NULL DEFAULT 'en,hi,ta,pa',
                        duration_ms INTEGER NOT NULL DEFAULT 0,
                        error_message TEXT NOT NULL DEFAULT '',
                        details_json TEXT NOT NULL DEFAULT '[]',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )
                for sql in (
                    "ALTER TABLE ingestion_runs ADD COLUMN IF NOT EXISTS trigger_source TEXT NOT NULL DEFAULT 'manual';",
                    "ALTER TABLE ingestion_runs ADD COLUMN IF NOT EXISTS updated_count INTEGER NOT NULL DEFAULT 0;",
                    "ALTER TABLE ingestion_runs ADD COLUMN IF NOT EXISTS skipped_count INTEGER NOT NULL DEFAULT 0;",
                    "ALTER TABLE ingestion_runs ADD COLUMN IF NOT EXISTS details_json TEXT NOT NULL DEFAULT '[]';",
                ):
                    cur.execute(sql)

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS ingestion_lock (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        locked_by TEXT NOT NULL DEFAULT '',
                        locked_at_epoch DOUBLE PRECISION NOT NULL DEFAULT 0
                    );
                    """
                )
                cur.execute(
                    "INSERT INTO ingestion_lock (id, locked_by, locked_at_epoch) VALUES (1, '', 0) ON CONFLICT (id) DO NOTHING;"
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS webhook_logs (
                        id SERIAL PRIMARY KEY,
                        event_type TEXT NOT NULL,
                        article_title TEXT NOT NULL,
                        urgency TEXT NOT NULL DEFAULT 'HIGH',
                        target_url TEXT NOT NULL DEFAULT '',
                        signature TEXT NOT NULL DEFAULT '',
                        delivery_status TEXT NOT NULL DEFAULT 'SIMULATED',
                        http_status INTEGER NOT NULL DEFAULT 0,
                        response_note TEXT NOT NULL DEFAULT '',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    """
                )
            conn.commit()
    else:
        with sqlite3.connect(get_sqlite_path()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS articles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url_hash TEXT NOT NULL UNIQUE,
                    content_hash TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    original_title TEXT NOT NULL,
                    english_title TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL,
                    sentiment TEXT NOT NULL DEFAULT 'NEUTRAL',
                    urgency TEXT NOT NULL DEFAULT 'LOW',
                    department TEXT NOT NULL DEFAULT 'General',
                    alert_reason TEXT NOT NULL DEFAULT '',
                    alert_status TEXT NOT NULL DEFAULT 'OPEN',
                    source_type TEXT NOT NULL DEFAULT 'NEWS_RSS',
                    trigger_source TEXT NOT NULL DEFAULT 'cron',
                    transcript_status TEXT NOT NULL DEFAULT 'NONE',
                    transcript_text TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT 'India',
                    entities TEXT NOT NULL DEFAULT '',
                    published_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            for col_sql in (
                "ALTER TABLE articles ADD COLUMN alert_status TEXT NOT NULL DEFAULT 'OPEN';",
                "ALTER TABLE articles ADD COLUMN content_hash TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE articles ADD COLUMN updated_at TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE articles ADD COLUMN source_type TEXT NOT NULL DEFAULT 'NEWS_RSS';",
                "ALTER TABLE articles ADD COLUMN trigger_source TEXT NOT NULL DEFAULT 'cron';",
                "ALTER TABLE articles ADD COLUMN transcript_status TEXT NOT NULL DEFAULT 'NONE';",
                "ALTER TABLE articles ADD COLUMN transcript_text TEXT NOT NULL DEFAULT '';",
                "ALTER TABLE articles ADD COLUMN location TEXT NOT NULL DEFAULT 'India';",
                "ALTER TABLE articles ADD COLUMN entities TEXT NOT NULL DEFAULT '';",
            ):
                try:
                    conn.execute(col_sql)
                except sqlite3.OperationalError:
                    pass

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingestion_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    status TEXT NOT NULL,
                    trigger_source TEXT NOT NULL DEFAULT 'manual',
                    fetched_count INTEGER NOT NULL DEFAULT 0,
                    new_count INTEGER NOT NULL DEFAULT 0,
                    updated_count INTEGER NOT NULL DEFAULT 0,
                    skipped_count INTEGER NOT NULL DEFAULT 0,
                    alert_count INTEGER NOT NULL DEFAULT 0,
                    languages TEXT NOT NULL DEFAULT 'en,hi,ta,pa',
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            for col_sql in (
                "ALTER TABLE ingestion_runs ADD COLUMN trigger_source TEXT NOT NULL DEFAULT 'manual';",
                "ALTER TABLE ingestion_runs ADD COLUMN updated_count INTEGER NOT NULL DEFAULT 0;",
                "ALTER TABLE ingestion_runs ADD COLUMN skipped_count INTEGER NOT NULL DEFAULT 0;",
                "ALTER TABLE ingestion_runs ADD COLUMN details_json TEXT NOT NULL DEFAULT '[]';",
            ):
                try:
                    conn.execute(col_sql)
                except sqlite3.OperationalError:
                    pass

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ingestion_lock (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    locked_by TEXT NOT NULL DEFAULT '',
                    locked_at_epoch REAL NOT NULL DEFAULT 0
                );
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO ingestion_lock (id, locked_by, locked_at_epoch) VALUES (1, '', 0);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS webhook_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    article_title TEXT NOT NULL,
                    urgency TEXT NOT NULL DEFAULT 'HIGH',
                    target_url TEXT NOT NULL DEFAULT '',
                    signature TEXT NOT NULL DEFAULT '',
                    delivery_status TEXT NOT NULL DEFAULT 'SIMULATED',
                    http_status INTEGER NOT NULL DEFAULT 0,
                    response_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            conn.commit()

    _initialized_mode = mode


def fetch_all(
    sql_pg: str, sql_sqlite: str, params: Sequence[Any] = ()
) -> List[Dict[str, Any]]:
    init_db()
    if get_db_mode() == "postgres":
        with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(sql_pg, params)
                return [dict(r) for r in cur.fetchall()]
    with sqlite3.connect(get_sqlite_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql_sqlite, params).fetchall()
        return [dict(r) for r in rows]


def execute_write(
    sql_pg: str, sql_sqlite: str, params: Sequence[Any] = ()
) -> Optional[Dict[str, Any]]:
    init_db()
    if get_db_mode() == "postgres":
        with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(sql_pg, params)
                row = cur.fetchone() if cur.description is not None else None
                rowcount = cur.rowcount
            conn.commit()
            return dict(row) if row else {"rowcount": rowcount}
    with sqlite3.connect(get_sqlite_path()) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.execute(sql_sqlite, params)
        conn.commit()
        return {"rowcount": cur.rowcount, "lastrowid": cur.lastrowid}


def acquire_ingestion_lock(owner: str) -> bool:
    """Atomically acquires the single ingestion lock if free or expired (>90s)."""
    init_db()
    now = time.time()
    cutoff = now - LOCK_TTL_SECONDS

    if get_db_mode() == "postgres":
        with psycopg.connect(get_database_url()) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE ingestion_lock
                    SET locked_by = %s, locked_at_epoch = %s
                    WHERE id = 1 AND (locked_by = '' OR locked_at_epoch < %s);
                    """,
                    (owner, now, cutoff),
                )
                acquired = cur.rowcount > 0
            conn.commit()
        return acquired

    with sqlite3.connect(get_sqlite_path()) as conn:
        cur = conn.execute(
            """
            UPDATE ingestion_lock
            SET locked_by = ?, locked_at_epoch = ?
            WHERE id = 1 AND (locked_by = '' OR locked_at_epoch < ?);
            """,
            (owner, now, cutoff),
        )
        conn.commit()
        return cur.rowcount > 0


def release_ingestion_lock() -> None:
    init_db()
    execute_write(
        "UPDATE ingestion_lock SET locked_by = '', locked_at_epoch = 0 WHERE id = 1;",
        "UPDATE ingestion_lock SET locked_by = '', locked_at_epoch = 0 WHERE id = 1;",
    )


def get_lock_status() -> Dict[str, Any]:
    init_db()
    rows = fetch_all(
        "SELECT locked_by, locked_at_epoch FROM ingestion_lock WHERE id = 1;",
        "SELECT locked_by, locked_at_epoch FROM ingestion_lock WHERE id = 1;",
    )
    if not rows:
        return {"active": False, "locked_by": ""}
    locked_by = rows[0].get("locked_by") or ""
    locked_at = float(rows[0].get("locked_at_epoch") or 0)
    active = bool(locked_by) and (time.time() - locked_at) < LOCK_TTL_SECONDS
    return {"active": active, "locked_by": locked_by if active else ""}


def get_storage_counts() -> Dict[str, Any]:
    """Returns live row counts vs retention caps for the DB storage meter."""
    init_db()
    a_row = fetch_all("SELECT COUNT(*) AS c FROM articles;", "SELECT COUNT(*) AS c FROM articles;")
    r_row = fetch_all("SELECT COUNT(*) AS c FROM ingestion_runs;", "SELECT COUNT(*) AS c FROM ingestion_runs;")
    w_row = fetch_all("SELECT COUNT(*) AS c FROM webhook_logs;", "SELECT COUNT(*) AS c FROM webhook_logs;")
    return {
        "articles": int(a_row[0]["c"]) if a_row else 0,
        "articles_cap": MAX_ARTICLES,
        "max_age_days": MAX_ARTICLE_AGE_DAYS,
        "runs": int(r_row[0]["c"]) if r_row else 0,
        "runs_cap": MAX_RUNS,
        "webhooks": int(w_row[0]["c"]) if w_row else 0,
        "webhooks_cap": MAX_WEBHOOK_LOGS,
    }


def prune_old_records() -> Dict[str, int]:
    """
    Enforces minimal DB storage automatically after every cron/manual run:
    - Deletes articles older than MAX_ARTICLE_AGE_DAYS (14d)
    - Caps articles to MAX_ARTICLES (200 latest)
    - Caps ingestion_runs to MAX_RUNS (30 latest)
    - Caps webhook_logs to MAX_WEBHOOK_LOGS (30 latest)
    """
    init_db()
    pruned = {"articles": 0, "runs": 0, "webhooks": 0}

    if get_db_mode() == "postgres":
        with psycopg.connect(get_database_url()) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM articles WHERE created_at < NOW() - INTERVAL '{MAX_ARTICLE_AGE_DAYS} days';"
                )
                pruned["articles"] += max(0, cur.rowcount or 0)
                cur.execute(
                    """
                    DELETE FROM articles
                    WHERE id NOT IN (
                        SELECT id FROM articles ORDER BY id DESC LIMIT %s
                    );
                    """,
                    (MAX_ARTICLES,),
                )
                pruned["articles"] += max(0, cur.rowcount or 0)
                cur.execute(
                    """
                    DELETE FROM ingestion_runs
                    WHERE id NOT IN (
                        SELECT id FROM ingestion_runs ORDER BY id DESC LIMIT %s
                    );
                    """,
                    (MAX_RUNS,),
                )
                pruned["runs"] += max(0, cur.rowcount or 0)
                cur.execute(
                    """
                    DELETE FROM webhook_logs
                    WHERE id NOT IN (
                        SELECT id FROM webhook_logs ORDER BY id DESC LIMIT %s
                    );
                    """,
                    (MAX_WEBHOOK_LOGS,),
                )
                pruned["webhooks"] += max(0, cur.rowcount or 0)
            conn.commit()
        return pruned

    with sqlite3.connect(get_sqlite_path()) as conn:
        cur = conn.execute(
            f"DELETE FROM articles WHERE created_at < datetime('now', '-{MAX_ARTICLE_AGE_DAYS} days');"
        )
        pruned["articles"] += max(0, cur.rowcount or 0)
        cur = conn.execute(
            "DELETE FROM articles WHERE id NOT IN (SELECT id FROM articles ORDER BY id DESC LIMIT ?);",
            (MAX_ARTICLES,),
        )
        pruned["articles"] += max(0, cur.rowcount or 0)
        cur = conn.execute(
            "DELETE FROM ingestion_runs WHERE id NOT IN (SELECT id FROM ingestion_runs ORDER BY id DESC LIMIT ?);",
            (MAX_RUNS,),
        )
        pruned["runs"] += max(0, cur.rowcount or 0)
        cur = conn.execute(
            "DELETE FROM webhook_logs WHERE id NOT IN (SELECT id FROM webhook_logs ORDER BY id DESC LIMIT ?);",
            (MAX_WEBHOOK_LOGS,),
        )
        pruned["webhooks"] += max(0, cur.rowcount or 0)
        conn.commit()
    return pruned
