"""
NewsRadar Docker Media Worker (ffmpeg + TinyASR).
Runs identically on:
  - Hugging Face Spaces (Docker SDK, free, no card required)
  - Azure Container Apps / Azure VM (production)
  - Local Docker / laptop

Captures audio from uploaded files OR live streams (.m3u8 / RTMP / YouTube Live),
transcribes on CPU with TinyASR (en, hi, ta, pa), and pushes transcripts straight
to the live NewsRadar FastAPI + Neon Postgres backend.
"""

import os
import subprocess
import tempfile
import time
from typing import Dict, Optional

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse

try:
    from tinyasr import Model as TinyASRModel
except Exception:
    TinyASRModel = None  # type: ignore[assignment]

NEWSRADAR_API_URL = os.getenv(
    "NEWSRADAR_API_URL",
    "https://newsradar-beta.vercel.app/api/py/ingest/transcript",
)

app = FastAPI(title="NewsRadar ffmpeg + TinyASR Worker", version="1.0.0")
MODEL_PACK_BY_LANG = {
    "en": "en-es-it-pt",
    "hi": "hi-mr-ur",
    "ta": "ta-te-kn-ml",
    "pa": "gu-bn-pa-si-or-as",
}

_MODEL_CACHE: Dict[str, object] = {}


def _get_model(language: str):
    if TinyASRModel is None:
        raise RuntimeError("tinyasr package is not installed in this environment.")
    pack_id = MODEL_PACK_BY_LANG.get(language, "en-es-it-pt")
    if pack_id not in _MODEL_CACHE:
        _MODEL_CACHE[pack_id] = TinyASRModel(pack_id, threads=2)
    return _MODEL_CACHE[pack_id]


def _extract_wav_from_file(input_path: str, output_wav: str, max_seconds: int = 90) -> None:
    cmd = [
        "ffmpeg", "-y", "-i", input_path,
        "-t", str(max_seconds),
        "-vn", "-ac", "1", "-ar", "16000",
        output_wav,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0 or not os.path.exists(output_wav):
        raise RuntimeError(f"ffmpeg failed: {proc.stderr[-300:]}")


def _resolve_stream_url(url: str) -> str:
    low = url.lower()
    if "youtube.com" in low or "youtu.be" in low:
        proc = subprocess.run(
            ["yt-dlp", "-f", "bestaudio/best", "-g", url],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(f"yt-dlp failed: {proc.stderr[-240:]}")
        return proc.stdout.strip().splitlines()[0]
    return url


def _capture_stream_wav(stream_url: str, output_wav: str, duration_sec: int = 25) -> None:
    resolved = _resolve_stream_url(stream_url)
    cmd = [
        "ffmpeg", "-y", "-i", resolved,
        "-t", str(duration_sec),
        "-vn", "-ac", "1", "-ar", "16000",
        output_wav,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=duration_sec + 45)
    if proc.returncode != 0 or not os.path.exists(output_wav):
        raise RuntimeError(f"ffmpeg stream capture failed: {proc.stderr[-300:]}")


def _push_to_newsradar(
    title: str, transcript: str, language: str, source: str, url: Optional[str] = None
) -> dict:
    payload = {
        "title": title[:300],
        "transcript": transcript[:2500],
        "language": language,
        "source": source[:120],
        "url": url or None,
    }
    with httpx.Client(timeout=25.0) as client:
        resp = client.post(NEWSRADAR_API_URL, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"NewsRadar API error ({resp.status_code}): {resp.text[:240]}")
        return resp.json()


def _transcribe_and_push(wav_path: str, language: str, title: str, source: str, url: Optional[str]) -> dict:
    t0 = time.perf_counter()
    model = _get_model(language)
    result = model.transcribe(wav_path, language=language)
    transcript = (getattr(result, "text", "") or "").strip()
    if not transcript:
        raise RuntimeError("No speech detected in audio clip.")
    stt_ms = int((time.perf_counter() - t0) * 1000)

    saved = _push_to_newsradar(title=title, transcript=transcript, language=language, source=source, url=url)
    return {
        "status": "OK",
        "language": language,
        "stt_ms": stt_ms,
        "transcript": transcript[:1500],
        "transcript_chars": len(transcript),
        "newsradar": saved,
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "worker": "ffmpeg + TinyASR",
        "tinyasr_installed": TinyASRModel is not None,
        "target_api": NEWSRADAR_API_URL,
    }


@app.post("/transcribe/file")
async def transcribe_file(
    file: UploadFile = File(...),
    language: str = Form("en"),
    title: str = Form("Uploaded News Audio Clip"),
    source: str = Form("TinyASR Worker"),
):
    if language not in ("en", "hi", "ta", "pa"):
        raise HTTPException(status_code=400, detail="language must be en, hi, ta, or pa")
    with tempfile.TemporaryDirectory() as tmp:
        raw_path = os.path.join(tmp, file.filename or "clip.mp4")
        wav_path = os.path.join(tmp, "audio.wav")
        with open(raw_path, "wb") as f:
            f.write(await file.read())
        try:
            _extract_wav_from_file(raw_path, wav_path)
            return _transcribe_and_push(wav_path, language, title, source, None)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))


@app.post("/transcribe/stream")
def transcribe_stream(
    stream_url: str = Form(...),
    language: str = Form("en"),
    title: str = Form("Live Broadcast Capture"),
    source: str = Form("Live Stream (ffmpeg + TinyASR)"),
    duration_sec: int = Form(25),
):
    if language not in ("en", "hi", "ta", "pa"):
        raise HTTPException(status_code=400, detail="language must be en, hi, ta, or pa")
    dur = max(10, min(60, int(duration_sec)))
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = os.path.join(tmp, "stream.wav")
        try:
            _capture_stream_wav(stream_url.strip(), wav_path, duration_sec=dur)
            return _transcribe_and_push(wav_path, language, title, source, stream_url.strip())
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))


@app.get("/", response_class=HTMLResponse)
def home():
    return """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>NewsRadar — ffmpeg + TinyASR Worker</title>
<style>
  body{font-family:system-ui,-apple-system,sans-serif;background:#f4f8ff;color:#0f172a;margin:0;padding:32px}
  .wrap{max-width:720px;margin:0 auto;display:grid;gap:20px}
  .card{background:#fff;border:1px solid #dbeafe;border-radius:20px;padding:24px;box-shadow:0 4px 16px rgba(37,99,235,.06)}
  h1{margin:0 0 6px;font-size:22px} p{margin:0;color:#64748b;font-size:13px}
  label{display:block;font-size:12px;font-weight:600;margin:12px 0 4px;color:#334155}
  input,select{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #cbd5e1;border-radius:10px;font-size:13px}
  button{margin-top:14px;background:#2563eb;color:#fff;border:0;border-radius:10px;padding:10px 18px;font-weight:600;cursor:pointer}
  button:disabled{opacity:.6}
  pre{background:#eff6ff;border:1px solid #bfdbfe;border-radius:12px;padding:12px;font-size:12px;overflow:auto;white-space:pre-wrap;display:none}
  a{color:#2563eb;text-decoration:none;font-weight:600}
</style></head>
<body><div class="wrap">
  <div class="card">
    <h1>NewsRadar — ffmpeg + TinyASR Worker</h1>
    <p>CPU-only speech-to-text (EN / HI / TA / PA). Automatically sends transcripts to <a href="https://newsradar-beta.vercel.app" target="_blank">newsradar-beta.vercel.app</a>.</p>
  </div>
  <div class="card">
    <strong>1. Upload Audio / Video File</strong>
    <form id="f1">
      <label>Title</label><input name="title" value="Regional News Clip" required>
      <label>Language</label>
      <select name="language"><option value="en">English (en)</option><option value="hi">Hindi (hi)</option><option value="ta">Tamil (ta)</option><option value="pa">Punjabi (pa)</option></select>
      <label>Audio/Video File (.mp3, .wav, .mp4, .m4a)</label><input type="file" name="file" accept="audio/*,video/*" required>
      <button type="submit">Transcribe & Send to NewsRadar</button>
    </form>
    <pre id="o1"></pre>
  </div>
  <div class="card">
    <strong>2. Capture Live Stream URL (.m3u8 / RTMP / YouTube)</strong>
    <form id="f2">
      <label>Title</label><input name="title" value="Live Broadcast Clip" required>
      <label>Stream URL</label><input name="stream_url" placeholder="https://.../live.m3u8" required>
      <label>Language</label>
      <select name="language"><option value="en">English (en)</option><option value="hi">Hindi (hi)</option><option value="ta">Tamil (ta)</option><option value="pa">Punjabi (pa)</option></select>
      <label>Capture Seconds (10–60)</label><input type="number" name="duration_sec" value="25" min="10" max="60">
      <button type="submit">Capture, Transcribe & Send</button>
    </form>
    <pre id="o2"></pre>
  </div>
</div>
<script>
async function bind(fid, oid, url){
  document.getElementById(fid).addEventListener('submit', async (e)=>{
    e.preventDefault();
    const out = document.getElementById(oid);
    const btn = e.target.querySelector('button');
    btn.disabled = true; out.style.display = 'block'; out.textContent = 'Processing with ffmpeg + TinyASR...';
    try{
      const r = await fetch(url, {method:'POST', body:new FormData(e.target)});
      const j = await r.json();
      out.textContent = JSON.stringify(j, null, 2);
    }catch(err){ out.textContent = 'Error: ' + err; }
    btn.disabled = false;
  });
}
bind('f1','o1','/transcribe/file');
bind('f2','o2','/transcribe/stream');
</script></body></html>"""
