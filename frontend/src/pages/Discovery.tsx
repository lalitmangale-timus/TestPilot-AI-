import { useMemo, useState } from "react";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Card, ErrorBox, Input, Loading, Modal, Notice, PageHeader, Stat, Table, Td } from "../components/ui";
import { useApi } from "../lib/hooks";
import { fmtMs, shortUrl } from "../lib/format";

interface PageRow { id: number; url: string; normalized_url: string; final_url?: string; status?: number; title?: string; depth: number; parent_url?: string;
  via: string; state: string; reason?: string; redirect_chain: string[]; meta: Record<string, any>; counts: Record<string, number>; load_ms?: number }
interface PagesResp { pages: PageRow[]; edges: { from: number; to: number }[]; external_links: number; states: Record<string, number>; inventory_totals: Record<string, number>; capped: boolean; cap_reasons: string[] }

function Graph({ pages, edges }: { pages: PageRow[]; edges: { from: number; to: number }[] }) {
  // Layered layout by crawl depth; edges drawn as thin curves. Hover a node for details.
  const crawled = pages.filter((p) => p.state === "crawled" || p.status);
  const byDepth = new Map<number, PageRow[]>();
  crawled.forEach((p) => byDepth.set(p.depth, [...(byDepth.get(p.depth) || []), p]));
  const depths = [...byDepth.keys()].sort((a, b) => a - b);
  const W = 900, colW = W / Math.max(depths.length, 1), rowH = 34;
  const H = Math.max(...depths.map((d) => byDepth.get(d)!.length), 1) * rowH + 30;
  const pos = new Map<number, { x: number; y: number }>();
  depths.forEach((d, i) => byDepth.get(d)!.forEach((p, j) => pos.set(p.id, { x: 20 + i * colW, y: 20 + j * rowH })));
  const [hover, setHover] = useState<PageRow | null>(null);
  return (
    <div>
      <div className="scroll-thin overflow-x-auto">
        <svg viewBox={`0 0 ${W + 160} ${H}`} className="min-w-[700px]" role="img" aria-label={`Page graph with ${crawled.length} pages and ${edges.length} links`}>
          {edges.map((e, i) => {
            const a = pos.get(e.from), b = pos.get(e.to);
            if (!a || !b || e.from === e.to) return null;
            const mx = (a.x + b.x) / 2 + 70;
            return <path key={i} d={`M${a.x + 140},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x},${b.y}`} fill="none" stroke="var(--grid)" strokeWidth={1} />;
          })}
          {crawled.map((p) => {
            const q = pos.get(p.id)!;
            const bad = (p.status || 0) >= 400;
            return (
              <g key={p.id} transform={`translate(${q.x},${q.y - 11})`} onMouseEnter={() => setHover(p)} onMouseLeave={() => setHover(null)} className="cursor-default">
                <rect width={140} height={22} rx={5} fill="var(--surface)" stroke={bad ? "var(--status-critical)" : "var(--border)"} strokeWidth={bad ? 2 : 1} />
                <text x={8} y={15} fontSize={11} fill="var(--text)">{(shortUrl(p.url) || "/").slice(0, 20)}{bad ? ` · ${p.status}` : ""}</text>
              </g>
            );
          })}
          {depths.map((d, i) => <text key={d} x={20 + i * colW} y={H - 4} fontSize={10} fill="var(--muted)">depth {d}</text>)}
        </svg>
      </div>
      <p className="h-5 text-xs text-[var(--muted)]">{hover ? `${hover.url} · HTTP ${hover.status ?? "?"} · ${hover.title || "untitled"} · via ${hover.via}` : "Hover a page for details. Red outline = HTTP error."}</p>
    </div>
  );
}

export default function Discovery() {
  const { runs, runId, setRunId, loading } = useRunSelection();
  const d = useApi<PagesResp>(runId ? `runs/${runId}/pages` : null, [runId]);
  const [q, setQ] = useState("");
  const [sel, setSel] = useState<PageRow | null>(null);
  const els = useApi<{ items: { id: number; kind: string; selector: string; text: string; attrs: Record<string, unknown> }[] }>(sel ? `pages/${sel.id}/elements` : null, [sel?.id]);
  const rows = useMemo(() => (d.data?.pages || []).filter((p) => !q || p.url.toLowerCase().includes(q.toLowerCase()) || (p.title || "").toLowerCase().includes(q.toLowerCase())), [d.data, q]);
  return (
    <RequireProject>
      <PageHeader title="Website discovery" description="Pages, relationships, redirects, sitemap and SPA routes found by the bounded crawler, with element inventory."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} />} />
      {!loading && !runs.length ? <NoRuns /> : d.loading && !d.data ? <Loading /> : d.error ? <ErrorBox error={d.error} /> : d.data && (
        <>
          {d.data.capped && <Notice tone="warning">The crawl was capped ({d.data.cap_reasons.join(", ")}). Coverage is partial; untested pages are listed as “capped”.</Notice>}
          <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-8">
            {Object.entries(d.data.states).map(([k, v]) => <Stat key={k} label={`Pages ${k}`} value={v} />)}
            {["links", "buttons", "forms", "inputs", "tabs", "dialogs"].map((k) => <Stat key={k} label={k} value={d.data!.inventory_totals[k] ?? 0} sub="summed over pages" />)}
          </div>
          <Card title="Page graph" className="mt-4" subtitle={`${d.data.edges.length} internal link relationships · ${d.data.external_links} external links recorded (never crawled)`}>
            <Graph pages={d.data.pages} edges={d.data.edges} />
          </Card>
          <Card title="Pages" className="mt-4" actions={<Input aria-label="Filter pages" placeholder="Filter…" value={q} onChange={(e) => setQ(e.target.value)} className="w-56" />}>
            <Table head={["URL", "HTTP", "Title", "State", "Via", "Depth", "Links", "Forms", "Load"]}>
              {rows.map((p) => (
                <tr key={p.id} className="cursor-pointer hover:bg-[var(--surface-2)]" onClick={() => setSel(p)}>
                  <Td className="max-w-72 truncate" title={p.url}>{shortUrl(p.url)}</Td>
                  <Td><Badge className={(p.status || 0) >= 400 ? "text-red-600" : ""}>{p.status ?? "-"}</Badge></Td>
                  <Td className="max-w-48 truncate">{p.title}</Td>
                  <Td title={p.reason}>{p.state}{p.reason && <div className="max-w-56 truncate text-xs text-[var(--muted)]">{p.reason}</div>}</Td>
                  <Td>{p.via}</Td><Td>{p.depth}</Td><Td>{p.counts?.links ?? "-"}</Td><Td>{p.counts?.forms ?? "-"}</Td><Td>{fmtMs(p.load_ms)}</Td>
                </tr>
              ))}
            </Table>
          </Card>
        </>
      )}
      <Modal open={!!sel} onClose={() => setSel(null)} title={sel?.url || ""} wide>
        {sel && (
          <div className="space-y-3 text-sm">
            <div className="grid gap-2 md:grid-cols-2">
              <div><b>Title:</b> {sel.title || "-"}</div><div><b>Description:</b> {sel.meta?.description || "-"}</div>
              <div><b>Canonical:</b> {sel.meta?.canonical || "-"}</div><div><b>Language:</b> {sel.meta?.lang || "-"}</div>
              <div><b>Redirects:</b> {sel.redirect_chain?.length ? sel.redirect_chain.join(" → ") : "none"}</div><div><b>Parent:</b> {sel.parent_url || "-"}</div>
            </div>
            {els.loading ? <Loading /> : (
              <Table head={["Kind", "Selector", "Text / label", "Attributes"]}>
                {(els.data?.items || []).map((e) => <tr key={e.id}><Td>{e.kind}</Td><Td className="font-mono text-xs">{e.selector}</Td><Td>{e.text}</Td>
                  <Td className="max-w-80 truncate font-mono text-xs" title={JSON.stringify(e.attrs)}>{JSON.stringify(e.attrs)}</Td></tr>)}
              </Table>
            )}
          </div>
        )}
      </Modal>
    </RequireProject>
  );
}
