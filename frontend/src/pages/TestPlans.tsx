import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Card, EmptyState, ErrorBox, Loading, Notice, PageHeader, SourceBadge, Table, Td } from "../components/ui";
import { useApi } from "../lib/hooks";
import { shortUrl } from "../lib/format";

interface Plan { id: number; title: string; source: string; created_at: string; content: {
  functional_areas: string[]; journeys: { name: string; pages: string[]; priority: string; rationale: string }[];
  scenarios: { title: string; type: string; page_url: string; rationale: string; requirement_basis: string }[];
  coverage_gaps: string[]; skipped_checks: { check: string; page: string; reason: string }[]; rejected_ai_cases: { title: string; reasons: string[] }[];
  agents: Record<string, string> } }

export default function TestPlans() {
  const { runs, runId, setRunId, loading } = useRunSelection();
  const d = useApi<{ plan: Plan | null }>(runId ? `runs/${runId}/plan` : null, [runId]);
  const p = d.data?.plan;
  return (
    <RequireProject>
      <PageHeader title="Test plans" description="Journeys, scenarios and coverage gaps produced by the discovery and planning agents (or their labelled deterministic fallbacks)."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />} />
      {!loading && !runs.length ? <NoRuns /> : d.loading ? <Loading /> : d.error ? <ErrorBox error={d.error} /> : !p ? <EmptyState title="No plan for this run yet" /> : (
        <div className="space-y-4">
          <div className="flex flex-wrap gap-2 text-xs">Plan source: <SourceBadge source={p.source} />
            {Object.entries(p.content.agents || {}).map(([a, s]) => <Badge key={a}>{a}: {s}</Badge>)}</div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="User journeys" subtitle="Prioritised by the discovery agent">
              <ul className="space-y-2 text-sm">{p.content.journeys.map((j, i) => (
                <li key={i} className="rounded-lg border border-[var(--border)] p-2.5"><div className="flex items-center justify-between"><b>{j.name}</b><Badge>{j.priority}</Badge></div>
                  <div className="text-xs text-[var(--muted)]">{j.pages.map(shortUrl).join(" → ")}</div>{j.rationale && <div className="mt-1 text-xs">{j.rationale}</div>}</li>))}
              </ul>
              {p.content.functional_areas.length > 0 && <p className="mt-3 text-xs text-[var(--muted)]">Functional areas: {p.content.functional_areas.join(", ")}</p>}
            </Card>
            <Card title="Coverage gaps and untested areas">
              <ul className="list-disc space-y-1 pl-5 text-sm">{p.content.coverage_gaps.map((g, i) => <li key={i}>{g}</li>)}</ul>
              {!p.content.coverage_gaps.length && <p className="text-sm text-[var(--muted)]">None reported.</p>}
              {p.content.rejected_ai_cases?.length > 0 && (
                <div className="mt-4"><Notice tone="warning">AI-generated cases rejected by schema or safety policy:</Notice>
                  <ul className="mt-2 space-y-1 text-xs">{p.content.rejected_ai_cases.map((r, i) => <li key={i}><b>{r.title}</b>: {r.reasons.join("; ")}</li>)}</ul></div>
              )}
            </Card>
          </div>
          <Card title={`Scenarios (${p.content.scenarios.length})`}>
            <Table head={["Scenario", "Type", "Page", "Requirement basis", "Rationale"]}>
              {p.content.scenarios.map((s, i) => <tr key={i}><Td>{s.title}</Td><Td><Badge>{s.type}</Badge></Td><Td>{shortUrl(s.page_url)}</Td>
                <Td><Badge className={s.requirement_basis === "inferred" ? "text-amber-600" : ""}>{s.requirement_basis}</Badge></Td><Td className="text-xs">{s.rationale}</Td></tr>)}
            </Table>
          </Card>
          <Card title={`Skipped checks (${p.content.skipped_checks.length})`} subtitle="Checks deliberately not performed in the selected mode, with reasons">
            <Table head={["Check", "Page", "Reason"]}>
              {p.content.skipped_checks.map((s, i) => <tr key={i}><Td>{s.check}</Td><Td>{shortUrl(s.page)}</Td><Td className="text-xs">{s.reason}</Td></tr>)}
            </Table>
          </Card>
        </div>
      )}
    </RequireProject>
  );
}
