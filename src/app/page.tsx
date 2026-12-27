"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Clock,
  Database,
  ExternalLink,
  Globe,
  Loader2,
  MapPin,
  Newspaper,
  Play,
  Radio,
  RefreshCw,
  Search,
  Send,
  Sparkles,
  Video,
  X,
} from "lucide-react";

type View = "feed" | "alerts" | "analytics" | "runs";

interface Article {
  id: number;
  source: string;
  language: string;
  original_title: string;
  english_title: string;
  summary: string;
  url: string;
  sentiment: string;
  urgency: string;
  department: string;
  alert_reason: string;
  alert_status: string;
  source_type?: string;
  transcript_status?: string;
  transcript_text?: string;
  location?: string;
  entities?: string;
  published_at: string;
  created_at: string;
}

interface WebhookLog {
  id: number;
  event_type: string;
  article_title: string;
  urgency: string;
  target_url: string;
  signature: string;
  delivery_status: string;
  http_status: number;
  response_note: string;
  created_at: string;
}

interface IngestionRun {
  id: number;
  status: string;
  trigger_source?: string;
  fetched_count: number;
  new_count: number;
  updated_count?: number;
  skipped_count?: number;
  alert_count: number;
  languages: string;
  duration_ms: number;
  created_at: string;
}

interface Stats {
  total_articles: number;
  open_alerts: number;
  by_language: Record<string, number>;
  by_sentiment: Record<string, number>;
  by_department: Record<string, number>;
  by_source_type?: Record<string, number>;
  by_location?: Record<string, number>;
  recent_runs?: IngestionRun[];
  last_run: IngestionRun | null;
  lock?: { active: boolean; locked_by: string };
  db_mode: string;
}

interface Health {
  status: string;
  db_mode?: string;
  has_gemini_key?: boolean;
}

interface StepPreview {
  title: string;
  source: string;
  urgency: string;
  action: string;
}

interface LiveProgress {
  open: boolean;
  running: boolean;
  percent: number;
  currentLabel: string;
  completedLangs: string[];
  fetched: number;
  added: number;
  updated: number;
  skipped: number;
  alerts: number;
  previews: StepPreview[];
  error: string | null;
}

const LANG_ORDER: Array<{ code: string; label: string }> = [
  { code: "en", label: "English" },
  { code: "hi", label: "Hindi" },
  { code: "ta", label: "Tamil" },
  { code: "pa", label: "Punjabi" },
];

const LANG_LABEL: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  ta: "Tamil",
  pa: "Punjabi",
};

const SOURCE_TYPE_LABEL: Record<string, string> = {
  NEWS_RSS: "News RSS",
  YOUTUBE: "YouTube",
};

const SENTIMENT_STYLE: Record<string, string> = {
  POSITIVE: "bg-emerald-500/15 text-emerald-300 border-emerald-500/25",
  NEUTRAL: "bg-slate-700/50 text-slate-300 border-slate-600/30",
  NEGATIVE: "bg-rose-500/15 text-rose-300 border-rose-500/25",
};

const URGENCY_STYLE: Record<string, string> = {
  CRITICAL: "bg-rose-500/25 text-rose-200 border-rose-500/40",
  HIGH: "bg-amber-500/20 text-amber-200 border-amber-500/35",
  MEDIUM: "bg-sky-500/15 text-sky-300 border-sky-500/25",
  LOW: "bg-white/[0.05] text-slate-400 border-white/[0.08]",
};

function BarBreakdown({
  title,
  data,
  colorClass,
  labelMap,
}: {
  title: string;
  data: Record<string, number>;
  colorClass: string;
  labelMap?: Record<string, string>;
}) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((acc, [, v]) => acc + v, 0) || 1;
  const maxVal = Math.max(1, ...entries.map(([, v]) => v));

  return (
    <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5 space-y-4">
      <h3 className="text-sm font-semibold text-white">{title}</h3>
      {entries.length === 0 ? (
        <p className="text-xs text-slate-500">No data yet. Run Fetch Live Now.</p>
      ) : (
        <div className="space-y-3">
          {entries.map(([key, count]) => (
            <div key={key} className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-300">{labelMap?.[key] || key}</span>
                <span className="font-mono text-slate-400">
                  {count} <span className="text-slate-600">({Math.round((count / total) * 100)}%)</span>
                </span>
              </div>
              <div className="h-2 rounded-full bg-white/[0.05] overflow-hidden">
                <div
                  className={`h-full rounded-full transition-all duration-500 ${colorClass}`}
                  style={{ width: `${(count / maxVal) * 100}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function SentimentDonut({ data }: { data: Record<string, number> }) {
  const pos = data.POSITIVE || 0;
  const neu = data.NEUTRAL || 0;
  const neg = data.NEGATIVE || 0;
  const total = pos + neu + neg;
  const r = 42;
  const circ = 2 * Math.PI * r;

  const seg = (val: number) => (total ? (val / total) * circ : 0);
  const posLen = seg(pos);
  const neuLen = seg(neu);
  const negLen = seg(neg);

  return (
    <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5 flex flex-col gap-4">
      <h3 className="text-sm font-semibold text-white">Sentiment Distribution</h3>
      <div className="flex items-center justify-center gap-6">
        <div className="relative w-28 h-28 shrink-0">
          <svg viewBox="0 0 110 110" className="w-full h-full -rotate-90">
            <circle cx="55" cy="55" r={r} fill="none" stroke="rgba(255,255,255,0.06)" strokeWidth="14" />
            {total > 0 && (
              <>
                <circle
                  cx="55" cy="55" r={r} fill="none" stroke="#10b981" strokeWidth="14"
                  strokeDasharray={`${posLen} ${circ - posLen}`} strokeDashoffset={0}
                />
                <circle
                  cx="55" cy="55" r={r} fill="none" stroke="#64748b" strokeWidth="14"
                  strokeDasharray={`${neuLen} ${circ - neuLen}`} strokeDashoffset={-posLen}
                />
                <circle
                  cx="55" cy="55" r={r} fill="none" stroke="#f43f5e" strokeWidth="14"
                  strokeDasharray={`${negLen} ${circ - negLen}`} strokeDashoffset={-(posLen + neuLen)}
                />
              </>
            )}
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-lg font-bold font-mono text-white">{total}</span>
            <span className="text-[9px] uppercase text-slate-400">Stories</span>
          </div>
        </div>
        <div className="space-y-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-emerald-500" />
            <span className="text-slate-300">Positive: <strong>{pos}</strong></span>
          </div>
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-slate-500" />
            <span className="text-slate-300">Neutral: <strong>{neu}</strong></span>
          </div>
          <div className="flex items-center gap-2">
            <span className="w-2.5 h-2.5 rounded-full bg-rose-500" />
            <span className="text-slate-300">Negative: <strong>{neg}</strong></span>
          </div>
        </div>
      </div>
    </div>
  );
}

function RunHistoryChart({ runs }: { runs: IngestionRun[] }) {
  const maxTotal = Math.max(
    1,
    ...runs.map((r) => (r.new_count || 0) + (r.updated_count || 0) + (r.skipped_count || 0))
  );

  return (
    <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5 space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-white">Ingestion Efficiency (New vs Updated vs Duplicate)</h3>
        <div className="flex items-center gap-3 text-[10px] text-slate-400">
          <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-sky-500" />New</span>
          <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-amber-400" />Updated</span>
          <span className="inline-flex items-center gap-1"><span className="w-2 h-2 rounded-sm bg-slate-600" />Skipped</span>
        </div>
      </div>
      {runs.length === 0 ? (
        <p className="text-xs text-slate-500 py-8 text-center">No run history yet.</p>
      ) : (
        <div className="h-36 flex items-end gap-3 px-2 pt-2">
          {runs.map((r) => {
            const newH = ((r.new_count || 0) / maxTotal) * 100;
            const updH = ((r.updated_count || 0) / maxTotal) * 100;
            const skipH = ((r.skipped_count || 0) / maxTotal) * 100;
            return (
              <div key={r.id} className="flex-1 flex flex-col items-center gap-1.5 h-full justify-end">
                <div className="w-full max-w-[36px] flex flex-col-reverse rounded-lg overflow-hidden bg-white/[0.04] h-full justify-start">
                  <div style={{ height: `${newH}%` }} className="bg-sky-500 transition-all" title={`New: ${r.new_count}`} />
                  <div style={{ height: `${updH}%` }} className="bg-amber-400 transition-all" title={`Updated: ${r.updated_count || 0}`} />
                  <div style={{ height: `${skipH}%` }} className="bg-slate-600 transition-all" title={`Skipped: ${r.skipped_count || 0}`} />
                </div>
                <span className="text-[10px] font-mono text-slate-500">#{r.id}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

const INITIAL_PROGRESS: LiveProgress = {
  open: false,
  running: false,
  percent: 0,
  currentLabel: "",
  completedLangs: [],
  fetched: 0,
  added: 0,
  updated: 0,
  skipped: 0,
  alerts: 0,
  previews: [],
  error: null,
};

export default function HomePage() {
  const [view, setView] = useState<View>("feed");
  const [health, setHealth] = useState<Health>({ status: "checking" });
  const [stats, setStats] = useState<Stats | null>(null);
  const [articles, setArticles] = useState<Article[]>([]);
  const [alerts, setAlerts] = useState<Article[]>([]);
  const [runs, setRuns] = useState<IngestionRun[]>([]);
  const [webhookLogs, setWebhookLogs] = useState<WebhookLog[]>([]);
  const [searchMode, setSearchMode] = useState<string>("sql_filter");

  const [langFilter, setLangFilter] = useState<string>("");
  const [sourceTypeFilter, setSourceTypeFilter] = useState<string>("");
  const [urgencyFilter, setUrgencyFilter] = useState<string>("");
  const [deptFilter, setDeptFilter] = useState<string>("");
  const [locationFilter, setLocationFilter] = useState<string>("");
  const [search, setSearch] = useState<string>("");
  const [ytUrl, setYtUrl] = useState<string>("");
  const [ytLang, setYtLang] = useState<string>("en");
  const [ytBusy, setYtBusy] = useState(false);
  const [webhookBusy, setWebhookBusy] = useState(false);
  const [expandedTranscriptId, setExpandedTranscriptId] = useState<number | null>(null);

  const [loading, setLoading] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [progress, setProgress] = useState<LiveProgress>(INITIAL_PROGRESS);

  const flash = (msg: string) => {
    setNotice(msg);
    setTimeout(() => setNotice(null), 5000);
  };

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (langFilter) qs.set("language", langFilter);
      if (sourceTypeFilter) qs.set("source_type", sourceTypeFilter);
      if (urgencyFilter) qs.set("urgency", urgencyFilter);
      if (deptFilter) qs.set("department", deptFilter);
      if (locationFilter) qs.set("location", locationFilter);
      if (search.trim()) qs.set("q", search.trim());

      const [hRes, sRes, aRes, alRes, rRes, wRes] = await Promise.all([
        fetch("/api/py/health"),
        fetch("/api/py/stats"),
        fetch(`/api/py/articles?${qs.toString()}`),
        fetch("/api/py/alerts"),
        fetch("/api/py/ingest/runs"),
        fetch("/api/py/alerts/webhooks"),
      ]);

      const [hJ, sJ, aJ, alJ, rJ, wJ] = await Promise.all([
        hRes.json(),
        sRes.json(),
        aRes.json(),
        alRes.json(),
        rRes.json(),
        wRes.json(),
      ]);

      setHealth(hJ);
      if (sRes.ok) setStats(sJ);
      if (aRes.ok) {
        setArticles(aJ.articles || []);
        setSearchMode(aJ.search_mode || "sql_filter");
      }
      if (alRes.ok) setAlerts(alJ.alerts || []);
      if (rRes.ok) setRuns(rJ.runs || []);
      if (wRes.ok) setWebhookLogs(wJ.webhooks || []);
    } finally {
      setLoading(false);
    }
  }, [langFilter, sourceTypeFilter, urgencyFilter, deptFilter, locationFilter, search]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleFetchLiveNow = async () => {
    if (progress.running) return;
    const startTs = performance.now();
    setProgress({
      ...INITIAL_PROGRESS,
      open: true,
      running: true,
      percent: 5,
      currentLabel: "Acquiring ingestion lock (preventing cron clash)...",
    });

    try {
      const lockRes = await fetch("/api/py/ingest/lock/acquire?source=manual", { method: "POST" });
      if (lockRes.status === 409) {
        setProgress((p) => ({
          ...p,
          running: false,
          percent: 100,
          currentLabel: "Sync already running",
          error: "A 6-hour cron or manual sync is already running. Try again in a few seconds.",
        }));
        return;
      }

      let fetched = 0;
      let added = 0;
      let updated = 0;
      let skipped = 0;
      let alertCount = 0;
      const doneLangs: string[] = [];
      let allPreviews: StepPreview[] = [];

      for (let i = 0; i < LANG_ORDER.length; i++) {
        const lang = LANG_ORDER[i];
        const basePct = 10 + i * 20;
        setProgress((p) => ({
          ...p,
          percent: basePct,
          currentLabel: `Fetching & translating ${lang.label} (${lang.code.toUpperCase()}) RSS feed...`,
        }));

        const stepRes = await fetch(`/api/py/ingest/step?language=${lang.code}&per_feed=4`, {
          method: "POST",
        });
        const step = await stepRes.json();
        if (!stepRes.ok) throw new Error(step.detail || `Failed on ${lang.label}`);

        fetched += step.fetched_count || 0;
        added += step.new_count || 0;
        updated += step.updated_count || 0;
        skipped += step.skipped_count || 0;
        alertCount += step.alert_count || 0;
        doneLangs.push(lang.code);
        allPreviews = [...(step.previews || []), ...allPreviews].slice(0, 6);

        setProgress((p) => ({
          ...p,
          percent: 10 + (i + 1) * 20,
          completedLangs: [...doneLangs],
          fetched,
          added,
          updated,
          skipped,
          alerts: alertCount,
          previews: allPreviews,
        }));
      }

      const durationMs = Math.round(performance.now() - startTs);
      await fetch("/api/py/ingest/finalize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fetched_count: fetched,
          new_count: added,
          updated_count: updated,
          skipped_count: skipped,
          alert_count: alertCount,
          duration_ms: durationMs,
        }),
      });

      setProgress((p) => ({
        ...p,
        running: false,
        percent: 100,
        currentLabel: `Done in ${(durationMs / 1000).toFixed(1)}s — DB lock released`,
      }));
      await loadAll();
    } catch (err) {
      await fetch("/api/py/ingest/finalize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      }).catch(() => {});
      setProgress((p) => ({
        ...p,
        running: false,
        error: err instanceof Error ? err.message : "Live fetch failed",
      }));
    }
  };

  const handleAlertStatus = async (id: number, status: "ACKNOWLEDGED" | "ESCALATED") => {
    const res = await fetch(`/api/py/articles/${id}/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ alert_status: status }),
    });
    if (res.ok) {
      flash(`Alert #${id} marked ${status}.`);
      loadAll();
    }
  };

  const handleAnalyzeYouTube = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ytUrl.trim() || ytBusy) return;
    setYtBusy(true);
    try {
      const res = await fetch("/api/py/youtube/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: ytUrl.trim(), language: ytLang }),
      });
      const data = await res.json();
      if (!res.ok) {
        flash(data.detail || "Could not analyze YouTube URL.");
        return;
      }
      const modeLabel =
        data.transcript_status === "FULL_TRANSCRIPT"
          ? `Full transcript (${data.transcript_chars} chars)`
          : "Metadata fallback (captions unavailable/blocked)";
      flash(`YouTube ${data.action}: "${data.title}" — ${modeLabel}`);
      setYtUrl("");
      setSourceTypeFilter("YOUTUBE");
      await loadAll();
    } catch {
      flash("Network error while analyzing YouTube URL.");
    } finally {
      setYtBusy(false);
    }
  };

  const handleTestWebhook = async () => {
    if (webhookBusy) return;
    setWebhookBusy(true);
    try {
      const res = await fetch("/api/py/alerts/test-webhook", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      const data = await res.json();
      if (res.ok) {
        flash(`Webhook ${data.delivery_status}: signed with ${String(data.signature || "").slice(0, 22)}...`);
        await loadAll();
      } else {
        flash(data.detail || "Webhook test failed.");
      }
    } finally {
      setWebhookBusy(false);
    }
  };

  const navItems: Array<{ id: View; label: string; icon: React.ComponentType<{ className?: string }>; badge?: number }> = [
    { id: "feed", label: "Live Feed", icon: Newspaper },
    { id: "alerts", label: "Urgent Alerts", icon: AlertTriangle, badge: stats?.open_alerts || 0 },
    { id: "analytics", label: "Analytics", icon: BarChart3 },
    { id: "runs", label: "Automation", icon: Clock },
  ];

  const departments = Object.keys(stats?.by_department || {});
  const locations = Object.keys(stats?.by_location || {});

  return (
    <div className="min-h-screen flex bg-[#070b14] text-slate-100">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex flex-col justify-between w-60 shrink-0 border-r border-white/[0.07] bg-[#0a0f1c] p-4 sticky top-0 h-screen">
        <div className="space-y-6">
          <div className="flex items-center gap-3 px-2 pt-1">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-sky-500 to-indigo-600 flex items-center justify-center shadow-lg shadow-sky-500/25">
              <Radio className="w-5 h-5 text-white" />
            </div>
            <div>
              <p className="text-sm font-bold text-white leading-none">NewsRadar</p>
              <p className="text-[11px] text-slate-400 mt-1">Media Intelligence</p>
            </div>
          </div>

          <nav className="space-y-1">
            {navItems.map((item) => {
              const Icon = item.icon;
              const active = view === item.id;
              return (
                <button
                  key={item.id}
                  onClick={() => setView(item.id)}
                  className={`w-full flex items-center justify-between px-3 py-2.5 rounded-xl text-sm font-medium transition cursor-pointer ${
                    active
                      ? "bg-sky-500/15 text-white border border-sky-400/25"
                      : "text-slate-400 hover:text-white hover:bg-white/[0.04] border border-transparent"
                  }`}
                >
                  <span className="flex items-center gap-3">
                    <Icon className={`w-4 h-4 ${active ? "text-sky-400" : "text-slate-500"}`} />
                    {item.label}
                  </span>
                  {item.badge ? (
                    <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-rose-500 text-white">
                      {item.badge}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </nav>
        </div>

        <div className="space-y-3 pt-4 border-t border-white/[0.07] text-[11px]">
          <div className="px-3 py-2.5 rounded-xl bg-white/[0.03] border border-white/[0.06] space-y-1.5">
            <div className="flex justify-between">
              <span className="text-slate-400">API</span>
              <span className="text-emerald-300 font-medium">{health.status === "healthy" ? "Online" : health.status}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-400">Database</span>
              <span className="capitalize text-sky-300">{health.db_mode || "auto"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-400">Cron</span>
              <span className="text-indigo-300">Every 6 hrs</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-400">Gemini</span>
              <span className={health.has_gemini_key ? "text-emerald-300" : "text-amber-300"}>
                {health.has_gemini_key ? "Connected" : "Fallback"}
              </span>
            </div>
          </div>
          <a
            href="/api/py/docs"
            target="_blank"
            rel="noreferrer"
            className="w-full flex items-center justify-center gap-1.5 py-2 rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.06] text-sky-300"
          >
            Swagger Docs <ExternalLink className="w-3 h-3" />
          </a>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="sticky top-0 z-30 h-16 border-b border-white/[0.07] bg-[#070b14]/85 backdrop-blur-xl px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <h1 className="text-base sm:text-lg font-semibold text-white truncate">
              {navItems.find((n) => n.id === view)?.label}
            </h1>
            <p className="hidden sm:block text-xs text-slate-400">
              24/7 monitoring • Smart upsert deduplication • 6-hr cron + live fetch
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              onClick={loadAll}
              disabled={loading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/[0.05] hover:bg-white/[0.09] border border-white/[0.08] text-xs text-slate-200 cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
            <button
              onClick={handleFetchLiveNow}
              disabled={progress.running}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 text-white text-xs font-semibold shadow-lg shadow-sky-500/20 cursor-pointer disabled:opacity-60"
            >
              {progress.running ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  Fetching...
                </>
              ) : (
                <>
                  <Play className="w-3.5 h-3.5" />
                  Fetch Live Now
                </>
              )}
            </button>
          </div>
        </header>

        <main className="flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6 pb-24 lg:pb-10 space-y-5">
          {notice && (
            <div className="p-3 rounded-2xl bg-sky-950/50 border border-sky-400/35 text-sky-200 text-xs flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 text-sky-400 shrink-0" />
              <span>{notice}</span>
            </div>
          )}

          {/* Live Fetch Progress Panel */}
          {progress.open && (
            <section className="rounded-3xl border border-sky-400/30 bg-[#0d1424] p-5 space-y-4 shadow-xl shadow-sky-950/30">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                    {progress.running ? (
                      <Loader2 className="w-4 h-4 text-sky-400 animate-spin" />
                    ) : progress.error ? (
                      <AlertTriangle className="w-4 h-4 text-rose-400" />
                    ) : (
                      <CheckCircle2 className="w-4 h-4 text-emerald-400" />
                    )}
                    Live Ingestion Pipeline
                  </h2>
                  <p className="text-xs text-slate-400 mt-0.5">{progress.currentLabel}</p>
                </div>
                {!progress.running && (
                  <button
                    onClick={() => setProgress(INITIAL_PROGRESS)}
                    className="p-1 rounded-lg text-slate-400 hover:text-white cursor-pointer"
                  >
                    <X className="w-4 h-4" />
                  </button>
                )}
              </div>

              {/* Animated Progress Bar */}
              <div className="space-y-1.5">
                <div className="h-2.5 rounded-full bg-white/[0.06] overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-500 ${
                      progress.error ? "bg-rose-500" : "bg-gradient-to-r from-sky-500 via-indigo-500 to-emerald-400"
                    }`}
                    style={{ width: `${progress.percent}%` }}
                  />
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
                  <div className="flex items-center gap-2">
                    {LANG_ORDER.map((l) => {
                      const done = progress.completedLangs.includes(l.code);
                      return (
                        <span
                          key={l.code}
                          className={`px-2 py-0.5 rounded-full font-medium ${
                            done
                              ? "bg-emerald-500/20 text-emerald-300"
                              : "bg-white/[0.05] text-slate-500"
                          }`}
                        >
                          {done ? "✓ " : ""}
                          {l.label}
                        </span>
                      );
                    })}
                  </div>
                  <span className="font-mono text-sky-300">{progress.percent}%</span>
                </div>
              </div>

              {/* Live Counters */}
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 text-center text-xs">
                <div className="rounded-xl bg-black/30 border border-white/[0.06] p-2.5">
                  <p className="font-mono text-base font-bold text-white">{progress.fetched}</p>
                  <p className="text-[10px] text-slate-400">Fetched</p>
                </div>
                <div className="rounded-xl bg-black/30 border border-white/[0.06] p-2.5">
                  <p className="font-mono text-base font-bold text-sky-400">{progress.added}</p>
                  <p className="text-[10px] text-slate-400">New Added</p>
                </div>
                <div className="rounded-xl bg-black/30 border border-white/[0.06] p-2.5">
                  <p className="font-mono text-base font-bold text-amber-300">{progress.updated}</p>
                  <p className="text-[10px] text-slate-400">Updated</p>
                </div>
                <div className="rounded-xl bg-black/30 border border-white/[0.06] p-2.5">
                  <p className="font-mono text-base font-bold text-slate-300">{progress.skipped}</p>
                  <p className="text-[10px] text-slate-400">Dupes Skipped</p>
                </div>
                <div className="rounded-xl bg-black/30 border border-white/[0.06] p-2.5 col-span-2 sm:col-span-1">
                  <p className="font-mono text-base font-bold text-rose-400">{progress.alerts}</p>
                  <p className="text-[10px] text-slate-400">Alerts</p>
                </div>
              </div>

              {progress.error && (
                <p className="text-xs text-rose-300 bg-rose-950/40 border border-rose-500/30 rounded-xl p-3">
                  {progress.error}
                </p>
              )}

              {progress.previews.length > 0 && (
                <div className="space-y-1.5 pt-2 border-t border-white/[0.06]">
                  <p className="text-[10px] uppercase tracking-wider text-slate-500">
                    Latest Processed Stories
                  </p>
                  {progress.previews.map((pv, idx) => (
                    <div key={idx} className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate text-slate-200">{pv.title}</span>
                      <span className={`shrink-0 px-2 py-0.5 rounded-full text-[9px] font-bold ${
                        pv.action === "UPDATED" ? "bg-amber-500/20 text-amber-300" : "bg-sky-500/20 text-sky-300"
                      }`}>
                        {pv.action}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {view === "feed" && (
            <>
              {/* Analyze Any Public YouTube URL (Interview Demo Tool) */}
              <form
                onSubmit={handleAnalyzeYouTube}
                className="rounded-2xl border border-rose-500/20 bg-[#0d1424] p-3.5 flex flex-col sm:flex-row items-stretch sm:items-center gap-2.5"
              >
                <div className="flex items-center gap-2 text-xs text-rose-300 font-medium shrink-0 px-1">
                  <Video className="w-4 h-4 text-rose-400" />
                  <span>YouTube URL</span>
                </div>
                <input
                  value={ytUrl}
                  onChange={(e) => setYtUrl(e.target.value)}
                  placeholder="Paste any public YouTube video URL to extract transcript & summarize..."
                  className="flex-1 px-3 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-white placeholder-slate-500 focus:outline-none focus:border-rose-400"
                />
                <select
                  value={ytLang}
                  onChange={(e) => setYtLang(e.target.value)}
                  className="px-2.5 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-slate-200 focus:outline-none focus:border-rose-400"
                >
                  <option value="en">EN</option>
                  <option value="hi">HI</option>
                  <option value="ta">TA</option>
                  <option value="pa">PA</option>
                </select>
                <button
                  type="submit"
                  disabled={ytBusy || !ytUrl.trim()}
                  className="px-3.5 py-2 rounded-xl bg-rose-600 hover:bg-rose-500 text-white text-xs font-semibold shrink-0 cursor-pointer disabled:opacity-50 inline-flex items-center justify-center gap-1.5"
                >
                  {ytBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                  {ytBusy ? "Analyzing..." : "Analyze"}
                </button>
              </form>

              <div className="rounded-2xl border border-white/[0.08] bg-[#0d1424] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    {["", "en", "hi", "ta", "pa"].map((code) => (
                      <button
                        key={code || "all"}
                        onClick={() => setLangFilter(code)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer ${
                          langFilter === code
                            ? "bg-sky-500 text-white"
                            : "bg-white/[0.04] text-slate-400 hover:text-white"
                        }`}
                      >
                        {code ? LANG_LABEL[code] : "All Languages"}
                      </button>
                    ))}
                  </div>
                  <div className="flex items-center gap-1.5">
                    {[
                      { id: "", label: "All Sources" },
                      { id: "NEWS_RSS", label: "News RSS" },
                      { id: "YOUTUBE", label: "YouTube" },
                    ].map((s) => (
                      <button
                        key={s.id || "all-src"}
                        onClick={() => setSourceTypeFilter(s.id)}
                        className={`px-2.5 py-1.5 rounded-lg text-xs font-medium transition cursor-pointer ${
                          sourceTypeFilter === s.id
                            ? "bg-rose-500/20 text-rose-200 border border-rose-500/35"
                            : "bg-white/[0.04] text-slate-400 hover:text-white border border-transparent"
                        }`}
                      >
                        {s.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
                  <div className="relative sm:col-span-4">
                    <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Full-text search headlines & transcripts..."
                      className="w-full pl-9 pr-14 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-white placeholder-slate-500 focus:outline-none focus:border-sky-400"
                    />
                    {search.trim() && (
                      <span className="absolute right-2 top-2 px-1.5 py-0.5 rounded text-[9px] font-mono bg-sky-500/20 text-sky-300">
                        {searchMode === "postgres_fts" ? "FTS" : "SQL"}
                      </span>
                    )}
                  </div>
                  <select
                    value={urgencyFilter}
                    onChange={(e) => setUrgencyFilter(e.target.value)}
                    className="sm:col-span-2 px-3 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-slate-200 focus:outline-none focus:border-sky-400"
                  >
                    <option value="">All Urgencies</option>
                    <option value="CRITICAL">Critical</option>
                    <option value="HIGH">High</option>
                    <option value="MEDIUM">Medium</option>
                    <option value="LOW">Low</option>
                  </select>
                  <select
                    value={deptFilter}
                    onChange={(e) => setDeptFilter(e.target.value)}
                    className="sm:col-span-3 px-3 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-slate-200 focus:outline-none focus:border-sky-400"
                  >
                    <option value="">All Departments</option>
                    {departments.map((d) => (
                      <option key={d} value={d}>
                        {d}
                      </option>
                    ))}
                  </select>
                  <select
                    value={locationFilter}
                    onChange={(e) => setLocationFilter(e.target.value)}
                    className="sm:col-span-3 px-3 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-slate-200 focus:outline-none focus:border-sky-400"
                  >
                    <option value="">All Locations</option>
                    {locations.map((loc) => (
                      <option key={loc} value={loc}>
                        {loc}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {articles.length === 0 ? (
                <div className="rounded-3xl border border-dashed border-white/[0.1] bg-[#0d1424]/60 p-12 text-center space-y-3">
                  <Globe className="w-8 h-8 text-sky-500/70 mx-auto" />
                  <p className="text-sm font-medium text-white">No articles ingested yet</p>
                  <p className="text-xs text-slate-400 max-w-md mx-auto">
                    Click <strong>Fetch Live Now</strong> to watch live EN, HI, TA &amp; PA scraping with progress bar and duplicate detection.
                  </p>
                </div>
              ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {articles.map((a) => (
                    <article
                      key={a.id}
                      className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5 flex flex-col justify-between gap-3 hover:border-sky-400/30 transition"
                    >
                      <div className="space-y-2.5">
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-medium">
                          {a.source_type === "YOUTUBE" && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rose-500/20 text-rose-200 border border-rose-500/35">
                              <Video className="w-2.5 h-2.5" />
                              YouTube
                            </span>
                          )}
                          {a.source_type === "YOUTUBE" && (
                            <span
                              className={`px-2 py-0.5 rounded-full border ${
                                a.transcript_status === "FULL_TRANSCRIPT"
                                  ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/25"
                                  : "bg-amber-500/15 text-amber-200 border-amber-500/25"
                              }`}
                            >
                              {a.transcript_status === "FULL_TRANSCRIPT" ? "Transcript" : "Metadata Only"}
                            </span>
                          )}
                          <span className="px-2 py-0.5 rounded-full bg-indigo-500/15 text-indigo-300 border border-indigo-500/25">
                            {LANG_LABEL[a.language] || a.language.toUpperCase()}
                          </span>
                          <span className={`px-2 py-0.5 rounded-full border ${URGENCY_STYLE[a.urgency] || URGENCY_STYLE.LOW}`}>
                            {a.urgency}
                          </span>
                          <span className={`px-2 py-0.5 rounded-full border ${SENTIMENT_STYLE[a.sentiment] || SENTIMENT_STYLE.NEUTRAL}`}>
                            {a.sentiment}
                          </span>
                          <span className="px-2 py-0.5 rounded-full bg-white/[0.04] text-slate-300 border border-white/[0.08]">
                            {a.department}
                          </span>
                          {a.location && (
                            <span className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full bg-teal-500/15 text-teal-300 border border-teal-500/25">
                              <MapPin className="w-2.5 h-2.5" />
                              {a.location}
                            </span>
                          )}
                        </div>
                        <h2 className="text-sm font-semibold text-white leading-snug">
                          {a.english_title || a.original_title}
                        </h2>
                        {a.language !== "en" && a.english_title !== a.original_title && (
                          <p className="text-[11px] text-slate-500 line-clamp-1">
                            Original: {a.original_title}
                          </p>
                        )}
                        <p className="text-xs text-slate-300/90 leading-relaxed line-clamp-3">
                          {a.summary}
                        </p>
                        {a.entities && (
                          <div className="flex flex-wrap gap-1">
                            {a.entities
                              .split(",")
                              .map((e) => e.trim())
                              .filter(Boolean)
                              .map((ent) => (
                                <span
                                  key={ent}
                                  className="px-2 py-0.5 rounded-md bg-white/[0.04] text-[10px] text-slate-400 border border-white/[0.06]"
                                >
                                  #{ent}
                                </span>
                              ))}
                          </div>
                        )}
                        {a.transcript_text && (
                          <div className="space-y-1.5">
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedTranscriptId(expandedTranscriptId === a.id ? null : a.id)
                              }
                              className="text-[11px] font-medium text-emerald-300 hover:text-emerald-200 cursor-pointer"
                            >
                              {expandedTranscriptId === a.id ? "Hide Transcript" : "View Transcript"}
                            </button>
                            {expandedTranscriptId === a.id && (
                              <div className="rounded-xl bg-black/35 border border-white/[0.07] p-3 text-[11px] text-slate-300 leading-relaxed max-h-40 overflow-y-auto">
                                {a.transcript_text}
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                      <div className="flex items-center justify-between gap-2 pt-3 border-t border-white/[0.06] text-[11px]">
                        <span className="text-slate-400 truncate">{a.source}</span>
                        <a
                          href={a.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-sky-400 hover:text-sky-300 shrink-0"
                        >
                          Source <ExternalLink className="w-3 h-3" />
                        </a>
                      </div>
                    </article>
                  ))}
                </div>
              )}
            </>
          )}

          {view === "alerts" && (
            alerts.length === 0 ? (
              <div className="rounded-3xl border border-dashed border-white/[0.1] bg-[#0d1424]/60 p-12 text-center text-xs text-slate-400">
                No HIGH or CRITICAL alerts detected yet.
              </div>
            ) : (
              <div className="space-y-4">
                {alerts.map((a) => (
                  <div
                    key={a.id}
                    className={`rounded-3xl border p-5 space-y-3 ${
                      a.urgency === "CRITICAL"
                        ? "bg-rose-950/35 border-rose-500/45"
                        : "bg-amber-950/20 border-amber-500/35"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${URGENCY_STYLE[a.urgency]}`}>
                          {a.urgency}
                        </span>
                        <span className="text-slate-300">{a.department}</span>
                        <span className="text-slate-500">• {LANG_LABEL[a.language] || a.language}</span>
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-white/[0.06] text-slate-300">
                          {a.alert_status}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <button
                          onClick={() => handleAlertStatus(a.id, "ACKNOWLEDGED")}
                          className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-medium cursor-pointer"
                        >
                          Acknowledge
                        </button>
                        <button
                          onClick={() => handleAlertStatus(a.id, "ESCALATED")}
                          className="px-3 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-500 text-white text-[11px] font-medium cursor-pointer"
                        >
                          Escalate
                        </button>
                      </div>
                    </div>
                    <h3 className="text-sm font-semibold text-white">{a.english_title || a.original_title}</h3>
                    <p className="text-xs text-slate-300">{a.summary}</p>
                    {a.alert_reason && (
                      <p className="text-xs text-amber-300 bg-black/25 rounded-xl px-3 py-2">
                        <strong>Alert Trigger:</strong> {a.alert_reason}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            )
          )}

          {view === "analytics" && (
            <div className="space-y-6">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5">
                  <Newspaper className="w-5 h-5 text-sky-400 mb-3" />
                  <p className="text-2xl font-bold font-mono text-white">{stats?.total_articles ?? 0}</p>
                  <p className="text-xs text-slate-400 mt-1">Unique Articles</p>
                </div>
                <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5">
                  <AlertTriangle className="w-5 h-5 text-rose-400 mb-3" />
                  <p className="text-2xl font-bold font-mono text-white">{stats?.open_alerts ?? 0}</p>
                  <p className="text-xs text-slate-400 mt-1">Open Alerts</p>
                </div>
                <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5">
                  <Globe className="w-5 h-5 text-indigo-400 mb-3" />
                  <p className="text-2xl font-bold font-mono text-white">4</p>
                  <p className="text-xs text-slate-400 mt-1">EN / HI / TA / PA</p>
                </div>
                <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5">
                  <Database className="w-5 h-5 text-emerald-400 mb-3" />
                  <p className="text-2xl font-bold capitalize text-white">{stats?.db_mode || "auto"}</p>
                  <p className="text-xs text-slate-400 mt-1">Active DB Engine</p>
                </div>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
                <SentimentDonut data={stats?.by_sentiment || {}} />
                <RunHistoryChart runs={stats?.recent_runs || []} />
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5">
                <BarBreakdown
                  title="By Source Type"
                  data={stats?.by_source_type || {}}
                  colorClass="bg-rose-500"
                  labelMap={SOURCE_TYPE_LABEL}
                />
                <BarBreakdown
                  title="By Language"
                  data={stats?.by_language || {}}
                  colorClass="bg-sky-500"
                  labelMap={LANG_LABEL}
                />
                <BarBreakdown
                  title="By Department"
                  data={stats?.by_department || {}}
                  colorClass="bg-emerald-500"
                />
                <BarBreakdown
                  title="By Location"
                  data={stats?.by_location || {}}
                  colorClass="bg-teal-500"
                />
              </div>
            </div>
          )}

          {view === "runs" && (
            <div className="space-y-5">
              <div className="rounded-3xl border border-sky-400/25 bg-[#0d1424] p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="space-y-1">
                  <h2 className="text-sm font-semibold text-white flex items-center gap-2">
                    <Sparkles className="w-4 h-4 text-sky-400" />
                    6-Hour Cron + Race-Safe Live Fetch
                  </h2>
                  <p className="text-xs text-slate-400">
                    GitHub Actions runs <code className="text-sky-300">0 */6 * * *</code> automatically.
                    DB lock (90s TTL) prevents clashes with manual demos. Ready-to-import{" "}
                    <code className="text-emerald-300">n8n/newsradar-workflow.json</code> included.
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    onClick={handleTestWebhook}
                    disabled={webhookBusy}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2.5 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold cursor-pointer disabled:opacity-60"
                  >
                    <Send className="w-3.5 h-3.5" />
                    {webhookBusy ? "Sending..." : "Test Alert Webhook"}
                  </button>
                  <button
                    onClick={handleFetchLiveNow}
                    disabled={progress.running}
                    className="px-4 py-2.5 rounded-xl bg-sky-500 hover:bg-sky-400 text-white text-xs font-semibold cursor-pointer disabled:opacity-60"
                  >
                    {progress.running ? "Fetching..." : "Fetch Live Now"}
                  </button>
                </div>
              </div>

              {/* HMAC-SHA256 Alert Webhook Delivery Logs */}
              <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] overflow-hidden">
                <div className="px-5 py-4 border-b border-white/[0.07] flex items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                    <Send className="w-4 h-4 text-emerald-400" />
                    Alert Webhook Dispatch Logs ({webhookLogs.length})
                  </h3>
                  <span className="text-[10px] font-mono text-slate-400">HMAC-SHA256 Signed</span>
                </div>
                {webhookLogs.length === 0 ? (
                  <p className="p-6 text-center text-xs text-slate-500">
                    No webhook dispatches yet. Click <strong>Test Alert Webhook</strong> to preview a signed payload.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-white/[0.02] text-slate-400 border-b border-white/[0.07]">
                        <tr>
                          <th className="py-2.5 px-4">Event</th>
                          <th className="py-2.5 px-4">Article</th>
                          <th className="py-2.5 px-4">Status</th>
                          <th className="py-2.5 px-4">Signature</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {webhookLogs.map((w) => (
                          <tr key={w.id}>
                            <td className="py-2.5 px-4 font-mono text-[11px] text-slate-300">{w.event_type}</td>
                            <td className="py-2.5 px-4 text-slate-200 max-w-xs truncate">{w.article_title}</td>
                            <td className="py-2.5 px-4">
                              <span
                                className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${
                                  w.delivery_status === "DELIVERED"
                                    ? "bg-emerald-500/20 text-emerald-300"
                                    : w.delivery_status === "SIMULATED"
                                    ? "bg-sky-500/20 text-sky-300"
                                    : "bg-rose-500/20 text-rose-300"
                                }`}
                              >
                                {w.delivery_status}
                                {w.http_status ? ` (${w.http_status})` : ""}
                              </span>
                            </td>
                            <td className="py-2.5 px-4 font-mono text-[10px] text-slate-500">{w.signature}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] overflow-hidden">
                <div className="px-5 py-4 border-b border-white/[0.07]">
                  <h3 className="text-sm font-semibold text-white flex items-center gap-2">
                    <Activity className="w-4 h-4 text-emerald-400" />
                    Ingestion Run History ({runs.length})
                  </h3>
                </div>
                {runs.length === 0 ? (
                  <p className="p-8 text-center text-xs text-slate-500">No ingestion runs recorded yet.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-white/[0.02] text-slate-400 border-b border-white/[0.07]">
                        <tr>
                          <th className="py-3 px-5">Run</th>
                          <th className="py-3 px-5">Source</th>
                          <th className="py-3 px-5">Fetched</th>
                          <th className="py-3 px-5">New</th>
                          <th className="py-3 px-5">Updated</th>
                          <th className="py-3 px-5">Skipped</th>
                          <th className="py-3 px-5">Alerts</th>
                          <th className="py-3 px-5">Time</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {runs.map((r) => (
                          <tr key={r.id}>
                            <td className="py-3 px-5 font-mono text-slate-400">#{r.id}</td>
                            <td className="py-3 px-5">
                              <span
                                className={`px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase ${
                                  r.trigger_source === "cron"
                                    ? "bg-indigo-500/20 text-indigo-300"
                                    : "bg-sky-500/20 text-sky-300"
                                }`}
                              >
                                {r.trigger_source || "manual"}
                              </span>
                            </td>
                            <td className="py-3 px-5 font-mono">{r.fetched_count}</td>
                            <td className="py-3 px-5 font-mono text-sky-300">{r.new_count}</td>
                            <td className="py-3 px-5 font-mono text-amber-300">{r.updated_count ?? 0}</td>
                            <td className="py-3 px-5 font-mono text-slate-400">{r.skipped_count ?? 0}</td>
                            <td className="py-3 px-5 font-mono text-rose-300">{r.alert_count}</td>
                            <td className="py-3 px-5 font-mono text-slate-400">{r.duration_ms} ms</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}
        </main>
      </div>

      {/* Mobile Bottom Nav */}
      <nav className="lg:hidden fixed bottom-0 inset-x-0 z-30 border-t border-white/[0.08] bg-[#0a0f1c]/95 backdrop-blur-xl px-2 py-1.5">
        <div className="grid grid-cols-4 gap-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = view === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setView(item.id)}
                className={`relative flex flex-col items-center py-1.5 rounded-xl text-[10px] font-medium cursor-pointer ${
                  active ? "text-sky-300 bg-sky-500/15" : "text-slate-400"
                }`}
              >
                <Icon className="w-4 h-4" />
                <span>{item.label.split(" ")[0]}</span>
                {item.badge ? (
                  <span className="absolute top-1 right-4 w-2 h-2 rounded-full bg-rose-500" />
                ) : null}
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
