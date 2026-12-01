// Crawl graph built only from genuine discovery data (crawler events or persisted page records).
// Edges are "first discovered on" relationships; pages with no recorded parent (start page, sitemap,
// custom URLs) are separate roots, never attached to an invented edge. Large crawls are clustered
// per parent ("+N more") so the SVG stays small; a list view is always available.
import { Expand, List, Maximize2, Minus, Network, Plus, Search } from "lucide-react";
import { memo, useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent, type WheelEvent as RWheelEvent } from "react";
import { shortUrl } from "../lib/format";
import { Button, Input, cx } from "./ui";

export interface GraphNode { url: string; parent?: string | null; state: string; title?: string | null; status?: number | null; depth?: number; reason?: string | null }

const MAX_CHILDREN = 10;
const MAX_RENDER = 260;
const COL = 170, ROW = 26;

export const STATE_META: Record<string, { label: string; color: string; shape: "dot" | "ring" | "square" | "diamond" | "dashed" }> = {
  queued: { label: "Queued", color: "var(--accent)", shape: "ring" },
  crawling: { label: "Checking now", color: "var(--accent)", shape: "dot" },
  crawled: { label: "Checked", color: "var(--status-good)", shape: "dot" },
  error_page: { label: "Checked (HTTP error)", color: "var(--status-serious)", shape: "dot" },
  failed: { label: "Failed to load", color: "var(--status-critical)", shape: "square" },
  skipped: { label: "Skipped / excluded", color: "var(--status-info)", shape: "diamond" },
  capped: { label: "Not checked (scope limit)", color: "var(--status-info)", shape: "dashed" },
};
export function nodeKind(n: GraphNode): string {
  if (n.state === "crawled") return (n.status ?? 0) >= 400 ? "error_page" : "crawled";
  if (n.state === "pending" || n.state === "queued") return "queued";
  if (n.state === "excluded" || n.state === "out_of_scope" || n.state === "skipped") return "skipped";
  return STATE_META[n.state] ? n.state : "queued";
}

function Shape({ kind, r = 7, active }: { kind: string; r?: number; active?: boolean }) {
  const m = STATE_META[kind] || STATE_META.queued;
  return (
    <>
      {active && <circle r={r} fill="none" stroke={m.color} strokeWidth={2} className="tp-ring" />}
      {m.shape === "dot" && <circle r={r} fill={m.color} stroke="var(--surface)" strokeWidth={1.5} />}
      {m.shape === "ring" && <circle r={r - 1} fill="var(--surface)" stroke={m.color} strokeWidth={2} />}
      {m.shape === "dashed" && <circle r={r - 1} fill="var(--surface)" stroke={m.color} strokeWidth={1.5} strokeDasharray="2 2" />}
      {m.shape === "square" && <rect x={-r + 1} y={-r + 1} width={2 * r - 2} height={2 * r - 2} rx={2} fill={m.color} />}
      {m.shape === "diamond" && <rect x={-r + 2} y={-r + 2} width={2 * r - 4} height={2 * r - 4} fill={m.color} transform="rotate(45)" />}
    </>
  );
}

export function GraphLegend() {
  return (
    <ul className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-[var(--muted)]" aria-label="Legend">
      {Object.entries(STATE_META).map(([k, m]) => (
        <li key={k} className="flex items-center gap-1"><svg width="14" height="14" viewBox="-7 -7 14 14" aria-hidden><Shape kind={k} r={5} /></svg>{m.label}</li>
      ))}
    </ul>
  );
}

type Placed = { id: string; x: number; y: number; node?: GraphNode; cluster?: { parent: string; hidden: number } };

function layout(nodes: Map<string, GraphNode>, expanded: Set<string>) {
  const children = new Map<string, string[]>();
  const roots: string[] = [];
  for (const n of nodes.values()) {
    if (n.parent && nodes.has(n.parent) && n.parent !== n.url) {
      const arr = children.get(n.parent) || [];
      arr.push(n.url);
      children.set(n.parent, arr);
    } else roots.push(n.url);
  }
  roots.sort((a, b) => (nodes.get(a)!.depth ?? 0) - (nodes.get(b)!.depth ?? 0));
  const placed: Placed[] = [];
  const edges: { from: string; to: string }[] = [];
  let row = 0;
  let budget = MAX_RENDER;
  const visit = (id: string, depth: number): number | null => {
    if (budget <= 0) return null;
    budget--;
    const kids = children.get(id) || [];
    // checked/active pages first so clustering hides queued/limit-skipped ones
    const rank = (u: string) => ({ crawling: 0, crawled: 1, failed: 2 } as Record<string, number>)[nodes.get(u)!.state] ?? 3;
    kids.sort((a, b) => rank(a) - rank(b));
    const shown = expanded.has(id) ? kids : kids.slice(0, MAX_CHILDREN);
    const ys: number[] = [];
    for (const k of shown) {
      const y = visit(k, depth + 1);
      if (y !== null) { ys.push(y); edges.push({ from: id, to: k }); }
    }
    const hidden = kids.length - ys.length;
    if (hidden > 0 && budget > 0) {
      const cid = `cluster:${id}`;
      const y = row++ * ROW;
      placed.push({ id: cid, x: (depth + 1) * COL, y, cluster: { parent: id, hidden } });
      edges.push({ from: id, to: cid });
      ys.push(y);
      budget--;
    }
    const y = ys.length ? (ys[0] + ys[ys.length - 1]) / 2 : row++ * ROW;
    placed.push({ id, x: depth * COL, y, node: nodes.get(id) });
    return y;
  };
  for (const r of roots) { if (visit(r, 0) !== null) row += 1; }
  const pos = new Map(placed.map((p) => [p.id, p]));
  return { placed, edges, pos, rendered: placed.filter((p) => p.node).length, rootCount: roots.length };
}

interface Props {
  nodes: Map<string, GraphNode>; version: number; activeUrl?: string | null; selected?: string | null;
  onSelect: (url: string) => void; emptyText?: string;
}

function CrawlGraphImpl({ nodes, version, activeUrl, selected, onSelect, emptyText }: Props) {
  const [view, setView] = useState<"graph" | "list">("graph");
  const [q, setQ] = useState("");
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [t, setT] = useState({ k: 1, x: 20, y: 20 });
  const svgRef = useRef<SVGSVGElement>(null);
  const drag = useRef<{ x: number; y: number; tx: number; ty: number } | null>(null);
  const userMoved = useRef(false);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const L = useMemo(() => layout(nodes, expanded), [version, expanded]);
  const path = useMemo(() => {
    const s = new Set<string>();
    let cur = activeUrl ? nodes.get(activeUrl) : undefined;
    while (cur && !s.has(cur.url)) { s.add(cur.url); cur = cur.parent ? nodes.get(cur.parent) : undefined; }
    return s;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeUrl, version]);
  const ql = q.trim().toLowerCase();
  const hits = useMemo(() => (ql ? [...nodes.values()].filter((n) => n.url.toLowerCase().includes(ql) || (n.title || "").toLowerCase().includes(ql)) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [ql, version]);
  const hitSet = useMemo(() => new Set(hits.map((h) => h.url)), [hits]);

  const fit = useCallback(() => {
    const el = svgRef.current;
    if (!el || !L.placed.length) return;
    const xs = L.placed.map((p) => p.x), ys = L.placed.map((p) => p.y);
    const w = Math.max(...xs) - Math.min(...xs) + COL + 40, h = Math.max(...ys) - Math.min(...ys) + 60;
    const k = Math.max(0.25, Math.min(1.4, Math.min(el.clientWidth / w, el.clientHeight / h)));
    setT({ k, x: 20 - Math.min(...xs) * k, y: 24 - Math.min(...ys) * k + Math.max(0, (el.clientHeight - h * k) / 2) });
  }, [L]);
  // auto-fit while the graph grows, until the user pans/zooms
  useEffect(() => { if (!userMoved.current) fit(); }, [fit]);

  const center = (url: string) => {
    const p = L.pos.get(url);
    const el = svgRef.current;
    if (!p || !el) return;
    userMoved.current = true;
    setT((o) => ({ ...o, x: el.clientWidth / 2 - p.x * o.k, y: el.clientHeight / 2 - p.y * o.k }));
  };
  const zoom = (f: number, cx0?: number, cy0?: number) => {
    const el = svgRef.current;
    if (!el) return;
    userMoved.current = true;
    const px = cx0 ?? el.clientWidth / 2, py = cy0 ?? el.clientHeight / 2;
    setT((o) => { const k = Math.max(0.2, Math.min(3, o.k * f)); return { k, x: px - (px - o.x) * (k / o.k), y: py - (py - o.y) * (k / o.k) }; });
  };
  const onWheel = (e: RWheelEvent) => {
    const r = svgRef.current!.getBoundingClientRect();
    zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
  };
  const onDown = (e: RPointerEvent) => { if ((e.target as Element).closest("[data-node]")) return; drag.current = { x: e.clientX, y: e.clientY, tx: t.x, ty: t.y }; (e.target as Element).setPointerCapture?.(e.pointerId); };
  const onMove = (e: RPointerEvent) => { const d = drag.current; if (!d) return; userMoved.current = true; setT((o) => ({ ...o, x: d.tx + e.clientX - d.x, y: d.ty + e.clientY - d.y })); };
  const onUp = () => { drag.current = null; };

  const showLabels = L.rendered <= 90 || t.k >= 1;
  if (!nodes.size) {
    return <div className="grid h-full min-h-60 place-items-center text-center text-sm text-[var(--muted)]"><div><Network className="mx-auto mb-2 size-6" aria-hidden />{emptyText || "Pages appear here as they are discovered."}</div></div>;
  }
  const hidden = nodes.size - L.rendered;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-2 pb-2">
        <div className="relative w-48">
          <Search className="pointer-events-none absolute top-2.5 left-2 size-3.5 text-[var(--muted)]" aria-hidden />
          <Input aria-label="Search pages" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search pages"
            onKeyDown={(e) => { if (e.key === "Enter" && hits[0]) { onSelect(hits[0].url); center(hits[0].url); } }} className="h-8 pl-7 text-xs" />
        </div>
        {ql && <span className="text-xs text-[var(--muted)]" aria-live="polite">{hits.length} match(es)</span>}
        <div className="ml-auto flex items-center gap-1">
          {view === "graph" && <>
            <Button size="sm" variant="ghost" aria-label="Zoom in" onClick={() => zoom(1.25)}><Plus className="size-4" /></Button>
            <Button size="sm" variant="ghost" aria-label="Zoom out" onClick={() => zoom(0.8)}><Minus className="size-4" /></Button>
            <Button size="sm" variant="ghost" aria-label="Fit to view" title="Fit to view" onClick={() => { userMoved.current = false; fit(); }}><Maximize2 className="size-4" /></Button>
          </>}
          <Button size="sm" variant={view === "list" ? "secondary" : "ghost"} onClick={() => setView((v) => (v === "graph" ? "list" : "graph"))}
            icon={view === "graph" ? <List className="size-4" /> : <Network className="size-4" />}>{view === "graph" ? "List" : "Graph"}</Button>
        </div>
      </div>
      {view === "graph" ? (
        <div className="relative min-h-0 flex-1 overflow-hidden rounded-lg border border-[var(--border)] bg-[var(--bg)]">
          <svg ref={svgRef} className="h-full w-full touch-none select-none" role="group" aria-label={`Crawl map with ${nodes.size} pages. Use the list view for a text alternative.`}
            onWheel={onWheel} onPointerDown={onDown} onPointerMove={onMove} onPointerUp={onUp} onPointerLeave={onUp}>
            <g transform={`translate(${t.x},${t.y}) scale(${t.k})`}>
              {L.edges.map((e) => {
                const a = L.pos.get(e.from), b = L.pos.get(e.to);
                if (!a || !b) return null;
                const onPath = path.has(e.from) && path.has(e.to);
                const mx = (a.x + b.x) / 2;
                return <path key={`${e.from}>${e.to}`} d={`M${a.x},${a.y} C${mx},${a.y} ${mx},${b.y} ${b.x},${b.y}`} fill="none"
                  stroke={onPath ? "var(--accent)" : "var(--border)"} strokeWidth={onPath ? 2 : 1} className="tp-fade" />;
              })}
              {L.placed.map((p) => p.cluster ? (
                <g key={p.id} data-node transform={`translate(${p.x},${p.y})`} className="cursor-pointer" role="button" tabIndex={0}
                  aria-label={`Show ${p.cluster.hidden} more pages`} onClick={() => setExpanded((s) => new Set(s).add(p.cluster!.parent))}
                  onKeyDown={(e) => e.key === "Enter" && setExpanded((s) => new Set(s).add(p.cluster!.parent))}>
                  <g className="tp-node"><rect x={-8} y={-9} width={62} height={18} rx={9} fill="var(--surface-2)" stroke="var(--border)" />
                  <text x={23} y={4} textAnchor="middle" fontSize={11} fill="var(--muted)">+{p.cluster.hidden} more</text></g>
                </g>
              ) : (() => {
                const n = p.node!;
                const kind = nodeKind(n);
                const isActive = n.url === activeUrl && n.state === "crawling";
                return (
                  <g key={p.id} data-node transform={`translate(${p.x},${p.y})`} className="cursor-pointer" role="button" tabIndex={0}
                    aria-label={`${shortUrl(n.url)}: ${STATE_META[kind].label}`} onClick={() => onSelect(n.url)} onKeyDown={(e) => e.key === "Enter" && onSelect(n.url)}>
                    <title>{`${n.url}\n${STATE_META[kind].label}${n.status ? ` · HTTP ${n.status}` : ""}`}</title>
                    {(selected === n.url || hitSet.has(n.url)) && <circle r={11} fill="none" stroke={selected === n.url ? "var(--text)" : "var(--status-warning)"} strokeWidth={2} />}
                    <g className="tp-node"><Shape kind={kind} active={isActive} /></g>
                    {(showLabels || isActive || selected === n.url || hitSet.has(n.url) || !n.parent) &&
                      <text x={11} y={4} fontSize={11} fill={path.has(n.url) ? "var(--text)" : "var(--muted)"} fontWeight={path.has(n.url) ? 600 : 400}>
                        {(() => { const s = shortUrl(n.url); return s.length > 24 ? s.slice(0, 23) + "…" : s; })()}</text>}
                  </g>
                );
              })())}
            </g>
          </svg>
          {hidden > 0 && <p className="absolute bottom-2 left-2 rounded bg-[var(--surface)] px-2 py-1 text-[11px] text-[var(--muted)] shadow-sm">
            Showing {L.rendered} of {nodes.size} pages. Click “+N more” to expand, or use the list.</p>}
          {L.rootCount > 1 && <p className="absolute right-2 bottom-2 rounded bg-[var(--surface)] px-2 py-1 text-[11px] text-[var(--muted)] shadow-sm" title="Pages from sitemap.xml or the custom URL list have no discovery link">
            <Expand className="mr-1 inline size-3" aria-hidden />{L.rootCount} starting points</p>}
        </div>
      ) : <PageList nodes={nodes} version={version} q={ql} onSelect={onSelect} selected={selected} />}
    </div>
  );
}

function PageList({ nodes, version, q, onSelect, selected }: { nodes: Map<string, GraphNode>; version: number; q: string; onSelect: (u: string) => void; selected?: string | null }) {
  const [limit, setLimit] = useState(100);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const rows = useMemo(() => [...nodes.values()].filter((n) => !q || n.url.toLowerCase().includes(q) || (n.title || "").toLowerCase().includes(q))
    .sort((a, b) => (a.depth ?? 0) - (b.depth ?? 0) || a.url.localeCompare(b.url)), [version, q]);
  return (
    <div className="scroll-thin min-h-0 flex-1 overflow-y-auto rounded-lg border border-[var(--border)]">
      <table className="w-full text-left text-xs">
        <thead className="sticky top-0 bg-[var(--surface)] text-[var(--muted)]"><tr><th className="px-2 py-1.5 font-medium">Page</th><th className="px-2 py-1.5 font-medium">State</th><th className="px-2 py-1.5 font-medium">Depth</th></tr></thead>
        <tbody className="divide-y divide-[var(--border)]">
          {rows.slice(0, limit).map((n) => {
            const kind = nodeKind(n);
            return (
              <tr key={n.url} className={cx("cursor-pointer hover:bg-[var(--surface-2)]", selected === n.url && "bg-[var(--accent-soft)]")} onClick={() => onSelect(n.url)}>
                <td className="max-w-72 truncate px-2 py-1" title={n.url}><button className="text-left hover:underline">{shortUrl(n.url)}</button>{n.title && <span className="ml-1 text-[var(--muted)]">{n.title}</span>}</td>
                <td className="px-2 py-1 whitespace-nowrap"><span className="inline-flex items-center gap-1"><svg width="12" height="12" viewBox="-6 -6 12 12" aria-hidden><Shape kind={kind} r={5} /></svg>{STATE_META[kind].label}</span></td>
                <td className="px-2 py-1 tabular-nums">{n.depth ?? "-"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {rows.length > limit && <div className="p-2 text-center"><Button size="sm" onClick={() => setLimit((l) => l + 200)}>Show more ({rows.length - limit} left)</Button></div>}
      {!rows.length && <p className="p-3 text-xs text-[var(--muted)]">No pages match.</p>}
    </div>
  );
}

export const CrawlGraph = memo(CrawlGraphImpl);
