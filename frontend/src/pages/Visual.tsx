import { Check, ImagePlus, X } from "lucide-react";
import { useRef, useState } from "react";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Button, Card, EmptyState, Field, Input, Modal, Notice, PageHeader, Select, Table, Tabs, Td, Textarea, useToast } from "../components/ui";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate, shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";

interface Baseline { id: number; page_key: string; browser: string; viewport: string; status: string; evidence_id: string; source_run_id: number; approved_at?: string; ignore_regions: { x: number; y: number; w: number; h: number }[]; threshold: number }
interface Comp { id: number; page_url: string; browser: string; viewport: string; result: string; pixel_diff_ratio: number; ssim: number; threshold: number; size_changed: boolean; current_evidence_id: string; diff_evidence_id?: string; baseline_evidence_id?: string; baseline_id: number }

export function BeforeAfter({ before, after }: { before: string; after: string }) {
  const [pos, setPos] = useState(50);
  const ref = useRef<HTMLDivElement>(null);
  const drag = (clientX: number) => {
    const r = ref.current?.getBoundingClientRect();
    if (r) setPos(Math.min(100, Math.max(0, ((clientX - r.left) / r.width) * 100)));
  };
  return (
    <div>
      <div ref={ref} className="relative cursor-ew-resize select-none overflow-hidden rounded border border-[var(--border)]"
        onMouseMove={(e) => e.buttons === 1 && drag(e.clientX)} onMouseDown={(e) => drag(e.clientX)} onTouchMove={(e) => drag(e.touches[0].clientX)}>
        <img src={after} alt="Current" className="block w-full" draggable={false} />
        <div className="absolute inset-0 overflow-hidden" style={{ width: `${pos}%` }}>
          <img src={before} alt="Baseline" className="block max-w-none" style={{ width: ref.current?.clientWidth || "100%" }} draggable={false} />
        </div>
        <div className="absolute inset-y-0 w-0.5 bg-[var(--accent)]" style={{ left: `${pos}%` }} />
        <span className="absolute top-2 left-2 rounded bg-black/60 px-1.5 text-[11px] text-white">Baseline</span>
        <span className="absolute top-2 right-2 rounded bg-black/60 px-1.5 text-[11px] text-white">Current</span>
      </div>
      <input type="range" min={0} max={100} value={pos} onChange={(e) => setPos(+e.target.value)} aria-label="Comparison slider" className="mt-2 w-full accent-[var(--accent)]" />
    </div>
  );
}

export default function Visual() {
  const { projectId, can } = useApp();
  const toast = useToast();
  const [tab, setTab] = useState<"comparisons" | "baselines" | "history">("comparisons");
  const { runs, runId, setRunId, loading } = useRunSelection();
  const comps = useApi<{ items: Comp[] }>(runId ? `runs/${runId}/visual` : null, [runId]);
  const [bStatus, setBStatus] = useState("pending");
  const baselines = useApi<{ items: Baseline[] }>(projectId ? `projects/${projectId}/baselines?status=${bStatus}` : null, [projectId, bStatus]);
  const history = useApi<{ items: { id: string; kind: string; page_url: string; viewport: string; browser: string; run_id: number; created_at: string }[] }>(tab === "history" && projectId ? `projects/${projectId}/screenshots?limit=120` : null, [projectId, tab]);
  const [sel, setSel] = useState<Comp | null>(null);
  const [regions, setRegions] = useState<{ b: Baseline; text: string; threshold: number } | null>(null);
  const reviewB = async (id: number, action: "approve" | "reject") => {
    await api(`baselines/${id}/review`, { body: { action } });
    toast("success", `Baseline ${action}d`);
    baselines.reload();
  };
  const approveAll = async () => {
    const items = baselines.data?.items || [];
    if (!confirm(`Approve ${items.length} pending baseline(s)? Only approve screenshots you have reviewed.`)) return;
    for (const b of items) await api(`baselines/${b.id}/review`, { body: { action: "approve" } });
    toast("success", `${items.length} baselines approved`);
    baselines.reload();
  };
  const promote = async () => {
    const r = await api<{ created_pending: number }>(`runs/${runId}/baselines/promote`, { method: "POST" });
    toast("success", `${r.created_pending} pending baseline(s) created from run #${runId}`);
    setTab("baselines");
    baselines.reload();
  };
  const saveRegions = async () => {
    if (!regions) return;
    try {
      const parsed = JSON.parse(regions.text || "[]");
      await api(`baselines/${regions.b.id}/regions`, { method: "PUT", body: { ignore_regions: parsed, threshold: regions.threshold } });
      toast("success", "Ignore regions saved");
      setRegions(null);
      baselines.reload();
    } catch (e) { toast("error", (e as Error).message); }
  };
  return (
    <RequireProject>
      <PageHeader title="Visual intelligence" description="Baselines per page, browser and viewport. Changes are compared with pixel ratio and SSIM, rendered as heatmaps. Baselines are never approved automatically."
        actions={<>{runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />}
          {runId && can("baseline.approve") && <Button icon={<ImagePlus className="size-4" />} onClick={promote}>Propose baselines from this run</Button>}</>} />
      <Tabs value={tab} onChange={setTab} items={[{ id: "comparisons", label: "Comparisons" }, { id: "baselines", label: "Baselines" }, { id: "history", label: "Screenshot history" }]} />
      {tab === "comparisons" && (!loading && !runs.length ? <NoRuns /> : (
        <Card title="Comparisons in this run" subtitle="Animations disabled and fonts awaited before capture; dynamic regions can be masked per baseline.">
          {!comps.data?.items.length ? <EmptyState title="No comparisons in this run">Approve baselines first; later runs are compared against approved baselines only.</EmptyState> : (
            <Table head={["Page", "Browser", "Viewport", "Result", "Pixel diff", "SSIM", "Threshold", ""]}>
              {comps.data.items.map((c) => <tr key={c.id}><Td>{shortUrl(c.page_url)}</Td><Td>{c.browser}</Td><Td>{c.viewport}</Td>
                <Td><Badge className={c.result === "changed" ? "text-amber-600" : "text-emerald-600"}>{c.result}{c.size_changed ? " · size changed" : ""}</Badge></Td>
                <Td className="tabular-nums">{(c.pixel_diff_ratio * 100).toFixed(2)}%</Td><Td className="tabular-nums">{c.ssim?.toFixed(3)}</Td><Td className="tabular-nums">{(c.threshold * 100).toFixed(2)}%</Td>
                <Td><Button size="sm" onClick={() => setSel(c)}>Compare</Button></Td></tr>)}
            </Table>
          )}
        </Card>
      ))}
      {tab === "baselines" && (
        <Card title="Baselines" actions={<>
          <Select aria-label="Baseline status" value={bStatus} onChange={(e) => setBStatus(e.target.value)} className="w-36">{["pending", "approved", "rejected", "superseded"].map((s) => <option key={s}>{s}</option>)}</Select>
          {bStatus === "pending" && can("baseline.approve") && (baselines.data?.items.length || 0) > 0 && <Button size="sm" onClick={approveAll}>Approve all reviewed</Button>}</>}>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {(baselines.data?.items || []).map((b) => (
              <div key={b.id} className="rounded-lg border border-[var(--border)] p-2">
                <a href={evidenceUrl(b.evidence_id)} target="_blank" rel="noreferrer"><img src={evidenceUrl(b.evidence_id)} alt={`Baseline ${b.page_key}`} className="aspect-[4/3] w-full rounded object-cover object-top" /></a>
                <div className="mt-1.5 text-xs"><b>{b.page_key}</b><div className="text-[var(--muted)]">{b.browser} · {b.viewport} · run #{b.source_run_id}</div>
                  {b.approved_at && <div className="text-[var(--muted)]">approved {fmtDate(b.approved_at)}</div>}
                  <div className="text-[var(--muted)]">{b.ignore_regions.length} ignore region(s) · threshold {(b.threshold * 100).toFixed(1)}%</div></div>
                {can("baseline.approve") && <div className="mt-2 flex gap-1">
                  {b.status !== "approved" && <Button size="sm" icon={<Check className="size-3.5" />} onClick={() => reviewB(b.id, "approve")}>Approve</Button>}
                  {b.status === "pending" && <Button size="sm" icon={<X className="size-3.5" />} onClick={() => reviewB(b.id, "reject")}>Reject</Button>}
                  <Button size="sm" variant="ghost" onClick={() => setRegions({ b, text: JSON.stringify(b.ignore_regions), threshold: b.threshold })}>Regions</Button>
                </div>}
              </div>
            ))}
          </div>
          {!baselines.data?.items.length && <EmptyState title={`No ${bStatus} baselines`} />}
        </Card>
      )}
      {tab === "history" && (
        <Card title="Historical screenshots" subtitle="Most recent 120 captures across runs">
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4 lg:grid-cols-6">
            {(history.data?.items || []).map((h) => <a key={h.id} href={evidenceUrl(h.id)} target="_blank" rel="noreferrer" className="text-[11px]">
              <img src={evidenceUrl(h.id)} alt={`${h.kind} ${shortUrl(h.page_url)}`} loading="lazy" className="aspect-video w-full rounded border border-[var(--border)] object-cover object-top" />
              {h.kind} · {shortUrl(h.page_url)} · {h.viewport} · #{h.run_id}</a>)}
          </div>
        </Card>
      )}
      <Modal open={!!sel} onClose={() => setSel(null)} title={sel ? `${shortUrl(sel.page_url)} · ${sel.browser} · ${sel.viewport}` : ""} wide>
        {sel && sel.baseline_evidence_id && (
          <div className="space-y-4">
            <BeforeAfter before={evidenceUrl(sel.baseline_evidence_id)} after={evidenceUrl(sel.current_evidence_id)} />
            {sel.diff_evidence_id && <div><p className="mb-1 text-sm font-medium">Difference heatmap</p><img src={evidenceUrl(sel.diff_evidence_id)} alt="Difference heatmap" className="w-full rounded border border-[var(--border)]" /></div>}
            <Notice>If the change is intended, propose baselines from this run and approve them after review.</Notice>
          </div>
        )}
      </Modal>
      <Modal open={!!regions} onClose={() => setRegions(null)} title="Ignore regions and threshold" footer={<Button variant="primary" onClick={saveRegions}>Save</Button>}>
        {regions && <div className="space-y-3">
          <Field label="Ignore regions (JSON list of {x, y, w, h} in screenshot pixels)" hint="Use for dynamic content such as dates, carousels or ads."><Textarea rows={5} value={regions.text} onChange={(e) => setRegions({ ...regions, text: e.target.value })} /></Field>
          <Field label="Threshold (fraction of changed pixels)"><Input type="number" step="0.005" min={0} max={0.5} value={regions.threshold} onChange={(e) => setRegions({ ...regions, threshold: +e.target.value })} /></Field>
        </div>}
      </Modal>
    </RequireProject>
  );
}
