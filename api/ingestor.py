"""
Live multilingual RSS news scraper & Gemini enrichment engine for NewsRadar.
Monitors English (en), Hindi (hi), Tamil (ta), and Punjabi (pa) public news feeds,
translates/summarizes via Gemini, and classifies sentiment, urgency & department.
"""

import hashlib
import html
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Dict, List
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


def _clean_text(raw: str) -> str:
    txt = html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def fetch_rss_items(per_feed: int = 4) -> List[Dict[str, str]]:
    """Fetches latest articles across all 4 configured regional RSS feeds."""
    items: List[Dict[str, str]] = []
    headers = {"User-Agent": "NewsRadar/1.0 (+https://newsradar-beta.vercel.app)"}

    for feed in RSS_FEEDS:
        try:
            if httpx is not None:
                with httpx.Client(timeout=8.0, follow_redirects=True) as client:
                    resp = client.get(feed["url"], headers=headers)
                    if resp.status_code != 200:
                        continue
                    xml_bytes = resp.content
            else:
                import urllib.request
                req = urllib.request.Request(feed["url"], headers=headers)
                with urllib.request.urlopen(req, timeout=8.0) as resp:
                    xml_bytes = resp.read()

            root = ET.fromstring(xml_bytes)
            channel_items = root.findall(".//item")[:per_feed]
            for el in channel_items:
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
                        "source": source[:120],
                        "language": feed["language"],
                        "original_title": title[:300],
                        "description": desc[:400],
                        "url": link,
                        "published_at": pub[:80],
                    }
                )
        except Exception:
            continue

    return items


def _heuristic_enrich(item: Dict[str, str]) -> Dict[str, str]:
    """Deterministic fallback when Gemini API key is absent or rate-limited."""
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
    """
    Translates regional headlines (Hindi/Tamil/Punjabi -> English), summarizes,
    and classifies sentiment, urgency & department in a single fast batched Gemini call.
    """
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

    prompt = f"""You are a multilingual media monitoring analyst for a public affairs team.
Analyze each news item below (languages: en=English, hi=Hindi, ta=Tamil, pa=Punjabi).
Translate non-English titles into crisp English, write a 1-sentence English summary, and classify sentiment, urgency, and department.

Items:
{json.dumps(compact, ensure_ascii=False)}

Return ONLY a valid JSON array of objects matching this exact schema (no markdown fences):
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
                raw = (resp.text or "").strip()
                raw = re.sub(r"^```json\s*", "", raw, flags=re.IGNORECASE)
                raw = re.sub(r"\s*```$", "", raw)
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    by_idx = {int(p.get("idx", -1)): p for p in parsed if isinstance(p, dict)}
                    enriched = []
                    for i, item in enumerate(items):
                        p = by_idx.get(i)
                        if p:
                            enriched.append(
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
                            enriched.append({**item, **_heuristic_enrich(item)})
                    return enriched
            except Exception:
                continue
    except Exception:
        pass

    return [{**item, **_heuristic_enrich(item)} for item in items]


def run_ingestion_cycle(per_feed: int = 4) -> Dict[str, Any]:
    """Full pipeline: fetch RSS -> filter existing hashes -> Gemini batch analyze -> insert."""
    start = time.perf_counter()
    from db import execute_write, fetch_all, get_db_mode, init_db

    init_db()
    raw_items = fetch_rss_items(per_feed=per_feed)
    fetched_count = len(raw_items)

    existing_rows = fetch_all("SELECT url_hash FROM articles;", "SELECT url_hash FROM articles;")
    existing_hashes = {r["url_hash"] for r in existing_rows}

    new_items = [it for it in raw_items if it["url_hash"] not in existing_hashes]
    enriched = analyze_items_with_gemini(new_items)

    alert_count = 0
    for art in enriched:
        if art["urgency"] in ("HIGH", "CRITICAL"):
            alert_count += 1
        execute_write(
            """
            INSERT INTO articles (
                url_hash, source, language, original_title, english_title, summary,
                url, sentiment, urgency, department, alert_reason, alert_status, published_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'OPEN', %s)
            ON CONFLICT (url_hash) DO NOTHING;
            """,
            """
            INSERT OR IGNORE INTO articles (
                url_hash, source, language, original_title, english_title, summary,
                url, sentiment, urgency, department, alert_reason, alert_status, published_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?);
            """,
            (
                art["url_hash"],
                art["source"],
                art["language"],
                art["original_title"],
                art["english_title"],
                art["summary"],
                art["url"],
                art["sentiment"],
                art["urgency"],
                art["department"],
                art["alert_reason"],
                art["published_at"],
            ),
        )

    duration_ms = int((time.perf_counter() - start) * 1000)
    status = "COMPLETED"

    execute_write(
        """
        INSERT INTO ingestion_runs (status, fetched_count, new_count, alert_count, languages, duration_ms, error_message)
        VALUES (%s, %s, %s, %s, 'en,hi,ta,pa', %s, '');
        """,
        """
        INSERT INTO ingestion_runs (status, fetched_count, new_count, alert_count, languages, duration_ms, error_message)
        VALUES (?, ?, ?, ?, 'en,hi,ta,pa', ?, '');
        """,
        (status, fetched_count, len(enriched), alert_count, duration_ms),
    )

    return {
        "status": status,
        "db_mode": get_db_mode(),
        "fetched_count": fetched_count,
        "new_count": len(enriched),
        "alert_count": alert_count,
        "duration_ms": duration_ms,
        "gemini_used": bool(os.getenv("GEMINI_API_KEY")),
    }
