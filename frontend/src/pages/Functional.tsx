import { useState } from "react";
import { StackedProportion } from "../components/charts";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Button, Card, ErrorBox, Loading, Modal, PageHeader, Select, SourceBadge, Table, Td, TestStatusBadge, testStatusColor } from "../components/ui";
import { evidenceUrl } from "../lib/api";
import { fmtMs } from "../lib/format";
import { useApi } from "../lib/hooks";
import { TEST_STATUSES } from "../lib/types";

interface Exec { id: number; case_id: number; case_key: string; title: string; category: string; source: string; status: string; reason: string; actual: string;
  expected: string; browser: string; viewport: string; duration_ms: number; attempts: number; step_results: { index: number; action: string; description: string; status: string; detail: string; duration_ms?: number }[];
  evidence_ids: string[]; failure_kind?: string | null; healing: { original: string; healed?: string; method: string; tried: unknown[] }[] }

export default function Functional() {
  const { runs, runId, setRunId, loading } = useRunSelection();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  // server-side paging: large runs (10,000+ executions) are never loaded into the browser at once
  const d = useApi<{ counts: Record<string, number>; items: Exec[]; total: number; page_size: number }>(runId ? `runs/${runId}/executions?page=${page}&page_size=200${status ? `&status=${encodeURIComponent(status)}` : ""}` : null, [runId, status, page]);
  const pages = Math.max(1, Math.ceil((d.data?.total || 0) / 200));
  const [sel, setSel] = useState<Exec | null>(null);
  const total = Object.values(d.data?.counts || {}).reduce((a, b) => a + b, 0);
  return (
    <RequireProject>
      <PageHeader title="Functional testing" description="Results of policy-gated test execution. Element existence alone never counts as a pass; every non-pass carries its reason."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />} />
      {!loading && !runs.length ? <NoRuns /> : d.loading && !d.data ? <Loading /> : d.error ? <ErrorBox error={d.error} /> : d.data && (
        <div className="space-y-4">
          <Card title="Outcomes" subtitle={`${total} executions in this run`}>
            <StackedProportion data={TEST_STATUSES.map((s) => ({ name: s, value: d.data!.counts[s] || 0, color: testStatusColor(s) }))} />
          </Card>
          <Card title="Executions" actions={<Select aria-label="Status filter" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} className="w-56"><option value="">All statuses</option>{TEST_STATUSES.map((s) => <option key={s}>{s}</option>)}</Select>}>
            <Table head={["Case", "Title", "Source", "Status", "Failure type", "Browser / viewport", "Duration", "Reason"]}>
              {d.data.items.map((e) => (
                <tr key={e.id} className="cursor-pointer hover:bg-[var(--surface-2)]" onClick={() => setSel(e)}>
                  <Td>{e.case_key}</Td><Td className="max-w-80">{e.title}</Td><Td><SourceBadge source={e.source} /></Td><Td><TestStatusBadge status={e.status} /></Td>
                  <Td className="text-xs">{e.failure_kind === "automation" ? "Automation (inconclusive)" : e.failure_kind === "infrastructure" ? "Browser/network" : e.failure_kind === "defect" ? "Site check failed" : "-"}</Td>
                  <Td>{e.browser} · {e.viewport}</Td><Td>{fmtMs(e.duration_ms)}</Td><Td className="max-w-96 text-xs">{e.reason}</Td>
                </tr>
              ))}
            </Table>
            {pages > 1 && (
              <div className="mt-3 flex items-center justify-between text-xs text-[var(--muted)]">
                <span>{d.data.total} execution(s) · page {page} of {pages}</span>
                <div className="flex gap-2"><Button size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
                  <Button size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>Next</Button></div>
              </div>
            )}
          </Card>
        </div>
      )}
      <Modal open={!!sel} onClose={() => setSel(null)} title={sel ? `${sel.case_key} — ${sel.title}` : ""} wide>
        {sel && (
          <div className="space-y-3 text-sm">
            <div className="flex flex-wrap items-center gap-2"><TestStatusBadge status={sel.status} /><Badge>{sel.browser} {sel.viewport}</Badge><Badge>{sel.attempts} attempt(s)</Badge></div>
            <div><b>Expected:</b> {sel.expected}</div><div><b>Actual:</b> {sel.actual || sel.reason}</div>
            <Table head={["#", "Action", "Description", "Result", "Detail"]}>
              {sel.step_results.map((s) => <tr key={s.index}><Td>{s.index + 1}</Td><Td className="font-mono text-xs">{s.action}</Td><Td>{s.description}</Td>
                <Td><Badge className={s.status === "passed" ? "text-emerald-600" : s.status === "failed" ? "text-red-600" : "text-amber-600"}>{s.status}</Badge></Td><Td className="text-xs">{s.detail}</Td></tr>)}
            </Table>
            {sel.healing?.length > 0 && <div className="rounded-lg border border-amber-300 p-2 text-xs">Self-healing (requires review, assertions unchanged): {sel.healing.map((h, i) => <div key={i}>{h.original} → {h.healed || "no validated alternative"} ({h.method})</div>)}</div>}
            <div className="flex flex-wrap gap-2">{sel.evidence_ids.map((id) => <a key={id} href={evidenceUrl(id)} target="_blank" rel="noreferrer" className="text-xs text-[var(--accent)] underline">
              <img src={evidenceUrl(id)} alt="Execution evidence" className="h-40 rounded border border-[var(--border)]" onError={(e) => (e.currentTarget.style.display = "none")} />Open evidence</a>)}</div>
          </div>
        )}
      </Modal>
    </RequireProject>
  );
}
