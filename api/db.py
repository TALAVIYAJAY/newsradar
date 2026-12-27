"""
Auto-switching database layer for NewsRadar.
- Local (no DATABASE_URL): uses SQLite (`newsradar.db`) automatically.
- Live on Vercel (DATABASE_URL set by Neon integration): uses Neon Postgres automatically.
"""

import os
import sqlite3
from typing import Any, Dict, List, Optional, Sequence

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


def init_db() -> None:
    """Creates core tables idempotently in either SQLite (local) or Neon Postgres (live)."""
    mode = get_db_mode()
    if mode == "postgres":
        url = get_database_url()
        with psycopg.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS articles (
                        id SERIAL PRIMARY KEY,
                        url_hash TEXT NOT NULL UNIQUE,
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
                        published_at TEXT NOT NULL DEFAULT '',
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
                    published_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            conn.commit()


def fetch_all(sql_pg: str, sql_sqlite: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    if get_db_mode() == "postgres":
        with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                cur.execute(sql_pg, params)
                return list(cur.fetchall())
    with sqlite3.connect(get_sqlite_path()) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(sql_sqlite, params).fetchall()
        return [dict(r) for r in rows]
