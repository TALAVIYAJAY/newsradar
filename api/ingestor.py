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
from urllib.parse import quote_plus, urlparse

try:
    import httpx
except Exception:
    httpx = None  # type: ignore[assignment]

try:
    from google import genai
    from google.genai import types as genai_types
except Exception:
    genai = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]

try:
    from youtube_transcript_api import YouTubeTranscriptApi
except Exception:
    YouTubeTranscriptApi = None  # type: ignore[assignment]

RSS_FEEDS: List[Dict[str, str]] = [
    {
        "language": "en",
        "label": "English",
        "query": "India government infrastructure OR health OR transport",
        "url": f"https://news.google.com/rss/search?q={quote_plus('India government infrastructure OR health OR transport')}&hl=en-IN&gl=IN&ceid=IN:en",
    },
    {
        "language": "hi",
        "label": "Hindi",
        "query": "भारत सरकार नीति स्वास्थ्य सड़क",
        "url": f"https://news.google.com/rss/search?q={quote_plus('भारत सरकार नीति स्वास्थ्य सड़क')}&hl=hi&gl=IN&ceid=IN:hi",
    },
    {
        "language": "ta",
        "label": "Tamil",
        "query": "தமிழ்நாடு அரசு செய்திகள்",
        "url": f"https://news.google.com/rss/search?q={quote_plus('தமிழ்நாடு அரசு செய்திகள்')}&hl=ta&gl=IN&ceid=IN:ta",
    },
    {
        "language": "pa",
        "label": "Punjabi",
        "query": "ਪੰਜਾਬ ਸਰਕਾਰ ਖ਼ਬਰਾਂ",
        "url": f"https://news.google.com/rss/search?q={quote_plus('ਪੰਜਾਬ ਸਰਕਾਰ ਖ਼ਬਰਾਂ')}&hl=pa&gl=IN&ceid=IN:pa",
    },
]

FEEDS_BY_LANG = {f["language"]: f for f in RSS_FEEDS}

# Public, unauthenticated YouTube news channel RSS feeds (no API key required)
YOUTUBE_FEEDS: List[Dict[str, str]] = [
    {
        "language": "en",
        "source": "DD News (YouTube)",
        "channel_url": "https://www.youtube.com/channel/UCKwucPzHZ7zCUIf7If-Wo1g",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCKwucPzHZ7zCUIf7If-Wo1g",
    },
    {
        "language": "hi",
        "source": "Aaj Tak (YouTube)",
        "channel_url": "https://www.youtube.com/channel/UCt4t-jeY85JegMlZ-E5UWtA",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCt4t-jeY85JegMlZ-E5UWtA",
    },
    {
        "language": "ta",
        "source": "Puthiya Thalaimurai (YouTube)",
        "channel_url": "https://www.youtube.com/channel/UCmyKnNRH0wH-r8I-ceP-dsg",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCmyKnNRH0wH-r8I-ceP-dsg",
    },
    {
        "language": "pa",
        "source": "PTC News (YouTube)",
        "channel_url": "https://www.youtube.com/channel/UCQLEbraENUGWh6p1Rv664rQ",
        "url": "https://www.youtube.com/feeds/videos.xml?channel_id=UCQLEbraENUGWh6p1Rv664rQ",
    },
]


def extract_domain(url: str) -> str:
    """Extracts clean hostname without leading 'www.' for domain analytics."""
    try:
        host = (urlparse(url or "").netloc or "").lower().strip()
        if host.startswith("www."):
            host = host[4:]
        return host or "unknown"
    except Exception:
        return "unknown"


def get_configured_sources() -> List[Dict[str, str]]:
    """Returns all 8 active ingestion feeds (4 Google News RSS + 4 YouTube Channel RSS)."""
    out: List[Dict[str, str]] = []
    for f in RSS_FEEDS:
        out.append(
            {
                "id": f"rss-{f['language']}",
                "source_type": "NEWS_RSS",
                "language": f["language"],
                "name": f"Google News ({f['label']})",
                "domain": "news.google.com",
                "query": f.get("query", ""),
                "url": f["url"],
                "limit_per_run": "2 articles",
            }
        )
    for y in YOUTUBE_FEEDS:
        out.append(
            {
                "id": f"yt-{y['language']}",
                "source_type": "YOUTUBE",
                "language": y["language"],
                "name": y["source"],
                "domain": "youtube.com",
                "query": "Channel Atom RSS",
                "url": y.get("channel_url", y["url"]),
                "limit_per_run": "1 video",
            }
        )
    return out

YT_FEEDS_BY_LANG = {f["language"]: f for f in YOUTUBE_FEEDS}

_ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015", "media": "http://search.yahoo.com/mrss/"}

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

LOCATION_KEYWORDS = [
    ("Chennai", ["chennai", "சென்னை"]),
    ("Coimbatore", ["coimbatore", "கோவை"]),
    ("Tamil Nadu", ["tamil nadu", "tamilnadu", "தமிழ்நாடு"]),
    ("Punjab", ["punjab", "ludhiana", "amritsar", "chandigarh", "ਪੰਜਾਬ"]),
    ("Uttarakhand", ["uttarakhand", "dehradun", "rishikesh", "haridwar", "उत्तराखंड"]),
    ("Delhi", ["delhi", "new delhi", "दिल्ली"]),
    ("Mumbai", ["mumbai", "maharashtra", "मुंबई"]),
    ("Bengaluru", ["bengaluru", "bangalore", "karnataka"]),
    ("Hyderabad", ["hyderabad", "telangana"]),
    ("Kolkata", ["kolkata", "west bengal"]),
]

ENTITY_KEYWORDS = [
    "Ministry of Health", "Health Department", "Police", "High Court", "Supreme Court",
    "Metro", "Railways", "GST Council", "RBI", "NDRF", "Disaster Management",
    "Municipal Corporation", "CM", "PM", "Governor", "University", "Parliament",
]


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


def _http_get_bytes(url: str, timeout: float = 8.0) -> Optional[bytes]:
    headers = {"User-Agent": "NewsRadar/1.2 (+https://newsradar-beta.vercel.app)"}
    try:
        if httpx is not None:
            with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                resp = client.get(url, headers=headers)
                if resp.status_code != 200:
                    return None
                return resp.content
        import urllib.request
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        return None


def extract_youtube_video_id(url: str) -> Optional[str]:
    """Extracts 11-char YouTube video ID from watch, youtu.be, shorts, live, or embed URLs."""
    u = (url or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", u):
        return u
    patterns = [
        r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})",
    ]
    for pat in patterns:
        m = re.search(pat, u)
        if m:
            return m.group(1)
    return None


def fetch_youtube_transcript(video_id: str, preferred_langs: Optional[List[str]] = None) -> tuple[str, str]:
    """
    Best-effort public transcript fetcher using youtube-transcript-api.
    Supports both v1.x (instance .fetch) and v0.x (classmethod .get_transcript).
    Returns (transcript_text, status) where status is 'FULL_TRANSCRIPT' or 'METADATA_ONLY'.
    """
    if not video_id or YouTubeTranscriptApi is None:
        return "", "METADATA_ONLY"

    langs = preferred_langs or ["en", "hi", "ta", "pa"]
    try:
        segments: Any = None
        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            try:
                segments = YouTubeTranscriptApi.get_transcript(video_id, languages=langs)
            except Exception:
                segments = YouTubeTranscriptApi.get_transcript(video_id)
        else:
            api = YouTubeTranscriptApi()
            try:
                segments = api.fetch(video_id, languages=langs)
            except Exception:
                segments = api.fetch(video_id)

        parts: List[str] = []
        for seg in segments or []:
            txt = seg.get("text", "") if isinstance(seg, dict) else getattr(seg, "text", "")
            txt = _clean_text(str(txt))
            if txt:
                parts.append(txt)
        full_text = re.sub(r"\s+", " ", " ".join(parts)).strip()
        if full_text:
            return full_text[:2500], "FULL_TRANSCRIPT"
    except Exception:
        return "", "METADATA_ONLY"
    return "", "METADATA_ONLY"


def fetch_youtube_for_language(language: str, per_feed: int = 2) -> List[Dict[str, str]]:
    """Fetches latest public videos from a regional YouTube news channel RSS feed."""
    feed = YT_FEEDS_BY_LANG.get(language)
    if not feed:
        return []

    xml_bytes = _http_get_bytes(feed["url"], timeout=8.0)
    if not xml_bytes:
        return []

    items: List[Dict[str, str]] = []
    try:
        root = ET.fromstring(xml_bytes)
        for entry in root.findall("atom:entry", _ATOM_NS)[:per_feed]:
            title = _clean_text(entry.findtext("atom:title", default="", namespaces=_ATOM_NS))
            video_id = _clean_text(entry.findtext("yt:videoId", default="", namespaces=_ATOM_NS))
            link_el = entry.find("atom:link", _ATOM_NS)
            link = (link_el.attrib.get("href") if link_el is not None else "") or (
                f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
            )
            pub = _clean_text(entry.findtext("atom:published", default="", namespaces=_ATOM_NS))
            desc = _clean_text(
                entry.findtext("media:group/media:description", default="", namespaces=_ATOM_NS)
            )
            if not title or not link:
                continue

            if not video_id:
                video_id = extract_youtube_video_id(link) or ""

            transcript_text, transcript_status = fetch_youtube_transcript(
                video_id, preferred_langs=[language, "en"]
            )
            snippet = (transcript_text[:400] if transcript_text else desc[:400])

            items.append(
                {
                    "url_hash": url_hash(link),
                    "content_hash": content_hash(title, desc[:300] + transcript_status),
                    "norm_title": normalize_title(title),
                    "source": feed["source"][:120],
                    "language": language,
                    "original_title": title[:300],
                    "description": snippet,
                    "url": link,
                    "published_at": pub[:80],
                    "source_type": "YOUTUBE",
                    "transcript_status": transcript_status,
                    "transcript_text": transcript_text,
                }
            )
    except Exception:
        return []

    return items


def fetch_rss_for_language(language: str, per_feed: int = 4) -> List[Dict[str, str]]:
    """Fetches latest public RSS articles for a single language feed."""
    feed = FEEDS_BY_LANG.get(language)
    if not feed:
        return []

    xml_bytes = _http_get_bytes(feed["url"], timeout=8.0)
    if not xml_bytes:
        return []

    items: List[Dict[str, str]] = []
    try:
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
                    "source_type": "NEWS_RSS",
                    "transcript_status": "NONE",
                    "transcript_text": "",
                }
            )
    except Exception:
        return []

    return items


def _extract_location(text: str) -> str:
    low = (text or "").lower()
    for canonical, words in LOCATION_KEYWORDS:
        if any(w in low for w in words):
            return canonical
    return "India"


def _extract_entities(text: str) -> str:
    low = (text or "").lower()
    found = [ent for ent in ENTITY_KEYWORDS if ent.lower() in low]
    return ", ".join(found[:4])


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
    raw_combined = f"{item['original_title']} {item.get('description', '')}"
    return {
        "english_title": item["original_title"],
        "summary": item.get("description") or item["original_title"],
        "sentiment": sentiment,
        "urgency": urgency,
        "department": department,
        "location": _extract_location(raw_combined),
        "entities": _extract_entities(raw_combined),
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
            "source_type": it.get("source_type", "NEWS_RSS"),
            "source": it["source"],
            "title": it["original_title"],
            "snippet": (it.get("transcript_text") or it.get("description") or "")[:350],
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
    "location": "Primary city or state (e.g., Chennai, Tamil Nadu, Punjab, Uttarakhand, Delhi, India)",
    "entities": "Comma-separated key ministries, agencies, or topics (max 4)",
    "alert_reason": "Short reason if urgency is HIGH or CRITICAL, else empty string"
  }}
]"""

    try:
        client = genai.Client(api_key=api_key)
        for model_name in ("gemini-3.1-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite"):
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
                                    "location": str(p.get("location") or _extract_location(item["original_title"]))[:80],
                                    "entities": str(p.get("entities") or _extract_entities(item["original_title"]))[:200],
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


def _smart_upsert_items(
    items: List[Dict[str, str]], language: str, trigger_source: str = "cron"
) -> Dict[str, Any]:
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
    skipped_items: List[Dict[str, str]] = []
    skipped_count = 0

    seen_batch_titles = set()
    for it in items:
        uh = it["url_hash"]
        ch = it["content_hash"]
        nt = it["norm_title"]

        if uh in existing_by_url:
            if existing_by_url[uh] == ch:
                skipped_count += 1
                skipped_items.append(it)
            else:
                to_update.append(it)
            continue

        if (nt and nt in existing_titles) or (nt and nt in seen_batch_titles):
            skipped_count += 1
            skipped_items.append(it)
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
                summary, url, sentiment, urgency, department, alert_reason, alert_status,
                source_type, trigger_source, transcript_status, transcript_text, location, entities, published_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'OPEN', %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (url_hash) DO UPDATE SET
                content_hash = EXCLUDED.content_hash,
                original_title = EXCLUDED.original_title,
                english_title = EXCLUDED.english_title,
                summary = EXCLUDED.summary,
                sentiment = EXCLUDED.sentiment,
                urgency = EXCLUDED.urgency,
                department = EXCLUDED.department,
                alert_reason = EXCLUDED.alert_reason,
                source_type = EXCLUDED.source_type,
                trigger_source = EXCLUDED.trigger_source,
                transcript_status = EXCLUDED.transcript_status,
                transcript_text = EXCLUDED.transcript_text,
                location = EXCLUDED.location,
                entities = EXCLUDED.entities,
                updated_at = NOW();
            """,
            """
            INSERT OR REPLACE INTO articles (
                url_hash, content_hash, source, language, original_title, english_title,
                summary, url, sentiment, urgency, department, alert_reason, alert_status,
                source_type, trigger_source, transcript_status, transcript_text, location, entities, published_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, datetime('now'));
            """,
            (
                art["url_hash"], art["content_hash"], art["source"], art["language"],
                art["original_title"], art["english_title"], art["summary"], art["url"],
                art["sentiment"], art["urgency"], art["department"], art["alert_reason"],
                art.get("source_type", "NEWS_RSS"), trigger_source,
                art.get("transcript_status", "NONE"),
                art.get("transcript_text", ""), art.get("location", "India"),
                art.get("entities", ""), art["published_at"],
            ),
        )
        if art["urgency"] == "CRITICAL":
            try:
                from webhooks import dispatch_alert_webhook
                dispatch_alert_webhook(art, event_type="CRITICAL_ALERT_CREATED")
            except Exception:
                pass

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
                source_type = %s,
                trigger_source = %s,
                transcript_status = %s,
                transcript_text = %s,
                location = %s,
                entities = %s,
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
                source_type = ?,
                trigger_source = ?,
                transcript_status = ?,
                transcript_text = ?,
                location = ?,
                entities = ?,
                published_at = ?,
                updated_at = datetime('now')
            WHERE url_hash = ?;
            """,
            (
                art["content_hash"], art["original_title"], art["english_title"], art["summary"],
                art["sentiment"], art["urgency"], art["department"], art["alert_reason"],
                art.get("source_type", "NEWS_RSS"), trigger_source,
                art.get("transcript_status", "NONE"),
                art.get("transcript_text", ""), art.get("location", "India"),
                art.get("entities", ""), art["published_at"], art["url_hash"],
            ),
        )

    previews = [
        {
            "title": a["english_title"],
            "source": a["source"],
            "domain": extract_domain(a.get("url", "")),
            "language": a.get("language", language),
            "urgency": a["urgency"],
            "action": "NEW",
            "source_type": a.get("source_type", "NEWS_RSS"),
            "transcript_status": a.get("transcript_status", "NONE"),
        }
        for a in enriched_insert
    ] + [
        {
            "title": a["english_title"],
            "source": a["source"],
            "domain": extract_domain(a.get("url", "")),
            "language": a.get("language", language),
            "urgency": a["urgency"],
            "action": "UPDATED",
            "source_type": a.get("source_type", "NEWS_RSS"),
            "transcript_status": a.get("transcript_status", "NONE"),
        }
        for a in enriched_update
    ] + [
        {
            "title": s["original_title"],
            "source": s["source"],
            "domain": extract_domain(s.get("url", "")),
            "language": s.get("language", language),
            "urgency": "LOW",
            "action": "SKIPPED",
            "source_type": s.get("source_type", "NEWS_RSS"),
            "transcript_status": s.get("transcript_status", "NONE"),
        }
        for s in skipped_items
    ]

    return {
        "language": language,
        "fetched_count": len(items),
        "new_count": len(enriched_insert),
        "updated_count": len(enriched_update),
        "skipped_count": skipped_count,
        "alert_count": alert_count,
        "previews": previews[:8],
        "details": previews[:16],
        "enriched_items": enriched,
    }


def _pick_fresh_and_updates(
    candidates: List[Dict[str, str]],
    existing_by_url: Dict[str, str],
    existing_titles: set,
    target_new: int,
    max_updates: int = 1,
) -> tuple[List[Dict[str, str]], List[Dict[str, str]], List[Dict[str, str]]]:
    """
    Latest-First Deep Scan:
    - Scans candidates in newest-first order.
    - Collects up to `max_updates` existing items whose content changed (updated in place).
    - Keeps scanning until it finds `target_new` brand-new unseen items.
    So even if the top item is updated or duplicated, the run still inserts fresh rows!
    """
    chosen_new: List[Dict[str, str]] = []
    chosen_updates: List[Dict[str, str]] = []
    skipped: List[Dict[str, str]] = []
    seen_titles = set()

    for it in candidates:
        uh = it["url_hash"]
        ch = it["content_hash"]
        nt = it["norm_title"]

        if uh in existing_by_url:
            if existing_by_url[uh] != ch and len(chosen_updates) < max_updates:
                chosen_updates.append(it)
            else:
                skipped.append(it)
            continue

        if (nt and nt in existing_titles) or (nt and nt in seen_titles):
            skipped.append(it)
            continue

        if len(chosen_new) < target_new:
            seen_titles.add(nt)
            chosen_new.append(it)
            if len(chosen_new) >= target_new and len(chosen_updates) >= max_updates:
                break

    return chosen_new, chosen_updates, skipped


def fetch_youtube_candidates(language: str, scan_limit: int = 15) -> List[Dict[str, str]]:
    """Fetches lightweight YouTube RSS entries (without fetching transcripts yet — super fast)."""
    feed = YT_FEEDS_BY_LANG.get(language)
    if not feed:
        return []

    xml_bytes = _http_get_bytes(feed["url"], timeout=8.0)
    if not xml_bytes:
        return []

    items: List[Dict[str, str]] = []
    try:
        root = ET.fromstring(xml_bytes)
        for entry in root.findall("atom:entry", _ATOM_NS)[:scan_limit]:
            title = _clean_text(entry.findtext("atom:title", default="", namespaces=_ATOM_NS))
            video_id = _clean_text(entry.findtext("yt:videoId", default="", namespaces=_ATOM_NS))
            link_el = entry.find("atom:link", _ATOM_NS)
            link = (link_el.attrib.get("href") if link_el is not None else "") or (
                f"https://www.youtube.com/watch?v={video_id}" if video_id else ""
            )
            pub = _clean_text(entry.findtext("atom:published", default="", namespaces=_ATOM_NS))
            desc = _clean_text(
                entry.findtext("media:group/media:description", default="", namespaces=_ATOM_NS)
            )
            if not title or not link:
                continue
            if not video_id:
                video_id = extract_youtube_video_id(link) or ""
            items.append(
                {
                    "video_id": video_id,
                    "url_hash": url_hash(link),
                    "content_hash": content_hash(title, desc[:300]),
                    "norm_title": normalize_title(title),
                    "source": feed["source"][:120],
                    "language": language,
                    "original_title": title[:300],
                    "description": desc[:400],
                    "url": link,
                    "published_at": pub[:80],
                    "source_type": "YOUTUBE",
                    "transcript_status": "METADATA_ONLY",
                    "transcript_text": "",
                }
            )
    except Exception:
        return []
    return items


def run_single_language_step(
    language: str,
    per_feed: int = 1,
    include_youtube: bool = True,
    yt_per_feed: int = 1,
    trigger_source: str = "manual",
) -> Dict[str, Any]:
    """
    Latest-First Deep Scan for ONE language:
    - Scans top 15 News RSS + top 15 YouTube RSS candidates.
    - Updates any changed existing item in place AND still inserts `per_feed` new News + `yt_per_feed` new YouTube rows.
    - Guarantees fresh unique stories every run (cron or manual) with zero duplicates.
    """
    from db import fetch_all, init_db

    init_db()
    start = time.perf_counter()

    existing_rows = fetch_all(
        "SELECT url_hash, content_hash, original_title FROM articles WHERE language = %s;",
        "SELECT url_hash, content_hash, original_title FROM articles WHERE language = ?;",
        (language,),
    )
    existing_by_url = {r["url_hash"]: (r.get("content_hash") or "") for r in existing_rows}
    existing_titles = {normalize_title(r.get("original_title") or "") for r in existing_rows}

    news_candidates = fetch_rss_for_language(language, per_feed=15)
    n_new, n_upd, n_skip = _pick_fresh_and_updates(
        news_candidates, existing_by_url, existing_titles, target_new=per_feed, max_updates=1
    )

    yt_new: List[Dict[str, str]] = []
    yt_upd: List[Dict[str, str]] = []
    yt_skip: List[Dict[str, str]] = []
    if include_youtube:
        yt_candidates = fetch_youtube_candidates(language, scan_limit=15)
        yt_new, yt_upd, yt_skip = _pick_fresh_and_updates(
            yt_candidates, existing_by_url, existing_titles, target_new=yt_per_feed, max_updates=1
        )
        # Only fetch transcripts for the selected fresh/updated videos (much faster!)
        for y in yt_new + yt_upd:
            vid = y.get("video_id") or extract_youtube_video_id(y.get("url", "")) or ""
            t_text, t_status = fetch_youtube_transcript(vid, preferred_langs=[language, "en"])
            if t_text:
                y["transcript_text"] = t_text
                y["transcript_status"] = t_status
                y["description"] = t_text[:400]

    selected_items = n_new + n_upd + yt_new + yt_upd
    res = _smart_upsert_items(selected_items, language, trigger_source=trigger_source)
    skipped_total = len(n_skip) + len(yt_skip) + int(res.get("skipped_count", 0))
    res["skipped_count"] = skipped_total
    res["fetched_count"] = len(selected_items) + skipped_total
    res["news_fetched"] = len(n_new) + len(n_upd)
    res["youtube_fetched"] = len(yt_new) + len(yt_upd)
    res["transcripts_found"] = sum(
        1 for y in yt_new + yt_upd if y.get("transcript_status") == "FULL_TRANSCRIPT"
    )
    res["duration_ms"] = int((time.perf_counter() - start) * 1000)
    return res


def analyze_youtube_with_gemini_direct(
    canonical_url: str, title: str, language: str = "en"
) -> tuple[Optional[Dict[str, Any]], str]:
    """
    Passes a public YouTube URL directly to Gemini via types.Part.from_uri().
    Google fetches the video natively, bypassing Vercel cloud-IP caption blocks!
    Returns (enriched_dict_or_None, error_reason).
    """
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or genai is None or genai_types is None:
        return None, "GEMINI_API_KEY or google-genai types missing"

    prompt = f"""Analyze this public YouTube video (expected language: {language}, title hint: "{title}").
Listen to the speech and watch key visuals. Return ONLY a valid JSON object (no markdown fences):
{{
  "english_title": "Clear descriptive English title",
  "summary": "2-3 concise sentences summarizing what the video explains or reports.",
  "transcript": "Key spoken transcript or detailed English/original narration summary (max 2500 chars).",
  "sentiment": "POSITIVE" | "NEUTRAL" | "NEGATIVE",
  "urgency": "LOW" | "MEDIUM" | "HIGH" | "CRITICAL",
  "department": "Health" | "Transport" | "Law & Order" | "Infrastructure" | "Education" | "Finance" | "Governance",
  "location": "Primary city/state/country mentioned, or India if general",
  "entities": "Comma-separated key concepts, agencies, or topics (max 4)",
  "alert_reason": "Short reason if urgency is HIGH or CRITICAL, else empty string"
}}"""

    last_err = ""
    try:
        client = genai.Client(api_key=api_key)
        video_part = genai_types.Part.from_uri(
            file_uri=canonical_url,
            mime_type="video/mp4",
        )
        for model_name in ("gemini-3.1-flash-lite", "gemini-2.5-flash", "gemini-2.5-flash-lite"):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[video_part, prompt],
                )
                raw = re.sub(
                    r"^```json\s*|\s*```$",
                    "",
                    (resp.text or "").strip(),
                    flags=re.IGNORECASE,
                )
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and parsed.get("summary"):
                    return {
                        "english_title": str(parsed.get("english_title") or title)[:300],
                        "summary": str(parsed.get("summary") or title)[:600],
                        "transcript": str(parsed.get("transcript") or "")[:3500],
                        "sentiment": str(parsed.get("sentiment") or "NEUTRAL").upper(),
                        "urgency": str(parsed.get("urgency") or "LOW").upper(),
                        "department": str(parsed.get("department") or "Governance"),
                        "location": str(parsed.get("location") or "India")[:80],
                        "entities": str(parsed.get("entities") or "")[:200],
                        "alert_reason": str(parsed.get("alert_reason") or "")[:250],
                        "model_used": model_name,
                    }, ""
                last_err = f"{model_name}: unexpected JSON shape"
            except Exception as exc:
                last_err = f"{model_name}: {type(exc).__name__}: {str(exc)[:180]}"
                continue
    except Exception as exc:
        return None, f"{type(exc).__name__}: {str(exc)[:180]}"
    return None, last_err


def analyze_single_youtube_url(url: str, language: str = "en") -> Dict[str, Any]:
    """
    On-demand single YouTube video analyzer for live interview demos.
    1) Tries Gemini native YouTube URL analysis first (bypasses Vercel IP blocks!).
    2) Falls back to youtube-transcript-api captions, then oEmbed metadata.
    """
    from db import execute_write, init_db

    init_db()
    video_id = extract_youtube_video_id(url)
    if not video_id:
        raise ValueError("Invalid YouTube URL. Please paste a valid youtube.com or youtu.be link.")

    canonical_url = f"https://www.youtube.com/watch?v={video_id}"
    title = f"YouTube Video ({video_id})"
    author = "YouTube"
    lang = language if language in FEEDS_BY_LANG else "en"

    oembed_bytes = _http_get_bytes(
        f"https://www.youtube.com/oembed?url={quote_plus(canonical_url)}&format=json",
        timeout=6.0,
    )
    if oembed_bytes:
        try:
            meta = json.loads(oembed_bytes.decode("utf-8", errors="ignore"))
            if meta.get("title"):
                title = _clean_text(str(meta["title"]))[:300]
            if meta.get("author_name"):
                author = f"{_clean_text(str(meta['author_name']))} (YouTube)"[:120]
        except Exception:
            pass

    uh = url_hash(canonical_url)

    # Path 1: Gemini native YouTube video understanding (works on Vercel!)
    direct, gemini_err = analyze_youtube_with_gemini_direct(canonical_url, title, lang)
    if direct:
        transcript_text = direct["transcript"]
        transcript_status = "FULL_TRANSCRIPT"
        ch = content_hash(title, "GEMINI_DIRECT|" + direct["summary"][:200])
        execute_write(
            """
            INSERT INTO articles (
                url_hash, content_hash, source, language, original_title, english_title,
                summary, url, sentiment, urgency, department, alert_reason, alert_status,
                source_type, trigger_source, transcript_status, transcript_text, location, entities, published_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'OPEN', 'YOUTUBE', 'url', %s, %s, %s, %s, '')
            ON CONFLICT (url_hash) DO UPDATE SET
                content_hash = EXCLUDED.content_hash,
                source = EXCLUDED.source,
                original_title = EXCLUDED.original_title,
                english_title = EXCLUDED.english_title,
                summary = EXCLUDED.summary,
                sentiment = EXCLUDED.sentiment,
                urgency = EXCLUDED.urgency,
                department = EXCLUDED.department,
                alert_reason = EXCLUDED.alert_reason,
                source_type = 'YOUTUBE',
                trigger_source = 'url',
                transcript_status = EXCLUDED.transcript_status,
                transcript_text = EXCLUDED.transcript_text,
                location = EXCLUDED.location,
                entities = EXCLUDED.entities,
                updated_at = NOW();
            """,
            """
            INSERT OR REPLACE INTO articles (
                url_hash, content_hash, source, language, original_title, english_title,
                summary, url, sentiment, urgency, department, alert_reason, alert_status,
                source_type, trigger_source, transcript_status, transcript_text, location, entities, published_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', 'YOUTUBE', 'url', ?, ?, ?, ?, '', datetime('now'));
            """,
            (
                uh, ch, author, lang, title, direct["english_title"], direct["summary"],
                canonical_url, direct["sentiment"], direct["urgency"], direct["department"],
                direct["alert_reason"], transcript_status, transcript_text,
                direct["location"], direct["entities"],
            ),
        )
        return {
            "video_id": video_id,
            "url": canonical_url,
            "source": author,
            "title": direct["english_title"],
            "original_title": title,
            "summary": direct["summary"],
            "sentiment": direct["sentiment"],
            "urgency": direct["urgency"],
            "department": direct["department"],
            "location": direct["location"],
            "entities": direct["entities"],
            "transcript_status": transcript_status,
            "transcript_chars": len(transcript_text),
            "analysis_engine": "gemini_native_video",
            "model_used": direct.get("model_used", ""),
            "action": "UPDATED",
        }

    # Path 2: Fallback to youtube-transcript-api + metadata
    transcript_text, transcript_status = fetch_youtube_transcript(
        video_id, preferred_langs=[lang, "en", "hi", "ta", "pa"]
    )
    item = {
        "url_hash": uh,
        "content_hash": content_hash(title, transcript_text[:300] + transcript_status),
        "norm_title": normalize_title(title),
        "source": author,
        "language": lang,
        "original_title": title,
        "description": transcript_text[:400] if transcript_text else title,
        "url": canonical_url,
        "published_at": "",
        "source_type": "YOUTUBE",
        "transcript_status": transcript_status,
        "transcript_text": transcript_text,
    }
    res = _smart_upsert_items([item], item["language"], trigger_source="url")
    if res.get("enriched_items"):
        enriched = res["enriched_items"][0]
    else:
        enriched = analyze_items_with_gemini([item])[0]
    return {
        "video_id": video_id,
        "url": canonical_url,
        "source": author,
        "title": enriched["english_title"],
        "original_title": title,
        "summary": enriched["summary"],
        "sentiment": enriched["sentiment"],
        "urgency": enriched["urgency"],
        "department": enriched["department"],
        "location": enriched.get("location", "India"),
        "entities": enriched.get("entities", ""),
        "transcript_status": transcript_status,
        "transcript_chars": len(transcript_text),
        "analysis_engine": "transcript_api_fallback",
        "gemini_error": gemini_err,
        "action": "NEW" if res["new_count"] else ("UPDATED" if res["updated_count"] else "UNCHANGED"),
    }


def run_ingestion_cycle(per_feed: int = 2, trigger_source: str = "manual") -> Dict[str, Any]:
    """Full atomic cycle across EN/HI/TA/PA with DB lock, minimal load, and auto-retention pruning."""
    from db import (
        acquire_ingestion_lock,
        execute_write,
        get_db_mode,
        init_db,
        prune_old_records,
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
    details: List[Dict[str, Any]] = []
    try:
        for feed in RSS_FEEDS:
            step = run_single_language_step(
                feed["language"], per_feed=per_feed, yt_per_feed=1, trigger_source=trigger_source
            )
            for k in totals:
                totals[k] += int(step.get(k, 0))
            details.extend(step.get("details", []))

        duration_ms = int((time.perf_counter() - start) * 1000)
        details_json = json.dumps(details[:24], ensure_ascii=False)
        execute_write(
            """
            INSERT INTO ingestion_runs
                (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message, details_json)
            VALUES ('COMPLETED', %s, %s, %s, %s, %s, %s, 'en,hi,ta,pa', %s, '', %s);
            """,
            """
            INSERT INTO ingestion_runs
                (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message, details_json)
            VALUES ('COMPLETED', ?, ?, ?, ?, ?, ?, 'en,hi,ta,pa', ?, '', ?);
            """,
            (
                trigger_source, totals["fetched_count"], totals["new_count"],
                totals["updated_count"], totals["skipped_count"], totals["alert_count"],
                duration_ms, details_json,
            ),
        )
        pruned = prune_old_records()
        return {
            "status": "COMPLETED",
            "trigger_source": trigger_source,
            "db_mode": get_db_mode(),
            **totals,
            "pruned": pruned,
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
    details: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    from db import execute_write, prune_old_records

    details_json = json.dumps((details or [])[:24], ensure_ascii=False)
    row = execute_write(
        """
        INSERT INTO ingestion_runs
            (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message, details_json)
        VALUES ('COMPLETED', %s, %s, %s, %s, %s, %s, 'en,hi,ta,pa', %s, '', %s)
        RETURNING id, status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, duration_ms, created_at;
        """,
        """
        INSERT INTO ingestion_runs
            (status, trigger_source, fetched_count, new_count, updated_count, skipped_count, alert_count, languages, duration_ms, error_message, details_json)
        VALUES ('COMPLETED', ?, ?, ?, ?, ?, ?, 'en,hi,ta,pa', ?, '', ?);
        """,
        (
            trigger_source, fetched_count, new_count, updated_count,
            skipped_count, alert_count, duration_ms, details_json,
        ),
    )
    prune_old_records()
    return row
