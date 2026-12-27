"""
Live multilingual RSS news scraper, Smart Upsert deduplication & Gemini enrichment engine.
Supports both full atomic cron cycles (`run_ingestion_cycle`) and per-language real-time
progress steps (`run_single_language_step`) for live interactive demos.
"""

import hashlib
import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

try:
    import httpx
except Exception:
    httpx = None  # type: ignore[assignment]

try:
    from google import genai
except Exception:
    genai = None  # type: ignore[assignment]

RSS_FEEDS: List[Dict[str, str]] = [
    {
        "language": "en",
        "label": "English",
        "url": f"https://news.google.com/rss/search?q={quote_plus('India government infrastructure OR health OR transport')}&hl=en-IN&gl=IN&ceid=IN:en",
    },
    {
        "language": "hi",
        "label": "Hindi",
        "url": f"https://news.google.com/rss/search?q={quote_plus('भारत सरकार नीति स्वास्थ्य सड़क')}&hl=hi&gl=IN&ceid=IN:hi",
    },
    {
        "language": "ta",
        "label": "Tamil",
        "url": f"https://news.google.com/rss/search?q={quote_plus('தமிழ்நாடு அரசு செய்திகள்')}&hl=ta&gl=IN&ceid=IN:ta",
    },
    {
        "language": "pa",
        "label": "Punjabi",
        "url": f"https://news.google.com/rss/search?q={quote_plus('ਪੰਜਾਬ ਸਰਕਾਰ ਖ਼ਬਰਾਂ')}&hl=pa&gl=IN&ceid=IN:pa",
    },
]

FEEDS_BY_LANG = {f["language"]: f for f in RSS_FEEDS}

URGENT_KEYWORDS = [
    "emergency", "flood", "cyclone", "fire", "accident", "crash", "protest",
    "strike", "outbreak", "death", "killed", "collapse", "warning", "alert",
    "outage", "shortage", "contamination", "earthquake", "riot", "crisis",
]

DEPT_KEYWORDS = {
    "Health": ["health", "hospital", "doctor", "vaccine", "disease", "medical", "dengue", "covid", "clinic"],
    "Transport": ["metro", "bus", "train", "railway", "highway", "traffic", "airport", "road", "bridge"],
    "Law & Order": ["police", "crime", "court", "arrest", "security", "protest", "safety", "law"],
    "Infrastructure": ["water", "power", "electricity", "drainage", "flood", "housing", "smart city", "dam"],
    "Education": ["school", "college", "university", "exam", "student", "teacher", "education"],
    "Finance": ["budget", "tax", "gst", "rupee", "bank", "inflation", "economy", "subsidy", "fund"],
}


def url_hash(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:32]


def content_hash(title: str, description: str) -> str:
    raw = f"{(title or '').strip().lower()}|{(description or '').strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def normalize_title(title: str) -> str:
    t = re.sub(r"\s*[-–|]\s*[^-–|]+$", "", (title or "").strip().lower())
    return re.sub(r"[^\w\s]+", "", t).strip()


def _clean_text(raw: str) -> str:
    txt = html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def fetch_rss_for_language(language: str, per_feed: int = 4) -> List[Dict[str, str]]:
    """Fetches latest public RSS articles for a single language feed."""
    feed = FEEDS_BY_LANG.get(language)
    if not feed:
        return []

    items: List[Dict[str, str]] = []
    headers = {"User-Agent": "NewsRadar/1.0 (+https://newsradar-beta.vercel.app)"}
    try:
        if httpx is not None:
            with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                resp = client.get(feed["url"], headers=headers)
                if resp.status_code != 200:
                    return []
                xml_bytes = resp.content
        else:
            import urllib.request
            req = urllib.request.Request(feed["url"], headers=headers)
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                xml_bytes = resp.read()

        root = ET.fromstring(xml_bytes)
        for el in root.findall(".//item")[:per_feed]:
            title = _clean_text(el.findtext("title") or "")
            link = (el.findtext("link") or "").strip()
            pub = _clean_text(el.findtext("pubDate") or "")
            desc = _clean_text(el.findtext("description") or "")
            source_el = el.find("source")
            source = _clean_text(source_el.text if source_el is not None else "Google News")
            if not title or not link:
                continue
            items.append(
                {
                    "url_hash": url_hash(link),
                    "content_hash": content_hash(title, desc),
                    "norm_title": normalize_title(title),
                    "source": source[:120],
                    "language": language,
                    "original_title": title[:300],
                    "description": desc[:400],
                    "url": link,
                    "published_at": pub[:80],
                }
            )
    except Exception:
        return []

    return items


def _heuristic_enrich(item: Dict[str, str]) -> Dict[str, str]:
    combined = f"{item['original_title']} {item.get('description', '')}".lower()
    department = "Governance"
    for dept, words in DEPT_KEYWORDS.items():
        if any(w in combined for w in words):
            department = dept
            break
    matched_urgent = [w for w in URGENT_KEYWORDS if w in combined]
    if matched_urgent:
        urgency = "CRITICAL" if len(matched_urgent) >= 2 else "HIGH"
        sentiment = "NEGATIVE"
        alert_reason = f"Detected urgent keywords: {', '.join(matched_urgent[:3])}"
    else:
        urgency = "LOW"
        sentiment = "NEUTRAL"
        alert_reason = ""
    return {
        "english_title": item["original_title"],
        "summary": item.get("description") or item["original_title"],
        "sentiment": sentiment,
        "urgency": urgency,
        "department": department,
        "alert_reason": alert_reason,
    }


def analyze_items_with_gemini(items: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    if not items:
        return []
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or genai is None:
        return [{**item, **_heuristic_enrich(item)} for item in items]

    compact = [
        {
            "idx": i,
            "lang": it["language"],
            "source": it["source"],
            "title": it["original_title"],
            "snippet": it.get("description", "")[:200],
        }
        for i, it in enumerate(items)
    ]

    prompt = f"""You are a multilingual media monitoring analyst.
Analyze each news item (en=English, hi=Hindi, ta=Tamil, pa=Punjabi).
Translate non-English titles into clear English, write a 1-sentence English summary, and classify sentiment, urgency, and department.

Items:
{json.dumps(compact, ensure_ascii=False)}

Return ONLY a valid JSON array (no markdown fences):
[
  {{
    "idx": 0,
    "english_title": "Clear English headline",
    "summary": "One concise English summary sentence.",
    "sentiment": "POSITIVE" | "NEUTRAL" | "NEGATIVE",
    "urgency": "LOW" | "MEDIUM" | "HIGH" | "CRITICAL",
    "department": "Health" | "Transport" | "Law & Order" | "Infrastructure" | "Education" | "Finance" | "Governance",
    "alert_reason": "Short reason if urgency is HIGH or CRITICAL, else empty string"
  }}
]"""

    try:
        client = genai.Client(api_key=api_key)
        for model_name in ("gemini-2.5-flash-lite", "gemini-2.5-flash"):
            try:
                resp = client.models.generate_content(model=model_name, contents=prompt)
                raw = re.sub(r"^```json\s*|\s*```$", "", (resp.text or "").strip(), flags=re.IGNORECASE)
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    by_idx = {int(p.get("idx", -1)): p for p in parsed if isinstance(p, dict)}
                    out = []
                    for i, item in enumerate(items):
                        p = by_idx.get(i)
                        if p:
                            out.append(
                                {
                                    **item,
                                    "english_title": str(p.get("english_title") or item["original_title"])[:300],
                                    "summary": str(p.get("summary") or item["original_title"])[:500],
                                    "sentiment": str(p.get("sentiment") or "NEUTRAL").upper(),
                                    "urgency": str(p.get("urgency") or "LOW").upper(),
                                    "department": str(p.get("department") or "Governance"),
                                    "alert_reason": str(p.get("alert_reason") or "")[:250],
                                }
                            )
                        else:
                            out.append({**item, **_heuristic_enrich(item)})
                    return out
            except Exception:
                continue
    except Exception:
        pass

    return [{**item, **_heuristic_enrich(item)} for item in items]


def _smart_upsert_items(items: List[Dict[str, str]], language: str) -> Dict[str, Any]:
    """
    Deduplicates and smart-upserts items:
    - Same URL + same content_hash -> skip (saves Gemini quota)
    - Same URL + changed content_hash -> update existing row in place (keeps latest!)
    - Exact same normalized title in same language -> skip syndicated copy
    """
    from db import execute_write, fetch_all

    existing_rows = fetch_all(
        "SELECT url_hash, content_hash, original_title FROM articles WHERE language = %s;",
        "SELECT url_hash, content_hash, original_title FROM articles WHERE language = ?;",
        (language,),
    )
    existing_by_url = {r["url_hash"]: (r.get("content_hash") or "") for r in existing_rows}
    existing_titles = {normalize_title(r.get("original_title") or "") for r in existing_rows}

    to_insert: List[Dict[str, str]] = []
    to_update: List[Dict[str, str]] = []
    skipped_count = 0

    seen_batch_titles = set()
    for it in items:
        uh = it["url_hash"]
        ch = it["content_hash"]
        nt = it["norm_title"]

        if uh in existing_by_url:
            if existing_by_url[uh] == ch:
                skipped_count += 1
            else:
                to_update.append(it)
            continue

        if (nt and nt in existing_titles) or (nt and nt in seen_batch_titles):
            skipped_count += 1
            continue

        seen_batch_titles.add(nt)
        to_insert.append(it)

    to_analyze = to_insert + to_update
    enriched = analyze_items_with_gemini(to_analyze)
    enriched_insert = enriched[: len(to_insert)]
    enriched_update = enriched[len(to_insert) :]

    alert_count = 0
    for art in enriched_insert:
        if art["urgency"] in ("HIGH", "CRITICAL"):
            alert_count += 1
        execute_write(
            """
            INSERT INTO articles (
                url_hash, content_hash, source, language, original_title, english_title,
                summary, url, sentiment, urgency, department, alert_reason, alert_status, published_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'OPEN', %s)
            ON CONFLICT (url_hash) DO UPDATE SET
                content_hash = EXCLUDED.content_hash,
                original_title = EXCLUDED.original_title,
                english_title = EXCLUDED.english_title,
                summary = EXCLUDED.summary,
                sentiment = EXCLUDED.sentiment,
                urgency = EXCLUDED.urgency,
                department = EXCLUDED.department,
                alert_reason = EXCLUDED.alert_reason,
                updated_at = NOW();
            """,
            """
            INSERT OR REPLACE INTO articles (
                url_hash, content_hash, source, language, original_title, english_title,
                summary, url, sentiment, urgency, department, alert_reason, alert_status, published_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, datetime('now'));
            """,
            (
                art["url_hash"], art["content_hash"], art["source"], art["language"],
                art["original_title"], art["english_title"], art["summary"], art["url"],
                art["sentiment"], art["urgency"], art["department"], art["alert_reason"], art["published_at"],
            ),
        )

    for art in enriched_update:
        if art["urgency"] in ("HIGH", "CRITICAL"):
            alert_count += 1
        execute_write(
            """
            UPDATE articles
            SET content_hash = %s,
                original_title = %s,
                english_title = %s,
                summary = %s,
                sentiment = %s,
                urgency = %s,
                department = %s,
                alert_reason = %s,
                published_at = %s,
                updated_at = NOW()
            WHERE url_hash = %s;
            """,
            """
            UPDATE articles
            SET content_hash = ?,
                original_title = ?,
                english_title = ?,
                summary = ?,
                sentiment = ?,
                urgency = ?,
                department = ?,
                alert_reason = ?,
                published_at = ?,
                updated_at = datetime('now')
            WHERE url_hash = ?;
            """,
            (
                art["content_hash"], art["original_title"], art["english_title"], art["summary"],
                art["sentiment"], art["urgency"], art["department"], art["alert_reason"],
                art["published_at"], art["url_hash"],
            ),
        )

    previews = [
        {
            "title": a["english_title"],
            "source": a["source"],
            "urgency": a["urgency"],
            "action": "NEW",
        }
        for a in enriched_insert[:3]
    ] + [
        {
            "title": a["english_title"],
            "source": a["source"],
            "urgency": a["urgency"],
            "action": "UPDATED",
        }
        for a in enriched_update[:2]
    ]

    return {
        "language": language,
        "fetched_count": len(items),
        "new_count": len(enriched_insert),
        "updated_count": len(enriched_update),
        "skipped_count": skipped_count,
        "alert_count": alert_count,
        "previews": previews,
    }


def run_single_language_step(language: str, per_feed: int = 4) -> Dict[str, Any]:
    """Fetches & smart-upserts ONE language feed (powers live UI progress bar)."""
    from db import init_db

    init_db()
    start = time.perf_counter()
    items = fetch_rss_for_language(language, per_feed=per_feed)
    res = _smart_upsert_items(items, language)
    res["duration_ms"] = int((time.perf_counter() - start) * 1000)
    return res


def run_ingestion_cycle(per_feed: int = 4, trigger_source: str = "manual") -> Dict[str, Any]:
    """Full atomic cycle across EN/HI/TA/PA with DB lock so cron & manual fetch never clash."""
    from db import (
        acquire_ingestion_lock,
        execute_write,
        get_db_mode,
        init_db,
        release_ingestion_lock,
    )

    init_db()
    if not acquire_ingestion_lock(trigger_source):
        return {
            "status": "LOCKED",
            "message": "Another ingestion run is currently in progress. Please wait a few seconds.",
            "db_mode": get_db_mode(),
        }

    start = time.perf_counter()
    totals = {
        "fetched_count": 0,
        "new_count": 0,
        "updated_count": 0,
        "skipped_count": 0,
        "alert_count": 0,
    }
    try:
        for feed in RSS_FEEDS:
            step = run_single_language_step(feed["language"], per_feed=per_feed)
            for k in totals:
                totals[k] += int(step.get(k, 0))

        duration_ms = int((time.perf_counter() - start) * 1000)
        execute_write(
            """
            INSERT INTO ingestion_runs
                (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message)
            VALUES ('COMPLETED', %s, %s, %s, %s, %s, %s, 'en,hi,ta,pa', %s, '');
            """,
            """
            INSERT INTO ingestion_runs
                (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message)
            VALUES ('COMPLETED', ?, ?, ?, ?, ?, ?, 'en,hi,ta,pa', ?, '');
            """,
            (
                trigger_source, totals["fetched_count"], totals["new_count"],
                totals["updated_count"], totals["skipped_count"], totals["alert_count"], duration_ms,
            ),
        )
        return {
            "status": "COMPLETED",
            "trigger_source": trigger_source,
            "db_mode": get_db_mode(),
            **totals,
            "duration_ms": duration_ms,
            "gemini_used": bool(os.getenv("GEMINI_API_KEY")),
        }
    finally:
        release_ingestion_lock()


def record_manual_run_summary(
    fetched_count: int,
    new_count: int,
    updated_count: int,
    skipped_count: int,
    alert_count: int,
    duration_ms: int,
    trigger_source: str = "manual",
) -> Optional[Dict[str, Any]]:
    from db import execute_write

    return execute_write(
        """
        INSERT INTO ingestion_runs
            (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message)
        VALUES ('COMPLETED', %s, %s, %s, %s, %s, %s, 'en,hi,ta,pa', %s, '')
        RETURNING id, status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, duration_ms, created_at;
        """,
        """
        INSERT INTO ingestion_runs
            (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message)
        VALUES ('COMPLETED', ?, ?, ?, ?, ?, ?, 'en,hi,ta,pa', ?, '');
        """,
        (trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, duration_ms),
    )
