"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Database,
  Download,
  ExternalLink,
  Globe,
  Layers,
  LayoutGrid,
  List,
  Loader2,
  MapPin,
  Newspaper,
  Play,
  Radio,
  RefreshCw,
  Search,
  Send,
  ShieldCheck,
  Sparkles,
  Video,
  X,
} from "lucide-react";

type View = "stories" | "analytics" | "sources";
type StoriesMode = "cards" | "table";
type LogsSubTab = "runs" | "webhooks";

interface Article {
  id: number;
  url_hash?: string;
  content_hash?: string;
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
  trigger_source?: string;
  transcript_status?: string;
  transcript_text?: string;
  location?: string;
  entities?: string;
  published_at: string;
  created_at: string;
  updated_at?: string;
}

interface RunDetail {
  title: string;
  source: string;
  domain?: string;
  language?: string;
  action: string;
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
  duration_ms: number;
  details?: RunDetail[];
  created_at: string;
}

interface StorageInfo {
  articles: number;
  articles_cap: number;
  runs: number;
  runs_cap: number;
  webhooks: number;
  webhooks_cap: number;
}

interface FeedSource {
  id: string;
  source_type: string;
  language: string;
  name: string;
  domain: string;
  query: string;
  url: string;
  limit_per_run: string;
  saved_count: number;
}

interface SourcesPayload {
  feeds: FeedSource[];
  domains: Array<{ domain: string; count: number }>;
  publishers: Array<{ source: string; count: number }>;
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
  created_at: string;
}

interface WorkerStats {
  total_sessions: number;
  total_chars: number;
  by_language: Record<string, number>;
  last_session_at: string | null;
  last_source: string | null;
}

interface Stats {
  total_articles: number;
  open_alerts: number;
  duplicate_rate_pct?: number;
  by_language: Record<string, number>;
  by_sentiment: Record<string, number>;
  by_urgency?: Record<string, number>;
  by_department: Record<string, number>;
  by_source_type?: Record<string, number>;
  by_trigger?: Record<string, number>;
  by_location?: Record<string, number>;
  by_domain?: Record<string, number>;
  worker_stats?: WorkerStats;
  storage?: StorageInfo;
  recent_runs?: IngestionRun[];
  last_run: IngestionRun | null;
  db_mode: string;
}

interface Health {
  status: string;
  db_mode?: string;
  has_gemini_key?: boolean;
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
  error: string | null;
}

const WORKER_URL = "https://newsradar-worker.whiteisland-27d564f3.centralindia.azurecontainerapps.io";
const WORKER_WS_URL = "wss://newsradar-worker.whiteisland-27d564f3.centralindia.azurecontainerapps.io/ws/stream";

const SAMPLE_YOUTUBE_PRESETS = [
  { label: "DD News (EN)", lang: "en", url: "https://www.youtube.com/watch?v=XNn_3LfFpko" },
  { label: "Aaj Tak (HI)", lang: "hi", url: "https://www.youtube.com/watch?v=7zqSlQMzovI" },
];

const SAMPLE_STREAM_PRESETS = [
  {
    label: "NDTV 24x7 (EN)",
    title: "NDTV 24x7 Live",
    lang: "en",
    url: "https://ndtv24x7elemarchana.akamaized.net/hls/live/2003678/ndtv24x7/master.m3u8",
  },
  {
    label: "NDTV India (HI)",
    title: "NDTV India Live",
    lang: "hi",
    url: "https://ndtvindiaelemarchana.akamaized.net/hls/live/2003679/ndtvindia/master.m3u8",
  },
];

const LANG_ORDER = [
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
  AUDIO_STREAM: "Audio/Stream",
};

const TRIGGER_LABEL: Record<string, string> = {
  cron: "Cron",
  manual: "Manual",
  url: "URL",
  worker: "Worker",
};

const TRIGGER_BADGE: Record<string, string> = {
  cron: "bg-indigo-50 text-indigo-700 border-indigo-200",
  manual: "bg-sky-50 text-sky-700 border-sky-200",
  url: "bg-violet-50 text-violet-700 border-violet-200",
  worker: "bg-emerald-50 text-emerald-700 border-emerald-200",
};

const URGENCY_BADGE: Record<string, string> = {
  CRITICAL: "bg-rose-50 text-rose-700 border-rose-200",
  HIGH: "bg-amber-50 text-amber-700 border-amber-200",
  MEDIUM: "bg-sky-50 text-sky-700 border-sky-200",
  LOW: "bg-slate-100 text-slate-600 border-slate-200",
};

const SENTIMENT_BADGE: Record<string, string> = {
  POSITIVE: "bg-emerald-50 text-emerald-700 border-emerald-200",
  NEUTRAL: "bg-slate-100 text-slate-600 border-slate-200",
  NEGATIVE: "bg-rose-50 text-rose-700 border-rose-200",
};

function cleanDomain(url: string): string {
  try {
    const h = new URL(url).hostname.toLowerCase();
    return h.startsWith("www.") ? h.slice(4) : h;
  } catch {
    return "web";
  }
}

function fmtTime(raw?: string): string {
  if (!raw) return "—";
  const d = new Date(raw);
  if (Number.isNaN(d.getTime())) return raw.slice(0, 16);
  return d.toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

function exportArticlesCsv(rows: Article[]) {
  const cols = ["id", "trigger_source", "language", "source_type", "source", "domain", "english_title", "urgency", "sentiment", "department", "location", "transcript_status", "url", "created_at"];
  const esc = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const lines = [
    cols.join(","),
    ...rows.map((r) =>
      [
        r.id, r.trigger_source || "cron", r.language, r.source_type || "NEWS_RSS", r.source, cleanDomain(r.url),
        r.english_title || r.original_title, r.urgency, r.sentiment, r.department,
        r.location || "India", r.transcript_status || "NONE", r.url, r.created_at,
      ].map(esc).join(",")
    ),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "newsradar-database-export.csv";
  a.click();
  URL.revokeObjectURL(a.href);
}

function FloatingShapes() {
  return (
    <div className="fixed inset-0 overflow-hidden pointer-events-none z-0" aria-hidden="true">
      <div className="nr-float-a absolute -top-24 -right-24 w-96 h-96 rounded-full bg-gradient-to-br from-blue-300/30 via-sky-200/25 to-transparent blur-3xl" />
      <div className="nr-float-b absolute top-1/3 -left-28 w-80 h-80 rounded-[40%] bg-gradient-to-tr from-blue-400/20 via-indigo-200/20 to-transparent blur-2xl" />
      <div className="nr-float-c absolute bottom-10 right-1/4 w-72 h-72 rounded-full bg-gradient-to-tl from-sky-300/25 via-blue-100/20 to-transparent blur-3xl" />
      <div className="nr-float-b hidden md:block absolute top-24 right-[14%] w-10 h-10 rounded-xl border-2 border-blue-200/70 bg-white/40 rotate-12" />
      <div className="nr-float-a hidden md:block absolute bottom-28 left-[18%] w-7 h-7 rounded-full border-2 border-sky-300/70 bg-white/50" />
      <div className="nr-float-c hidden md:block absolute top-[58%] right-[8%] w-5 h-5 rounded-md bg-blue-300/35 rotate-45" />
    </div>
  );
}

function BarCard({
  title,
  data,
  barColor,
  labelMap,
}: {
  title: string;
  data: Record<string, number>;
  barColor: string;
  labelMap?: Record<string, string>;
}) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((acc, [, v]) => acc + v, 0) || 1;
  const maxVal = Math.max(1, ...entries.map(([, v]) => v));

  return (
    <div className="rounded-3xl border border-blue-100 bg-white/85 backdrop-blur-sm p-5 shadow-sm space-y-3.5">
      <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
      {entries.length === 0 ? (
        <p className="text-xs text-slate-400">No data yet.</p>
      ) : (
        <div className="space-y-2.5">
          {entries.map(([key, count]) => (
            <div key={key} className="space-y-1">
              <div className="flex justify-between gap-2 text-xs">
                <span className="text-slate-700 truncate">{labelMap?.[key] || key}</span>
                <span className="font-mono text-slate-500 shrink-0">
                  {count} ({Math.round((count / total) * 100)}%)
                </span>
              </div>
              <div className="h-2 rounded-full bg-blue-50 overflow-hidden">
                <div className={`h-full rounded-full ${barColor} transition-all duration-500`} style={{ width: `${(count / maxVal) * 100}%` }} />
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
    <div className="rounded-3xl border border-blue-100 bg-white/85 backdrop-blur-sm p-5 shadow-sm flex flex-col gap-4">
      <h3 className="text-sm font-semibold text-slate-900">Sentiment</h3>
      <div className="flex items-center justify-center gap-5">
        <div className="relative w-24 h-24 shrink-0">
          <svg viewBox="0 0 110 110" className="w-full h-full -rotate-90">
            <circle cx="55" cy="55" r={r} fill="none" stroke="#eff6ff" strokeWidth="14" />
            {total > 0 && (
              <>
                <circle cx="55" cy="55" r={r} fill="none" stroke="#10b981" strokeWidth="14" strokeDasharray={`${posLen} ${circ - posLen}`} strokeDashoffset={0} />
                <circle cx="55" cy="55" r={r} fill="none" stroke="#94a3b8" strokeWidth="14" strokeDasharray={`${neuLen} ${circ - neuLen}`} strokeDashoffset={-posLen} />
                <circle cx="55" cy="55" r={r} fill="none" stroke="#f43f5e" strokeWidth="14" strokeDasharray={`${negLen} ${circ - negLen}`} strokeDashoffset={-(posLen + neuLen)} />
              </>
            )}
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-base font-bold font-mono text-slate-900">{total}</span>
            <span className="text-[9px] uppercase text-slate-400">Total</span>
          </div>
        </div>
        <div className="space-y-1.5 text-xs text-slate-700">
          <div className="flex items-center gap-2"><span className="w-2.5 h-2.5 rounded-full bg-emerald-500" />Positive: <strong>{pos}</strong></div>
          <div className="flex items-center gap-2"><span className="w-2.5 h-2.5 rounded-full bg-slate-400" />Neutral: <strong>{neu}</strong></div>
          <div className="flex items-center gap-2"><span className="w-2.5 h-2.5 rounded-full bg-rose-500" />Negative: <strong>{neg}</strong></div>
        </div>
      </div>
    </div>
  );
}

function RunEfficiencyChart({ runs }: { runs: IngestionRun[] }) {
  const maxTotal = Math.max(
    1,
    ...runs.map((r) => (r.new_count || 0) + (r.updated_count || 0) + (r.skipped_count || 0))
  );

  return (
    <div className="rounded-3xl border border-blue-100 bg-white/85 backdrop-blur-sm p-5 shadow-sm space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold text-slate-900">Run Efficiency (New vs Updated vs Skipped)</h3>
        <div className="flex items-center gap-3 text-[11px] text-slate-500">
          <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-sm bg-blue-600" />New</span>
          <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-sm bg-amber-400" />Updated</span>
          <span className="inline-flex items-center gap-1"><span className="w-2.5 h-2.5 rounded-sm bg-slate-300" />Skipped</span>
        </div>
      </div>
      {runs.length === 0 ? (
        <p className="text-xs text-slate-400 py-8 text-center">No runs yet.</p>
      ) : (
        <div className="h-36 flex items-end gap-2.5 px-2 pt-2">
          {runs.map((r) => {
            const newH = ((r.new_count || 0) / maxTotal) * 100;
            const updH = ((r.updated_count || 0) / maxTotal) * 100;
            const skipH = ((r.skipped_count || 0) / maxTotal) * 100;
            return (
              <div key={r.id} className="flex-1 flex flex-col items-center gap-1.5 h-full justify-end">
                <div className="w-full max-w-[38px] flex flex-col-reverse rounded-lg overflow-hidden bg-blue-50 h-full justify-start">
                  <div style={{ height: `${newH}%` }} className="bg-blue-600 transition-all" />
                  <div style={{ height: `${updH}%` }} className="bg-amber-400 transition-all" />
                  <div style={{ height: `${skipH}%` }} className="bg-slate-300 transition-all" />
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
  error: null,
};

export default function HomePage() {
  const [view, setView] = useState<View>("stories");
  const [storiesMode, setStoriesMode] = useState<StoriesMode>("cards");
  const [logsTab, setLogsTab] = useState<LogsSubTab>("runs");
  const [urgentOnly, setUrgentOnly] = useState(false);
  const [health, setHealth] = useState<Health>({ status: "checking" });
  const [stats, setStats] = useState<Stats | null>(null);
  const [sourcesData, setSourcesData] = useState<SourcesPayload | null>(null);
  const [articles, setArticles] = useState<Article[]>([]);
  const [runs, setRuns] = useState<IngestionRun[]>([]);
  const [webhookLogs, setWebhookLogs] = useState<WebhookLog[]>([]);
  const [searchMode, setSearchMode] = useState<string>("sql_filter");

  const [langFilter, setLangFilter] = useState("");
  const [sourceTypeFilter, setSourceTypeFilter] = useState("");
  const [triggerFilter, setTriggerFilter] = useState("");
  const [urgencyFilter, setUrgencyFilter] = useState("");
  const [locationFilter, setLocationFilter] = useState("");
  const [search, setSearch] = useState("");
  const [selectedArticle, setSelectedArticle] = useState<Article | null>(null);

  const [inputMode, setInputMode] = useState<"youtube" | "stream">("youtube");
  const [workerHealth, setWorkerHealth] = useState<"idle" | "checking" | "online" | "sleeping">("idle");

  // Lazy health check: ONLY runs when the user switches to the Live Stream tab
  // so normal page visits never accidentally wake Azure Container Apps from scale-to-zero.
  useEffect(() => {
    if (inputMode !== "stream") return;
    let cancelled = false;
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => ctrl.abort(), 8000);
    setWorkerHealth("checking");
    fetch(`${WORKER_URL}/health`, { signal: ctrl.signal })
      .then((r) => {
        if (!cancelled) setWorkerHealth(r.ok ? "online" : "sleeping");
      })
      .catch(() => {
        if (!cancelled) setWorkerHealth("sleeping");
      })
      .finally(() => window.clearTimeout(timer));
    return () => {
      cancelled = true;
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, [inputMode]);
  const [ytUrl, setYtUrl] = useState("");
  const [ytLang, setYtLang] = useState("en");
  const [ytBusy, setYtBusy] = useState(false);
  const [streamUrl, setStreamUrl] = useState("");
  const [streamTitle, setStreamTitle] = useState("Live Broadcast Clip");
  const [streamLang, setStreamLang] = useState("auto");
  const [streamDelaySec, setStreamDelaySec] = useState(0);
  const [streamRunning, setStreamRunning] = useState(false);
  const [streamChunks, setStreamChunks] = useState<Array<{ ts: string; text: string }>>([]);
  const [streamStatus, setStreamStatus] = useState("");
  const [streamCountdown, setStreamCountdown] = useState<number | null>(null);
  const [streamDoneNote, setStreamDoneNote] = useState<{ kind: "auto" | "manual"; text: string } | null>(null);
  const streamWsRef = useRef<WebSocket | null>(null);
  const streamBoxRef = useRef<HTMLDivElement | null>(null);
  const countdownTimerRef = useRef<number | null>(null);
  const firstCaptionSeenRef = useRef(false);
  const delayTimersRef = useRef<number[]>([]);
  const [webhookBusy, setWebhookBusy] = useState(false);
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
      if (triggerFilter) qs.set("trigger_source", triggerFilter);
      if (urgencyFilter) qs.set("urgency", urgencyFilter);
      if (locationFilter) qs.set("location", locationFilter);
      if (search.trim()) qs.set("q", search.trim());

      const [hRes, sRes, srcRes, aRes, rRes, wRes] = await Promise.all([
        fetch("/api/py/health"),
        fetch("/api/py/stats"),
        fetch("/api/py/sources"),
        fetch(`/api/py/articles?${qs.toString()}`),
        fetch("/api/py/ingest/runs"),
        fetch("/api/py/alerts/webhooks"),
      ]);
      const [hJ, sJ, srcJ, aJ, rJ, wJ] = await Promise.all([
        hRes.json(), sRes.json(), srcRes.json(), aRes.json(), rRes.json(), wRes.json(),
      ]);

      setHealth(hJ);
      if (sRes.ok) setStats(sJ);
      if (srcRes.ok) setSourcesData(srcJ);
      if (aRes.ok) {
        setArticles(aJ.articles || []);
        setSearchMode(aJ.search_mode || "sql_filter");
      }
      if (rRes.ok) setRuns(rJ.runs || []);
      if (wRes.ok) setWebhookLogs(wJ.webhooks || []);
    } finally {
      setLoading(false);
    }
  }, [langFilter, sourceTypeFilter, triggerFilter, urgencyFilter, locationFilter, search]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (streamBoxRef.current) {
      streamBoxRef.current.scrollTop = streamBoxRef.current.scrollHeight;
    }
  }, [streamChunks]);

  const handleFetchLiveNow = async () => {
    if (progress.running) return;
    const startTs = performance.now();
    setProgress({
      ...INITIAL_PROGRESS,
      open: true,
      running: true,
      percent: 8,
      currentLabel: "Starting live fetch...",
    });
    try {
      const lockRes = await fetch("/api/py/ingest/lock/acquire?source=manual", { method: "POST" });
      if (lockRes.status === 409) {
        setProgress((p) => ({
          ...p,
          running: false,
          percent: 100,
          currentLabel: "Already syncing",
          error: "Another sync is running right now. Try again in a few seconds.",
        }));
        return;
      }

      let fetched = 0, added = 0, updated = 0, skipped = 0, alertCount = 0;
      const doneLangs: string[] = [];
      let details: RunDetail[] = [];

      for (let i = 0; i < LANG_ORDER.length; i++) {
        const lang = LANG_ORDER[i];
        setProgress((p) => ({
          ...p,
          percent: 12 + i * 20,
          currentLabel: `Fetching ${lang.label}...`,
        }));
        const stepRes = await fetch(`/api/py/ingest/step?language=${lang.code}&per_feed=1&source=manual`, { method: "POST" });
        const step = await stepRes.json();
        if (!stepRes.ok) throw new Error(step.detail || `Failed on ${lang.label}`);
        fetched += step.fetched_count || 0;
        added += step.new_count || 0;
        updated += step.updated_count || 0;
        skipped += step.skipped_count || 0;
        alertCount += step.alert_count || 0;
        doneLangs.push(lang.code);
        details = [...(step.details || []), ...details].slice(0, 24);
        setProgress((p) => ({
          ...p,
          percent: 12 + (i + 1) * 20,
          completedLangs: [...doneLangs],
          fetched, added, updated, skipped, alerts: alertCount,
        }));
      }

      const durationMs = Math.round(performance.now() - startTs);
      await fetch("/api/py/ingest/finalize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          fetched_count: fetched, new_count: added, updated_count: updated,
          skipped_count: skipped, alert_count: alertCount, duration_ms: durationMs, details,
        }),
      });
      setProgress((p) => ({
        ...p,
        running: false,
        percent: 100,
        currentLabel: `Done in ${(durationMs / 1000).toFixed(1)}s`,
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
        error: err instanceof Error ? err.message : "Fetch failed",
      }));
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
        flash(data.detail || "Could not analyze video.");
        return;
      }
      flash(`Saved "${data.title}" (${data.transcript_status === "FULL_TRANSCRIPT" ? "Transcript extracted" : "Metadata only"}).`);
      setYtUrl("");
      setSourceTypeFilter("YOUTUBE");
      await loadAll();
    } finally {
      setYtBusy(false);
    }
  };

  const stopCountdown = () => {
    if (countdownTimerRef.current !== null) {
      window.clearInterval(countdownTimerRef.current);
      countdownTimerRef.current = null;
    }
    setStreamCountdown(null);
  };

  const startCountdownIfNeeded = () => {
    if (firstCaptionSeenRef.current) return;
    firstCaptionSeenRef.current = true;
    setStreamCountdown(180);
    countdownTimerRef.current = window.setInterval(() => {
      setStreamCountdown((prev) => {
        if (prev === null || prev <= 1) {
          stopCountdown();
          return null;
        }
        return prev - 1;
      });
    }, 1000);
  };

  const handleStopStream = () => {
    stopCountdown();
    if (streamWsRef.current && streamWsRef.current.readyState === WebSocket.OPEN) {
      setStreamStatus("Stopping, summarizing & saving...");
      streamWsRef.current.send(JSON.stringify({ action: "stop" }));
    } else {
      setStreamRunning(false);
      setStreamStatus("Stopped.");
    }
  };

  const handleAnalyzeStream = (e: React.FormEvent) => {
    e.preventDefault();
    if (streamRunning) {
      handleStopStream();
      return;
    }
    if (!streamUrl.trim()) return;

    const targetUrl = streamUrl.trim();
    const targetTitle = streamTitle.trim() || "Live Broadcast Clip";
    const targetLang = streamLang;

    delayTimersRef.current.forEach((t) => window.clearTimeout(t));
    delayTimersRef.current = [];
    stopCountdown();
    firstCaptionSeenRef.current = false;
    setStreamRunning(true);
    setStreamChunks([]);
    setStreamDoneNote(null);
    setStreamStatus("Connecting to Azure Container App (ffmpeg + TinyASR)...");

    try {
      const ws = new WebSocket(WORKER_WS_URL);
      streamWsRef.current = ws;

      ws.onopen = () => {
        ws.send(JSON.stringify({ stream_url: targetUrl, language: targetLang, title: targetTitle }));
      };

      ws.onmessage = async (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === "status" || msg.type === "detected") {
            setStreamStatus(msg.text || "Working...");
          } else if (msg.type === "partial") {
            setStreamStatus(`LIVE: ${String(msg.text || "").slice(0, 90)}`);
          } else if (msg.type === "commit") {
            const text = String(msg.text || "");
            const emit = () => {
              startCountdownIfNeeded();
              const ts = new Date().toLocaleTimeString("en-IN", { hour12: false });
              setStreamChunks((prev) => [...prev, { ts, text }]);
            };
            if (streamDelaySec > 0) {
              const tid = window.setTimeout(emit, streamDelaySec * 1000);
              delayTimersRef.current.push(tid);
            } else {
              emit();
            }
          } else if (msg.type === "saved") {
            stopCountdown();
            const isAuto = Boolean(msg.auto_stopped);
            const doneMsg = isAuto
              ? "Auto-stopped at 3:00 safety limit — full transcript summarized & saved."
              : "Stopped manually — full transcript summarized & saved.";
            setStreamStatus(doneMsg);
            setStreamDoneNote({ kind: isAuto ? "auto" : "manual", text: doneMsg });
            flash(`Saved "${msg?.newsradar?.title || targetTitle}" from Azure TinyASR worker!`);
            setTriggerFilter("worker");
            await loadAll();
            setStreamRunning(false);
          } else if (msg.type === "error") {
            stopCountdown();
            setStreamStatus(`Error: ${msg.text || "Worker error"}`);
            flash(msg.text || "Azure stream worker error.");
            setStreamRunning(false);
          }
        } catch {
          // ignore malformed event
        }
      };

      ws.onerror = () => {
        setStreamStatus("Could not reach Azure worker WebSocket (container may be waking up — retry in 10s).");
        setStreamRunning(false);
      };

      ws.onclose = () => {
        stopCountdown();
        streamWsRef.current = null;
        setStreamRunning(false);
      };
    } catch {
      setStreamStatus("Failed to open WebSocket.");
      setStreamRunning(false);
    }
  };

  const handleAlertStatus = async (id: number, status: "ACKNOWLEDGED" | "ESCALATED") => {
    const res = await fetch(`/api/py/articles/${id}/status`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ alert_status: status }),
    });
    if (res.ok) {
      flash(`Story #${id} marked ${status}.`);
      setSelectedArticle((prev) => (prev && prev.id === id ? { ...prev, alert_status: status } : prev));
      loadAll();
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
        flash(`Webhook ${data.delivery_status} (HMAC-SHA256 logged).`);
        setLogsTab("webhooks");
        loadAll();
      }
    } finally {
      setWebhookBusy(false);
    }
  };

  const navItems: Array<{
    id: View;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
    badge?: number;
  }> = [
    { id: "stories", label: "Stories", icon: Newspaper, badge: stats?.open_alerts || 0 },
    { id: "analytics", label: "Analytics", icon: BarChart3 },
    { id: "sources", label: "Sources & Logs", icon: Layers },
  ];

  const locations = Object.keys(stats?.by_location || {});
  const storage = stats?.storage;
  const visibleStories = urgentOnly
    ? articles.filter((a) => a.urgency === "HIGH" || a.urgency === "CRITICAL")
    : articles;

  return (
    <div className="min-h-screen flex bg-[#f4f8ff] text-slate-900 relative overflow-x-hidden">
      <FloatingShapes />

      {/* Clean White Left Sidebar */}
      <aside className="hidden lg:flex flex-col justify-between w-60 shrink-0 border-r border-blue-100 bg-white/85 backdrop-blur-md p-4 sticky top-0 h-screen z-20">
        <div className="space-y-6">
          <div className="flex items-center gap-3 px-2 pt-1">
            <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-blue-600 to-sky-500 flex items-center justify-center shadow-md shadow-blue-500/25">
              <Radio className="w-5 h-5 text-white" />
            </div>
            <div>
              <p className="text-sm font-bold text-slate-900 leading-none">NewsRadar</p>
              <p className="text-[11px] text-slate-500 mt-1">Media Intelligence</p>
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
                      ? "bg-blue-600 text-white shadow-md shadow-blue-600/20"
                      : "text-slate-600 hover:text-blue-700 hover:bg-blue-50"
                  }`}
                >
                  <span className="flex items-center gap-3">
                    <Icon className={`w-4 h-4 ${active ? "text-white" : "text-slate-400"}`} />
                    {item.label}
                  </span>
                  {item.badge ? (
                    <span className={`px-1.5 py-0.5 text-[10px] font-bold rounded-full ${active ? "bg-white text-blue-700" : "bg-rose-500 text-white"}`}>
                      {item.badge}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </nav>
        </div>

        <div className="space-y-2.5 pt-4 border-t border-blue-100 text-[11px]">
          <div className="px-3 py-2.5 rounded-xl bg-blue-50/70 border border-blue-100 space-y-1.5">
            <div className="flex justify-between">
              <span className="text-slate-500">Status</span>
              <span className="text-emerald-600 font-semibold">{health.status === "healthy" ? "Online" : health.status}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Database</span>
              <span className="capitalize text-blue-700 font-medium">{health.db_mode || "auto"}</span>
            </div>
            <div className="flex justify-between">
              <span className="text-slate-500">Stored</span>
              <span className="font-mono text-slate-700">{storage?.articles ?? stats?.total_articles ?? 0}</span>
            </div>
          </div>
          <a
            href="/api/py/docs"
            target="_blank"
            rel="noreferrer"
            className="w-full flex items-center justify-center gap-1.5 py-2 rounded-xl bg-white hover:bg-blue-50 border border-blue-100 text-blue-600 font-medium transition"
          >
            API Docs <ExternalLink className="w-3 h-3" />
          </a>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col relative z-10">
        <header className="sticky top-0 z-20 h-16 border-b border-blue-100 bg-white/80 backdrop-blur-md px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-3">
          <h1 className="text-base sm:text-lg font-bold text-slate-900">
            {navItems.find((n) => n.id === view)?.label}
          </h1>
          <div className="flex items-center gap-2">
            <button
              onClick={loadAll}
              disabled={loading}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white hover:bg-blue-50 border border-blue-100 text-xs font-medium text-slate-700 cursor-pointer disabled:opacity-50"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-blue-600" : ""}`} />
              <span className="hidden sm:inline">Refresh</span>
            </button>
            <button
              onClick={handleFetchLiveNow}
              disabled={progress.running}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold shadow-md shadow-blue-600/20 cursor-pointer disabled:opacity-60"
            >
              {progress.running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
              {progress.running ? "Fetching..." : "Fetch Live Now"}
            </button>
          </div>
        </header>

        <main className="flex-1 max-w-6xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-6 pb-24 lg:pb-10 space-y-5">
          {notice && (
            <div className="p-3 rounded-2xl bg-blue-50 border border-blue-200 text-blue-800 text-xs flex items-center gap-2 shadow-sm">
              <CheckCircle2 className="w-4 h-4 text-blue-600 shrink-0" />
              <span>{notice}</span>
            </div>
          )}

          {progress.open && (
            <section className="rounded-3xl border border-blue-200 bg-white/95 p-5 space-y-3 shadow-md">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
                  {progress.running ? <Loader2 className="w-4 h-4 text-blue-600 animate-spin" /> : progress.error ? <AlertTriangle className="w-4 h-4 text-rose-500" /> : <CheckCircle2 className="w-4 h-4 text-emerald-500" />}
                  {progress.currentLabel}
                </div>
                {!progress.running && (
                  <button onClick={() => setProgress(INITIAL_PROGRESS)} className="p-1 text-slate-400 hover:text-slate-700 cursor-pointer"><X className="w-4 h-4" /></button>
                )}
              </div>
              <div className="h-2 rounded-full bg-blue-100 overflow-hidden">
                <div className={`h-full rounded-full transition-all duration-500 ${progress.error ? "bg-rose-500" : "bg-gradient-to-r from-blue-600 to-sky-400"}`} style={{ width: `${progress.percent}%` }} />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
                <div className="flex gap-1.5">
                  {LANG_ORDER.map((l) => (
                    <span key={l.code} className={`px-2 py-0.5 rounded-full font-medium ${progress.completedLangs.includes(l.code) ? "bg-emerald-50 text-emerald-700 border border-emerald-200" : "bg-slate-100 text-slate-400"}`}>
                      {progress.completedLangs.includes(l.code) ? "✓ " : ""}{l.label}
                    </span>
                  ))}
                </div>
                <span className="font-mono">Checked {progress.fetched} • +{progress.added} new • ↻{progress.updated} • ↷{progress.skipped} dupes</span>
              </div>
              {progress.error && <p className="text-xs text-rose-600">{progress.error}</p>}
            </section>
          )}

          {/* 1. STORIES (UNIFIED FEED + DB TABLE + ALERTS) */}
          {view === "stories" && (
            <>
              <div className="rounded-2xl border border-blue-100 bg-white/90 p-3 shadow-sm space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="inline-flex rounded-lg border border-blue-100 bg-blue-50/70 p-0.5">
                    <button
                      type="button"
                      onClick={() => setInputMode("youtube")}
                      className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-semibold cursor-pointer transition ${
                        inputMode === "youtube" ? "bg-white text-blue-700 shadow-xs" : "text-slate-500"
                      }`}
                    >
                      <Video className="w-3.5 h-3.5" /> YouTube URL
                    </button>
                    <button
                      type="button"
                      onClick={() => setInputMode("stream")}
                      className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-md text-xs font-semibold cursor-pointer transition ${
                        inputMode === "stream" ? "bg-white text-emerald-700 shadow-xs" : "text-slate-500"
                      }`}
                    >
                      <Radio className="w-3.5 h-3.5" /> Live Stream (TinyASR)
                    </button>
                  </div>
                  {inputMode === "stream" && (
                    <span
                      className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-[11px] font-semibold border ${
                        workerHealth === "online"
                          ? "bg-emerald-50 text-emerald-700 border-emerald-200"
                          : workerHealth === "checking"
                          ? "bg-blue-50 text-blue-700 border-blue-200"
                          : "bg-slate-100 text-slate-600 border-slate-200"
                      }`}
                      title="Checked lazily only on the Live Stream tab to avoid waking Azure from scale-to-zero"
                    >
                      <span
                        className={`w-1.5 h-1.5 rounded-full ${
                          workerHealth === "online"
                            ? "bg-emerald-500"
                            : workerHealth === "checking"
                            ? "bg-blue-500 animate-pulse"
                            : "bg-slate-400"
                        }`}
                      />
                      {workerHealth === "online"
                        ? "Worker Online"
                        : workerHealth === "checking"
                        ? "Checking..."
                        : "Sleeping (wakes on start)"}
                    </span>
                  )}
                </div>

                {inputMode === "youtube" ? (
                  <div className="space-y-2">
                    <form onSubmit={handleAnalyzeYouTube} className="flex flex-col sm:flex-row items-stretch sm:items-center gap-2">
                      <input
                        value={ytUrl}
                        onChange={(e) => setYtUrl(e.target.value)}
                        placeholder="Paste any public YouTube video link (Gemini 3.1 Flash-Lite)..."
                        className="flex-1 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-900 placeholder-slate-400 focus:outline-none focus:border-blue-500 focus:bg-white"
                      />
                      <select value={ytLang} onChange={(e) => setYtLang(e.target.value)} className="px-2.5 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-blue-500">
                        <option value="en">EN</option>
                        <option value="hi">HI</option>
                        <option value="ta">TA</option>
                        <option value="pa">PA</option>
                      </select>
                      <button type="submit" disabled={ytBusy || !ytUrl.trim()} className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50 shrink-0">
                        {ytBusy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
                        {ytBusy ? "Analyzing..." : "Analyze"}
                      </button>
                    </form>
                    <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                      <span className="text-slate-400 font-medium">Try sample:</span>
                      {SAMPLE_YOUTUBE_PRESETS.map((p) => (
                        <button
                          key={p.url}
                          type="button"
                          onClick={() => {
                            setYtUrl(p.url);
                            setYtLang(p.lang);
                          }}
                          className="px-2 py-0.5 rounded-full bg-blue-50 hover:bg-blue-100 text-blue-700 border border-blue-200 font-medium cursor-pointer transition"
                        >
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </div>
                ) : (
                  <div className="space-y-2.5">
                    <form onSubmit={handleAnalyzeStream} className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                      <input
                        value={streamUrl}
                        onChange={(e) => setStreamUrl(e.target.value)}
                        disabled={streamRunning}
                        placeholder="Paste direct .m3u8 / HLS / MP3 stream URL (YouTube: use YouTube URL tab)"
                        className="sm:col-span-5 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-900 placeholder-slate-400 focus:outline-none focus:border-emerald-500 focus:bg-white disabled:opacity-60"
                      />
                      <input
                        value={streamTitle}
                        onChange={(e) => setStreamTitle(e.target.value)}
                        disabled={streamRunning}
                        placeholder="Clip title"
                        className="sm:col-span-2 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-900 placeholder-slate-400 focus:outline-none focus:border-emerald-500 focus:bg-white disabled:opacity-60"
                      />
                      <select
                        value={streamLang}
                        onChange={(e) => setStreamLang(e.target.value)}
                        disabled={streamRunning}
                        className="sm:col-span-1 px-2 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-emerald-500 disabled:opacity-60"
                      >
                        <option value="auto">Auto</option>
                        <option value="en">EN</option>
                        <option value="hi">HI</option>
                        <option value="ta">TA</option>
                        <option value="pa">PA</option>
                      </select>
                      <select
                        value={streamDelaySec}
                        onChange={(e) => setStreamDelaySec(Number(e.target.value))}
                        disabled={streamRunning}
                        title="Caption display delay to sync with buffered VLC/browser video"
                        className="sm:col-span-1 px-2 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-emerald-500 disabled:opacity-60"
                      >
                        <option value={0}>0s</option>
                        <option value={10}>10s</option>
                        <option value={15}>15s</option>
                        <option value={20}>20s</option>
                      </select>
                      <button
                        type="submit"
                        disabled={!streamRunning && !streamUrl.trim()}
                        className={`sm:col-span-3 inline-flex items-center justify-center gap-1.5 px-3 py-2 rounded-xl text-white text-xs font-semibold cursor-pointer disabled:opacity-50 ${
                          streamRunning
                            ? "bg-rose-600 hover:bg-rose-700"
                            : "bg-emerald-600 hover:bg-emerald-700"
                        }`}
                      >
                        {streamRunning ? (
                          <>
                            <X className="w-3.5 h-3.5" /> Stop &amp; Save
                          </>
                        ) : (
                          <>
                            <Radio className="w-3.5 h-3.5" /> Start Live
                          </>
                        )}
                      </button>
                    </form>

                    {!streamRunning && (
                      <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                        <span className="text-slate-400 font-medium">Try sample:</span>
                        {SAMPLE_STREAM_PRESETS.map((p) => (
                          <button
                            key={p.url}
                            type="button"
                            onClick={() => {
                              setStreamUrl(p.url);
                              setStreamTitle(p.title);
                              setStreamLang(p.lang);
                            }}
                            className="px-2 py-0.5 rounded-full bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 font-medium cursor-pointer transition"
                          >
                            {p.label}
                          </button>
                        ))}
                      </div>
                    )}

                    {(streamStatus || streamChunks.length > 0) && (
                      <div className="rounded-xl bg-emerald-50/60 border border-emerald-200 p-3 space-y-2">
                        <div className="flex items-center justify-between gap-2 text-[11px] font-medium text-emerald-800">
                          <span className="inline-flex items-center gap-1.5">
                            {streamRunning && <span className="w-2 h-2 rounded-full bg-rose-500 animate-pulse" />}
                            {streamStatus}
                          </span>
                          <div className="flex items-center gap-2 shrink-0">
                            {streamCountdown !== null && (
                              <span
                                className={`font-mono px-2 py-0.5 rounded-full border ${
                                  streamCountdown <= 30
                                    ? "bg-amber-100 text-amber-800 border-amber-300"
                                    : "bg-white text-emerald-700 border-emerald-200"
                                }`}
                              >
                                {Math.floor(streamCountdown / 60)}:{String(streamCountdown % 60).padStart(2, "0")} left (3:00 limit)
                              </span>
                            )}
                            <span className="font-mono text-emerald-700">{streamChunks.length} chunk(s)</span>
                          </div>
                        </div>
                        {streamChunks.length > 0 && (
                          <div
                            ref={streamBoxRef}
                            className="max-h-40 overflow-y-auto scroll-smooth space-y-1.5 text-xs text-slate-800 bg-white/80 rounded-lg border border-emerald-100 p-2.5"
                          >
                            {streamChunks.map((c, idx) => (
                              <p key={idx} className="leading-relaxed">
                                <span className="font-mono text-[10px] text-emerald-700 mr-1.5">[{c.ts}]</span>
                                {c.text}
                              </p>
                            ))}
                          </div>
                        )}
                        {streamDoneNote && (
                          <div
                            className={`rounded-lg px-3 py-2 text-xs font-medium flex items-center gap-2 border ${
                              streamDoneNote.kind === "auto"
                                ? "bg-amber-50 text-amber-800 border-amber-200"
                                : "bg-blue-50 text-blue-800 border-blue-200"
                            }`}
                          >
                            <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
                            <span>{streamDoneNote.text}</span>
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="rounded-2xl border border-blue-100 bg-white/90 p-3.5 shadow-sm flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap gap-1.5">
                    {["", "en", "hi", "ta", "pa"].map((code) => (
                      <button
                        key={code || "all"}
                        onClick={() => setLangFilter(code)}
                        className={`px-3 py-1.5 rounded-lg text-xs font-medium cursor-pointer transition ${
                          langFilter === code ? "bg-blue-600 text-white" : "bg-blue-50/70 text-slate-600 hover:bg-blue-100"
                        }`}
                      >
                        {code ? LANG_LABEL[code] : "All"}
                      </button>
                    ))}
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      onClick={() => setUrgentOnly(!urgentOnly)}
                      className={`inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer transition ${
                        urgentOnly
                          ? "bg-rose-600 text-white"
                          : "bg-rose-50 text-rose-700 border border-rose-200 hover:bg-rose-100"
                      }`}
                    >
                      <AlertTriangle className="w-3 h-3" /> Urgent Only
                    </button>
                    <div className="inline-flex rounded-lg border border-blue-100 bg-blue-50/60 p-0.5">
                      <button
                        onClick={() => setStoriesMode("cards")}
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer ${
                          storiesMode === "cards" ? "bg-white text-blue-700 shadow-xs" : "text-slate-500"
                        }`}
                      >
                        <LayoutGrid className="w-3.5 h-3.5" /> Cards
                      </button>
                      <button
                        onClick={() => setStoriesMode("table")}
                        className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-md text-xs font-medium cursor-pointer ${
                          storiesMode === "table" ? "bg-white text-blue-700 shadow-xs" : "text-slate-500"
                        }`}
                      >
                        <List className="w-3.5 h-3.5" /> Table
                      </button>
                    </div>
                    <button
                      onClick={() => exportArticlesCsv(visibleStories)}
                      disabled={visibleStories.length === 0}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-50"
                    >
                      <Download className="w-3.5 h-3.5" /> CSV
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                  <div className="relative sm:col-span-4">
                    <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                    <input
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      placeholder="Search headlines, transcripts..."
                      className="w-full pl-9 pr-12 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-900 placeholder-slate-400 focus:outline-none focus:border-blue-500 focus:bg-white"
                    />
                    {search.trim() && (
                      <span className="absolute right-2 top-2 px-1.5 py-0.5 rounded text-[9px] font-mono bg-blue-100 text-blue-700">
                        {searchMode === "postgres_fts" ? "FTS" : "SQL"}
                      </span>
                    )}
                  </div>
                  <select value={sourceTypeFilter} onChange={(e) => setSourceTypeFilter(e.target.value)} className="sm:col-span-2 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-blue-500">
                    <option value="">All Types</option>
                    <option value="NEWS_RSS">News RSS</option>
                    <option value="YOUTUBE">YouTube</option>
                    <option value="AUDIO_STREAM">Audio/Stream</option>
                  </select>
                  <select value={triggerFilter} onChange={(e) => setTriggerFilter(e.target.value)} className="sm:col-span-2 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-blue-500">
                    <option value="">All Triggers</option>
                    <option value="cron">Cron</option>
                    <option value="manual">Manual</option>
                    <option value="url">YouTube URL</option>
                    <option value="worker">Worker (TinyASR)</option>
                  </select>
                  <select value={urgencyFilter} onChange={(e) => setUrgencyFilter(e.target.value)} className="sm:col-span-2 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-blue-500">
                    <option value="">All Urgencies</option>
                    <option value="CRITICAL">Critical</option>
                    <option value="HIGH">High</option>
                    <option value="MEDIUM">Medium</option>
                    <option value="LOW">Low</option>
                  </select>
                  <select value={locationFilter} onChange={(e) => setLocationFilter(e.target.value)} className="sm:col-span-2 px-3 py-2 rounded-xl bg-slate-50 border border-slate-200 text-xs text-slate-700 focus:outline-none focus:border-blue-500">
                    <option value="">All Locations</option>
                    {locations.map((loc) => <option key={loc} value={loc}>{loc}</option>)}
                  </select>
                </div>
              </div>

              {visibleStories.length === 0 ? (
                <div className="rounded-3xl border border-dashed border-blue-200 bg-white/80 p-12 text-center space-y-2">
                  <Globe className="w-8 h-8 text-blue-400 mx-auto" />
                  <p className="text-sm font-semibold text-slate-800">No stories match</p>
                  <p className="text-xs text-slate-500">Click <strong>Fetch Live Now</strong> or adjust your filters.</p>
                </div>
              ) : storiesMode === "cards" ? (
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                  {visibleStories.map((a) => (
                    <article
                      key={a.id}
                      onClick={() => setSelectedArticle(a)}
                      className="rounded-3xl border border-blue-100 bg-white/90 hover:border-blue-300 hover:shadow-md p-5 flex flex-col justify-between gap-3 transition cursor-pointer"
                    >
                      <div className="space-y-2">
                        <div className="flex flex-wrap items-center gap-1.5 text-[10px] font-semibold">
                          <span className={`px-2 py-0.5 rounded-full border uppercase ${TRIGGER_BADGE[(a.trigger_source || "cron").toLowerCase()] || TRIGGER_BADGE.cron}`}>
                            {TRIGGER_LABEL[(a.trigger_source || "cron").toLowerCase()] || "Cron"}
                          </span>
                          {a.source_type === "YOUTUBE" && (
                            <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200">
                              <Video className="w-2.5 h-2.5" /> YouTube
                            </span>
                          )}
                          <span className="px-2 py-0.5 rounded-full bg-blue-50 text-blue-700 border border-blue-200">
                            {LANG_LABEL[a.language] || a.language.toUpperCase()}
                          </span>
                          <span className={`px-2 py-0.5 rounded-full border ${URGENCY_BADGE[a.urgency] || URGENCY_BADGE.LOW}`}>
                            {a.urgency}
                          </span>
                          <span className={`px-2 py-0.5 rounded-full border ${SENTIMENT_BADGE[a.sentiment] || SENTIMENT_BADGE.NEUTRAL}`}>
                            {a.sentiment}
                          </span>
                          {a.location && (
                            <span className="inline-flex items-center gap-0.5 px-2 py-0.5 rounded-full bg-teal-50 text-teal-700 border border-teal-200">
                              <MapPin className="w-2.5 h-2.5" /> {a.location}
                            </span>
                          )}
                        </div>
                        <h2 className="text-sm font-semibold text-slate-900 leading-snug">
                          {a.english_title || a.original_title}
                        </h2>
                        <p className="text-xs text-slate-600 leading-relaxed line-clamp-2">{a.summary}</p>
                      </div>
                      <div className="flex items-center justify-between gap-2 pt-3 border-t border-slate-100 text-[11px]">
                        <span className="text-slate-500 truncate">{a.source} • <span className="font-mono">{cleanDomain(a.url)}</span></span>
                        <span className="text-blue-600 font-medium shrink-0">Inspect →</span>
                      </div>
                    </article>
                  ))}
                </div>
              ) : (
                <div className="rounded-3xl border border-blue-100 bg-white/95 shadow-sm overflow-hidden">
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-blue-50/70 text-slate-600 border-b border-blue-100">
                        <tr>
                          <th className="py-3 px-4 font-semibold">ID</th>
                          <th className="py-3 px-4 font-semibold">Trigger</th>
                          <th className="py-3 px-4 font-semibold">Type</th>
                          <th className="py-3 px-4 font-semibold">Lang</th>
                          <th className="py-3 px-4 font-semibold">Domain</th>
                          <th className="py-3 px-4 font-semibold">Headline</th>
                          <th className="py-3 px-4 font-semibold">Urgency</th>
                          <th className="py-3 px-4 font-semibold">Location</th>
                          <th className="py-3 px-4 font-semibold">Saved</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {visibleStories.map((a) => (
                          <tr
                            key={a.id}
                            onClick={() => setSelectedArticle(a)}
                            className="hover:bg-blue-50/50 cursor-pointer transition"
                          >
                            <td className="py-2.5 px-4 font-mono text-slate-400">#{a.id}</td>
                            <td className="py-2.5 px-4">
                              <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border uppercase ${TRIGGER_BADGE[(a.trigger_source || "cron").toLowerCase()] || TRIGGER_BADGE.cron}`}>
                                {TRIGGER_LABEL[(a.trigger_source || "cron").toLowerCase()] || "Cron"}
                              </span>
                            </td>
                            <td className="py-2.5 px-4">{SOURCE_TYPE_LABEL[a.source_type || "NEWS_RSS"]}</td>
                            <td className="py-2.5 px-4 uppercase font-mono text-blue-700">{a.language}</td>
                            <td className="py-2.5 px-4 font-mono text-slate-500">{cleanDomain(a.url)}</td>
                            <td className="py-2.5 px-4 font-medium text-slate-900 max-w-xs truncate">{a.english_title || a.original_title}</td>
                            <td className="py-2.5 px-4">
                              <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border ${URGENCY_BADGE[a.urgency] || URGENCY_BADGE.LOW}`}>
                                {a.urgency}
                              </span>
                            </td>
                            <td className="py-2.5 px-4 text-slate-600">{a.location || "India"}</td>
                            <td className="py-2.5 px-4 text-slate-500 whitespace-nowrap">{fmtTime(a.created_at)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          )}

          {/* 2. SOURCES & LOGS */}
          {view === "sources" && (
            <div className="space-y-5">
              <div className="rounded-3xl border border-blue-100 bg-white/95 shadow-sm overflow-hidden">
                <div className="px-5 py-4 border-b border-blue-100">
                  <h2 className="text-sm font-semibold text-slate-900">Active Sources ({sourcesData?.feeds.length || 8})</h2>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs text-left">
                    <thead className="bg-blue-50/70 text-slate-600 border-b border-blue-100">
                      <tr>
                        <th className="py-3 px-4 font-semibold">Source</th>
                        <th className="py-3 px-4 font-semibold">Type</th>
                        <th className="py-3 px-4 font-semibold">Lang</th>
                        <th className="py-3 px-4 font-semibold">Domain</th>
                        <th className="py-3 px-4 font-semibold">Saved</th>
                        <th className="py-3 px-4 font-semibold">Open</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {(sourcesData?.feeds || []).map((f) => (
                        <tr key={f.id} className="hover:bg-blue-50/40">
                          <td className="py-3 px-4 font-medium text-slate-900">{f.name}</td>
                          <td className="py-3 px-4">{SOURCE_TYPE_LABEL[f.source_type]}</td>
                          <td className="py-3 px-4 uppercase font-mono text-blue-700">{f.language}</td>
                          <td className="py-3 px-4 font-mono text-slate-500">{f.domain}</td>
                          <td className="py-3 px-4 font-mono text-emerald-700 font-semibold">{f.saved_count}</td>
                          <td className="py-3 px-4"><a href={f.url} target="_blank" rel="noreferrer" className="text-blue-600 hover:text-blue-800"><ExternalLink className="w-3.5 h-3.5" /></a></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="rounded-3xl border border-blue-100 bg-white/95 shadow-sm overflow-hidden">
                <div className="px-5 py-3.5 border-b border-blue-100 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex gap-1.5">
                    <button
                      onClick={() => setLogsTab("runs")}
                      className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                        logsTab === "runs" ? "bg-blue-600 text-white" : "bg-blue-50 text-slate-600"
                      }`}
                    >
                      Run History ({runs.length})
                    </button>
                    <button
                      onClick={() => setLogsTab("webhooks")}
                      className={`px-3 py-1.5 rounded-lg text-xs font-semibold cursor-pointer ${
                        logsTab === "webhooks" ? "bg-blue-600 text-white" : "bg-blue-50 text-slate-600"
                      }`}
                    >
                      Webhook Logs ({webhookLogs.length})
                    </button>
                  </div>
                  <button
                    onClick={handleTestWebhook}
                    disabled={webhookBusy}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold cursor-pointer disabled:opacity-60"
                  >
                    <Send className="w-3.5 h-3.5" />
                    {webhookBusy ? "Sending..." : "Test Webhook"}
                  </button>
                </div>

                {logsTab === "runs" ? (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-blue-50/70 text-slate-600 border-b border-blue-100">
                        <tr>
                          <th className="py-2.5 px-4 font-semibold">ID</th>
                          <th className="py-2.5 px-4 font-semibold">Trigger</th>
                          <th className="py-2.5 px-4 font-semibold">Checked</th>
                          <th className="py-2.5 px-4 font-semibold">New</th>
                          <th className="py-2.5 px-4 font-semibold">Updated</th>
                          <th className="py-2.5 px-4 font-semibold">Skipped</th>
                          <th className="py-2.5 px-4 font-semibold">Duration</th>
                          <th className="py-2.5 px-4 font-semibold">Time</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {runs.length === 0 ? (
                          <tr><td colSpan={8} className="py-8 text-center text-slate-400">No runs yet.</td></tr>
                        ) : (
                          runs.map((r) => (
                            <tr key={r.id} className="hover:bg-blue-50/40">
                              <td className="py-2.5 px-4 font-mono text-slate-400">#{r.id}</td>
                              <td className="py-2.5 px-4">
                                <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold border uppercase ${TRIGGER_BADGE[(r.trigger_source || "manual").toLowerCase()] || TRIGGER_BADGE.manual}`}>
                                  {r.trigger_source || "manual"}
                                </span>
                              </td>
                              <td className="py-2.5 px-4 font-mono">{r.fetched_count}</td>
                              <td className="py-2.5 px-4 font-mono text-blue-600 font-semibold">+{r.new_count}</td>
                              <td className="py-2.5 px-4 font-mono text-amber-600">{r.updated_count ?? 0}</td>
                              <td className="py-2.5 px-4 font-mono text-slate-500">{r.skipped_count ?? 0}</td>
                              <td className="py-2.5 px-4 font-mono text-slate-600">{r.duration_ms} ms</td>
                              <td className="py-2.5 px-4 text-slate-500 whitespace-nowrap">{fmtTime(r.created_at)}</td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-xs text-left">
                      <thead className="bg-blue-50/70 text-slate-600 border-b border-blue-100">
                        <tr>
                          <th className="py-2.5 px-4 font-semibold">Event</th>
                          <th className="py-2.5 px-4 font-semibold">Article</th>
                          <th className="py-2.5 px-4 font-semibold">Status</th>
                          <th className="py-2.5 px-4 font-semibold">Signature</th>
                          <th className="py-2.5 px-4 font-semibold">Time</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {webhookLogs.length === 0 ? (
                          <tr><td colSpan={5} className="py-8 text-center text-slate-400">No webhook logs yet.</td></tr>
                        ) : (
                          webhookLogs.map((w) => (
                            <tr key={w.id} className="hover:bg-blue-50/40">
                              <td className="py-2.5 px-4 font-mono text-slate-700">{w.event_type}</td>
                              <td className="py-2.5 px-4 text-slate-800 max-w-xs truncate">{w.article_title}</td>
                              <td className="py-2.5 px-4">
                                <span className={`px-2 py-0.5 rounded-full text-[10px] font-semibold ${w.delivery_status === "DELIVERED" ? "bg-emerald-50 text-emerald-700" : w.delivery_status === "SIMULATED" ? "bg-blue-50 text-blue-700" : "bg-rose-50 text-rose-700"}`}>
                                  {w.delivery_status}
                                </span>
                              </td>
                              <td className="py-2.5 px-4 font-mono text-[10px] text-slate-500">{w.signature}</td>
                              <td className="py-2.5 px-4 text-slate-500 whitespace-nowrap">{fmtTime(w.created_at)}</td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* 3. ANALYTICS */}
          {view === "analytics" && (
            <div className="space-y-5">
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                <div className="rounded-3xl border border-blue-100 bg-white/90 p-5 shadow-sm">
                  <Newspaper className="w-5 h-5 text-blue-600 mb-2.5" />
                  <p className="text-2xl font-bold font-mono text-slate-900">{stats?.total_articles ?? 0}</p>
                  <p className="text-xs text-slate-500 mt-1">Stored Articles</p>
                </div>
                <div className="rounded-3xl border border-blue-100 bg-white/90 p-5 shadow-sm">
                  <AlertTriangle className="w-5 h-5 text-rose-500 mb-2.5" />
                  <p className="text-2xl font-bold font-mono text-slate-900">{stats?.open_alerts ?? 0}</p>
                  <p className="text-xs text-slate-500 mt-1">Open Alerts</p>
                </div>
                <div className="rounded-3xl border border-blue-100 bg-white/90 p-5 shadow-sm">
                  <ShieldCheck className="w-5 h-5 text-emerald-600 mb-2.5" />
                  <p className="text-2xl font-bold font-mono text-emerald-600">{stats?.duplicate_rate_pct ?? 0}%</p>
                  <p className="text-xs text-slate-500 mt-1">Dupes Skipped</p>
                </div>
                <div className="rounded-3xl border border-blue-100 bg-white/90 p-5 shadow-sm">
                  <Database className="w-5 h-5 text-sky-600 mb-2.5" />
                  <p className="text-2xl font-bold capitalize text-slate-900">{stats?.db_mode || "auto"}</p>
                  <p className="text-xs text-slate-500 mt-1">{stats?.last_run ? `${stats.last_run.duration_ms} ms last run` : "No runs yet"}</p>
                </div>
              </div>

              <RunEfficiencyChart runs={stats?.recent_runs || []} />

              <div className="rounded-3xl border border-emerald-100 bg-white/90 p-5 shadow-sm space-y-4">
                <div className="flex items-center gap-2">
                  <div className="w-8 h-8 rounded-xl bg-emerald-50 border border-emerald-200 flex items-center justify-center">
                    <Radio className="w-4 h-4 text-emerald-600" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">Live Worker Activity (Azure TinyASR)</h3>
                    <p className="text-[11px] text-slate-500">Tracked from Postgres — zero Azure secrets stored in Vercel</p>
                  </div>
                </div>
                <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
                  <div className="rounded-2xl bg-slate-50/90 border border-slate-100 p-3.5">
                    <p className="text-xl font-bold font-mono text-slate-900">{stats?.worker_stats?.total_sessions ?? 0}</p>
                    <p className="text-[11px] text-slate-500 mt-0.5">Live Sessions Saved</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50/90 border border-slate-100 p-3.5">
                    <p className="text-xl font-bold font-mono text-emerald-600">
                      {(stats?.worker_stats?.total_chars ?? 0).toLocaleString()}
                    </p>
                    <p className="text-[11px] text-slate-500 mt-0.5">Transcript Chars Captured</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50/90 border border-slate-100 p-3.5">
                    <p className="text-sm font-semibold text-slate-900 truncate">
                      {Object.entries(stats?.worker_stats?.by_language || {}).length > 0
                        ? Object.entries(stats?.worker_stats?.by_language || {})
                            .map(([k, v]) => `${k.toUpperCase()} (${v})`)
                            .join(", ")
                        : "—"}
                    </p>
                    <p className="text-[11px] text-slate-500 mt-1">Languages Captured</p>
                  </div>
                  <div className="rounded-2xl bg-slate-50/90 border border-slate-100 p-3.5">
                    <p className="text-xs font-semibold text-slate-900 truncate">
                      {stats?.worker_stats?.last_session_at
                        ? fmtTime(stats.worker_stats.last_session_at)
                        : "No live sessions yet"}
                    </p>
                    <p className="text-[11px] text-slate-500 mt-1 truncate">
                      {stats?.worker_stats?.last_source || "Last Live Stream"}
                    </p>
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5">
                <BarCard title="Top Domains" data={stats?.by_domain || {}} barColor="bg-blue-600" />
                <BarCard title="By Trigger" data={stats?.by_trigger || {}} barColor="bg-indigo-600" labelMap={TRIGGER_LABEL} />
                <BarCard title="Source Type" data={stats?.by_source_type || {}} barColor="bg-sky-500" labelMap={SOURCE_TYPE_LABEL} />
                <BarCard title="Language" data={stats?.by_language || {}} barColor="bg-cyan-500" labelMap={LANG_LABEL} />
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-5">
                <SentimentDonut data={stats?.by_sentiment || {}} />
                <BarCard title="Urgency" data={stats?.by_urgency || {}} barColor="bg-amber-500" />
                <BarCard title="Department" data={stats?.by_department || {}} barColor="bg-emerald-500" />
                <BarCard title="Location" data={stats?.by_location || {}} barColor="bg-teal-500" />
              </div>
            </div>
          )}
        </main>
      </div>

      {/* Clean Record Inspector Drawer */}
      {selectedArticle && (
        <div className="fixed inset-0 z-50 bg-slate-900/35 backdrop-blur-xs flex justify-end" onClick={() => setSelectedArticle(null)}>
          <div
            className="w-full max-w-md bg-white h-full shadow-2xl border-l border-blue-100 p-6 overflow-y-auto space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3">
              <div>
                <p className="text-[11px] font-mono text-blue-600">Record #{selectedArticle.id}</p>
                <h2 className="text-base font-bold text-slate-900 mt-1">{selectedArticle.english_title || selectedArticle.original_title}</h2>
              </div>
              <button onClick={() => setSelectedArticle(null)} className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-500 cursor-pointer"><X className="w-4 h-4" /></button>
            </div>

            <div className="flex flex-wrap gap-1.5 text-[11px] font-semibold">
              <span className="px-2.5 py-0.5 rounded-full bg-blue-50 text-blue-700 border border-blue-200">{LANG_LABEL[selectedArticle.language] || selectedArticle.language}</span>
              <span className={`px-2.5 py-0.5 rounded-full border ${URGENCY_BADGE[selectedArticle.urgency]}`}>{selectedArticle.urgency}</span>
              <span className={`px-2.5 py-0.5 rounded-full border ${SENTIMENT_BADGE[selectedArticle.sentiment]}`}>{selectedArticle.sentiment}</span>
              <span className="px-2.5 py-0.5 rounded-full bg-teal-50 text-teal-700 border border-teal-200">{selectedArticle.location || "India"}</span>
            </div>

            <div className="space-y-1.5">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Summary</p>
              <p className="text-xs text-slate-700 leading-relaxed">{selectedArticle.summary}</p>
            </div>

            {selectedArticle.language !== "en" && (
              <div className="space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Original Headline</p>
                <p className="text-xs text-slate-600">{selectedArticle.original_title}</p>
              </div>
            )}

            {selectedArticle.transcript_text && (
              <div className="space-y-1.5">
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Transcript</p>
                <div className="rounded-2xl bg-blue-50/60 border border-blue-100 p-3 text-xs text-slate-700 leading-relaxed max-h-56 overflow-y-auto">
                  {selectedArticle.transcript_text}
                </div>
              </div>
            )}

            <div className="rounded-2xl bg-slate-50 border border-slate-200 p-3.5 text-[11px] space-y-1.5 font-mono text-slate-600">
              <div><strong>trigger:</strong> {(selectedArticle.trigger_source || "cron").toUpperCase()}</div>
              <div><strong>source:</strong> {selectedArticle.source}</div>
              <div><strong>domain:</strong> {cleanDomain(selectedArticle.url)}</div>
              <div><strong>department:</strong> {selectedArticle.department}</div>
              <div><strong>transcript_status:</strong> {selectedArticle.transcript_status || "NONE"}</div>
              <div><strong>entities:</strong> {selectedArticle.entities || "—"}</div>
              <div><strong>saved_at:</strong> {fmtTime(selectedArticle.created_at)}</div>
            </div>

            {(selectedArticle.urgency === "HIGH" || selectedArticle.urgency === "CRITICAL") && (
              <div className="flex gap-2">
                <button
                  onClick={() => handleAlertStatus(selectedArticle.id, "ACKNOWLEDGED")}
                  className="flex-1 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold cursor-pointer"
                >
                  Acknowledge
                </button>
                <button
                  onClick={() => handleAlertStatus(selectedArticle.id, "ESCALATED")}
                  className="flex-1 py-2 rounded-xl bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold cursor-pointer"
                >
                  Escalate
                </button>
              </div>
            )}

            <a
              href={selectedArticle.url}
              target="_blank"
              rel="noreferrer"
              className="w-full inline-flex items-center justify-center gap-2 py-2.5 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-semibold"
            >
              Open Original Source <ExternalLink className="w-3.5 h-3.5" />
            </a>
          </div>
        </div>
      )}

      {/* Mobile Bottom Nav */}
      <nav className="lg:hidden fixed bottom-0 inset-x-0 z-30 border-t border-blue-100 bg-white/95 backdrop-blur-md px-2 py-1.5">
        <div className="grid grid-cols-3 gap-1">
          {navItems.map((item) => {
            const Icon = item.icon;
            const active = view === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setView(item.id)}
                className={`relative flex flex-col items-center py-1.5 rounded-xl text-[10px] font-medium cursor-pointer ${
                  active ? "text-blue-700 bg-blue-50" : "text-slate-500"
                }`}
              >
                <Icon className="w-4 h-4" />
                <span>{item.label.split(" ")[0]}</span>
                {item.badge ? <span className="absolute top-1 right-2.5 w-2 h-2 rounded-full bg-rose-500" /> : null}
              </button>
            );
          })}
        </div>
      </nav>
    </div>
  );
}
