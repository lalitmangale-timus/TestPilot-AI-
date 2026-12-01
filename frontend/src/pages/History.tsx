import { useState } from "react";
import { Link } from "react-router-dom";
import { Badge, Button, Card, ErrorBox, Loading, PageHeader, RunStatus, Select, Table, Td, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import { duration, fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Paged, Run } from "../lib/types";

export default function History() {
  const { can } = useApp();
  const toast = useToast();
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const d = useApi<Paged<Run>>(`runs?page=${page}&page_size=50${status ? `&status=${status}` : ""}`, [status, page]);
  const rerun = async (id: number) => {
    try { const r = await api<Run>(`runs/${id}/rerun`, { method: "POST" }); toast("success", `Run #${r.id} queued`); d.reload(); } catch (e) { toast("error", (e as Error).message); }
  };
  return (
    <>
      <PageHeader title="Test history" description="All assessment runs across your accessible projects, with outcomes and durations. Results persist across restarts." />
      <Card actions={<Select aria-label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} className="w-40"><option value="">All statuses</option>
        {["queued", "running", "completed", "partial", "failed", "cancelled", "interrupted"].map((s) => <option key={s}>{s}</option>)}</Select>}>
        {d.loading && !d.data ? <Loading /> : <ErrorBox error={d.error} />}
        <Table head={["Run", "Project", "Status", "Trigger", "Mode", "Start URL", "Pages", "Executions", "Unique / new defects", "Started", "Duration", ""]}>
          {(d.data?.items || []).map((r) => {
            const cr = r.counts.case_results || {};
            return (
              <tr key={r.id}>
                <Td><Link className="text-[var(--accent)] underline" to={`/live?run=${r.id}`}>#{r.id}</Link></Td><Td>{r.project_name}</Td><Td><RunStatus status={r.outcome || r.status} /></Td>
                <Td><Badge>{r.trigger}{r.attempt && r.attempt > 1 ? ` · attempt ${r.attempt}` : ""}</Badge></Td><Td>{r.mode}</Td>
                <Td className="max-w-64 truncate" title={r.start_url}>{r.start_url}</Td><Td className="tabular-nums">{r.counts.pages_crawled ?? "-"}</Td>
                <Td className="text-xs tabular-nums">{Object.keys(cr).length ? `${cr.Passed || 0} passed · ${cr.Failed || 0} failed · ${cr.Blocked || 0} blocked` : "-"}</Td>
                <Td className="tabular-nums">{r.counts.unique_defects ?? "-"} / {r.counts.new_defects ?? "-"}</Td>
                <Td className="text-xs">{fmtDate(r.started_at || r.created_at)}</Td><Td>{duration(r.started_at, r.finished_at)}</Td>
                <Td>{can("run.create") && !["queued", "running"].includes(r.status) && <Button size="sm" onClick={() => rerun(r.id)}>Re-run</Button>}</Td>
              </tr>
            );
          })}
        </Table>
        {d.data && <div className="mt-3 flex items-center justify-between text-xs text-[var(--muted)]"><span>{d.data.total} runs</span>
          <div className="flex gap-2"><Button size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button><Button size="sm" disabled={page * 50 >= d.data.total} onClick={() => setPage(page + 1)}>Next</Button></div></div>}
      </Card>
    </>
  );
}
