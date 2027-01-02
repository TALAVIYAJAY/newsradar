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
import subprocess
import tempfile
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

NEWSRADAR_API_URL = os.getenv(
    "NEWSRADAR_API_URL",
    "https://newsradar-beta.vercel.app/api/py/ingest/transcript",
)

MODEL_PACK_BY_LANG = {
    "en": "en-es-it-pt",
    "hi": "hi-mr-ur",
    "ta": "ta-te-kn-ml",
    "pa": "gu-bn-pa-si-or-as",
}

app = FastAPI(title="NewsRadar Real-Time ffmpeg + TinyASR Worker", version="2.0.0")
_MODEL_CACHE: Dict[str, object] = {}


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
    title: str, transcript: str, language: str, source: str, url: Optional[str] = None
) -> dict:
    payload = {
        "title": (title or "Live Broadcast Clip")[:300],
        "transcript": transcript.strip()[:2500],
        "language": language,
        "source": source[:120],
        "url": url or None,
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
        language = str(init_msg.get("language") or "en").strip().lower()
        title = str(init_msg.get("title") or "Live Broadcast Stream").strip()
        if not stream_url:
            await ws.send_json({"type": "error", "text": "Please provide a stream URL."})
            return
        if language not in MODEL_PACK_BY_LANG:
            language = "en"

        await ws.send_json({"type": "status", "text": "Loading TinyASR model pack..."})
        model = await asyncio.to_thread(_get_model, language)

        await ws.send_json({"type": "status", "text": "Resolving stream URL..."})
        resolved_url = await asyncio.to_thread(_resolve_stream_url, stream_url)

        stop_task = asyncio.create_task(listen_for_stop())

        # Mode A: Native real-time TinyASR streaming session (gapless!)
        if hasattr(model, "session"):
            await ws.send_json({"type": "status", "text": "LIVE (native ffmpeg PCM -> TinyASR session)"})
            ff_proc = subprocess.Popen(
                [
                    "ffmpeg", "-loglevel", "error", "-reconnect", "1", "-reconnect_streamed", "1",
                    "-i", resolved_url,
                    "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            chunk_bytes = 8000 * 4  # 0.5s of 16 kHz mono float32 PCM
            with model.session(language) as session:
                while not stop_event.is_set():
                    data = await asyncio.to_thread(ff_proc.stdout.read, chunk_bytes)
                    if not data:
                        break
                    samples = np.frombuffer(data, dtype=np.float32)
                    events = await asyncio.to_thread(session.push, samples)
                    for ev in events or []:
                        kind, text = _extract_event_info(ev)
                        if not text:
                            continue
                        if "commit" in kind or "final" in kind:
                            committed_lines.append(text)
                            latest_partial = ""
                            await ws.send_json({"type": "commit", "text": text})
                        elif "partial" in kind or "replace" in kind:
                            latest_partial = text
                            await ws.send_json({"type": "partial", "text": text})

                for ev in await asyncio.to_thread(session.finish) or []:
                    _, text = _extract_event_info(ev)
                    if text:
                        committed_lines.append(text)
                        await ws.send_json({"type": "commit", "text": text})
        else:
            # Mode B: Single continuous ffmpeg pipe -> non-overlapping 8s WAV chunks
            # (Zero HLS segment overlap, zero repeated sentences, zero CDN reconnect delay!)
            await ws.send_json({"type": "status", "text": "LIVE (continuous ffmpeg pipe -> TinyASR)"})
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
            chunk_bytes = 16000 * 2 * 8  # Exact 8 seconds of 16 kHz mono 16-bit PCM
            chunk_idx = 0
            while not stop_event.is_set():
                buf = bytearray()
                while len(buf) < chunk_bytes and not stop_event.is_set():
                    piece = await asyncio.to_thread(ff_proc.stdout.read, chunk_bytes - len(buf))
                    if not piece:
                        break
                    buf.extend(piece)
                if not buf:
                    break
                chunk_idx += 1
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
                    wav_path = tf.name
                try:
                    with wave.open(wav_path, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(16000)
                        wf.writeframes(bytes(buf))
                    result = await asyncio.to_thread(model.transcribe, wav_path, language=language)
                    text = (getattr(result, "text", "") or "").strip()
                    if text:
                        committed_lines.append(text)
                        await ws.send_json({"type": "commit", "text": text, "chunk": chunk_idx})
                finally:
                    if os.path.exists(wav_path):
                        os.remove(wav_path)

        stop_task.cancel()
        if ff_proc and ff_proc.poll() is None:
            ff_proc.terminate()

        if latest_partial:
            committed_lines.append(latest_partial)

        # Save rolling last ~60s (last 2,500 chars) as 1 row in NewsRadar Neon Postgres
        final_text = " ".join(committed_lines).strip()[-2500:]
        if final_text:
            try:
                await ws.send_json({"type": "status", "text": "Saving rolling 60s window to NewsRadar..."})
                saved = await asyncio.to_thread(
                    _push_to_newsradar,
                    title,
                    final_text,
                    language,
                    "Live Stream (Docker ffmpeg + TinyASR)",
                    stream_url,
                )
                await ws.send_json({"type": "saved", "text": final_text, "newsradar": saved})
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
      <button id="stopBtn" class="stop" disabled>Stop & Save 60s</button>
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
    statusEl.textContent = 'Stopping & saving rolling 60s window...';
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
