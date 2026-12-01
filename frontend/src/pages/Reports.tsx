import { Download, FileText } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { RequireProject } from "../components/pickers";
import { Badge, Button, Card, EmptyState, Field, Notice, PageHeader, Select, Table, Td, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import { download, fmtBytes, fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Paged, Run } from "../lib/types";

interface Report { id: string; run_id?: number; format: string; template: string; size_bytes: number; created_at: string; download_url: string }
const FORMATS = [["pdf", "PDF"], ["xlsx", "Excel"], ["html", "HTML"], ["json", "JSON"], ["csv", "CSV (defect register)"], ["junit", "JUnit XML"]];

export default function Reports() {
  const { projectId, can } = useApp();
  const toast = useToast();
  const runs = useApi<Paged<Run>>(projectId ? `projects/${projectId}/runs?page_size=100` : null, [projectId]);
  const list = useApi<{ items: Report[] }>(projectId ? `projects/${projectId}/reports` : null, [projectId]);
  const [params] = useSearchParams();
  const [f, setF] = useState({ format: "pdf", template: "technical", run_id: params.get("run") || "" });
  const [busy, setBusy] = useState(false);
  const runId = f.run_id || String(runs.data?.items.find((r) => ["completed", "partial"].includes(r.status))?.id || "");
  const create = async () => {
    setBusy(true);
    try {
      const r = await api<Report>(`projects/${projectId}/reports`, { body: { format: f.format, template: f.template, run_id: runId === "project" ? null : Number(runId) } });
      toast("success", `${r.format.toUpperCase()} report generated`);
      list.reload();
      download(r.download_url);
    } catch (e) { toast("error", (e as Error).message); } finally { setBusy(false); }
  };
  return (
    <RequireProject>
      <PageHeader title="Reports" description="Executive or technical reports generated from persisted results: scope, methodology, environment, results, unique defect register, evidence, coverage and limitations." />
      <div className="grid gap-4 lg:grid-cols-[360px_1fr]">
        <Card title="Generate report">
          <div className="space-y-3">
            <Field label="Run"><Select value={runId} onChange={(e) => setF({ ...f, run_id: e.target.value })}>
              <option value="project">Whole project (all defects, no run details)</option>
              {(runs.data?.items || []).map((r) => <option key={r.id} value={r.id}>#{r.id} · {r.status} · {fmtDate(r.created_at)}</option>)}</Select></Field>
            <Field label="Format"><Select value={f.format} onChange={(e) => setF({ ...f, format: e.target.value })}>{FORMATS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
            <Field label="Template"><Select value={f.template} onChange={(e) => setF({ ...f, template: e.target.value })}><option value="technical">Technical (full details)</option><option value="executive">Executive (summary and register)</option></Select></Field>
            <Button variant="primary" icon={<FileText className="size-4" />} loading={busy} disabled={!can("report.create") || !runId} onClick={create}>Generate & download</Button>
            <Notice>Branding (organization name, logo, colour, title) is configured in Settings. Downloads require project access; spreadsheet cells are protected against formula injection.</Notice>
          </div>
        </Card>
        <Card title="Generated reports">
          {!list.data?.items.length ? <EmptyState title="No reports yet" /> : (
            <Table head={["Created", "Run", "Format", "Template", "Size", ""]}>
              {list.data.items.map((r) => <tr key={r.id}><Td>{fmtDate(r.created_at)}</Td><Td>{r.run_id ? `#${r.run_id}` : "project"}</Td><Td><Badge>{r.format.toUpperCase()}</Badge></Td><Td>{r.template}</Td>
                <Td>{fmtBytes(r.size_bytes)}</Td><Td><Button size="sm" icon={<Download className="size-3.5" />} onClick={() => download(r.download_url)}>Download</Button></Td></tr>)}
            </Table>
          )}
        </Card>
      </div>
    </RequireProject>
  );
}
