# NewsRadar — 24/7 Multilingual Media Monitoring

**Live Demo:** [https://newsradar-beta.vercel.app](https://newsradar-beta.vercel.app)

A full-stack **24/7 multilingual news monitoring & alerting platform** covering **English, Hindi, Tamil & Punjabi** feeds. Built with **Next.js (App Router)**, **FastAPI**, **Google Gemini**, **SQLite (local) / Neon Postgres (Vercel)**, **GitHub Actions Cron**, and **n8n**.

## Architecture
```mermaid
flowchart LR
    C["24/7 Free Cron<br/>(GitHub Actions / n8n)"] --> F["FastAPI (/api/py/ingest/run)"]
    F --> R["Live RSS Feeds<br/>(EN • HI • TA • PA)"]
    R --> G["Gemini Translation & Triage<br/>(Title, Summary, Sentiment, Urgency, Dept)"]
    G --> DB["Auto-Switching DB<br/>SQLite (local) / Neon Postgres (Vercel)"]
    DB --> UI["Responsive Next.js Dashboard<br/>(Feed, Alerts, Analytics, Runs)"]
```

## Key Features
- **Multilingual Ingestion:** Public Google News RSS feeds in **English, Hindi, Tamil, and Punjabi** with SHA-256 deduplication.
- **Gemini Enrichment:** Batched translation into English, 1-sentence summary, `POSITIVE / NEUTRAL / NEGATIVE` sentiment, `LOW → CRITICAL` urgency, and department tagging.
- **Real-Time Alert Queue:** Dedicated view for `HIGH` and `CRITICAL` stories with `Acknowledge` and `Escalate` actions.
- **Auto-Switching Database:** Uses local SQLite (`newsradar.db`) when `DATABASE_URL` is absent; switches automatically to **Neon Postgres** on Vercel.
- **Zero-Cost 24/7 Automation:** Free GitHub Actions cron (`.github/workflows/ingest-cron.yml`) runs every 30 minutes + ready-to-import [`n8n/newsradar-workflow.json`](n8n/newsradar-workflow.json).
- **DevOps Ready:** `Dockerfile` + GitHub Actions CI (`.github/workflows/ci.yml`) + Swagger Docs (`/api/py/docs`).

## Local Setup
```bash
# Add GEMINI_API_KEY in .env.local (optional — heuristic fallback works offline)
npm install
npm run dev
```
