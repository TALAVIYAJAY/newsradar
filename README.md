# NewsRadar

24/7 multilingual news monitoring, translation, summarization, and real-time alerting platform built with **Next.js (App Router)**, **FastAPI**, **Gemini**, and auto-switching **SQLite (local) / Neon Postgres (Vercel)**.

## Local Setup
1. Add your `GEMINI_API_KEY` to `.env.local` (leave blank to run without LLM calls).
2. Database automatically uses local SQLite (`newsradar.db`) when `DATABASE_URL` is not set.

## Vercel Deployment
1. Import `TALAVIYAJAY/newsradar` into Vercel (auto-detects **Next.js**).
2. Add `GEMINI_API_KEY` in **Environment Variables**.
3. Attach free **Neon Postgres** in Vercel **Storage** tab — backend switches to Postgres automatically.
