import { useMemo, useState } from "react";
import { CategoryBars } from "../components/charts";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Card, ErrorBox, Loading, Notice, PageHeader, Stat, Table, Td } from "../components/ui";
import { shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";

interface Rule { id: string; impact: string | null; nodes: number; help: string; wcag: string[]; kind: string }
interface Row { id: number; page_url: string; browser: string; viewport: string; engine: string; violations: number; passes: number; incomplete: number; inapplicable: number; by_impact: Record<string, number>; rules: Rule[] }
const IMPACT_COLORS: Record<string, string> = { critical: "var(--status-critical)", serious: "var(--status-serious)", moderate: "var(--status-warning)", minor: "var(--status-info)" };

export default function AccessibilityPage() {
  const { runs, runId, setRunId, loading } = useRunSelection();
  const d = useApi<{ items: Row[]; manual_checks: string[]; disclaimer: string }>(runId ? `runs/${runId}/accessibility` : null, [runId]);
  const [sel, setSel] = useState<Row | null>(null);
  const agg = useMemo(() => {
    const impact: Record<string, number> = {};
    const rules = new Map<string, Rule & { pages: number }>();
    for (const r of d.data?.items || []) {
      Object.entries(r.by_impact).forEach(([k, v]) => (impact[k] = (impact[k] || 0) + v));
      r.rules.filter((x) => x.kind === "violation").forEach((x) => {
        const cur = rules.get(x.id);
        rules.set(x.id, cur ? { ...cur, nodes: cur.nodes + x.nodes, pages: cur.pages + 1 } : { ...x, pages: 1 });
      });
    }
    return { impact, rules: [...rules.values()].sort((a, b) => b.nodes - a.nodes) };
  }, [d.data]);
  const items = d.data?.items || [];
  return (
    <RequireProject>
      <PageHeader title="Accessibility" description="Automated axe-core checks mapped to WCAG 2.2 success criteria where axe provides them."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />} />
      {!loading && !runs.length ? <NoRuns /> : d.loading && !d.data ? <Loading /> : d.error ? <ErrorBox error={d.error} /> : (
        <div className="space-y-4">
          <Notice tone="warning">{d.data?.disclaimer}</Notice>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Pages checked" value={items.length} sub={items[0]?.engine} />
            <Stat label="Violation nodes" value={items.reduce((a, b) => a + b.violations, 0)} />
            <Stat label="Rules needing review" value={items.reduce((a, b) => a + b.incomplete, 0)} sub="axe 'incomplete' results" />
            <Stat label="Passed rule checks" value={items.reduce((a, b) => a + b.passes, 0)} />
          </div>
          <div className="grid gap-4 lg:grid-cols-2">
            <Card title="Violation nodes by impact" subtitle="Summed across checked pages">
              <CategoryBars data={["critical", "serious", "moderate", "minor"].map((k) => ({ name: k, value: agg.impact[k] || 0, color: IMPACT_COLORS[k] }))} />
            </Card>
            <Card title="Manual checks still required" subtitle="Automated tools cannot verify these">
              <ul className="list-disc space-y-1 pl-5 text-sm">{d.data?.manual_checks.map((m) => <li key={m}>{m}</li>)}</ul>
            </Card>
          </div>
          <Card title="Violated rules">
            <Table head={["Rule", "Impact", "WCAG", "Pages", "Nodes", "Help"]}>
              {agg.rules.map((r) => <tr key={r.id}><Td className="font-mono text-xs">{r.id}</Td><Td><Badge>{r.impact || "n/a"}</Badge></Td><Td>{r.wcag.join(", ") || "best practice"}</Td>
                <Td>{r.pages}</Td><Td>{r.nodes}</Td><Td className="text-xs">{r.help}</Td></tr>)}
            </Table>
          </Card>
          <Card title="Per page">
            <Table head={["Page", "Browser", "Viewport", "Violation nodes", "Needs review", "Passes", ""]}>
              {items.map((r) => <tr key={r.id}><Td>{shortUrl(r.page_url)}</Td><Td>{r.browser}</Td><Td>{r.viewport}</Td><Td>{r.violations}</Td><Td>{r.incomplete}</Td><Td>{r.passes}</Td>
                <Td><button className="text-xs text-[var(--accent)] underline" onClick={() => setSel(sel?.id === r.id ? null : r)}>{sel?.id === r.id ? "Hide" : "Rules"}</button></Td></tr>)}
            </Table>
            {sel && <Table className="mt-3" head={["Rule", "Kind", "Impact", "Nodes", "WCAG"]}>
              {sel.rules.map((r) => <tr key={r.id + r.kind}><Td className="font-mono text-xs">{r.id}</Td><Td>{r.kind.replace("_", " ")}</Td><Td>{r.impact || "n/a"}</Td><Td>{r.nodes}</Td><Td>{r.wcag.join(", ")}</Td></tr>)}
            </Table>}
          </Card>
        </div>
      )}
    </RequireProject>
  );
}
