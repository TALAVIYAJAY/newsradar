---
title: NewsRadar TinyASR Worker
emoji: 🎙️
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
---

# NewsRadar — `ffmpeg` + TinyASR Docker Worker

Standalone CPU-only speech-to-text worker for **English, Hindi, Tamil, and Punjabi**.
- Captures audio from uploaded files or live streams (`.m3u8`, RTMP, YouTube Live) via `ffmpeg`.
- Transcribes locally on CPU with [TinyASR](https://tinyasr.org/) (Apache 2.0, ~35 MB per pack).
- Pushes transcripts straight to `POST https://newsradar-beta.vercel.app/api/py/ingest/transcript`.

The exact same `Dockerfile` deploys to **Hugging Face Spaces (free, no card)** or **Azure Container Apps**.
