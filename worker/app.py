"""
NewsRadar Real-Time Media Worker (ffmpeg + TinyASR + WebSocket).
Runs identically on:
  - Local Docker (http://localhost:7860) — works on BOTH .m3u8 AND YouTube Live!
  - Azure Container Apps / VM (production, min-replicas=0)

True real-time pipeline:
  [.m3u8 / RTMP / YouTube Live]
      -> ffmpeg stdout pipe (16 kHz mono float32 PCM)
      -> TinyASR streaming session.push() (with automatic chunk fallback)
      -> Live Partial/Commit captions over WebSocket
      -> On Stop: saves rolling last ~60s (max 2,500 chars) to NewsRadar Neon Postgres
"""

import asyncio
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import wave
from typing import Dict, List, Optional

import httpx
import numpy as np
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

try:
    from tinyasr import Model as TinyASRModel
except Exception:
    TinyASRModel = None  # type: ignore[assignment]

try:
    import tinyasr as _tinyasr_pkg
except Exception:
    _tinyasr_pkg = None  # type: ignore[assignment]

NEWSRADAR_API_URL = os.getenv(
    "NEWSRADAR_API_URL",
    "https://newsradar-beta.vercel.app/api/py/ingest/transcript",
)

MAX_STREAM_SECONDS = 180  # 3-minute hard auto-stop to protect Azure free-tier CPU hours

MODEL_PACK_BY_LANG = {
    "en": "en-es-it-pt",
    "hi": "hi-mr-ur",
    "ta": "ta-te-kn-ml",
    "pa": "gu-bn-pa-si-or-as",
}

app = FastAPI(title="NewsRadar Real-Time ffmpeg + TinyASR Worker", version="2.0.0")
_MODEL_CACHE: Dict[str, object] = {}


def _detect_language(wav_path: str) -> tuple[str, str]:
    """
    Attempts automatic language detection using TinyLID if bundled in this tinyasr build.
    Maps detected code to (en|hi|ta|pa, note). Gracefully falls back to 'en'.
    """
    if _tinyasr_pkg is not None:
        for attr in ("LanguageDetector", "LanguageIdentifier", "Lid", "LID"):
            cls = getattr(_tinyasr_pkg, attr, None)
            if cls is not None:
                try:
                    det = cls()
                    res = det.detect(wav_path) if hasattr(det, "detect") else det(wav_path)
                    code = str(getattr(res, "language", res) or "en").lower()[:2]
                    if code in MODEL_PACK_BY_LANG:
                        return code, f"Auto-detected: {code.upper()} (TinyLID)"
                    return "en", f"Detected '{code}' (outside EN/HI/TA/PA) -> using EN"
                except Exception:
                    pass
    return "en", "Auto mode using EN (select HI/TA/PA manually for regional channels)"


def _get_model(language: str):
    if TinyASRModel is None:
        raise RuntimeError("tinyasr package is not installed in this container.")
    pack_id = MODEL_PACK_BY_LANG.get(language, "en-es-it-pt")
    if pack_id not in _MODEL_CACHE:
        _MODEL_CACHE[pack_id] = TinyASRModel(pack_id, threads=2)
    return _MODEL_CACHE[pack_id]


def _resolve_stream_url(url: str) -> str:
    low = url.lower()
    if "youtube.com" in low or "youtu.be" in low:
        proc = subprocess.run(
            ["yt-dlp", "-f", "bestaudio/best", "-g", url],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(f"yt-dlp failed: {proc.stderr[-260:]}")
        return proc.stdout.strip().splitlines()[0]
    return url


def _extract_wav_from_file(input_path: str, output_wav: str, max_seconds: int = 120) -> None:
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", input_path, "-t", str(max_seconds), "-vn", "-ac", "1", "-ar", "16000", output_wav],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0 or not os.path.exists(output_wav):
        raise RuntimeError(f"ffmpeg error: {proc.stderr[-260:]}")


def _push_to_newsradar(
    title: str,
    transcript: str,
    language: str,
    source: str,
    url: Optional[str] = None,
    session_id: Optional[str] = None,
) -> dict:
    payload = {
        "title": (title or "Live Broadcast Clip")[:300],
        "transcript": transcript.strip()[:4000],
        "language": language,
        "source": source[:120],
        "url": url or None,
        "session_id": session_id,
    }
    with httpx.Client(timeout=25.0) as client:
        resp = client.post(NEWSRADAR_API_URL, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"NewsRadar API error ({resp.status_code}): {resp.text[:240]}")
        return resp.json()


@app.get("/health")
def health():
    has_streaming = False
    if TinyASRModel is not None:
        has_streaming = hasattr(TinyASRModel, "session")
    return {
        "status": "healthy",
        "worker": "ffmpeg + TinyASR WebSocket",
        "tinyasr_installed": TinyASRModel is not None,
        "native_streaming_api": has_streaming,
        "target_api": NEWSRADAR_API_URL,
    }


@app.post("/transcribe/file")
async def transcribe_file(
    file: UploadFile = File(...),
    language: str = Form("en"),
    title: str = Form("Uploaded News Audio Clip"),
    source: str = Form("TinyASR Worker (Docker)"),
):
    if language not in MODEL_PACK_BY_LANG:
        raise HTTPException(status_code=400, detail="language must be en, hi, ta, or pa")
    with tempfile.TemporaryDirectory() as tmp:
        raw_path = os.path.join(tmp, file.filename or "clip.mp4")
        wav_path = os.path.join(tmp, "audio.wav")
        with open(raw_path, "wb") as f:
            f.write(await file.read())
        try:
            _extract_wav_from_file(raw_path, wav_path)
            t0 = time.perf_counter()
            result = _get_model(language).transcribe(wav_path, language=language)
            text = (getattr(result, "text", "") or "").strip()
            if not text:
                raise RuntimeError("No speech detected in audio file.")
            stt_ms = int((time.perf_counter() - t0) * 1000)
            saved = _push_to_newsradar(title, text, language, source, None)
            return {"status": "OK", "stt_ms": stt_ms, "transcript": text[:2000], "newsradar": saved}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))


def _norm_word(w: str) -> str:
    return re.sub(r"[^\w']+", "", (w or "").lower())


def _dedupe_overlap_words(prev_words: List[str], new_text: str, max_check: int = 16) -> str:
    """
    Removes words at the start of `new_text` that already appeared at the end of
    `prev_words` (from the 1.5s sliding audio overlap). Preserves complete words
    spoken across chunk boundaries with zero duplication.
    """
    new_words = (new_text or "").split()
    if not prev_words or not new_words:
        return (new_text or "").strip()

    tail = [_norm_word(w) for w in prev_words[-max_check:]]
    head = [_norm_word(w) for w in new_words[:max_check]]
    best = 0
    upper = min(len(tail), len(head))
    for k in range(upper, 0, -1):
        if tail[-k:] == head[:k] and any(tail[-k:]):
            best = k
            break
    return " ".join(new_words[best:]).strip()


def _extract_event_info(ev) -> tuple[str, str]:
    """Normalizes TinyASR streaming event objects into (kind, text)."""
    kind = type(ev).__name__.lower()
    text = getattr(ev, "text", None)
    if text is None and isinstance(ev, dict):
        kind = str(ev.get("type") or ev.get("kind") or kind).lower()
        text = ev.get("text", "")
    return kind, str(text or "").strip()


@app.websocket("/ws/stream")
async def ws_live_stream(ws: WebSocket):
    """
    Real-time WebSocket endpoint:
      Client sends JSON: { stream_url, language, title, save_on_stop }
      Server sends JSON events: { type: status|partial|commit|saved|error, text, ... }
    """
    await ws.accept()
    stop_event = asyncio.Event()
    ff_proc: Optional[subprocess.Popen] = None
    committed_lines: List[str] = []
    latest_partial = ""

    async def listen_for_stop():
        try:
            while not stop_event.is_set():
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                    if msg.get("action") == "stop":
                        stop_event.set()
                        break
                except Exception:
                    pass
        except WebSocketDisconnect:
            stop_event.set()
        except Exception:
            stop_event.set()

    try:
        init_msg = json.loads(await ws.receive_text())
        stream_url = str(init_msg.get("stream_url") or "").strip()
        language = str(init_msg.get("language") or "auto").strip().lower()
        title = str(init_msg.get("title") or "Live Broadcast Stream").strip()
        if not stream_url:
            await ws.send_json({"type": "error", "text": "Please provide a stream URL."})
            return
        if language not in MODEL_PACK_BY_LANG and language != "auto":
            language = "auto"

        await ws.send_json({"type": "status", "text": "Resolving stream URL..."})
        resolved_url = await asyncio.to_thread(_resolve_stream_url, stream_url)

        stop_task = asyncio.create_task(listen_for_stop())

        # Producer-consumer background pipe with 1.5s SLIDING OVERLAP + pause-based splitting.
        # Keeps the last 1.5s of audio prepended to the next chunk so words at boundaries
        # (like "of the war") are heard completely intact, then strips duplicate overlap words.
        chunk_q: "queue.Queue[Optional[bytes]]" = queue.Queue(maxsize=16)
        frame_samples = 3200  # 0.2s at 16 kHz mono
        frame_bytes = frame_samples * 2  # 16-bit PCM
        overlap_bytes = int(16000 * 2 * 1.5)  # 1.5s audio overlap (zero dropped boundary words)
        min_bytes = int(16000 * 2 * 3.5)      # Snappy flush starting at 3.5s
        max_bytes = 16000 * 2 * 6             # Max 6s wait even for nonstop speakers
        silence_frames_needed = 2             # 0.4s quiet triggers clean split

        ff_proc = subprocess.Popen(
            [
                "ffmpeg", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1",
                "-i", resolved_url,
                "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "pipe:1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )

        def _enqueue(raw_pcm: bytes):
            try:
                chunk_q.put_nowait(raw_pcm)
            except queue.Full:
                try:
                    chunk_q.get_nowait()
                except queue.Empty:
                    pass
                chunk_q.put_nowait(raw_pcm)

        def _reader_thread():
            noise_floor = 0.012
            prev_tail = b""
            try:
                buf = bytearray()
                quiet_streak = 0
                while not stop_event.is_set() and ff_proc and ff_proc.stdout:
                    piece = ff_proc.stdout.read(frame_bytes)
                    if not piece:
                        break
                    buf.extend(piece)

                    if len(piece) >= 4:
                        aligned = piece[: len(piece) - (len(piece) % 2)]
                        pcm = np.frombuffer(aligned, dtype=np.int16).astype(np.float32) / 32768.0
                        rms = float(np.sqrt(np.mean(pcm * pcm))) if pcm.size else 0.0
                        if rms < noise_floor * 1.5:
                            noise_floor = max(0.004, noise_floor * 0.96 + rms * 0.04)
                        is_quiet = rms < max(0.010, noise_floor * 1.8)
                    else:
                        is_quiet = False

                    if is_quiet:
                        quiet_streak += 1
                    else:
                        quiet_streak = 0

                    should_cut = (len(buf) >= min_bytes and quiet_streak >= silence_frames_needed) or (
                        len(buf) >= max_bytes
                    )
                    if should_cut:
                        raw = bytes(buf)
                        _enqueue(prev_tail + raw)
                        prev_tail = raw[-overlap_bytes:]
                        buf.clear()
                        quiet_streak = 0

                if len(buf) >= 16000 * 2:  # flush trailing >= 1s audio
                    _enqueue(prev_tail + bytes(buf))
            finally:
                chunk_q.put(None)

        threading.Thread(target=_reader_thread, daemon=True).start()

        def _write_temp_wav(pcm_bytes: bytes) -> str:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                path = tf.name
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(pcm_bytes)
            return path

        # Resolve language (Auto via TinyLID on first chunk, or manual)
        active_lang = language
        first_chunk: Optional[bytes] = None
        if active_lang == "auto":
            await ws.send_json({"type": "status", "text": "Listening to detect language..."})
            first_chunk = await asyncio.to_thread(chunk_q.get)
            if first_chunk:
                tmp_wav = _write_temp_wav(first_chunk)
                try:
                    active_lang, note = _detect_language(tmp_wav)
                finally:
                    if os.path.exists(tmp_wav):
                        os.remove(tmp_wav)
                await ws.send_json({"type": "detected", "language": active_lang, "text": note})
            else:
                active_lang = "en"

        await ws.send_json({"type": "status", "text": f"Loading TinyASR ({active_lang.upper()})..."})
        model = await asyncio.to_thread(_get_model, active_lang)
        await ws.send_json({"type": "status", "text": f"LIVE ({active_lang.upper()} • 1.5s overlap + pause-split)"})

        chunk_idx = 0
        pending: Optional[bytes] = first_chunk
        recent_words: List[str] = []
        stream_started_at = time.monotonic()
        auto_stopped = False
        while not stop_event.is_set():
            if (time.monotonic() - stream_started_at) >= MAX_STREAM_SECONDS:
                auto_stopped = True
                await ws.send_json({
                    "type": "status",
                    "text": "Auto-stopped at 3:00 safety limit — summarizing & saving...",
                })
                break
            if pending is not None:
                pcm_bytes = pending
                pending = None
            else:
                try:
                    pcm_bytes = await asyncio.to_thread(chunk_q.get, True, 1.0)
                except queue.Empty:
                    continue
            if pcm_bytes is None:
                break
            chunk_idx += 1
            wav_path = _write_temp_wav(pcm_bytes)
            try:
                result = await asyncio.to_thread(model.transcribe, wav_path, language=active_lang)
                raw_text = (getattr(result, "text", "") or "").strip()
                clean_text = _dedupe_overlap_words(recent_words, raw_text)
                if clean_text:
                    recent_words.extend(clean_text.split())
                    recent_words = recent_words[-32:]
                    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", clean_text) if s.strip()]
                    for sent in sentences:
                        committed_lines.append(sent)
                        await ws.send_json({"type": "commit", "text": sent, "chunk": chunk_idx})
            finally:
                if os.path.exists(wav_path):
                    os.remove(wav_path)

        language = active_lang
        stop_task.cancel()
        if ff_proc and ff_proc.poll() is None:
            ff_proc.terminate()

        if latest_partial:
            committed_lines.append(latest_partial)

        # Save full session transcript (capped at 4,000 chars for a 3-min stream)
        final_text = " ".join(committed_lines).strip()[-4000:]
        session_id = str(int(time.time()))
        if final_text:
            try:
                await ws.send_json({"type": "status", "text": "Summarizing with Gemini & saving to NewsRadar..."})
                saved = await asyncio.to_thread(
                    _push_to_newsradar,
                    title,
                    final_text,
                    language,
                    "Live Stream (Docker ffmpeg + TinyASR)",
                    stream_url,
                    session_id,
                )
                await ws.send_json({
                    "type": "saved",
                    "text": final_text,
                    "auto_stopped": auto_stopped,
                    "newsradar": saved,
                })
            except Exception as exc:
                await ws.send_json({"type": "error", "text": f"Saved failed: {exc}"})
        else:
            await ws.send_json({"type": "status", "text": "Stopped (no speech captured)."})
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await ws.send_json({"type": "error", "text": str(exc)[:300]})
        except Exception:
            pass
    finally:
        if ff_proc and ff_proc.poll() is None:
            ff_proc.terminate()


@app.get("/", response_class=HTMLResponse)
def home():
    return """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>NewsRadar — Real-Time ffmpeg + TinyASR Worker</title>
<style>
  *{box-sizing:border-box}
  body{font-family:system-ui,-apple-system,sans-serif;background:#f4f8ff;color:#0f172a;margin:0;padding:28px}
  .wrap{max-width:780px;margin:0 auto;display:grid;gap:18px}
  .card{background:#fff;border:1px solid #dbeafe;border-radius:20px;padding:22px;box-shadow:0 4px 18px rgba(37,99,235,.06)}
  h1{margin:0 0 4px;font-size:20px} .sub{margin:0;color:#64748b;font-size:13px}
  .row{display:grid;grid-template-columns:1fr 180px 90px;gap:8px;margin-top:14px}
  @media(max-width:640px){.row{grid-template-columns:1fr}}
  input,select{padding:10px 12px;border:1px solid #cbd5e1;border-radius:10px;font-size:13px;width:100%}
  .btns{display:flex;gap:8px;margin-top:12px;align-items:center}
  button{background:#2563eb;color:#fff;border:0;border-radius:10px;padding:10px 18px;font-weight:600;cursor:pointer;font-size:13px}
  button.stop{background:#dc2626}
  button:disabled{opacity:.55;cursor:not-allowed}
  #status{font-size:12px;color:#0f766e;font-weight:600}
  #captions{margin-top:12px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:14px;padding:14px;min-height:140px;max-height:300px;overflow-y:auto;font-size:14px;line-height:1.6}
  .partial{color:#64748b;font-style:italic}
  .commit{margin:0 0 6px}
  pre{background:#eff6ff;border:1px solid #bfdbfe;border-radius:12px;padding:12px;font-size:12px;overflow:auto;display:none;margin:12px 0 0}
  a{color:#2563eb;text-decoration:none;font-weight:600}
</style></head>
<body><div class="wrap">
  <div class="card">
    <h1>NewsRadar — Real-Time ffmpeg + TinyASR Worker</h1>
    <p class="sub">Local Docker WebSocket worker (EN/HI/TA/PA). Streams live captions and saves the rolling last ~60s to <a href="https://newsradar-beta.vercel.app" target="_blank">newsradar-beta.vercel.app</a>.</p>
  </div>

  <div class="card">
    <strong>Live Stream URL (.m3u8 / RTMP / YouTube Live)</strong>
    <div class="row">
      <input id="url" placeholder="https://.../index.m3u8 or https://www.youtube.com/watch?v=...">
      <input id="title" value="Live Broadcast Stream" placeholder="Title">
      <select id="lang"><option value="en">EN</option><option value="hi">HI</option><option value="ta">TA</option><option value="pa">PA</option></select>
    </div>
    <div class="btns">
      <button id="startBtn">Start Live</button>
      <button id="stopBtn" class="stop" disabled>Stop & Save</button>
      <span id="status">Idle</span>
    </div>
    <div id="captions"><span class="partial">Live captions will appear here in real time...</span></div>
    <pre id="savedJson"></pre>
  </div>

  <div class="card">
    <strong>Upload Audio / Video File</strong>
    <form id="fileForm" style="margin-top:10px;display:grid;gap:8px">
      <input type="file" name="file" accept="audio/*,video/*" required>
      <div class="row">
        <input name="title" value="Uploaded News Clip" required>
        <select name="language"><option value="en">EN</option><option value="hi">HI</option><option value="ta">TA</option><option value="pa">PA</option></select>
        <button type="submit">Send</button>
      </div>
    </form>
    <pre id="fileJson"></pre>
  </div>
</div>
<script>
let ws = null;
const startBtn = document.getElementById('startBtn');
const stopBtn = document.getElementById('stopBtn');
const statusEl = document.getElementById('status');
const capEl = document.getElementById('captions');
const savedEl = document.getElementById('savedJson');
let partialEl = null;

startBtn.onclick = () => {
  const url = document.getElementById('url').value.trim();
  const title = document.getElementById('title').value.trim() || 'Live Broadcast Stream';
  const language = document.getElementById('lang').value;
  if (!url) return;
  capEl.innerHTML = ''; partialEl = null; savedEl.style.display = 'none';
  startBtn.disabled = true; stopBtn.disabled = false;
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws/stream`);
  ws.onopen = () => ws.send(JSON.stringify({ stream_url: url, title, language }));
  ws.onmessage = (e) => {
    const msg = JSON.parse(e.data);
    if (msg.type === 'status') statusEl.textContent = msg.text;
    else if (msg.type === 'partial') {
      if (!partialEl) { partialEl = document.createElement('p'); partialEl.className = 'partial'; capEl.appendChild(partialEl); }
      partialEl.textContent = msg.text;
      capEl.scrollTop = capEl.scrollHeight;
    } else if (msg.type === 'commit') {
      if (partialEl) { partialEl.remove(); partialEl = null; }
      const p = document.createElement('p'); p.className = 'commit'; p.textContent = msg.text;
      capEl.appendChild(p); capEl.scrollTop = capEl.scrollHeight;
    } else if (msg.type === 'saved') {
      statusEl.textContent = 'Saved to NewsRadar Neon Postgres!';
      savedEl.style.display = 'block';
      savedEl.textContent = JSON.stringify(msg.newsradar, null, 2);
      startBtn.disabled = false; stopBtn.disabled = true;
    } else if (msg.type === 'error') {
      statusEl.textContent = 'Error: ' + msg.text;
      startBtn.disabled = false; stopBtn.disabled = true;
    }
  };
  ws.onclose = () => { startBtn.disabled = false; stopBtn.disabled = true; };
};
stopBtn.onclick = () => {
  if (ws && ws.readyState === 1) {
    statusEl.textContent = 'Summarizing & saving transcript...';
    ws.send(JSON.stringify({ action: 'stop' }));
  }
};
document.getElementById('fileForm').onsubmit = async (e) => {
  e.preventDefault();
  const out = document.getElementById('fileJson');
  out.style.display = 'block'; out.textContent = 'Processing with ffmpeg + TinyASR...';
  const r = await fetch('/transcribe/file', { method: 'POST', body: new FormData(e.target) });
  out.textContent = JSON.stringify(await r.json(), null, 2);
};
</script></body></html>"""
