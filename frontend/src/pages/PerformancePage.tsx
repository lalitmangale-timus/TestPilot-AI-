import { CategoryBars } from "../components/charts";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Card, ErrorBox, Loading, Notice, PageHeader, Table, Td } from "../components/ui";
import { fmtBytes, fmtMs, shortUrl } from "../lib/format";
import { useApi } from "../lib/hooks";

interface Row { id: number; page_url: string; browser: string; viewport: string; source: string; profile: Record<string, unknown>;
  metrics: Record<string, any>; unavailable: string[] }
const GOOD: Record<string, [number, number]> = { lcp_ms: [2500, 4000], cls: [0.1, 0.25], tbt_ms: [200, 600], fcp_ms: [1800, 3000] };
const grade = (k: string, v: number | null | undefined) => {
  if (v === null || v === undefined || !GOOD[k]) return null;
  return v <= GOOD[k][0] ? "good" : v <= GOOD[k][1] ? "needs improvement" : "poor";
};
const gradeColor = (g: string | null) => (g === "good" ? "var(--status-good)" : g === "poor" ? "var(--status-critical)" : g ? "var(--status-warning)" : "var(--status-info)");

function Metric({ k, v }: { k: string; v: number | null | undefined }) {
  const g = grade(k, v);
  const text = v === null || v === undefined ? "n/a" : k === "cls" ? v.toFixed(3) : fmtMs(v);
  return <span className="inline-flex items-center gap-1 tabular-nums">{g && <span className="inline-block size-2 rounded-full" style={{ background: gradeColor(g) }} aria-hidden />}{text}{g && <span className="sr-only">({g})</span>}</span>;
}

export default function PerformancePage() {
  const { runs, runId, setRunId, loading } = useRunSelection();
  const d = useApi<{ items: Row[]; disclaimer: string }>(runId ? `runs/${runId}/performance` : null, [runId]);
  const items = d.data?.items || [];
  const lcpBars = items.filter((r) => r.metrics.lcp_ms != null && r.source === "playwright-lab")
    .map((r) => ({ name: `${shortUrl(r.page_url)} (${r.browser})`, value: r.metrics.lcp_ms, color: gradeColor(grade("lcp_ms", r.metrics.lcp_ms)) }));
  return (
    <RequireProject>
      <PageHeader title="Performance" description="Lab measurements per page. Dots show the Core Web Vitals band (good / needs improvement / poor)."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />} />
      {!loading && !runs.length ? <NoRuns /> : d.loading && !d.data ? <Loading /> : d.error ? <ErrorBox error={d.error} /> : (
        <div className="space-y-4">
          <Notice>{d.data?.disclaimer} Speed Index is only available from Lighthouse runs; LCP, CLS and TBT are Chromium-only in the Playwright lab source.</Notice>
          <Card title="Largest Contentful Paint by page (lab)" subtitle={`${lcpBars.length} of ${items.length} measurements had LCP available`}>
            <CategoryBars data={lcpBars} unit=" ms" height={Math.max(160, lcpBars.length * 28)} />
          </Card>
          <Card title="Measurements">
            <Table head={["Page", "Source", "Browser / viewport", "LCP", "CLS", "FCP", "TBT", "TTFB", "Load", "Requests", "Transfer", "Profile", "Unavailable"]}>
              {items.map((r) => (
                <tr key={r.id}>
                  <Td>{shortUrl(r.page_url)}</Td><Td><Badge>{r.source}</Badge></Td><Td>{r.browser} · {r.viewport}</Td>
                  {["lcp_ms", "cls", "fcp_ms", "tbt_ms", "ttfb_ms", "load_ms"].map((k) => <Td key={k}><Metric k={k} v={r.metrics[k]} /></Td>)}
                  <Td className="tabular-nums">{r.metrics.request_count ?? "n/a"}</Td><Td className="tabular-nums">{fmtBytes(r.metrics.transfer_bytes)}</Td>
                  <Td className="text-xs">{Object.entries(r.profile || {}).filter(([k]) => k !== "engine").map(([k, v]) => `${k}: ${v}`).join(", ")}</Td>
                  <Td className="text-xs text-[var(--muted)]">{r.unavailable.join(", ")}</Td>
                </tr>
              ))}
            </Table>
          </Card>
          {items.some((r) => r.metrics.slow_requests?.length) && (
            <Card title="Slow requests (> 1 s)">
              <Table head={["Page", "Resource", "Type", "Duration"]}>
                {items.flatMap((r) => (r.metrics.slow_requests || []).map((s: { url: string; type: string; duration_ms: number }, i: number) =>
                  <tr key={`${r.id}-${i}`}><Td>{shortUrl(r.page_url)}</Td><Td className="max-w-96 truncate">{s.url}</Td><Td>{s.type}</Td><Td>{fmtMs(s.duration_ms)}</Td></tr>))}
              </Table>
            </Card>
          )}
        </div>
      )}
    </RequireProject>
  );
}
