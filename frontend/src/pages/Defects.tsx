import { Send } from "lucide-react";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { RequireProject } from "../components/pickers";
import { Badge, Button, Card, Checkbox, ErrorBox, Input, KeyValue, Loading, Modal, Notice, PageHeader, Select, SeverityBadge, SourceBadge, Table, Td, Textarea, useToast } from "../components/ui";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate, shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";
import { FINDING_STATUSES, SEVERITIES, type Evidence, type Finding, type Paged } from "../lib/types";

interface Detail extends Finding {
  assignee_name?: string; affected_pages: string[]; affected_browsers: string[]; affected_viewports: string[];
  occurrences: { id: number; run_id: number; page_url: string; browser: string; viewport: string; element?: string; detail: Record<string, unknown>; created_at: string }[];
  evidence: Evidence[]; comments: { id: number; user: string; body: string; created_at: string }[];
  history: { field: string; old: string; new: string; note: string; user: string; created_at: string }[];
  deliveries: { id: number; status: string; external_ref?: string; created_at: string }[];
}

const CATEGORIES = ["failed_asset", "broken_link", "navigation_failure", "failed_api_request", "js_error", "layout", "accessibility", "performance",
  "functional", "visual_regression", "broken_image", "network_failure", "blocked_request", "ai_suspected_visual"];

export default function Defects() {
  const { projectId, can } = useApp();
  const toast = useToast();
  const [params, setParams] = useSearchParams();
  const [f, setF] = useState({ q: "", severity: params.get("severity") || "", status: "", category: params.get("category") || "", source: params.get("source") || "", sort: "severity", run_id: params.get("run") || "", page: 1 });
  const qs = new URLSearchParams(Object.entries(f).filter(([, v]) => v).map(([k, v]) => [k, String(v)])).toString();
  const list = useApi<Paged<Finding>>(projectId ? `projects/${projectId}/findings?page_size=50&${qs}` : null, [projectId, qs]);
  const users = useApi<{ items: { id: number; name: string }[] }>("users");
  const integrations = useApi<{ items: { id: number; name: string; kind: string; enabled: boolean }[] }>("integrations");
  const [sel, setSel] = useState<number[]>([]);
  const openId = Number(params.get("finding")) || null;
  const detail = useApi<Detail>(openId ? `findings/${openId}` : null, [openId]);
  const [comment, setComment] = useState("");
  const [note, setNote] = useState("");
  const [send, setSend] = useState({ integration_id: "", confirm: false });
  useEffect(() => setSel([]), [qs]);
  const open = (id: number | null) => { const p = new URLSearchParams(params); if (id) p.set("finding", String(id)); else p.delete("finding"); setParams(p); };
  const patch = async (body: Record<string, unknown>) => {
    try { await api(`findings/${openId}`, { method: "PATCH", body: { ...body, note } }); setNote(""); detail.reload(); list.reload(); toast("success", "Defect updated"); }
    catch (e) { toast("error", (e as Error).message); }
  };
  const bulk = async (patchBody: Record<string, unknown>) => {
    try { const r = await api<{ updated: number }>("findings/bulk", { body: { finding_ids: sel, patch: patchBody } }); toast("success", `${r.updated} defect(s) updated`); setSel([]); list.reload(); }
    catch (e) { toast("error", (e as Error).message); }
  };
  const addComment = async () => { await api(`findings/${openId}/comments`, { body: { body: comment } }); setComment(""); detail.reload(); };
  const doSend = async () => {
    try { const r = await api<{ detail: string; external_ref?: string }>(`findings/${openId}/send`, { body: { integration_id: Number(send.integration_id), confirm_external_write: send.confirm } });
      toast("success", r.detail); setSend({ integration_id: "", confirm: false }); detail.reload(); }
    catch (e) { toast("error", (e as Error).message); }
  };
  const items = list.data?.items || [];
  const x = detail.data;
  return (
    <RequireProject>
      <PageHeader title="Issues" description="Unique defects (deduplicated by fingerprint) with every occurrence preserved. Severity rules are explainable and editable in Settings." />
      <Card title={<div className="flex flex-wrap items-center gap-2">
        <Input aria-label="Search defects" placeholder="Search…" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value, page: 1 })} className="w-52" />
        <Select aria-label="Severity" value={f.severity} onChange={(e) => setF({ ...f, severity: e.target.value, page: 1 })} className="w-36"><option value="">All severities</option>{SEVERITIES.map((s) => <option key={s}>{s}</option>)}</Select>
        <Select aria-label="Status" value={f.status} onChange={(e) => setF({ ...f, status: e.target.value, page: 1 })} className="w-36"><option value="">All statuses</option>{FINDING_STATUSES.map((s) => <option key={s}>{s}</option>)}</Select>
        <Select aria-label="Category" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value, page: 1 })} className="w-44"><option value="">All categories</option>{CATEGORIES.map((s) => <option key={s} value={s}>{s.replace(/_/g, " ")}</option>)}</Select>
        <Select aria-label="Source" value={f.source} onChange={(e) => setF({ ...f, source: e.target.value, page: 1 })} className="w-40"><option value="">All sources</option><option value="deterministic">Deterministic</option><option value="ai_suspected">AI-suspected</option></Select>
        <Select aria-label="Sort" value={f.sort} onChange={(e) => setF({ ...f, sort: e.target.value })} className="w-40"><option value="severity">Severity</option><option value="-occurrences">Most occurrences</option><option value="-detected">Newest</option><option value="-updated">Recently updated</option></Select>
        {f.run_id && <Badge>run #{f.run_id} <button aria-label="Clear run filter" onClick={() => setF({ ...f, run_id: "" })}>×</button></Badge>}
      </div>}
        actions={sel.length > 0 && can("finding.triage") && <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs">{sel.length} selected</span>
          <Select aria-label="Bulk status" defaultValue="" onChange={(e) => e.target.value && bulk({ status: e.target.value })} className="w-40"><option value="">Set status…</option>{FINDING_STATUSES.map((s) => <option key={s}>{s}</option>)}</Select>
          {can("finding.edit") && <Select aria-label="Bulk severity" defaultValue="" onChange={(e) => e.target.value && bulk({ severity: e.target.value })} className="w-40"><option value="">Set severity…</option>{SEVERITIES.map((s) => <option key={s}>{s}</option>)}</Select>}
          <Select aria-label="Bulk assignee" defaultValue="" onChange={(e) => e.target.value && bulk({ assignee_id: Number(e.target.value) })} className="w-40"><option value="">Assign to…</option>{(users.data?.items || []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</Select>
        </div>}>
        {list.loading && !list.data ? <Loading /> : <ErrorBox error={list.error} />}
        <Table head={[<input key="a" type="checkbox" aria-label="Select all" checked={items.length > 0 && sel.length === items.length} onChange={(e) => setSel(e.target.checked ? items.map((i) => i.id) : [])} />,
          "Key", "Title", "Severity", "Status", "Category", "Source", "Confidence", "Occurrences", "Detected"]}>
          {items.map((d) => (
            <tr key={d.id} className="hover:bg-[var(--surface-2)]">
              <Td><input type="checkbox" aria-label={`Select ${d.key}`} checked={sel.includes(d.id)} onChange={(e) => setSel(e.target.checked ? [...sel, d.id] : sel.filter((y) => y !== d.id))} /></Td>
              <Td><button className="text-[var(--accent)] underline" onClick={() => open(d.id)}>{d.key}</button></Td>
              <Td className="max-w-96">{d.title}</Td><Td><SeverityBadge severity={d.severity} /></Td><Td><Badge>{d.status}</Badge></Td>
              <Td>{d.category.replace(/_/g, " ")}{d.subtype && <span className="text-xs text-[var(--muted)]"> · {d.subtype}</span>}</Td><Td><SourceBadge source={d.source} /></Td>
              <Td className="tabular-nums">{Math.round(d.confidence * 100)}%</Td><Td className="tabular-nums">{d.occurrence_count}</Td><Td className="text-xs">{fmtDate(d.detected_at)}</Td>
            </tr>
          ))}
        </Table>
        {list.data && <div className="mt-3 flex items-center justify-between text-xs text-[var(--muted)]"><span>{list.data.total} unique defects</span>
          <div className="flex gap-2"><Button size="sm" disabled={f.page <= 1} onClick={() => setF({ ...f, page: f.page - 1 })}>Previous</Button>
            <Button size="sm" disabled={f.page * 50 >= list.data.total} onClick={() => setF({ ...f, page: f.page + 1 })}>Next</Button></div></div>}
      </Card>

      <Modal open={!!openId} onClose={() => open(null)} title={x ? `${x.key} — ${x.title}` : "Defect"} wide>
        {detail.loading && !x ? <Loading /> : x && (
          <div className="grid gap-4 lg:grid-cols-[1fr_300px]">
            <div className="space-y-4 text-sm">
              <div className="flex flex-wrap items-center gap-2"><SeverityBadge severity={x.severity} /><Badge>{x.status}</Badge><SourceBadge source={x.source} /><Badge>confidence {Math.round(x.confidence * 100)}%</Badge>
                {x.wcag?.length > 0 && <Badge>WCAG {x.wcag.join(", ")}</Badge>}</div>
              {x.source === "ai_suspected" && <Notice tone="warning">AI-suspected: not confirmed by deterministic checks. Verify manually.</Notice>}
              <p>{x.description}</p>
              <KeyValue items={[["Expected", x.expected], ["Actual", x.actual], ["Severity rationale", x.severity_rule],
                ["Pages", x.affected_pages.slice(0, 8).map(shortUrl).join(", ") + (x.affected_pages.length > 8 ? ` +${x.affected_pages.length - 8}` : "")],
                ["Browsers / viewports", `${x.affected_browsers.join(", ")} · ${x.affected_viewports.join(", ")}`], ["Occurrences", String(x.occurrence_count)]]} />
              <div><b>Reproduction steps</b><ol className="mt-1 list-decimal pl-5">{(x.reproduction_steps || []).map((s, i) => <li key={i}>{s}</li>)}</ol></div>
              {(x.possible_cause || x.recommendation) && <div className="rounded-lg border border-[var(--border)] p-3">
                <div className="mb-1 text-xs text-[var(--muted)]">Suggestion from {x.possible_cause_source || "rules"} — not a confirmed cause</div>
                {x.possible_cause && <p><b>Possible cause:</b> {x.possible_cause}</p>}{x.recommendation && <p><b>Recommendation:</b> {x.recommendation}</p>}</div>}
              {x.evidence.length > 0 && <div><b>Evidence</b><div className="mt-2 grid grid-cols-2 gap-2 md:grid-cols-3">
                {x.evidence.slice(0, 9).map((e) => <a key={e.id} href={e.url} target="_blank" rel="noreferrer" className="text-[11px]">
                  {e.mime.startsWith("image/") ? <img src={evidenceUrl(e.id)} alt={`${e.kind} evidence`} loading="lazy" className="aspect-video w-full rounded border border-[var(--border)] object-cover object-top" /> : <span className="underline">{e.kind} file</span>}
                  {e.kind} · {e.viewport}</a>)}</div></div>}
              <div><b>Occurrences</b>
                <Table head={["Run", "Page", "Browser", "Viewport", "Element"]}>{x.occurrences.slice(0, 50).map((o) => <tr key={o.id}><Td>#{o.run_id}</Td><Td>{shortUrl(o.page_url)}</Td><Td>{o.browser}</Td><Td>{o.viewport}</Td><Td className="font-mono text-xs">{o.element}</Td></tr>)}</Table>
              </div>
            </div>
            <aside className="space-y-4 text-sm">
              {can("finding.triage") && <div className="space-y-2 rounded-lg border border-[var(--border)] p-3">
                <b>Triage</b>
                <Select aria-label="Status" value={x.status} onChange={(e) => patch({ status: e.target.value })}>{FINDING_STATUSES.map((s) => <option key={s}>{s}</option>)}</Select>
                <Select aria-label="Severity" value={x.severity} onChange={(e) => patch({ severity: e.target.value })} disabled={!can("finding.edit")}>{SEVERITIES.map((s) => <option key={s}>{s}</option>)}</Select>
                <Select aria-label="Assignee" value={x.assignee_id ?? ""} onChange={(e) => patch(e.target.value ? { assignee_id: Number(e.target.value) } : { clear_assignee: true })}>
                  <option value="">Unassigned</option>{(users.data?.items || []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}</Select>
                <Input aria-label="Change note" placeholder="Note for history (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
              </div>}
              {can("integration.send") && (integrations.data?.items || []).some((i) => i.enabled) && <div className="space-y-2 rounded-lg border border-[var(--border)] p-3">
                <b>Send to external system</b>
                <Select aria-label="Integration" value={send.integration_id} onChange={(e) => setSend({ ...send, integration_id: e.target.value })}><option value="">Choose integration…</option>
                  {(integrations.data?.items || []).filter((i) => i.enabled).map((i) => <option key={i.id} value={i.id}>{i.name} ({i.kind})</option>)}</Select>
                <Checkbox id="confirm-send" checked={send.confirm} onChange={(v) => setSend({ ...send, confirm: v })} label="I approve creating an item in the external system" />
                <Button size="sm" icon={<Send className="size-3.5" />} disabled={!send.integration_id || !send.confirm} onClick={doSend}>Send</Button>
                {x.deliveries.map((d) => <div key={d.id} className="text-xs">{d.status} · {fmtDate(d.created_at)} {d.external_ref && <a className="underline" href={d.external_ref} target="_blank" rel="noreferrer">link</a>}</div>)}
              </div>}
              <div className="space-y-2"><b>Comments</b>
                {x.comments.map((c) => <div key={c.id} className="rounded-lg bg-[var(--surface-2)] p-2 text-xs"><b>{c.user}</b> · {fmtDate(c.created_at)}<p className="mt-1 whitespace-pre-wrap">{c.body}</p></div>)}
                {can("finding.comment") && <><Textarea rows={2} aria-label="New comment" value={comment} onChange={(e) => setComment(e.target.value)} /><Button size="sm" disabled={!comment.trim()} onClick={addComment}>Comment</Button></>}
              </div>
              <div><b>History</b><ul className="mt-1 space-y-1 text-xs">{x.history.map((h, i) => <li key={i}>{fmtDate(h.created_at)} · {h.user || "system"}: {h.field} {h.old ?? "∅"} → {h.new ?? "∅"}{h.note && ` (${h.note})`}</li>)}</ul></div>
            </aside>
          </div>
        )}
      </Modal>
    </RequireProject>
  );
}
