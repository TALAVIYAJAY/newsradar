"""
Lightweight evaluation suite for NewsRadar's ingestion, classification,
entity/location extraction, deduplication, and YouTube URL parsing.

Run locally with:
    python evals/run_evals.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "api"))

import ingestor  # noqa: E402
import webhooks  # noqa: E402

CLASSIFICATION_CASES = [
    {
        "name": "Chennai flood critical alert",
        "title": "Severe flood and power outage alert in Chennai after heavy rain",
        "description": "Tamil Nadu emergency teams deployed across low-lying areas.",
        "expect_urgency": {"HIGH", "CRITICAL"},
        "expect_dept": "Infrastructure",
        "expect_location": "Chennai",
    },
    {
        "name": "Punjab hospital outbreak",
        "title": "Dengue outbreak warning issued at Ludhiana hospital",
        "description": "Punjab health department increases clinic capacity.",
        "expect_urgency": {"HIGH", "CRITICAL"},
        "expect_dept": "Health",
        "expect_location": "Punjab",
    },
    {
        "name": "Uttarakhand highway collapse",
        "title": "Landslide collapse blocks Rishikesh highway in Uttarakhand",
        "description": "Traffic halted and accident rescue underway.",
        "expect_urgency": {"HIGH", "CRITICAL"},
        "expect_dept": "Transport",
        "expect_location": "Uttarakhand",
    },
    {
        "name": "Routine education announcement",
        "title": "Annual university exam schedule published for Tamil Nadu students",
        "description": "Colleges begin registration for semester exams.",
        "expect_urgency": {"LOW", "MEDIUM"},
        "expect_dept": "Education",
        "expect_location": "Tamil Nadu",
    },
    {
        "name": "Finance budget update",
        "title": "GST council reviews subsidy and tax rates for small firms",
        "description": "Union finance ministry shares quarterly economy note.",
        "expect_urgency": {"LOW", "MEDIUM"},
        "expect_dept": "Finance",
        "expect_location": "India",
    },
    {
        "name": "Delhi police protest alert",
        "title": "Massive protest near court triggers police security alert in Delhi",
        "description": "Commuters advised to avoid central avenue.",
        "expect_urgency": {"HIGH", "CRITICAL"},
        "expect_dept": "Law & Order",
        "expect_location": "Delhi",
    },
]

YOUTUBE_CASES = [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://youtu.be/abc123DEF45?t=30", "abc123DEF45"),
    ("https://www.youtube.com/shorts/xyz987UVW12", "xyz987UVW12"),
    ("https://www.youtube.com/live/live1234567", "live1234567"),
    ("https://example.com/not-youtube", None),
]


def main() -> int:
    passed = 0
    total = 0

    print("=== NewsRadar Eval Benchmark ===")
    for case in CLASSIFICATION_CASES:
        total += 1
        item = {
            "original_title": case["title"],
            "description": case["description"],
        }
        out = ingestor._heuristic_enrich(item)
        ok_u = out["urgency"] in case["expect_urgency"]
        ok_d = out["department"] == case["expect_dept"]
        ok_l = out["location"] == case["expect_location"]
        if ok_u and ok_d and ok_l:
            passed += 1
            print(f"  [PASS] {case['name']} -> {out['urgency']} | {out['department']} | {out['location']}")
        else:
            print(f"  [FAIL] {case['name']} -> got {out}")

    for url, expected in YOUTUBE_CASES:
        total += 1
        got = ingestor.extract_youtube_video_id(url)
        if got == expected:
            passed += 1
            print(f"  [PASS] YouTube ID: {url} -> {got}")
        else:
            print(f"  [FAIL] YouTube ID: {url} -> expected {expected}, got {got}")

    # Dedupe & HMAC signature checks
    total += 1
    t1 = ingestor.normalize_title("Metro delay hits Chennai commuters - The Hindu")
    t2 = ingestor.normalize_title("Metro delay hits Chennai commuters | NDTV")
    if t1 == t2 and t1:
        passed += 1
        print(f"  [PASS] Syndicated title dedupe: '{t1}'")
    else:
        print(f"  [FAIL] Syndicated title dedupe: '{t1}' != '{t2}'")

    total += 1
    sig1 = webhooks.sign_payload(b'{"a":1}', "secret")
    sig2 = webhooks.sign_payload(b'{"a":1}', "secret")
    sig3 = webhooks.sign_payload(b'{"a":2}', "secret")
    if sig1 == sig2 and sig1 != sig3 and len(sig1) == 64:
        passed += 1
        print("  [PASS] HMAC-SHA256 webhook signature determinism & integrity")
    else:
        print("  [FAIL] HMAC-SHA256 signature check")

    pct = round((passed / total) * 100, 1)
    print(f"\nScore: {passed}/{total} ({pct}%)")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
