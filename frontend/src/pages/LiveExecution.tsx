import { Ban, RotateCcw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Button, Card, Notice, PageHeader, RunStatus, Stat, cx, useToast } from "../components/ui";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { duration, fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Counts, Run } from "../lib/types";

interface Ev { seq: number; type: string; level: string; message: string; data: Record<string, any>; created_at: string }

const STAGES = ["scope", "discovery", "planning", "generation", "execution", "audit", "vision", "completed"];

export default function LiveExecution() {
  const { can } = useApp();
  const toast = useToast();
  const { runs, runId, setRunId, loading, reload } = useRunSelection();
  const run = useApi<Run>(runId ? `runs/${runId}` : null, [runId]);
  const [events, setEvents] = useState<Ev[]>([]);
  const [live, setLive] = useState<{ status: string; stage: string; counts: Counts } | null>(null);
  const [connected, setConnected] = useState(false);
  const [filter, setFilter] = useState<string>("all");
  const logRef = useRef<HTMLDivElement>(null);
  const [, tick] = useState(0);

  useEffect(() => {
    if (!runId) return;
    setEvents([]);
    setLive(null);
    const es = new EventSource(`/api/v1/runs/${runId}/events?stream=true`);
    es.addEventListener("run_event", (m) => setEvents((x) => [...x, JSON.parse((m as MessageEvent).data)].slice(-2000)));
    es.addEventListener("status", (m) => setLive(JSON.parse((m as MessageEvent).data)));
    es.addEventListener("end", () => { es.close(); setConnected(false); void run.reload(); void reload(); });
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    return () => es.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);
  useEffect(() => { const id = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(id); }, []);
  useEffect(() => { logRef.current?.scrollTo({ top: logRef.current.scrollHeight }); }, [events.length]);

  const r = run.data;
  const status = live?.status || r?.status || "";
  const stage = live?.stage || r?.stage || "";
  const counts: Counts = live?.counts || r?.counts || {};
  const results = counts.case_results || {};
  const executed = Object.values(results).reduce((a, b) => a + b, 0);
  const shots = events.filter((e) => e.type === "screenshot" && e.data.evidence_id).slice(-8).reverse();
  const defects = events.filter((e) => e.type === "test" && e.data.status === "Failed").slice(-6).reverse();
  const current = [...events].reverse().find((e) => e.type === "test" && e.data.status === "running" || e.type === "page");
  const shown = events.filter((e) => filter === "all" || e.type === filter || (filter === "problems" && (e.level === "error" || e.level === "warning")));
  const active = status === "running" || status === "queued";

  const cancel = async () => {
    if (!runId || !confirm("Cancel this run? Completed work is kept.")) return;
    try { await api(`runs/${runId}/cancel`, { method: "POST" }); toast("info", "Cancellation requested"); } catch (e) { toast("error", (e as Error).message); }
  };
  const rerun = async () => {
    try { const n = await api<Run>(`runs/${runId}/rerun`, { method: "POST" }); toast("success", `Run #${n.id} queued`); await reload(); setRunId(n.id); } catch (e) { toast("error", (e as Error).message); }
  };
  return (
    <RequireProject>
      <PageHeader title="Live execution" description="Genuine run events streamed from the worker (Server-Sent Events). Counts are real; no progress percentage is invented."
        actions={<>
          {runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />}
          {active && can("run.cancel") && <Button variant="danger" icon={<Ban className="size-4" />} onClick={cancel} disabled={r?.cancel_requested}>Cancel run</Button>}
          {!active && r && can("run.create") && <Button icon={<RotateCcw className="size-4" />} onClick={rerun}>Re-run</Button>}
        </>} />
      {!loading && !runs.length ? <NoRuns /> : r && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-3 text-sm">
            <RunStatus status={status} /><span className="text-[var(--muted)]">{r.start_url} · {r.mode} mode · trigger {r.trigger}</span>
            <Badge className={connected ? "text-emerald-600" : "text-[var(--muted)]"}>{connected ? "stream connected" : "stream idle"}</Badge>
            <span className="text-[var(--muted)]">Elapsed {duration(r.started_at, active ? null : r.finished_at)}</span>
          </div>
          <ol className="flex flex-wrap gap-1" aria-label="Pipeline stages">
            {STAGES.map((s) => {
              const idx = STAGES.indexOf(stage), me = STAGES.indexOf(s);
              const state = stage === s ? "current" : idx > me || status === "completed" ? "done" : "todo";
              return <li key={s} className={cx("rounded-md border px-2.5 py-1 text-xs", state === "current" ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : state === "done" ? "border-[var(--border)] text-[var(--text)]" : "border-dashed border-[var(--border)] text-[var(--muted)]")}>{s}</li>;
            })}
          </ol>
          {r.error && <Notice tone="warning">{r.error}</Notice>}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
            <Stat label="Pages crawled" value={counts.pages_crawled ?? 0} sub={`of ${counts.pages_discovered ?? "?"} discovered`} />
            <Stat label="Test cases" value={counts.cases_total ?? 0} sub={`${counts.cases_rejected ?? 0} AI cases rejected`} />
            <Stat label="Executions" value={executed} sub={`of ${counts.executions_planned ?? "?"} planned`} />
            <Stat label="Passed / Failed" value={`${results.Passed || 0} / ${results.Failed || 0}`} sub={`${results.Blocked || 0} blocked · ${results["Requires manual verification"] || 0} manual`} />
            <Stat label="Audits" value={counts.audits_done ?? 0} sub={`of ${counts.audits_total ?? "?"} page×browser×viewport`} />
            <Stat label="Observations" value={counts.observations ?? 0} />
            <Stat label="Unique defects" value={counts.unique_defects ?? (active ? "pending" : 0)} sub={counts.new_defects != null ? `${counts.new_defects} new` : "computed at the end"} />
          </div>
          {current && active && <p className="text-sm"><b>Now:</b> {current.message}</p>}
          <div className="grid gap-4 lg:grid-cols-[1fr_380px]">
            <Card title="Event log" actions={<div className="flex gap-1">{["all", "stage", "page", "test", "agent", "problems"].map((f) =>
              <button key={f} onClick={() => setFilter(f)} className={cx("rounded px-2 py-0.5 text-xs", filter === f ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]")}>{f}</button>)}</div>}>
              <div ref={logRef} className="scroll-thin h-[460px] overflow-y-auto font-mono text-xs" role="log" aria-live="polite">
                {shown.map((e) => (
                  <div key={e.seq} className={cx("flex gap-2 border-b border-[var(--border)] py-1", e.level === "error" && "text-red-600 dark:text-red-400", e.level === "warning" && "text-amber-700 dark:text-amber-400")}>
                    <span className="shrink-0 text-[var(--muted)]">{new Date(e.created_at).toLocaleTimeString()}</span>
                    <span className="w-16 shrink-0 text-[var(--muted)]">{e.type}</span><span className="break-all">{e.message}</span>
                  </div>
                ))}
                {!shown.length && <p className="text-[var(--muted)]">Waiting for events…</p>}
              </div>
            </Card>
            <div className="space-y-4">
              <Card title="Latest screenshots">
                <div className="grid grid-cols-2 gap-2">
                  {shots.map((e) => <a key={e.seq} href={evidenceUrl(e.data.annotated_id || e.data.evidence_id)} target="_blank" rel="noreferrer" title={e.message}>
                    <img src={evidenceUrl(e.data.evidence_id)} alt={`${e.data.viewport} screenshot`} className="aspect-video w-full rounded border border-[var(--border)] object-cover object-top" />
                    <span className="text-[11px] text-[var(--muted)]">{e.data.viewport}</span></a>)}
                </div>
                {!shots.length && <p className="text-xs text-[var(--muted)]">Screenshots appear during the audit stage.</p>}
              </Card>
              <Card title="Recent failures" actions={<Link to={`/defects?run=${runId}`} className="text-xs text-[var(--accent)] underline">Defects</Link>}>
                <ul className="space-y-1.5 text-xs">{defects.map((e) => <li key={e.seq} className="break-words">{e.message}</li>)}</ul>
                {!defects.length && <p className="text-xs text-[var(--muted)]">No failed tests so far.</p>}
              </Card>
              <p className="text-xs text-[var(--muted)]">Created {fmtDate(r.created_at)}. Pause/resume is not supported; cancel keeps partial results.</p>
            </div>
          </div>
        </div>
      )}
    </RequireProject>
  );
}
