"use client";

import React, { useEffect, useState } from "react";
import { Activity, Database, ExternalLink, Globe, Radio } from "lucide-react";

interface Health {
  status: string;
  db_mode?: string;
  has_gemini_key?: boolean;
  version?: string;
}

export default function HomePage() {
  const [health, setHealth] = useState<Health>({ status: "checking" });

  useEffect(() => {
    fetch("/api/py/health")
      .then((r) => r.json())
      .then((data) => setHealth(data))
      .catch(() => setHealth({ status: "offline" }));
  }, []);

  return (
    <div className="min-h-screen bg-[#070b14] text-slate-100 flex flex-col">
      <header className="border-b border-white/[0.08] bg-[#0a0f1c]/90 backdrop-blur px-6 py-4">
        <div className="max-w-5xl mx-auto flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 flex items-center justify-center shadow-lg shadow-sky-500/20">
              <Radio className="w-5 h-5 text-white" />
            </div>
            <div>
              <h1 className="text-base font-bold text-white tracking-tight leading-none">
                NewsRadar
              </h1>
              <p className="text-[11px] text-slate-400 mt-1">
                24/7 Multilingual Media Monitoring
              </p>
            </div>
          </div>

          <a
            href="/api/py/docs"
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs text-sky-300 transition"
          >
            API Docs <ExternalLink className="w-3.5 h-3.5" />
          </a>
        </div>
      </header>

      <main className="flex-1 max-w-5xl w-full mx-auto px-6 py-16 flex flex-col items-center justify-center text-center gap-6">
        <span className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-sky-500/10 border border-sky-400/25 text-xs font-medium text-sky-300">
          <Globe className="w-3.5 h-3.5" />
          English • Hindi • Tamil • Punjabi
        </span>

        <h2 className="text-3xl sm:text-4xl font-bold tracking-tight text-white max-w-2xl">
          Real-time multilingual news ingestion, translation &amp; alerting.
        </h2>

        <p className="text-sm text-slate-400 max-w-xl leading-relaxed">
          Starter deployment is live and connected. Next up: automated 24/7 RSS scraping,
          Gemini translation &amp; urgency classification, semantic search, and real-time alerts.
        </p>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 w-full max-w-xl mt-2">
          <div className="rounded-2xl border border-white/[0.08] bg-[#0d1424] p-4 text-left">
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <Activity className="w-4 h-4 text-emerald-400" />
              Backend API
            </div>
            <p className="text-sm font-semibold text-white mt-1.5">
              {health.status === "healthy" ? "Online" : health.status}
            </p>
          </div>
          <div className="rounded-2xl border border-white/[0.08] bg-[#0d1424] p-4 text-left">
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <Database className="w-4 h-4 text-sky-400" />
              Database Mode
            </div>
            <p className="text-sm font-semibold text-white mt-1.5 capitalize">
              {health.db_mode || "Auto"}
            </p>
          </div>
          <div className="rounded-2xl border border-white/[0.08] bg-[#0d1424] p-4 text-left">
            <div className="flex items-center gap-2 text-xs text-slate-400">
              <Radio className="w-4 h-4 text-indigo-400" />
              Gemini Key
            </div>
            <p className="text-sm font-semibold text-white mt-1.5">
              {health.has_gemini_key ? "Configured" : "Not Set"}
            </p>
          </div>
        </div>
      </main>
    </div>
  );
}
