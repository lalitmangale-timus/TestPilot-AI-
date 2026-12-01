import { BarChart3, Bot, Bug, FileStack, FolderKanban, Layers, PlayCircle, Rocket } from "lucide-react";
import { Link, Navigate } from "react-router-dom";
import { CategoryBars, StackedProportion, TrendLines } from "../components/charts";
import { Button, Card, EmptyState, ErrorBox, Loading, PageHeader, RunStatus, Stat, Table, Td, severityColor, testStatusColor } from "../components/ui";
import { useApp } from "../lib/app-state";
import { fmtDate, fmtMs } from "../lib/format";
import { useApi } from "../lib/hooks";
import { SEVERITIES, TEST_STATUSES, type Run } from "../lib/types";

interface Dash {
  projects: number; assessments: number; runs_by_status: Record<string, number>; pages_discovered_total: number;
  cases_by_source: Record<string, number>; executions_by_status: Record<string, number>; findings_total: number;
  findings_by_severity: Record<string, number>; open_findings_by_severity: Record<string, number>; findings_by_status: Record<string, number>;
  findings_by_category: Record<string, number>; unique_open: number; resolved: number; agent_activity: Record<string, number>;
  coverage: null | { run_id: number; pages_crawled: number; pages_discovered: number; capped: boolean; cases_total: number;
    executions: { browser: string; viewport: string; count: number }[]; audited: { browser: string; viewport: string; screenshots: number }[] };
  trend: { run_id: number; date: string; by_severity: Record<string, number>; unique_defects: number; new_defects: number; median_lcp_ms: number | null; median_fcp_ms: number | null; passed?: number; failed?: number }[];
  recent_runs: Run[];
}

export default function Overview() {
  const { projectId, projects } = useApp();
  const scope = projectId;
  const d = useApi<Dash>(`dashboard${scope ? `?project_id=${scope}` : ""}`, [scope]);
  if (!projects.length) return <Navigate to="/onboarding" replace />;
  if (d.loading && !d.data) return <Loading />;
  if (d.error) return <ErrorBox error={d.error} onRetry={d.reload} />;
  const x = d.data!;
  const execTotal = Object.values(x.executions_by_status).reduce((a, b) => a + b, 0);
  const casesTotal = Object.values(x.cases_by_source).reduce((a, b) => a + b, 0);
  const sevData = SEVERITIES.map((s) => ({ name: s, value: x.open_findings_by_severity[s] || 0, color: severityColor(s) }));
  const trend = x.trend.map((t) => ({ run: `#${t.run_id}`, "Critical+High": (t.by_severity.Critical || 0) + (t.by_severity.High || 0),
    Medium: t.by_severity.Medium || 0, "Low+Info": (t.by_severity.Low || 0) + (t.by_severity.Informational || 0), lcp: t.median_lcp_ms, fcp: t.median_fcp_ms }));
  const cats = Object.entries(x.findings_by_category).sort((a, b) => b[1] - a[1]).slice(0, 8)
    .map(([name, value]) => ({ name: name.replace(/_/g, " "), value, color: "var(--series-1)" }));
  return (
    <>
      <PageHeader title="Overview" description="Measured results for the selected project. Counts show their denominators; unavailable data is labelled, never estimated."
        actions={<Link to="/scan/new"><Button variant="primary" icon={<Rocket className="size-4" />}>Start scan</Button></Link>} />
      {x.recent_runs[0] && (() => { const lr = x.recent_runs[0]; const live = ["queued", "running"].includes(lr.status); return (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-sm">
          <span className="font-medium">Latest scan #{lr.id}</span><RunStatus status={lr.outcome || lr.status} />
          <span className="max-w-[40ch] truncate text-[var(--muted)]">{lr.start_url}</span>
          <span className="text-xs text-[var(--muted)]">{lr.counts.pages_crawled ?? 0} pages checked · {lr.counts.unique_defects ?? "-"} issues</span>
          <Link className="ml-auto" to={live ? `/live?run=${lr.id}` : `/results?run=${lr.id}`}><Button size="sm" icon={live ? <PlayCircle className="size-4" /> : <BarChart3 className="size-4" />}>{live ? "Watch live" : "View results"}</Button></Link>
        </div>); })()}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        <Stat label="Projects" value={x.projects} icon={<FolderKanban className="size-4" />} />
        <Stat label="Scans" value={x.assessments} sub={`${x.runs_by_status.completed || 0} complete · ${x.runs_by_status.partial || 0} partial`} icon={<Layers className="size-4" />} />
        <Stat label="Pages discovered" value={x.pages_discovered_total} sub="across all runs" />
        <Stat label="Test cases" value={casesTotal} sub={`${x.cases_by_source.ai || 0} AI · ${x.cases_by_source.deterministic || 0} rule · ${x.cases_by_source.manual || 0} manual`} icon={<FileStack className="size-4" />} />
        <Stat label="Open defects" value={x.unique_open} sub={`of ${x.findings_total} unique · ${x.resolved} resolved`} icon={<Bug className="size-4" />} />
        <Stat label="Agent runs" value={Object.values(x.agent_activity).reduce((a, b) => a + b, 0)}
          sub={`${x.agent_activity.succeeded || 0} AI · ${(x.agent_activity.fallback || 0) + (x.agent_activity.failed_fallback || 0)} fallback`} icon={<Bot className="size-4" />} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card title="Open defects by severity" subtitle={`${x.unique_open} open of ${x.findings_total} unique defects`}>
          <CategoryBars data={sevData} />
        </Card>
        <Card title="Test executions" subtitle={`${execTotal} executions across all runs`}>
          <StackedProportion data={TEST_STATUSES.map((s) => ({ name: s, value: x.executions_by_status[s] || 0, color: testStatusColor(s) }))} />
          {x.coverage && (
            <div className="mt-4 space-y-1 text-xs">
              <div className="font-medium">Coverage of latest run #{x.coverage.run_id}</div>
              <div>Pages crawled: <b>{x.coverage.pages_crawled}</b> of {x.coverage.pages_discovered} discovered {x.coverage.capped && <span className="text-amber-600">(capped — partial coverage)</span>}</div>
              <div>Browser/viewport audits: {x.coverage.audited.map((a) => `${a.browser} ${a.viewport}`).join(", ") || "none"}</div>
              <div>Functional executions: {x.coverage.executions.map((a) => `${a.browser} ${a.viewport} (${a.count})`).join(", ") || "none"}</div>
            </div>
          )}
        </Card>
        <Card title="Defects by category" subtitle="unique defects, all statuses">
          <CategoryBars data={cats} />
        </Card>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card title="Defect trend" subtitle="Unique defects observed per completed run">
          <TrendLines data={trend} xKey="run" series={[{ key: "Critical+High", label: "Critical + High", color: "var(--series-1)" },
            { key: "Medium", label: "Medium", color: "var(--series-2)" }, { key: "Low+Info", label: "Low + Info", color: "var(--series-3)" }]} />
        </Card>
        <Card title="Performance trend (lab)" subtitle="Median across audited pages; Chromium-only metrics are blank elsewhere">
          <TrendLines data={trend} xKey="run" valueFormat={(v) => fmtMs(v)} series={[{ key: "lcp", label: "Median LCP", color: "var(--series-1)" }, { key: "fcp", label: "Median FCP", color: "var(--series-2)" }]} />
        </Card>
      </div>
      <Card title="Recent runs" className="mt-4" actions={<Link to="/history" className="text-xs text-[var(--accent)] underline">All history</Link>}>
        {x.recent_runs.length ? (
          <Table head={["Run", "Project", "Status", "Stage", "Start URL", "Pages", "Defects", "Started"]}>
            {x.recent_runs.map((r) => (
              <tr key={r.id}>
                <Td><Link className="text-[var(--accent)] underline" to={["queued", "running"].includes(r.status) ? `/live?run=${r.id}` : `/results?run=${r.id}`}>#{r.id}</Link></Td>
                <Td>{r.project_name}</Td><Td><RunStatus status={r.outcome || r.status} /></Td><Td>{r.stage}</Td>
                <Td className="max-w-64 truncate" title={r.start_url}>{r.start_url}</Td>
                <Td className="tabular-nums">{r.counts.pages_crawled ?? "-"}</Td><Td className="tabular-nums">{r.counts.unique_defects ?? "-"}</Td>
                <Td>{fmtDate(r.started_at || r.created_at)}</Td>
              </tr>
            ))}
          </Table>
        ) : <EmptyState title="No runs yet" />}
      </Card>
    </>
  );
}
