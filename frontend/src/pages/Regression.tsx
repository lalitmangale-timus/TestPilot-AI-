import { CalendarClock, Play, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Button, Card, Checkbox, EmptyState, ErrorBox, Field, Input, Loading, Modal, Notice, PageHeader, Select, SeverityBadge, Stat, Table, Tabs, Td, useToast } from "../components/ui";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate, shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Run } from "../lib/types";

interface Brief { id: number; key: string; title: string; severity: string; category: string; status: string }
interface Comparison { base_run_id: number; run_id: number; counts: Record<string, number>; new: Brief[]; resolved: Brief[]; not_retested: Brief[]; recurring: Brief[];
  visual_changes: { page_url: string; browser: string; viewport: string; pixel_diff_ratio: number; ssim: number; diff_evidence_id?: string }[] }
interface Schedule { id: number; name: string; kind: string; time_of_day?: string; weekdays: number[]; interval_minutes?: number; run_at?: string; timezone: string; enabled: boolean;
  next_run_at?: string; last_run_at?: string; last_run_id?: number; last_outcome?: string; notify_new_defects: boolean; max_retries: number; config: Record<string, unknown> }

function BriefTable({ items }: { items: Brief[] }) {
  if (!items.length) return <p className="text-xs text-[var(--muted)]">None.</p>;
  return <Table head={["Key", "Title", "Severity", "Status"]}>{items.map((b) => <tr key={b.id}><Td><Link className="text-[var(--accent)] underline" to={`/defects?finding=${b.id}`}>{b.key}</Link></Td><Td>{b.title}</Td><Td><SeverityBadge severity={b.severity} /></Td><Td>{b.status}</Td></tr>)}</Table>;
}

export default function Regression() {
  const [tab, setTab] = useState<"compare" | "schedules">("compare");
  const { runs, runId, setRunId, loading } = useRunSelection((r) => ["completed", "cancelled"].includes(r.status));
  const [baseId, setBaseId] = useState<number | null>(null);
  const cmp = useApi<{ comparison: Comparison | null; reason?: string }>(runId ? `runs/${runId}/regression${baseId ? `?base_run_id=${baseId}` : ""}` : null, [runId, baseId]);
  const c = cmp.data?.comparison;
  return (
    <RequireProject>
      <PageHeader title="Regression testing" description="Compare runs for newly introduced, resolved and recurring defects, test outcome changes and visual differences; schedule recurring regression runs." />
      <Tabs value={tab} onChange={setTab} items={[{ id: "compare", label: "Compare runs" }, { id: "schedules", label: "Schedules" }]} />
      {tab === "compare" ? (!loading && runs.length < 1 ? <NoRuns /> : (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-3">
            <RunPicker runs={runs} runId={runId} onChange={setRunId} label="Current" />
            <RunPicker runs={runs.filter((r) => r.id !== runId)} runId={baseId ?? (c?.base_run_id || null)} onChange={setBaseId} label="Baseline run" />
          </div>
          {cmp.loading ? <Loading /> : cmp.error ? <ErrorBox error={cmp.error} /> : !c ? <EmptyState title="Nothing to compare">{cmp.data?.reason}</EmptyState> : (
            <>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
                <Stat label="New defects" value={c.counts.new} /><Stat label="No longer observed" value={c.counts.resolved} sub="on re-tested pages" />
                <Stat label="Not re-tested" value={c.counts.not_retested} /><Stat label="Recurring" value={c.counts.recurring} />
                <Stat label="Newly failing tests" value={c.counts.newly_failing_tests} /><Stat label="Newly passing tests" value={c.counts.newly_passing_tests} />
                <Stat label="Visual changes" value={c.counts.visual_changed} />
              </div>
              <Notice>“No longer observed” is a comparison result, not a status change; resolve defects explicitly after verification.</Notice>
              <div className="grid gap-4 lg:grid-cols-2">
                <Card title={`New in run #${c.run_id}`}><BriefTable items={c.new} /></Card>
                <Card title={`No longer observed since run #${c.base_run_id}`}><BriefTable items={c.resolved} /></Card>
                <Card title="Recurring"><BriefTable items={c.recurring} /></Card>
                <Card title="Visual changes vs approved baselines">
                  {c.visual_changes.length ? <div className="grid grid-cols-2 gap-2">{c.visual_changes.map((v, i) => <a key={i} href={evidenceUrl(v.diff_evidence_id)} target="_blank" rel="noreferrer" className="text-xs">
                    {v.diff_evidence_id && <img src={evidenceUrl(v.diff_evidence_id)} alt="Visual difference heatmap" className="aspect-video w-full rounded border border-[var(--border)] object-cover object-top" />}
                    {shortUrl(v.page_url)} · {v.viewport} · {(v.pixel_diff_ratio * 100).toFixed(2)}%</a>)}</div> : <p className="text-xs text-[var(--muted)]">None.</p>}
                </Card>
              </div>
            </>
          )}
        </div>
      )) : <Schedules />}
    </RequireProject>
  );
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

function Schedules() {
  const { projectId, can, projects } = useApp();
  const toast = useToast();
  const list = useApi<{ items: Schedule[]; scheduler_enabled: boolean }>(projectId ? `projects/${projectId}/schedules` : null, [projectId]);
  const lastRuns = useApi<{ items: Run[] }>(projectId ? `projects/${projectId}/runs?page_size=1&status=completed` : null, [projectId]);
  const [form, setForm] = useState<null | { name: string; kind: string; time_of_day: string; weekdays: number[]; interval_minutes: number; run_at: string; timezone: string; notify_new_defects: boolean; max_retries: number; start_url: string; max_pages: number }>(null);
  const [error, setError] = useState<string | null>(null);
  const project = projects.find((p) => p.id === projectId);
  const openNew = () => setForm({ name: "Nightly regression", kind: "daily", time_of_day: "02:00", weekdays: [0], interval_minutes: 360, run_at: "", timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    notify_new_defects: true, max_retries: 1, start_url: project?.websites[0] ? project.websites[0].origin + "/" : "", max_pages: 10 });
  const save = async () => {
    if (!form) return;
    setError(null);
    const lastCfg = lastRuns.data?.items[0]?.config || {};
    const config = { ...lastCfg, start_url: form.start_url, max_pages: form.max_pages, mode: "read_only", execute_case_ids: null };
    try {
      await api(`projects/${projectId}/schedules`, { body: { name: form.name, kind: form.kind, time_of_day: form.kind === "daily" || form.kind === "weekly" ? form.time_of_day : null,
        weekdays: form.kind === "weekly" ? form.weekdays : [], interval_minutes: form.kind === "interval" ? form.interval_minutes : null,
        run_at: form.kind === "once" && form.run_at ? new Date(form.run_at).toISOString() : null, timezone: form.timezone, config,
        notify_new_defects: form.notify_new_defects, max_retries: form.max_retries } });
      setForm(null); list.reload(); toast("success", "Schedule created");
    } catch (e) { setError((e as Error).message); }
  };
  const runNow = async (id: number) => { try { const r = await api<Run>(`schedules/${id}/run-now`, { method: "POST" }); toast("success", `Run #${r.id} queued`); list.reload(); } catch (e) { toast("error", (e as Error).message); } };
  const del = async (id: number) => { if (!confirm("Delete schedule?")) return; await api(`schedules/${id}`, { method: "DELETE" }); list.reload(); };
  return (
    <Card title={<span className="flex items-center gap-2"><CalendarClock className="size-4" /> Scheduled runs</span>}
      subtitle={list.data && !list.data.scheduler_enabled ? "Scheduler is disabled on this server (TESTPILOT_SCHEDULER_ENABLED)." : "Persistent schedules survive restarts; overlapping runs are skipped; failed runs retry."}
      actions={can("schedule.manage") && <Button variant="primary" icon={<Plus className="size-4" />} onClick={openNew}>New schedule</Button>}>
      {!list.data?.items.length ? <EmptyState title="No schedules" /> : (
        <Table head={["Name", "When", "Time zone", "Next run", "Last outcome", "Notify", ""]}>
          {list.data.items.map((s) => <tr key={s.id}><Td><b>{s.name}</b> {!s.enabled && <Badge>disabled</Badge>}</Td>
            <Td>{s.kind === "daily" ? `Daily ${s.time_of_day}` : s.kind === "weekly" ? `${s.weekdays.map((d) => WEEKDAYS[d]).join(", ")} ${s.time_of_day}` : s.kind === "interval" ? `Every ${s.interval_minutes} min` : `Once ${fmtDate(s.run_at)}`}</Td>
            <Td>{s.timezone}</Td><Td>{fmtDate(s.next_run_at)}</Td><Td className="text-xs">{s.last_outcome || "-"}{s.last_run_id && <> · <Link className="underline" to={`/live?run=${s.last_run_id}`}>#{s.last_run_id}</Link></>}</Td>
            <Td>{s.notify_new_defects ? "new defects" : "off"}</Td>
            <Td className="flex gap-1">{can("run.create") && <Button size="sm" icon={<Play className="size-3.5" />} onClick={() => runNow(s.id)}>Run now</Button>}
              {can("schedule.manage") && <Button size="sm" variant="ghost" aria-label="Delete schedule" onClick={() => del(s.id)}><Trash2 className="size-3.5" /></Button>}</Td></tr>)}
        </Table>
      )}
      <Modal open={!!form} onClose={() => setForm(null)} title="New schedule" footer={<><Button onClick={() => setForm(null)}>Cancel</Button><Button variant="primary" onClick={save}>Create</Button></>}>
        {form && <div className="space-y-3">
          <Field label="Name"><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Frequency"><Select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="interval">Interval</option><option value="once">One time</option></Select></Field>
            <Field label="Time zone"><Input value={form.timezone} onChange={(e) => setForm({ ...form, timezone: e.target.value })} /></Field>
          </div>
          {(form.kind === "daily" || form.kind === "weekly") && <Field label="Time (HH:MM)"><Input type="time" value={form.time_of_day} onChange={(e) => setForm({ ...form, time_of_day: e.target.value })} /></Field>}
          {form.kind === "weekly" && <div className="flex flex-wrap gap-3">{WEEKDAYS.map((d, i) => <Checkbox key={d} id={`wd${i}`} label={d} checked={form.weekdays.includes(i)} onChange={(v) => setForm({ ...form, weekdays: v ? [...form.weekdays, i] : form.weekdays.filter((x) => x !== i) })} />)}</div>}
          {form.kind === "interval" && <Field label="Every (minutes, ≥ 5)"><Input type="number" min={5} value={form.interval_minutes} onChange={(e) => setForm({ ...form, interval_minutes: +e.target.value })} /></Field>}
          {form.kind === "once" && <Field label="Run at (local time)"><Input type="datetime-local" value={form.run_at} onChange={(e) => setForm({ ...form, run_at: e.target.value })} /></Field>}
          <Field label="Start URL (authorized website)"><Input value={form.start_url} onChange={(e) => setForm({ ...form, start_url: e.target.value })} /></Field>
          <div className="grid grid-cols-2 gap-3"><Field label="Max pages"><Input type="number" min={1} max={200} value={form.max_pages} onChange={(e) => setForm({ ...form, max_pages: +e.target.value })} /></Field>
            <Field label="Retries on failure"><Input type="number" min={0} max={5} value={form.max_retries} onChange={(e) => setForm({ ...form, max_retries: +e.target.value })} /></Field></div>
          <Checkbox id="notify" checked={form.notify_new_defects} onChange={(v) => setForm({ ...form, notify_new_defects: v })} label="Notify on new defects" description="Uses integrations that an administrator enabled for automatic notifications." />
          <Notice>Scheduled runs use read-only mode with the latest run's categories, browsers and viewports. Unauthorized targets cannot be scheduled.</Notice>
          <ErrorBox error={error} />
        </div>}
      </Modal>
    </Card>
  );
}
