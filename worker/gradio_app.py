"""
NewsRadar — Free Hugging Face Spaces Worker (Gradio + ZeroGPU).
Uses ffmpeg + TinyASR (EN / HI / TA / PA) and pushes transcripts straight
to your live Vercel + Neon Postgres dashboard:
  https://newsradar-beta.vercel.app/api/py/ingest/transcript
"""

import json
import os
import subprocess
import tempfile
import time

import gradio as gr
import httpx
import spaces

try:
    from tinyasr import Model as TinyASRModel
except Exception:
    TinyASRModel = None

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

_MODEL_CACHE = {}


def _get_model(lang: str):
    if TinyASRModel is None:
        raise RuntimeError("tinyasr package failed to install.")
    pack_id = MODEL_PACK_BY_LANG.get(lang, "en-es-it-pt")
    if pack_id not in _MODEL_CACHE:
        _MODEL_CACHE[pack_id] = TinyASRModel(pack_id, threads=2)
    return _MODEL_CACHE[pack_id]


def _extract_wav(input_path: str, out_wav: str, max_sec: int = 90):
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", input_path, "-t", str(max_sec), "-vn", "-ac", "1", "-ar", "16000", out_wav],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0 or not os.path.exists(out_wav):
        raise RuntimeError(f"ffmpeg error: {proc.stderr[-250:]}")


def _resolve_stream(url: str) -> str:
    low = url.lower()
    if "youtube.com" in low or "youtu.be" in low:
        proc = subprocess.run(
            ["yt-dlp", "-f", "bestaudio/best", "-g", url],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise RuntimeError(f"yt-dlp error: {proc.stderr[-200:]}")
        return proc.stdout.strip().splitlines()[0]
    return url


def _push_to_newsradar(title: str, transcript: str, language: str, source: str, url: str = None):
    payload = {
        "title": (title or "Regional News Clip")[:300],
        "transcript": transcript[:2500],
        "language": language,
        "source": source[:120],
        "url": url,
    }
    with httpx.Client(timeout=25.0) as client:
        resp = client.post(NEWSRADAR_API_URL, json=payload)
        if resp.status_code >= 400:
            raise RuntimeError(f"NewsRadar API error ({resp.status_code}): {resp.text[:220]}")
        return resp.json()


@spaces.GPU(duration=60)
def transcribe_file(audio_path: str, language: str, title: str):
    if not audio_path:
        return "Please upload an audio or video file.", "{}"
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = os.path.join(tmp, "audio.wav")
        _extract_wav(audio_path, wav_path)
        t0 = time.perf_counter()
        result = _get_model(language).transcribe(wav_path, language=language)
        text = (getattr(result, "text", "") or "").strip()
        ms = int((time.perf_counter() - t0) * 1000)
        if not text:
            return "No speech detected.", "{}"
        saved = _push_to_newsradar(title, text, language, "TinyASR Worker (HF)")
        return f"Done in {ms} ms!\n\n{text}", json.dumps(saved, indent=2)


@spaces.GPU(duration=60)
def transcribe_stream(stream_url: str, language: str, title: str, duration_sec: int):
    if not stream_url or not stream_url.strip():
        return "Please paste a .m3u8 / RTMP / YouTube URL.", "{}"
    dur = max(10, min(60, int(duration_sec or 25)))
    with tempfile.TemporaryDirectory() as tmp:
        wav_path = os.path.join(tmp, "stream.wav")
        resolved = _resolve_stream(stream_url.strip())
        proc = subprocess.run(
            ["ffmpeg", "-y", "-i", resolved, "-t", str(dur), "-vn", "-ac", "1", "-ar", "16000", wav_path],
            capture_output=True, text=True, timeout=dur + 45,
        )
        if proc.returncode != 0 or not os.path.exists(wav_path):
            return f"ffmpeg stream error: {proc.stderr[-250:]}", "{}"
        t0 = time.perf_counter()
        result = _get_model(language).transcribe(wav_path, language=language)
        text = (getattr(result, "text", "") or "").strip()
        ms = int((time.perf_counter() - t0) * 1000)
        if not text:
            return "No speech detected in stream.", "{}"
        saved = _push_to_newsradar(title, text, language, "Live Stream (ffmpeg + TinyASR)", stream_url.strip())
        return f"Captured {dur}s & transcribed in {ms} ms!\n\n{text}", json.dumps(saved, indent=2)


with gr.Blocks(title="NewsRadar — ffmpeg + TinyASR Worker") as demo:
    gr.Markdown(
        "# NewsRadar — `ffmpeg` + TinyASR Worker\n"
        "Transcribe **English, Hindi, Tamil, or Punjabi** news clips/streams and auto-send to "
        "[newsradar-beta.vercel.app](https://newsradar-beta.vercel.app)."
    )
    with gr.Tab("Upload Audio / Video"):
        f_file = gr.File(label="Audio/Video File (.mp3, .wav, .mp4, .m4a)", type="filepath")
        f_lang = gr.Dropdown(["en", "hi", "ta", "pa"], value="en", label="Language")
        f_title = gr.Textbox(value="Regional News Clip", label="Title")
        f_btn = gr.Button("Transcribe & Send to NewsRadar", variant="primary")
        f_out = gr.Textbox(label="Transcript", lines=8)
        f_json = gr.Code(label="Saved in NewsRadar (Neon Postgres)", language="json")
        f_btn.click(transcribe_file, [f_file, f_lang, f_title], [f_out, f_json])

    with gr.Tab("Live Stream URL (.m3u8 / RTMP / YouTube)"):
        s_url = gr.Textbox(placeholder="https://.../live.m3u8", label="Stream URL")
        s_lang = gr.Dropdown(["en", "hi", "ta", "pa"], value="en", label="Language")
        s_title = gr.Textbox(value="Live Broadcast Clip", label="Title")
        s_dur = gr.Slider(10, 60, value=25, step=5, label="Capture Seconds")
        s_btn = gr.Button("Capture, Transcribe & Send", variant="primary")
        s_out = gr.Textbox(label="Transcript", lines=8)
        s_json = gr.Code(label="Saved in NewsRadar (Neon Postgres)", language="json")
        s_btn.click(transcribe_stream, [s_url, s_lang, s_title, s_dur], [s_out, s_json])

demo.launch()
