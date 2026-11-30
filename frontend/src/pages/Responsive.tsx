import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Card, ErrorBox, Loading, Notice, PageHeader, Select, SeverityBadge, SourceBadge, Table, Td } from "../components/ui";
import { evidenceUrl } from "../lib/api";
import { shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";
import { useApp } from "../lib/app-state";
import type { Evidence, Finding, Paged } from "../lib/types";

export default function Responsive() {
  const { projectId } = useApp();
  const { runs, runId, setRunId, loading } = useRunSelection();
  const ev = useApi<{ items: Evidence[] }>(runId ? `runs/${runId}/evidence` : null, [runId]);
  const findings = useApi<Paged<Finding>>(runId && projectId ? `projects/${projectId}/findings?run_id=${runId}&category=layout,broken_image,ai_suspected_visual&page_size=200` : null, [runId, projectId]);
  const [page, setPage] = useState("");
  const [browser, setBrowser] = useState("");
  const shots = (ev.data?.items || []).filter((e) => (e.kind === "screenshot" || e.kind === "annotated") && !e.meta?.case && e.page_url);
  const pages = useMemo(() => [...new Set(shots.map((s) => s.page_url!))], [shots]);
  const browsers = useMemo(() => [...new Set(shots.map((s) => s.browser!))], [shots]);
  const activePage = page || pages[0] || "";
  const activeBrowser = browser || browsers[0] || "";
  const row = shots.filter((s) => s.page_url === activePage && s.browser === activeBrowser);
  const widthOf = (v: string) => Number(row.find((s) => s.viewport === v)?.meta?.size?.[0] || 0);
  const viewports = [...new Set(row.map((s) => s.viewport!))].sort((a, b) => widthOf(b) - widthOf(a));
  return (
    <RequireProject>
      <PageHeader title="Responsive testing" description="Side-by-side captures per viewport with DOM/CSS geometry findings. Annotated images mark detected issues."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />} />
      {!loading && !runs.length ? <NoRuns /> : ev.loading && !ev.data ? <Loading /> : ev.error ? <ErrorBox error={ev.error} /> : (
        <div className="space-y-4">
          <Card title="Side-by-side comparison" actions={<>
            <Select aria-label="Page" value={activePage} onChange={(e) => setPage(e.target.value)} className="w-64">{pages.map((p) => <option key={p} value={p}>{shortUrl(p)}</option>)}</Select>
            <Select aria-label="Browser" value={activeBrowser} onChange={(e) => setBrowser(e.target.value)} className="w-32">{browsers.map((b) => <option key={b}>{b}</option>)}</Select>
          </>}>
            {!viewports.length ? <p className="text-sm text-[var(--muted)]">No responsive captures in this run (responsive/visual categories may be off).</p> : (
              <div className="scroll-thin flex gap-3 overflow-x-auto pb-2">
                {viewports.map((v) => {
                  const shot = row.find((s) => s.viewport === v && s.kind === "screenshot");
                  const ann = row.find((s) => s.viewport === v && s.kind === "annotated");
                  return (
                    <figure key={v} className="w-72 shrink-0">
                      <figcaption className="mb-1 flex items-center justify-between text-xs"><b>{v}</b>{ann && <Badge className="text-amber-600">{ann.meta?.issues} issue box(es)</Badge>}</figcaption>
                      {shot && <a href={evidenceUrl(ann?.id || shot.id)} target="_blank" rel="noreferrer"><img src={evidenceUrl(ann?.id || shot.id)} alt={`${shortUrl(activePage)} at ${v}`} className="max-h-[520px] w-full rounded border border-[var(--border)] object-cover object-top" /></a>}
                      {ann && shot && <a className="text-xs text-[var(--accent)] underline" href={evidenceUrl(shot.id)} target="_blank" rel="noreferrer">Original screenshot</a>}
                    </figure>
                  );
                })}
              </div>
            )}
          </Card>
          <Card title="Layout findings in this run" subtitle="Deterministic geometry checks are separated from AI-suspected issues (source column).">
            <Notice>Intended overlays (sticky headers, cookie banners, fixed elements) are excluded from overlap checks. Overlap and blank-region findings are heuristic and carry lower confidence.</Notice>
            <Table className="mt-3" head={["Defect", "Severity", "Type", "Source", "Confidence", "Occurrences"]}>
              {(findings.data?.items || []).map((f) => <tr key={f.id}><Td><Link className="text-[var(--accent)] underline" to={`/defects?finding=${f.id}`}>{f.key}</Link> {f.title}</Td>
                <Td><SeverityBadge severity={f.severity} /></Td><Td>{f.subtype || f.category}</Td><Td><SourceBadge source={f.source} /></Td><Td>{Math.round(f.confidence * 100)}%</Td><Td>{f.occurrence_count}</Td></tr>)}
            </Table>
          </Card>
        </div>
      )}
    </RequireProject>
  );
}
