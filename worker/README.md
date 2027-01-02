# NewsRadar — Real-Time `ffmpeg` + TinyASR Docker Worker

Standalone CPU-only WebSocket worker for **English, Hindi, Tamil, and Punjabi** live broadcast transcription.

- Pipes audio continuously from `.m3u8` / RTMP / YouTube Live via **`ffmpeg`** (`s16le pipe:1`) into non-overlapping 8-second chunks.
- Transcribes locally on CPU with **[TinyASR](https://tinyasr.org/)** (Apache 2.0, ~35 MB per pack, cached in `/home/user/.cache/tinyasr`).
- Streams live captions over **`WebSocket /ws/stream`**.
- On Stop, saves the rolling last ~60s (max 2,500 chars) straight to `POST https://newsradar-beta.vercel.app/api/py/ingest/transcript`.

## Run Locally (Docker)
```bash
docker build -t newsradar-worker:latest ./worker
docker run -d --name newsradar-worker -p 7865:7860 -v newsradar_tinyasr_cache:/home/user/.cache newsradar-worker:latest
```
Open `http://localhost:7865`.

## Production (Azure Container Apps — Scale to Zero)
Deploy this exact `Dockerfile` with **`min-replicas: 0`** and env var `NEWSRADAR_API_URL=https://newsradar-beta.vercel.app/api/py/ingest/transcript`.
