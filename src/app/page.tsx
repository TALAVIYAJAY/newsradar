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
  Newspaper,
  Play,
  Radio,
  RefreshCw,
  Search,
  Sparkles,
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
  published_at: string;
  created_at: string;
}

interface IngestionRun {
  id: number;
  status: string;
  fetched_count: number;
  new_count: number;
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
  last_run: IngestionRun | null;
  db_mode: string;
}

interface Health {
  status: string;
  db_mode?: string;
  has_gemini_key?: boolean;
}

const LANG_LABEL: Record<string, string> = {
  en: "English",
  hi: "Hindi",
  ta: "Tamil",
  pa: "Punjabi",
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
  const maxVal = Math.max(1, ...entries.map(([, v]) => v));

  return (
    <div className="rounded-3xl border border-white/[0.08] bg-[#0d1424] p-5 space-y-4">
      <h3 className="text-sm font-semibold text-white">{title}</h3>
      {entries.length === 0 ? (
        <p className="text-xs text-slate-500">No data yet. Run ingestion first.</p>
      ) : (
        <div className="space-y-3">
          {entries.map(([key, count]) => (
            <div key={key} className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="text-slate-300">{labelMap?.[key] || key}</span>
                <span className="font-mono text-slate-400">{count}</span>
              </div>
              <div className="h-2 rounded-full bg-white/[0.05] overflow-hidden">
                <div
                  className={`h-full rounded-full ${colorClass}`}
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

export default function HomePage() {
  const [view, setView] = useState<View>("feed");
  const [health, setHealth] = useState<Health>({ status: "checking" });
  const [stats, setStats] = useState<Stats | null>(null);
  const [articles, setArticles] = useState<Article[]>([]);
  const [alerts, setAlerts] = useState<Article[]>([]);
  const [runs, setRuns] = useState<IngestionRun[]>([]);

  const [langFilter, setLangFilter] = useState<string>("");
  const [urgencyFilter, setUrgencyFilter] = useState<string>("");
  const [deptFilter, setDeptFilter] = useState<string>("");
  const [search, setSearch] = useState<string>("");

  const [loading, setLoading] = useState(false);
  const [ingesting, setIngesting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const flash = (msg: string) => {
    setNotice(msg);
    setTimeout(() => setNotice(null), 5000);
  };

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const qs = new URLSearchParams();
      if (langFilter) qs.set("language", langFilter);
      if (urgencyFilter) qs.set("urgency", urgencyFilter);
      if (deptFilter) qs.set("department", deptFilter);
      if (search.trim()) qs.set("q", search.trim());

      const [hRes, sRes, aRes, alRes, rRes] = await Promise.all([
        fetch("/api/py/health"),
        fetch("/api/py/stats"),
        fetch(`/api/py/articles?${qs.toString()}`),
        fetch("/api/py/alerts"),
        fetch("/api/py/ingest/runs"),
      ]);

      const [hJ, sJ, aJ, alJ, rJ] = await Promise.all([
        hRes.json(),
        sRes.json(),
        aRes.json(),
        alRes.json(),
        rRes.json(),
      ]);

      setHealth(hJ);
      if (sRes.ok) setStats(sJ);
      if (aRes.ok) setArticles(aJ.articles || []);
      if (alRes.ok) setAlerts(alJ.alerts || []);
      if (rRes.ok) setRuns(rJ.runs || []);
    } finally {
      setLoading(false);
    }
  }, [langFilter, urgencyFilter, deptFilter, search]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleRunIngestion = async () => {
    setIngesting(true);
    try {
      const res = await fetch("/api/py/ingest/run?per_feed=4", { method: "POST" });
      const json = await res.json();
      if (!res.ok) throw new Error(json.detail || "Ingestion failed");
      flash(
        `Scanned ${json.fetched_count} live headlines • ${json.new_count} new • ${json.alert_count} urgent alerts (${json.duration_ms} ms)`
      );
      await loadAll();
    } catch (err) {
      flash(err instanceof Error ? err.message : "Could not run ingestion");
    } finally {
      setIngesting(false);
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

  const navItems: Array<{ id: View; label: string; icon: React.ComponentType<{ className?: string }>; badge?: number }> = [
    { id: "feed", label: "Live Feed", icon: Newspaper },
    { id: "alerts", label: "Urgent Alerts", icon: AlertTriangle, badge: stats?.open_alerts || 0 },
    { id: "analytics", label: "Analytics", icon: BarChart3 },
    { id: "runs", label: "Automation", icon: Clock },
  ];

  const departments = Object.keys(stats?.by_department || {});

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
              24/7 monitoring across English, Hindi, Tamil &amp; Punjabi news feeds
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
              onClick={handleRunIngestion}
              disabled={ingesting}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-sky-500 hover:bg-sky-400 text-white text-xs font-semibold shadow-lg shadow-sky-500/20 cursor-pointer disabled:opacity-60"
            >
              {ingesting ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  Scanning...
                </>
              ) : (
                <>
                  <Play className="w-3.5 h-3.5" />
                  Run Ingestion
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

          {view === "feed" && (
            <>
              {/* Filter Bar */}
              <div className="rounded-2xl border border-white/[0.08] bg-[#0d1424] p-4 space-y-3">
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
                <div className="grid grid-cols-1 sm:grid-cols-12 gap-2.5">
                  <div className="relative sm:col-span-6">
                    <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Search translated headlines, summaries, sources..."
                      className="w-full pl-9 pr-3 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-white placeholder-slate-500 focus:outline-none focus:border-sky-400"
                    />
                  </div>
                  <select
                    value={urgencyFilter}
                    onChange={(e) => setUrgencyFilter(e.target.value)}
                    className="sm:col-span-3 px-3 py-2 rounded-xl bg-black/30 border border-white/[0.08] text-xs text-slate-200 focus:outline-none focus:border-sky-400"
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
                </div>
              </div>

              {/* Articles Grid */}
              {articles.length === 0 ? (
                <div className="rounded-3xl border border-dashed border-white/[0.1] bg-[#0d1424]/60 p-12 text-center space-y-3">
                  <Globe className="w-8 h-8 text-sky-500/70 mx-auto" />
                  <p className="text-sm font-medium text-white">No articles ingested yet</p>
                  <p className="text-xs text-slate-400 max-w-md mx-auto">
                    Click <strong>Run Ingestion</strong> in the top right to fetch live English, Hindi, Tamil &amp; Punjabi news headlines and translate them with Gemini.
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
                  <p className="text-xs text-slate-400 mt-1">Total Articles</p>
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

              <div className="grid grid-cols-1 md:grid-cols-3 gap-5">
                <BarBreakdown
                  title="By Language"
                  data={stats?.by_language || {}}
                  colorClass="bg-sky-500"
                  labelMap={LANG_LABEL}
                />
                <BarBreakdown
                  title="By Sentiment"
                  data={stats?.by_sentiment || {}}
                  colorClass="bg-indigo-500"
                />
                <BarBreakdown
                  title="By Department"
                  data={stats?.by_department || {}}
                  colorClass="bg-emerald-500"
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
                    24/7 Autonomous Ingestion (Free)
                  </h2>
                  <p className="text-xs text-slate-400">
                    GitHub Actions cron hits <code className="text-sky-300">POST /api/py/ingest/run</code> every 30 minutes.
                    Ready-to-import workflow also included at <code className="text-emerald-300">n8n/newsradar-workflow.json</code>.
                  </p>
                </div>
                <button
                  onClick={handleRunIngestion}
                  disabled={ingesting}
                  className="px-4 py-2.5 rounded-xl bg-sky-500 hover:bg-sky-400 text-white text-xs font-semibold cursor-pointer shrink-0 disabled:opacity-60"
                >
                  {ingesting ? "Running..." : "Trigger Now"}
                </button>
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
                          <th className="py-3 px-5">Status</th>
                          <th className="py-3 px-5">Fetched</th>
                          <th className="py-3 px-5">New</th>
                          <th className="py-3 px-5">Alerts</th>
                          <th className="py-3 px-5">Latency</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-white/[0.05]">
                        {runs.map((r) => (
                          <tr key={r.id}>
                            <td className="py-3 px-5 font-mono text-slate-400">#{r.id}</td>
                            <td className="py-3 px-5">
                              <span className="px-2 py-0.5 rounded-full text-[10px] bg-emerald-500/15 text-emerald-300">
                                {r.status}
                              </span>
                            </td>
                            <td className="py-3 px-5 font-mono">{r.fetched_count}</td>
                            <td className="py-3 px-5 font-mono text-sky-300">{r.new_count}</td>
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
