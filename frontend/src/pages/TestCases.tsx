import { CheckCircle2, Download, Pencil, Play, Plus, Upload, XCircle } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { RequireProject } from "../components/pickers";
import { Badge, Button, Card, ErrorBox, Field, Input, Loading, Modal, Notice, PageHeader, Select, SourceBadge, Table, Td, Textarea, TestStatusBadge, useToast } from "../components/ui";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { download, fmtDate, fmtMs, shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Paged, Run } from "../lib/types";

interface Case { id: number; key: string; title: string; category: string; url: string; prerequisites: string; steps: Record<string, unknown>[];
  expected_result: string; priority: string; review_status: string; source: string; expectation_basis: string; requires_state_change: boolean;
  version: number; tags: string[]; last_status?: string; test_data: Record<string, unknown> }
interface CaseDetail extends Case { versions: { version: number; change_note: string; created_at: string }[];
  executions: { id: number; run_id: number; status: string; reason: string; actual: string; browser: string; viewport: string; duration_ms: number;
    step_results: { index: number; action: string; status: string; detail: string }[]; evidence_ids: string[]; healing: Record<string, unknown>[]; created_at: string }[];
  validation: { index: number; reason: string; decision: string }[] }

const EMPTY = { title: "", url: "", category: "functional", priority: "Medium", expected_result: "", prerequisites: "", steps: "[\n  {\"action\": \"navigate\", \"url\": \"\"},\n  {\"action\": \"assert_status\", \"value\": 400, \"op\": \"lt\"}\n]", tags: "", expectation_basis: "verified", change_note: "" };

export default function TestCases() {
  const { projectId, can } = useApp();
  const toast = useToast();
  const nav = useNavigate();
  const [filters, setFilters] = useState({ q: "", source: "", review_status: "", last_status: "", page: 1 });
  const qs = new URLSearchParams(Object.entries(filters).filter(([, v]) => v).map(([k, v]) => [k, String(v)])).toString();
  const list = useApi<Paged<Case>>(projectId ? `projects/${projectId}/cases?page_size=50&${qs}` : null, [projectId, qs]);
  const [selected, setSelected] = useState<number[]>([]);
  const [detailId, setDetailId] = useState<number | null>(null);
  const detail = useApi<CaseDetail>(detailId ? `cases/${detailId}` : null, [detailId]);
  const [editing, setEditing] = useState<null | { id?: number; form: typeof EMPTY }>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  const save = async () => {
    if (!editing || !projectId) return;
    setError(null);
    let steps: unknown;
    try { steps = JSON.parse(editing.form.steps); } catch { setError("Steps must be valid JSON (a list of step objects)."); return; }
    const body = { ...editing.form, steps, tags: editing.form.tags.split(",").map((t) => t.trim()).filter(Boolean) };
    try {
      if (editing.id) await api(`cases/${editing.id}`, { method: "PUT", body });
      else await api(`projects/${projectId}/cases`, { body });
      setEditing(null);
      list.reload();
      if (editing.id) detail.reload();
      toast("success", "Test case saved (new version recorded)");
    } catch (e) { setError((e as Error).message); }
  };
  const review = async (id: number, decision: string) => {
    await api(`cases/${id}/review`, { body: { decision, note: decision === "approved" ? "Expectation confirmed by reviewer" : "" } });
    list.reload(); detail.reload();
    toast("success", `Case ${decision.replace("_", " ")}`);
  };
  const rerun = async (ids: number[]) => {
    try {
      const r = await api<Run>(`projects/${projectId}/cases/rerun`, { body: { case_ids: ids } });
      toast("success", `Rerun queued as run #${r.id}`);
      nav(`/live?run=${r.id}`);
    } catch (e) { toast("error", (e as Error).message); }
  };
  const doImport = async (f: File) => {
    const fd = new FormData();
    fd.append("file", f);
    try {
      const r = await api<{ created: number; errors: { row: number; error: unknown }[] }>(`projects/${projectId}/cases/import`, { form: fd });
      toast(r.errors.length ? "info" : "success", `Imported ${r.created} case(s)${r.errors.length ? `, ${r.errors.length} rejected` : ""}`);
      setImporting(false);
      list.reload();
    } catch (e) { toast("error", (e as Error).message); }
  };
  const openEdit = (c?: Case) => setEditing({ id: c?.id, form: c ? { title: c.title, url: c.url, category: c.category, priority: c.priority, expected_result: c.expected_result,
    prerequisites: c.prerequisites, steps: JSON.stringify(c.steps, null, 2), tags: c.tags.join(", "), expectation_basis: c.expectation_basis, change_note: "" } : { ...EMPTY } });
  const items = list.data?.items || [];
  return (
    <RequireProject>
      <PageHeader title="Test cases" description="Versioned, schema-validated cases from rules, AI agents (always reviewed) or manual authoring. Steps use an allowlisted action DSL — no scripts."
        actions={<>
          <Button icon={<Download className="size-4" />} onClick={() => download(`/api/v1/projects/${projectId}/cases/export?fmt=json`)}>Export JSON</Button>
          <Button icon={<Download className="size-4" />} onClick={() => download(`/api/v1/projects/${projectId}/cases/export?fmt=csv`)}>Export CSV</Button>
          {can("case.edit") && <Button icon={<Upload className="size-4" />} onClick={() => setImporting(true)}>Import</Button>}
          {can("case.edit") && <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => openEdit()}>New case</Button>}
        </>} />
      <Card actions={selected.length > 0 && can("run.create") && <Button size="sm" icon={<Play className="size-4" />} onClick={() => rerun(selected)}>Rerun {selected.length} selected</Button>}
        title={<div className="flex flex-wrap items-center gap-2">
          <Input aria-label="Search" placeholder="Search title, key, URL…" value={filters.q} onChange={(e) => setFilters({ ...filters, q: e.target.value, page: 1 })} className="w-60" />
          <Select aria-label="Source" value={filters.source} onChange={(e) => setFilters({ ...filters, source: e.target.value, page: 1 })} className="w-36"><option value="">All sources</option><option value="deterministic">Rule-based</option><option value="ai">AI</option><option value="manual">Manual</option></Select>
          <Select aria-label="Review" value={filters.review_status} onChange={(e) => setFilters({ ...filters, review_status: e.target.value, page: 1 })} className="w-40"><option value="">Any review state</option><option value="approved">Approved</option><option value="requires_review">Requires review</option><option value="rejected">Rejected</option></Select>
          <Select aria-label="Last result" value={filters.last_status} onChange={(e) => setFilters({ ...filters, last_status: e.target.value, page: 1 })} className="w-44"><option value="">Any last result</option>{["Passed", "Failed", "Blocked", "Skipped", "Requires manual verification"].map((s) => <option key={s}>{s}</option>)}</Select>
        </div>}>
        {list.loading && !list.data ? <Loading /> : <ErrorBox error={list.error} />}
        <Table head={[<input key="all" type="checkbox" aria-label="Select all" checked={items.length > 0 && selected.length === items.length} onChange={(e) => setSelected(e.target.checked ? items.map((i) => i.id) : [])} />,
          "Key", "Title", "Category", "Page", "Source", "Review", "Expectation", "Last result", "v"]}>
          {items.map((c) => (
            <tr key={c.id} className="hover:bg-[var(--surface-2)]">
              <Td><input type="checkbox" aria-label={`Select ${c.key}`} checked={selected.includes(c.id)} onChange={(e) => setSelected(e.target.checked ? [...selected, c.id] : selected.filter((x) => x !== c.id))} /></Td>
              <Td><button className="text-[var(--accent)] underline" onClick={() => setDetailId(c.id)}>{c.key}</button></Td>
              <Td className="max-w-80">{c.title}</Td><Td>{c.category}</Td><Td>{shortUrl(c.url)}</Td><Td><SourceBadge source={c.source} /></Td>
              <Td><Badge className={c.review_status === "requires_review" ? "text-amber-600" : c.review_status === "rejected" ? "text-red-600" : ""}>{c.review_status.replace("_", " ")}</Badge></Td>
              <Td><Badge>{c.expectation_basis}</Badge></Td><Td>{c.last_status ? <TestStatusBadge status={c.last_status} /> : "-"}</Td><Td>{c.version}</Td>
            </tr>
          ))}
        </Table>
        {list.data && <div className="mt-3 flex items-center justify-between text-xs text-[var(--muted)]">
          <span>{list.data.total} cases</span>
          <div className="flex gap-2"><Button size="sm" disabled={filters.page <= 1} onClick={() => setFilters({ ...filters, page: filters.page - 1 })}>Previous</Button>
            <Button size="sm" disabled={filters.page * 50 >= list.data.total} onClick={() => setFilters({ ...filters, page: filters.page + 1 })}>Next</Button></div>
        </div>}
      </Card>

      <Modal open={!!detailId} onClose={() => setDetailId(null)} title={detail.data ? `${detail.data.key} — ${detail.data.title}` : "Test case"} wide
        footer={detail.data && <>
          {can("case.review") && detail.data.review_status !== "approved" && <Button icon={<CheckCircle2 className="size-4" />} onClick={() => review(detail.data!.id, "approved")}>Approve</Button>}
          {can("case.review") && detail.data.review_status !== "rejected" && <Button icon={<XCircle className="size-4" />} onClick={() => review(detail.data!.id, "rejected")}>Reject</Button>}
          {can("case.edit") && <Button icon={<Pencil className="size-4" />} onClick={() => openEdit(detail.data!)}>Edit</Button>}
          {can("run.create") && <Button variant="primary" icon={<Play className="size-4" />} onClick={() => rerun([detail.data!.id])}>Rerun</Button>}
        </>}>
        {detail.loading || !detail.data ? <Loading /> : (
          <div className="space-y-4 text-sm">
            <div className="grid gap-3 md:grid-cols-2">
              <div><b>URL:</b> {detail.data.url}</div><div><b>Priority:</b> {detail.data.priority} · <SourceBadge source={detail.data.source} /> · v{detail.data.version}</div>
              <div className="md:col-span-2"><b>Expected result:</b> {detail.data.expected_result} <Badge>{detail.data.expectation_basis}</Badge></div>
              {detail.data.prerequisites && <div className="md:col-span-2"><b>Prerequisites:</b> {detail.data.prerequisites}</div>}
            </div>
            {detail.data.expectation_basis === "inferred" && <Notice tone="warning">The expected outcome was inferred, not taken from requirements. Approve only after confirming it.</Notice>}
            {detail.data.validation.length > 0 && <Notice tone="warning">{detail.data.validation.map((v) => v.reason).join("; ")}</Notice>}
            <div><b>Steps</b><ol className="mt-1 list-decimal space-y-0.5 pl-5 font-mono text-xs">{detail.data.steps.map((s, i) => <li key={i}>{JSON.stringify(s)}</li>)}</ol></div>
            <div><b>Execution history</b>
              <Table head={["Run", "Status", "Browser", "Duration", "Reason / actual", "Evidence"]}>
                {detail.data.executions.map((e) => (
                  <tr key={e.id}><Td>#{e.run_id}</Td><Td><TestStatusBadge status={e.status} /></Td><Td>{e.browser} {e.viewport}</Td><Td>{fmtMs(e.duration_ms)}</Td>
                    <Td className="text-xs">{e.reason || e.actual}{e.healing?.length > 0 && <div className="text-amber-600">Self-healing: {e.healing.map((h) => `${h.original} → ${h.healed || "not healed"}`).join("; ")}</div>}</Td>
                    <Td>{e.evidence_ids.slice(0, 2).map((id) => <a key={id} href={evidenceUrl(id)} target="_blank" rel="noreferrer"><img src={evidenceUrl(id)} alt="Execution screenshot" className="h-12 rounded border border-[var(--border)]" /></a>)}</Td></tr>
                ))}
              </Table>
            </div>
            <div className="text-xs text-[var(--muted)]">Versions: {detail.data.versions.map((v) => `v${v.version} (${v.change_note}, ${fmtDate(v.created_at)})`).join(" · ")}</div>
          </div>
        )}
      </Modal>

      <Modal open={!!editing} onClose={() => setEditing(null)} title={editing?.id ? "Edit test case" : "New test case"} wide
        footer={<><Button onClick={() => setEditing(null)}>Cancel</Button><Button variant="primary" onClick={save}>Save</Button></>}>
        {editing && (
          <div className="grid gap-3 md:grid-cols-2">
            <Field label="Title"><Input value={editing.form.title} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, title: e.target.value } })} /></Field>
            <Field label="Page URL (must be an authorized website)"><Input value={editing.form.url} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, url: e.target.value } })} /></Field>
            <Field label="Category"><Select value={editing.form.category} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, category: e.target.value } })}>{["functional", "navigation", "forms", "accessibility", "responsive"].map((x) => <option key={x}>{x}</option>)}</Select></Field>
            <Field label="Priority"><Select value={editing.form.priority} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, priority: e.target.value } })}>{["High", "Medium", "Low"].map((x) => <option key={x}>{x}</option>)}</Select></Field>
            <div className="md:col-span-2"><Field label="Expected result"><Textarea rows={2} value={editing.form.expected_result} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, expected_result: e.target.value } })} /></Field></div>
            <Field label="Expectation basis"><Select value={editing.form.expectation_basis} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, expectation_basis: e.target.value } })}><option value="verified">Verified against requirements</option><option value="inferred">Inferred</option></Select></Field>
            <Field label="Tags (comma separated)"><Input value={editing.form.tags} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, tags: e.target.value } })} /></Field>
            <div className="md:col-span-2"><Field label="Steps (JSON)" hint="Actions: navigate, click, fill, select_option, check, uncheck, press, hover, wait, wait_for, go_back, go_forward, reload, scroll, screenshot, submit_form (staging only), assert_*. Locators: {strategy: role|text|label|css|testid|placeholder, value, name?}">
              <Textarea rows={12} value={editing.form.steps} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, steps: e.target.value } })} /></Field></div>
            {editing.id && <div className="md:col-span-2"><Field label="Change note"><Input value={editing.form.change_note} onChange={(e) => setEditing({ ...editing, form: { ...editing.form, change_note: e.target.value } })} /></Field></div>}
            <div className="md:col-span-2"><ErrorBox error={error} /></div>
          </div>
        )}
      </Modal>
      <Modal open={importing} onClose={() => setImporting(false)} title="Import test cases">
        <p className="mb-3 text-sm text-[var(--muted)]">JSON (TestPilot export format) or CSV with the export columns. Every case is validated; imported cases require review.</p>
        <input type="file" accept=".json,.csv" aria-label="Import file" onChange={(e) => e.target.files?.[0] && doImport(e.target.files[0])} />
      </Modal>
    </RequireProject>
  );
}
