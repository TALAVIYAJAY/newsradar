"""
HMAC-SHA256 Alert Webhook Dispatcher for NewsRadar.
Dispatches signed JSON payloads whenever CRITICAL/HIGH alerts are detected
or when the user triggers a live test from the dashboard.
"""

import hashlib
import hmac
import json
import os
import time
from typing import Any, Dict, Optional

try:
    import httpx
except Exception:
    httpx = None  # type: ignore[assignment]


def sign_payload(payload_bytes: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()


def dispatch_alert_webhook(
    article: Dict[str, Any],
    event_type: str = "ALERT_TRIGGERED",
    target_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Sends an HMAC-SHA256 signed alert webhook and logs the delivery attempt in DB.
    If ALERT_WEBHOOK_URL is unset, records a 'SIMULATED' delivery with the signed
    payload so the end-to-end alert loop can still be inspected and demoed live.
    """
    from db import execute_write

    url = (target_url or os.getenv("ALERT_WEBHOOK_URL") or "").strip()
    secret = os.getenv("ALERT_WEBHOOK_SECRET") or "newsradar-demo-secret"

    payload = {
        "event": event_type,
        "timestamp": int(time.time()),
        "article": {
            "id": article.get("id"),
            "title": article.get("english_title") or article.get("original_title") or "",
            "language": article.get("language") or "en",
            "source": article.get("source") or "",
            "source_type": article.get("source_type") or "NEWS_RSS",
            "urgency": article.get("urgency") or "HIGH",
            "sentiment": article.get("sentiment") or "NEGATIVE",
            "department": article.get("department") or "Governance",
            "location": article.get("location") or "",
            "alert_reason": article.get("alert_reason") or "",
            "url": article.get("url") or "",
        },
    }
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    signature = sign_payload(raw_bytes, secret)

    delivery_status = "SIMULATED"
    http_status = 0
    response_note = "ALERT_WEBHOOK_URL not configured — signed payload logged for preview."

    if url:
        headers = {
            "Content-Type": "application/json",
            "X-NewsRadar-Event": event_type,
            "X-NewsRadar-Signature": f"sha256={signature}",
        }
        try:
            if httpx is not None:
                with httpx.Client(timeout=5.0) as client:
                    resp = client.post(url, content=raw_bytes, headers=headers)
                    http_status = resp.status_code
                    delivery_status = "DELIVERED" if 200 <= resp.status_code < 300 else "FAILED"
                    response_note = (resp.text or "")[:200]
            else:
                import urllib.request
                req = urllib.request.Request(url, data=raw_bytes, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=5.0) as resp:
                    http_status = resp.getcode()
                    delivery_status = "DELIVERED" if 200 <= http_status < 300 else "FAILED"
                    response_note = "Delivered via urllib"
        except Exception as exc:
            delivery_status = "FAILED"
            http_status = 0
            response_note = f"{type(exc).__name__}: {str(exc)[:180]}"

    execute_write(
        """
        INSERT INTO webhook_logs
            (event_type, article_title, urgency, target_url, signature, delivery_status, http_status, response_note)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s);
        """,
        """
        INSERT INTO webhook_logs
            (event_type, article_title, urgency, target_url, signature, delivery_status, http_status, response_note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            event_type,
            payload["article"]["title"][:240],
            payload["article"]["urgency"],
            url or "(simulated-local)",
            signature[:24] + "...",
            delivery_status,
            http_status,
            response_note,
        ),
    )

    return {
        "event_type": event_type,
        "delivery_status": delivery_status,
        "http_status": http_status,
        "signature": f"sha256={signature}",
        "target_url": url or "(simulated-local)",
        "response_note": response_note,
        "payload": payload,
    }
