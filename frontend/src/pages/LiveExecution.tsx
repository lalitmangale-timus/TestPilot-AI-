import {
  Activity, AlertTriangle, Ban, Bug, Camera, CheckCircle2, CircleDashed, Clock, Copy, Download, FileSearch, Globe, Layers, Loader2, MonitorSmartphone,
  Pause, Play, RotateCcw, SlidersHorizontal, Smartphone, Tablet, Monitor, XCircle, Wrench,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { CrawlGraph, GraphLegend, STATE_META, nodeKind, type GraphNode } from "../components/CrawlGraph";
import { HardwareStrip, useHardware } from "../components/HardwarePanel";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Button, Card, Hint, Input, Modal, Notice, PageHeader, ProgressRing, RunStatus, SeverityBadge, Tabs, cx, useToast } from "../components/ui";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { duration, shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Counts, Finding, Paged, Run, StageState } from "../lib/types";

export interface Ev { seq: number; type: string; level: string; message: string; data: Record<string, any>; created_at: string }

/** Friendly stage labels mapped from real worker stages. */
export const STEPS: { id: string; label: string; worker: string[] }[] = [
  { id: "scope", label: "Scope", worker: ["scope", "queued"] },
  { id: "discovery", label: "Discover", worker: ["discovery"] },
  { id: "planning", label: "Plan", worker: ["planning", "generation"] },
  { id: "execution", label: "Test", worker: ["execution"] },
  { id: "audit", label: "Audit", worker: ["audit"] },
  { id: "vision", label: "Visual review", worker: ["vision"] },
  { id: "report", label: "Report", worker: [] },
];
const ACTIVE = ["queued", "running"];
const norm = (u?: string | null) => (u || "").replace(/#.*$/, "").replace(/\/$/, "");
const deviceOf = (vp?: string) => (/mobile|phone|390|375|360/i.test(vp || "") ? "mobile" : /tablet|ipad|768|810|820/i.test(vp || "") ? "tablet" : "desktop");

export function stageStates(run: Run | null, status: string, stage: string, counts: Counts): { id: string; label: string; status: string; reason?: string }[] {
  const recorded = counts.stages as Record<string, StageState> | undefined;
  if (recorded) return STEPS.map((s) => ({ id: s.id, label: s.label, status: recorded[s.id]?.status || "pending", reason: recorded[s.id]?.reason }));
  // scans recorded before per-stage status existed: only the current stage is known
  const cur = STEPS.findIndex((s) => s.worker.includes(stage));
  return STEPS.map((s, i) => ({ id: s.id, label: s.label,
    status: ACTIVE.includes(status) ? (i === cur ? "running" : i < cur ? "completed" : "pending") : "unknown",
    reason: !ACTIVE.includes(status) && run ? "Not recorded for scans made before stage tracking" : undefined }));
}

const STAGE_STYLE: Record<string, { cls: string; icon: ReactNode; text: string }> = {
  running: { cls: "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]", icon: <Loader2 className="size-3.5 animate-spin" aria-hidden />, text: "in progress" },
  completed: { cls: "border-emerald-500/40 text-[var(--text)]", icon: <CheckCircle2 className="size-3.5 text-emerald-600 dark:text-emerald-400" aria-hidden />, text: "done" },
  partial: { cls: "border-amber-500/60 text-amber-800 dark:text-amber-300", icon: <AlertTriangle className="size-3.5" aria-hidden />, text: "partial" },
  skipped: { cls: "border-dashed border-[var(--border)] text-[var(--muted)]", icon: <CircleDashed className="size-3.5" aria-hidden />, text: "skipped" },
  failed: { cls: "border-red-500/50 text-red-700 dark:text-red-300", icon: <XCircle className="size-3.5" aria-hidden />, text: "failed" },
  cancelled: { cls: "border-amber-500/50 text-amber-800 dark:text-amber-300", icon: <Ban className="size-3.5" aria-hidden />, text: "cancelled" },
  pending: { cls: "border-dashed border-[var(--border)] text-[var(--muted)]", icon: <CircleDashed className="size-3.5" aria-hidden />, text: "not started" },
  unknown: { cls: "border-dashed border-[var(--border)] text-[var(--muted)]", icon: <CircleDashed className="size-3.5" aria-hidden />, text: "not recorded" },
};

export function Stepper({ steps }: { steps: ReturnType<typeof stageStates> }) {
  return (
    <ol className="flex flex-wrap items-center gap-1.5" aria-label="Scan stages">
      {steps.map((s, i) => {
        const st = STAGE_STYLE[s.status] || STAGE_STYLE.pending;
        return (
          <li key={s.id} className="flex items-center gap-1.5">
            <span title={s.reason ? `${s.label}: ${st.text} (${s.reason})` : `${s.label}: ${st.text}`}
              className={cx("flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs", st.cls, s.status === "running" && "tp-pulse")}>
              {st.icon}<span className="font-medium">{s.label}</span><span className="sr-only">: {st.text}{s.reason ? `, ${s.reason}` : ""}</span>
            </span>
            {i < steps.length - 1 && <span className="h-px w-3 bg-[var(--border)]" aria-hidden />}
          </li>
        );
      })}
    </ol>
  );
}

function Metric({ icon, label, value, sub, ring, hint }: { icon: ReactNode; label: string; value: ReactNode; sub?: ReactNode; ring?: { v: number; t: number | null | undefined }; hint?: string }) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
      {ring ? <ProgressRing value={ring.v} total={ring.t} size={40} label={label} /> : <span className="grid size-10 place-items-center rounded-full bg-[var(--surface-2)] text-[var(--muted)]">{icon}</span>}
      <div className="min-w-0">
        <div className="flex items-center text-[11px] font-medium text-[var(--muted)]">{label}{hint && <Hint text={hint} />}</div>
        <div className="text-lg leading-tight font-semibold tabular-nums">{value}</div>
        {sub && <div className="truncate text-[11px] text-[var(--muted)]">{sub}</div>}
      </div>
    </div>
  );
}

interface Shot { id: string; annotated?: string; url: string; browser: string; viewport: string; at: string; label: string }
interface FeedItem { seq: number; at: string; icon: ReactNode; text: ReactNode; tone?: "bad" | "warn" | "good" }

function feedItem(e: Ev): FeedItem | null {
  const d = e.data || {};
  const at = e.created_at;
  if (e.type === "page") {
    if (d.state === "crawling") return null; // shown in "Now checking"
    if (d.state === "failed") return { seq: e.seq, at, icon: <XCircle className="size-3.5 text-red-600" aria-hidden />, text: <>Page failed to load: <b>{shortUrl(d.url)}</b></>, tone: "bad" };
    if (d.state === "skipped" || d.state === "excluded") return { seq: e.seq, at, icon: <CircleDashed className="size-3.5" aria-hidden />, text: <>Skipped {shortUrl(d.url)}{d.reason ? `: ${d.reason}` : ""}</> };
    if (d.state === "crawled" || d.crawled) return { seq: e.seq, at, icon: <Globe className="size-3.5 text-emerald-600" aria-hidden />,
      text: <>Checked <b>{shortUrl(d.url)}</b>{d.status ? ` (HTTP ${d.status})` : ""}{d.children_total ? `, found ${d.children_total} new page(s)` : ""}</>, tone: (d.status ?? 0) >= 400 ? "warn" : undefined };
    return null;
  }
  if (e.type === "test") {
    if (d.status === "running") return null;
    const pass = d.status === "Passed", fail = d.status === "Failed";
    const kind = d.failure_kind === "automation" ? " (automation problem, not a confirmed site issue)" : d.failure_kind === "infrastructure" ? " (browser/network problem)" : "";
    return { seq: e.seq, at, icon: pass ? <CheckCircle2 className="size-3.5 text-emerald-600" aria-hidden /> : fail ? <XCircle className="size-3.5 text-red-600" aria-hidden /> : <CircleDashed className="size-3.5" aria-hidden />,
      text: <>{pass ? "Test passed" : fail ? "Test failed" : `Test ${String(d.status || "").toLowerCase()}`}: {d.title || d.case}{fail ? kind : ""} <span className="text-[var(--muted)]">[{d.viewport}]</span></>,
      tone: fail ? (d.failure_kind === "defect" ? "bad" : "warn") : pass ? "good" : undefined };
  }
  if (e.type === "screenshot") return { seq: e.seq, at, icon: <Camera className="size-3.5" aria-hidden />, text: <>Screenshot captured: {shortUrl(d.url)} <span className="text-[var(--muted)]">[{d.browser} {d.viewport}]</span></> };
  if (e.type === "stage") return { seq: e.seq, at, icon: <Layers className="size-3.5 text-[var(--accent)]" aria-hidden />, text: <b>{e.message}</b> };
  if (e.type === "done") return { seq: e.seq, at, icon: <CheckCircle2 className="size-3.5" aria-hidden />, text: <b>{e.message}</b>, tone: d.status === "failed" ? "bad" : d.status === "completed" ? "good" : "warn" };
  if (e.type === "agent") return { seq: e.seq, at, icon: <Wrench className="size-3.5" aria-hidden />, text: e.message };
  if (e.type === "error") return { seq: e.seq, at, icon: <XCircle className="size-3.5 text-red-600" aria-hidden />, text: e.message, tone: "bad" };
  if (/limit reached|timed out|timeout/i.test(e.message)) return { seq: e.seq, at, icon: <Clock className="size-3.5 text-amber-600" aria-hidden />, text: e.message, tone: "warn" };
  return null;
}

export default function LiveExecution() {
  const { can, projectId } = useApp();
  const toast = useToast();
  const { runs, runId, setRunId, loading, reload } = useRunSelection();
  const run = useApi<Run>(runId ? `runs/${runId}` : null, [runId]);
  const [live, setLive] = useState<{ status: string; stage: string; counts: Counts } | null>(null);
  const [conn, setConn] = useState<"connecting" | "live" | "reconnecting" | "ended">("connecting");
  const [lastBeat, setLastBeat] = useState(Date.now());
  const [version, setVersion] = useState(0);
  const [tab, setTab] = useState<"activity" | "issues" | "screens" | "logs">("activity");
  const [selected, setSelected] = useState<string | null>(null);
  const [device, setDevice] = useState<"desktop" | "tablet" | "mobile">("desktop");
  const [zoomShot, setZoomShot] = useState<Shot | null>(null);
  const [, tick] = useState(0);
  // event state lives in refs and is flushed to React in batches (avoids re-rendering per event)
  const evs = useRef<Ev[]>([]);
  const seen = useRef<Set<number>>(new Set());
  const nodes = useRef<Map<string, GraphNode>>(new Map());
  const shots = useRef<Shot[]>([]);
  const active = useRef<{ url: string; browser?: string; viewport?: string; action: string; at: string } | null>(null);
  const dirty = useRef(false);

  const ingest = useCallback((e: Ev) => {
    if (seen.current.has(e.seq)) return; // replayed after reconnect
    seen.current.add(e.seq);
    evs.current.push(e);
    if (evs.current.length > 6000) evs.current.splice(0, 1000); // bounded client memory on very large scans
    if (shots.current.length > 400) shots.current.splice(0, 100);
    const d = e.data || {};
    if (e.type === "page" && d.url) {
      const m = nodes.current;
      const prev = m.get(d.url);
      const state = d.state || (d.crawled ? "crawled" : prev?.state || "queued");
      m.set(d.url, { url: d.url, parent: prev?.parent ?? d.parent ?? null, state, title: d.title ?? prev?.title, status: d.status ?? prev?.status,
        depth: d.depth ?? prev?.depth, reason: d.reason ?? prev?.reason });
      for (const c of (d.children || []) as { url: string; state: string }[]) {
        if (!m.has(c.url)) m.set(c.url, { url: c.url, parent: d.url, state: c.state, depth: (d.depth ?? 0) + 1 });
      }
      if (state === "crawling") active.current = { url: d.url, browser: d.browser, viewport: d.viewport, action: "Loading page and collecting links", at: e.created_at };
    }
    if (e.type === "test" && d.status === "running") active.current = { url: d.url || "", browser: d.browser, viewport: d.viewport, action: `Running test ${d.case}`, at: e.created_at };
    if (e.type === "screenshot" && d.evidence_id) {
      shots.current.push({ id: d.evidence_id, annotated: d.annotated_id, url: d.url, browser: d.browser, viewport: d.viewport, at: e.created_at, label: "Page audit" });
      active.current = { url: d.url, browser: d.browser, viewport: d.viewport, action: "Auditing layout, accessibility and performance", at: e.created_at };
    }
    if (e.type === "test" && Array.isArray(d.evidence) && d.evidence[0])
      shots.current.push({ id: d.evidence[0], url: d.url || "", browser: d.browser, viewport: d.viewport, at: e.created_at, label: `Test ${d.case} (${d.status})` });
    if (e.type === "done") active.current = null;
    dirty.current = true;
  }, []);

  // reset on run change, then stream real events (SSE). Reconnects resume via Last-Event-ID; duplicates are dropped by seq.
  useEffect(() => {
    if (!runId) return;
    evs.current = []; seen.current = new Set(); nodes.current = new Map(); shots.current = []; active.current = null;
    setLive(null); setSelected(null); setVersion((v) => v + 1); setConn("connecting");
    const es = new EventSource(`/api/v1/runs/${runId}/events?stream=true`);
    es.addEventListener("run_event", (m) => { try { ingest(JSON.parse((m as MessageEvent).data)); } catch { /* malformed event ignored */ } });
    es.addEventListener("status", (m) => { setLive(JSON.parse((m as MessageEvent).data)); setLastBeat(Date.now()); setConn("live"); });
    es.addEventListener("end", () => { es.close(); setConn("ended"); void run.reload(); void reload(); });
    es.onerror = () => setConn((c) => (c === "ended" ? c : "reconnecting"));
    const flush = window.setInterval(() => { if (dirty.current) { dirty.current = false; setVersion((v) => v + 1); } }, 400);
    return () => { es.close(); window.clearInterval(flush); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  const r = run.data;
  const status = live?.status || r?.status || "";
  const isActive = ACTIVE.includes(status);
  useEffect(() => { if (!isActive) return; const id = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(id); }, [isActive]);
  // finished scans: use persisted page records (they include parent links and limit-skipped pages)
  const pages = useApi<{ pages: { normalized_url: string; parent_url: string | null; state: string; title: string | null; status: number | null; depth: number; reason: string | null }[] }>(
    r && !isActive && conn === "ended" ? `runs/${r.id}/pages` : null, [r?.id, isActive, conn]);
  useEffect(() => {
    if (!pages.data) return;
    const m = new Map<string, GraphNode>();
    for (const p of pages.data.pages) m.set(p.normalized_url, { url: p.normalized_url, parent: p.parent_url, state: p.state, title: p.title, status: p.status, depth: p.depth, reason: p.reason });
    nodes.current = m;
    setVersion((v) => v + 1);
  }, [pages.data]);
  const findings = useApi<Paged<Finding>>(r && !isActive && projectId ? `projects/${r.project_id}/findings?run_id=${r.id}&page_size=50&sort=severity` : null, [r?.id, isActive]);

  const counts: Counts = live?.counts || r?.counts || {};
  const stage = live?.stage || r?.stage || "";
  const steps = stageStates(r, status, stage, counts);
  const outcome = isActive ? status : r?.outcome || status;
  const results = (counts.case_results || {}) as Record<string, number>;
  const terminal = Object.values(results).reduce((a, b) => a + b, 0);
  const passFail = (results.Passed || 0) + (results.Failed || 0);
  const kinds = (counts.failure_kinds || {}) as Record<string, number>;
  const maxPages = r?.config?.max_pages as number | undefined;
  const stale = isActive && conn === "live" && Date.now() - lastBeat > 15000;
  const all = evs.current;
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const feed = useMemo(() => all.map(feedItem).filter(Boolean).slice(-200).reverse() as FeedItem[], [version]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const failedTests = useMemo(() => all.filter((e) => e.type === "test" && e.data.status === "Failed").reverse(), [version]);
  const deviceShots = shots.current.filter((s) => deviceOf(s.viewport) === device);
  const latestShot = deviceShots[deviceShots.length - 1];
  const sel = selected ? nodes.current.get(selected) : null;

  const hw = useHardware(isActive);
  const jobsQ = (counts.jobs || {}) as Record<string, Record<string, number>>;
  const queued = (jobsQ.exec?.pending || 0) + (jobsQ.audit?.pending || 0);
  const inFlight = (jobsQ.exec?.leased || 0) + (jobsQ.audit?.leased || 0);
  const resumable = ["partial", "paused", "interrupted"].includes(status) && !!(counts as any).checkpoint;
  const pause = async () => {
    try { await api(`runs/${runId}/pause`, { method: "POST" }); toast("info", "Pausing: running tests finish first, then the scan is saved"); } catch (e) { toast("error", (e as Error).message); }
  };
  const resume = async (more: boolean) => {
    const cur = Number(r?.config?.max_duration_s || 600);
    const body = more ? { max_duration_s: Math.min(259200, cur * 2), long_running: cur * 2 > 3600 ? true : undefined } : {};
    try { await api(`runs/${runId}/resume`, { body }); toast("success", "Scan resumed from its checkpoint"); setLive(null); await run.reload(); setRunId(runId!); window.location.reload(); }
    catch (e) { toast("error", (e as Error).message); }
  };
  const cancel = async () => {
    if (!runId || !confirm("Cancel this scan? Work completed so far is kept.")) return;
    try { await api(`runs/${runId}/cancel`, { method: "POST" }); toast("info", "Cancellation requested"); void run.reload(); } catch (e) { toast("error", (e as Error).message); }
  };
  const rerun = async () => {
    try { const n = await api<Run>(`runs/${runId}/rerun`, { method: "POST" }); toast("success", `Scan #${n.id} queued`); await reload(); setRunId(n.id); } catch (e) { toast("error", (e as Error).message); }
  };

  return (
    <RequireProject>
      <PageHeader title="Live scan"
        actions={<>
          {runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} label="Scan" />}
          {status === "running" && can("run.cancel") && <Button icon={<Pause className="size-4" />} onClick={pause} title="Stop starting new tests; running ones finish; resume later">Pause</Button>}
          {resumable && can("run.create") && <>
            <Button variant="primary" icon={<Play className="size-4" />} onClick={() => resume(false)} title="Continue from the checkpoint; finished work is kept">Resume</Button>
            <Button icon={<Play className="size-4" />} onClick={() => resume(true)} title="Continue with twice the time limit">Resume with more time</Button>
          </>}
          {(isActive || resumable) && can("run.cancel") && <Button variant="danger" icon={<Ban className="size-4" />} onClick={cancel} disabled={r?.cancel_requested && isActive}>{r?.cancel_requested && isActive ? "Cancelling…" : "Cancel"}</Button>}
          {!isActive && r && can("run.create") && <>
            <Button icon={<RotateCcw className="size-4" />} onClick={rerun} disabled={!!r.staging_auth_configured} title={r.staging_auth_configured ? "Scans with a staging login must be re-created with credentials" : undefined}>Rerun</Button>
            <Link to={`/scan/new?from=${r.id}`}><Button icon={<SlidersHorizontal className="size-4" />}>Adjust & rerun</Button></Link>
          </>}
          {!isActive && r && <Link to={`/results?run=${r.id}`}><Button variant="primary" icon={<FileSearch className="size-4" />}>View results</Button></Link>}
        </>} />
      {!loading && !runs.length ? <NoRuns /> : r && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
            <RunStatus status={outcome} />
            <span className="font-medium">{r.project_name}</span>
            <span className="max-w-[40ch] truncate text-[var(--muted)]" title={r.start_url}>{r.start_url}</span>
            <Badge>{r.mode === "read_only" ? "read-only" : r.mode}</Badge>
            <span className="flex items-center gap-1 text-[var(--muted)]"><Clock className="size-3.5" aria-hidden />{duration(r.started_at, isActive ? null : r.finished_at)}</span>
            <Badge className={conn === "live" && !stale ? "text-emerald-600 dark:text-emerald-400" : conn === "reconnecting" || stale ? "text-amber-600" : "text-[var(--muted)]"}>
              {conn === "live" ? (stale ? "waiting for updates" : "Live stream connected") : conn === "reconnecting" ? "reconnecting…" : conn === "ended" ? "replay of recorded events" : "connecting…"}
            </Badge>
          </div>
          <Stepper steps={steps} />
          {!isActive && r.outcome_reasons && r.outcome_reasons.length > 0 && (
            <Notice tone="warning"><b>{outcome === "partial" ? "Partial scan." : "Not everything ran."}</b> {r.outcome_reasons.map((x) => x.message).join(" ")}</Notice>
          )}
          {r.error && <Notice tone="warning">{r.error}</Notice>}
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 xl:grid-cols-7">
            <Metric icon={<Globe className="size-4" />} label="Pages found" value={counts.pages_discovered ?? 0} sub="discovered in scope" hint="Pages found by following links. Not all are checked: the scope limit decides how many." />
            <Metric icon={<Globe className="size-4" />} label="Pages checked" value={<>{counts.pages_crawled ?? 0}{maxPages ? <span className="text-sm text-[var(--muted)]">/{maxPages}</span> : null}</>}
              ring={{ v: counts.pages_crawled ?? 0, t: maxPages }} sub={maxPages ? `scope limit ${maxPages} pages` : undefined} />
            <Metric icon={<Activity className="size-4" />} label="Test outcomes" value={<>{terminal}<span className="text-sm text-[var(--muted)]">/{counts.executions_planned ?? "?"}</span></>}
              ring={{ v: terminal, t: (counts.executions_planned as number) ?? null }} sub={`${passFail} pass/fail · ${results["Not executed"] || 0} not run`}
              hint="Recorded results out of planned test runs. 'Not run' tests were never started (for example because the time limit was reached)." />
            <Metric icon={<Bug className="size-4" />} label="Issues" value={counts.unique_defects ?? (isActive ? (kinds.defect || 0) : 0)}
              sub={counts.unique_defects != null ? `${(counts.defects_by_source as any)?.ai_suspected || 0} AI-suspected · ${counts.automation_errors || 0} automation errors` : "failed checks so far; deduplicated at the end"} />
            <Metric icon={<MonitorSmartphone className="size-4" />} label="Device checks" value={<>{counts.audits_done ?? 0}<span className="text-sm text-[var(--muted)]">/{counts.audits_total ?? "?"}</span></>}
              ring={{ v: (counts.audits_done as number) ?? 0, t: (counts.audits_total as number) ?? null }} sub="page × browser × device audits" />
            <Metric icon={<Layers className="size-4" />} label="Coverage" value={<>{counts.pages_crawled ?? 0}<span className="text-sm text-[var(--muted)]"> of {counts.pages_discovered ?? "?"}</span></>}
              sub="found pages checked" hint="Share of discovered pages that were actually checked. A scope limit keeps this below 100% on purpose." />
            <Metric icon={<Layers className="size-4" />} label="Queue" value={queued} sub={`${inFlight} running now`}
              hint="Tests and audits waiting in the durable queue. They survive restarts and are picked up on resume." />
          </div>
          {isActive && <HardwareStrip hw={hw.data} aiExpected={(r.config?.categories || []).includes("ai_analysis")} />}
          {isActive && active.current && (
            <p className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-sm" aria-live="polite">
              <Loader2 className="size-4 animate-spin text-[var(--accent)]" aria-hidden /><b>Now:</b> {active.current.action}
              <span className="truncate text-[var(--muted)]">{shortUrl(active.current.url)}</span>
              {active.current.browser && <Badge>{active.current.browser} · {active.current.viewport}</Badge>}
              <span className="text-xs text-[var(--muted)]">{new Date(active.current.at).toLocaleTimeString()}</span>
            </p>
          )}
          <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_400px]">
            <div className="min-w-0 space-y-3">
              <Card title="Site map" subtitle={pages.data ? "From saved page records" : "Built from discovery events as they arrive"} actions={<GraphLegend />}>
                <div className="relative h-[440px]">
                  <CrawlGraph nodes={nodes.current} version={version} activeUrl={isActive ? active.current?.url : null} selected={selected} onSelect={setSelected}
                    emptyText={isActive ? "Waiting for the first page…" : "No page relationships were recorded for this scan."} />
                  {sel && (
                    <div className="absolute top-12 right-2 w-72 rounded-lg border border-[var(--border)] bg-[var(--surface)] p-3 text-xs shadow-lg" role="dialog" aria-label="Page details">
                      <div className="mb-1 flex items-start justify-between gap-2"><b className="break-all">{shortUrl(sel.url)}</b>
                        <button aria-label="Close page details" onClick={() => setSelected(null)} className="text-[var(--muted)]">✕</button></div>
                      {sel.title && <p className="mb-1 text-[var(--muted)]">{sel.title}</p>}
                      <dl className="grid grid-cols-[70px_1fr] gap-1">
                        <dt className="text-[var(--muted)]">Status</dt><dd>{STATE_META[nodeKind(sel)].label}{sel.status ? ` · HTTP ${sel.status}` : ""}</dd>
                        {sel.reason && <><dt className="text-[var(--muted)]">Reason</dt><dd>{sel.reason}</dd></>}
                        <dt className="text-[var(--muted)]">Found on</dt><dd className="break-all">{sel.parent ? <button className="text-[var(--accent)] underline" onClick={() => setSelected(sel.parent!)}>{shortUrl(sel.parent)}</button> : "start / sitemap / custom list"}</dd>
                        <dt className="text-[var(--muted)]">Links to</dt><dd>{[...nodes.current.values()].filter((n) => n.parent === sel.url).length} new page(s)</dd>
                        <dt className="text-[var(--muted)]">Failed tests</dt><dd>{failedTests.filter((e) => norm(e.data.url) === norm(sel.url)).length}</dd>
                      </dl>
                      {(() => { const s = [...shots.current].reverse().find((x) => norm(x.url) === norm(sel.url)); return s ? (
                        <button className="mt-2 block w-full" onClick={() => setZoomShot(s)} aria-label="Enlarge latest screenshot of this page">
                          <img src={evidenceUrl(s.id)} alt={`Latest snapshot of ${shortUrl(sel.url)}`} className="aspect-video w-full rounded border border-[var(--border)] object-cover object-top" />
                          <span className="text-[11px] text-[var(--muted)]">Snapshot · {s.viewport}</span></button>) : <p className="mt-2 text-[var(--muted)]">No screenshot of this page yet.</p>; })()}
                    </div>
                  )}
                </div>
              </Card>
              <Card title="Browser snapshot" subtitle="Latest real screenshot captured by the scan (not a live video)"
                actions={<div role="tablist" aria-label="Device" className="flex rounded-lg border border-[var(--border)] p-0.5">
                  {([["desktop", Monitor], ["tablet", Tablet], ["mobile", Smartphone]] as const).map(([id, Icon]) => (
                    <button key={id} role="tab" aria-selected={device === id} onClick={() => setDevice(id)}
                      className={cx("flex items-center gap-1 rounded-md px-2 py-1 text-xs capitalize", device === id ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]")}>
                      <Icon className="size-3.5" aria-hidden />{id}</button>))}</div>}>
                {latestShot ? (
                  <div className={cx("mx-auto", device === "mobile" ? "max-w-[260px]" : device === "tablet" ? "max-w-[420px]" : "")}>
                    <button className="block w-full" onClick={() => setZoomShot(latestShot)} aria-label="Enlarge screenshot">
                      <img key={latestShot.id} src={evidenceUrl(latestShot.id)} alt={`${latestShot.viewport} snapshot of ${shortUrl(latestShot.url)}`}
                        className="max-h-[360px] w-full rounded-lg border border-[var(--border)] object-cover object-top transition-opacity duration-300" />
                    </button>
                    <p className="mt-1.5 flex flex-wrap gap-x-2 text-[11px] text-[var(--muted)]">
                      <span>Snapshot</span><span className="text-[var(--text)]">{shortUrl(latestShot.url)}</span><span>{latestShot.browser} · {latestShot.viewport}</span>
                      <span>{latestShot.label}</span><span>{new Date(latestShot.at).toLocaleTimeString()}</span>
                    </p>
                  </div>
                ) : <p className="py-8 text-center text-xs text-[var(--muted)]">{isActive ? `No ${device} screenshot yet. Screenshots are captured during tests and page audits.` : `No ${device} screenshots were captured in this scan.`}</p>}
              </Card>
            </div>
            <Card className="flex min-w-0 flex-col">
              <Tabs value={tab} onChange={setTab} items={[{ id: "activity", label: "Activity" }, { id: "issues", label: `Issues${failedTests.length ? ` (${failedTests.length})` : ""}` },
                { id: "screens", label: `Screenshots (${shots.current.length})` }, { id: "logs", label: "Technical logs" }]} />
              <div className="scroll-thin h-[700px] overflow-y-auto">
                {tab === "activity" && (
                  <ul className="space-y-1" aria-live="polite" aria-label="Activity feed">
                    {feed.map((f) => (
                      <li key={f.seq} className={cx("flex gap-2 rounded-md px-1.5 py-1 text-xs", f.tone === "bad" && "bg-red-50 dark:bg-red-950/30", f.tone === "warn" && "bg-amber-50 dark:bg-amber-950/30")}>
                        <span className="mt-0.5 shrink-0">{f.icon}</span><span className="min-w-0 flex-1 break-words">{f.text}</span>
                        <time className="shrink-0 text-[10px] text-[var(--muted)]">{new Date(f.at).toLocaleTimeString()}</time>
                      </li>))}
                    {!feed.length && <p className="text-xs text-[var(--muted)]">{isActive ? "Waiting for activity…" : "No activity recorded."}</p>}
                  </ul>
                )}
                {tab === "issues" && <IssuesTab failed={failedTests} findings={findings.data?.items} active={isActive} runId={r.id} />}
                {tab === "screens" && (
                  <div className="grid grid-cols-2 gap-2">
                    {[...shots.current].reverse().map((s, i) => (
                      <button key={`${s.id}-${i}`} onClick={() => setZoomShot(s)} className="text-left" aria-label={`Enlarge ${s.viewport} snapshot of ${shortUrl(s.url)}`}>
                        <img src={evidenceUrl(s.id)} loading="lazy" alt="" className="aspect-video w-full rounded border border-[var(--border)] object-cover object-top" />
                        <span className="block truncate text-[11px] text-[var(--muted)]">{shortUrl(s.url)} · {s.viewport}</span>
                      </button>))}
                    {!shots.current.length && <p className="col-span-2 text-xs text-[var(--muted)]">No screenshots yet.</p>}
                  </div>
                )}
                {tab === "logs" && <TechLog events={all} version={version} runId={r.id} />}
              </div>
            </Card>
          </div>
          <p className="text-xs text-[var(--muted)]">Pause and resume are not supported. Cancel stops the scan and keeps everything recorded so far.</p>
        </div>
      )}
      <Modal open={!!zoomShot} onClose={() => setZoomShot(null)} title={zoomShot ? `Snapshot · ${shortUrl(zoomShot.url)} · ${zoomShot.browser} ${zoomShot.viewport}` : ""} wide>
        {zoomShot && <>
          <img src={evidenceUrl(zoomShot.annotated || zoomShot.id)} alt={`Full snapshot of ${zoomShot.url}`} className="w-full rounded border border-[var(--border)]" />
          <p className="mt-2 text-xs text-[var(--muted)]">{zoomShot.label} · captured {new Date(zoomShot.at).toLocaleString()}{zoomShot.annotated ? " · layout issues outlined" : ""}</p>
        </>}
      </Modal>
    </RequireProject>
  );
}

function IssuesTab({ failed, findings, active, runId }: { failed: Ev[]; findings?: Finding[]; active: boolean; runId: number }) {
  const label = (k?: string) => k === "automation" ? { t: "Automation problem", c: "text-amber-700 dark:text-amber-400", tip: "The test could not find or use an element. Inconclusive: not a confirmed website issue." }
    : k === "infrastructure" ? { t: "Browser/network", c: "text-[var(--muted)]", tip: "The browser or network failed; the page was not judged." }
    : { t: "Suspected site issue", c: "text-red-700 dark:text-red-400", tip: "A check on the website's behaviour failed." };
  return (
    <div className="space-y-3">
      {!active && findings && (
        <section>
          <h3 className="mb-1.5 text-xs font-semibold">Deduplicated issues for this scan <Link className="font-normal text-[var(--accent)] underline" to={`/issues?run=${runId}`}>open Issues</Link></h3>
          <ul className="space-y-1.5">
            {findings.map((f) => (
              <li key={f.id} className="rounded-lg border border-[var(--border)] p-2 text-xs">
                <div className="flex items-center gap-2"><SeverityBadge severity={f.severity} />{f.source === "ai_suspected" && <Badge className="text-[var(--accent)]">AI-suspected</Badge>}
                  <Link className="truncate font-medium hover:underline" to={`/issues?finding=${f.id}`}>{f.title}</Link></div>
                <div className="mt-0.5 text-[var(--muted)]">{f.key} · {f.category.replace(/_/g, " ")} · seen {f.occurrence_count}×</div>
              </li>))}
            {!findings.length && <p className="text-xs text-[var(--muted)]">No issues recorded for this scan.</p>}
          </ul>
        </section>
      )}
      <section>
        <h3 className="mb-1.5 text-xs font-semibold">Failed tests {active && "so far"}</h3>
        <ul className="space-y-1.5">
          {failed.slice(0, 100).map((e) => { const l = label(e.data.failure_kind); return (
            <li key={e.seq} className="rounded-lg border border-[var(--border)] p-2 text-xs">
              <div className="flex flex-wrap items-center gap-2"><span className={cx("font-medium", l.c)} title={l.tip}>{l.t}</span><span className="text-[var(--muted)]">{e.data.case} · {e.data.viewport}</span></div>
              <p className="mt-0.5 font-medium">{e.data.title || e.message}</p>
              {e.data.url && <p className="truncate text-[var(--muted)]">{shortUrl(e.data.url)}</p>}
              <details className="mt-0.5"><summary className="cursor-pointer text-[var(--muted)]">Details</summary><p className="break-words">{e.message}</p></details>
            </li>); })}
          {!failed.length && <p className="text-xs text-[var(--muted)]">No failed tests.</p>}
        </ul>
      </section>
    </div>
  );
}

function TechLog({ events, version, runId }: { events: Ev[]; version: number; runId: number }) {
  const [filter, setFilter] = useState("all");
  const [q, setQ] = useState("");
  const toast = useToast();
  const shown = useMemo(() => events.filter((e) => (filter === "all" || e.type === filter || (filter === "problems" && (e.level === "error" || e.level === "warning")))
    && (!q || e.message.toLowerCase().includes(q.toLowerCase()))).slice(-1500),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [version, filter, q]);
  const text = () => shown.map((e) => `${e.created_at}\t${e.level}\t${e.type}\t${e.message}`).join("\n");
  const copy = async () => { try { await navigator.clipboard.writeText(text()); toast("success", "Log copied"); } catch { toast("error", "Clipboard unavailable"); } };
  const exportLog = () => {
    const url = URL.createObjectURL(new Blob([text()], { type: "text/plain" }));
    const a = document.createElement("a"); a.href = url; a.download = `scan-${runId}-log.txt`; a.click(); URL.revokeObjectURL(url);
  };
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-1">
        {["all", "stage", "page", "test", "agent", "problems"].map((f) => <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f}
          className={cx("rounded px-2 py-0.5 text-xs", filter === f ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]")}>{f}</button>)}
        <Input aria-label="Search log" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search" className="ml-auto h-7 w-28 text-xs" />
        <Button size="sm" variant="ghost" aria-label="Copy log" onClick={copy}><Copy className="size-3.5" /></Button>
        <Button size="sm" variant="ghost" aria-label="Download log" onClick={exportLog}><Download className="size-3.5" /></Button>
      </div>
      <div className="font-mono text-[11px]" role="log">
        {shown.map((e) => (
          <div key={e.seq} className={cx("flex gap-2 border-b border-[var(--border)] py-0.5", e.level === "error" && "text-red-600 dark:text-red-400", e.level === "warning" && "text-amber-700 dark:text-amber-400")}>
            <span className="shrink-0 text-[var(--muted)]">{new Date(e.created_at).toLocaleTimeString()}</span>
            <span className="w-12 shrink-0 text-[var(--muted)]">{e.type}</span><span className="break-all">{e.message}</span>
          </div>))}
        {!shown.length && <p className="text-[var(--muted)]">No log lines.</p>}
      </div>
    </div>
  );
}
