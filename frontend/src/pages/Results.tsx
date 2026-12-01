import { AlertTriangle, Bug, CheckCircle2, FileDown, Gauge, Globe, Layers, PlayCircle, SlidersHorizontal, XCircle } from "lucide-react";
import { lazy, Suspense, useMemo, useState, type ReactNode } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from "recharts";
import { CategoryBars, StackedProportion } from "../components/charts";
import { NoRuns, RequireProject, RunPicker, useRunSelection } from "../components/pickers";
import { Badge, Button, Card, EmbeddedCtx, Hint, KeyValue, Loading, Notice, PageHeader, RunStatus, SeverityBadge, Table, Tabs, Td, cx, severityColor, testStatusColor } from "../components/ui";
import { evidenceUrl } from "../lib/api";
import { duration, fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";
import { SEVERITIES, type Run } from "../lib/types";
import { Stepper, stageStates } from "./LiveExecution";

const Functional = lazy(() => import("./Functional"));
const Responsive = lazy(() => import("./Responsive"));
const Visual = lazy(() => import("./Visual"));
const AccessibilityPage = lazy(() => import("./AccessibilityPage"));
const PerformancePage = lazy(() => import("./PerformancePage"));

interface Insights {
  matrix: { page: string; category: string; count: number }[];
  gallery: { finding_id: number; key: string; title: string; severity: string; category: string; source: string; page: string; browser: string; viewport: string; evidence_id: string }[];
  by_source_severity: Record<string, Record<string, number>>;
  devices: { browser: string; viewport: string; screenshots: number; executions: Record<string, number> }[];
  failure_kinds: Record<string, number>;
  milestones: { seq: number; type: string; stage: string; message: string; at: string }[];
  findings_total: number;
}
type Tab = "overview" | "functional" | "devices" | "visual" | "a11y" | "perf" | "tech";
const pct = (a: number, b: number) => (b ? Math.round((a / b) * 100) : 0);
const ACTIVE = ["queued", "running"];

function Headline({ icon, label, value, denom, hint }: { icon: ReactNode; label: string; value: ReactNode; denom: ReactNode; hint?: string }) {
  return (
    <div className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-4">
      <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--muted)]">{icon}{label}{hint && <Hint text={hint} />}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums">{value}</div>
      <div className="mt-0.5 text-xs text-[var(--muted)]">{denom}</div>
    </div>
  );
}

export default function Results() {
  const nav = useNavigate();
  const { runs, runId, setRunId, loading } = useRunSelection();
  const run = useApi<Run>(runId ? `runs/${runId}` : null, [runId]);
  const ins = useApi<Insights>(runId ? `runs/${runId}/insights` : null, [runId]);
  const [tab, setTab] = useState<Tab>("overview");
  const r = run.data;
  const active = r ? ACTIVE.includes(r.status) : false;
  return (
    <RequireProject>
      <PageHeader title="Results" description="What this scan checked, what it found, and what it did not get to."
        actions={runs.length > 0 && <RunPicker runs={runs} runId={runId} onChange={setRunId} label="Scan" />} />
      {!loading && !runs.length ? <NoRuns /> : !r ? <Loading /> : active ? (
        <Notice>This scan is still running. <Link className="underline" to={`/live?run=${r.id}`}>Watch it live</Link>; results appear here when it finishes.</Notice>
      ) : (
        <>
          <OutcomeBanner r={r} />
          <div className="my-4 flex flex-wrap gap-2">
            <Link to={`/issues?run=${r.id}`}><Button variant="primary" icon={<Bug className="size-4" />}>Review issues</Button></Link>
            <Link to={`/reports?run=${r.id}`}><Button icon={<FileDown className="size-4" />}>Export report</Button></Link>
            {["partial", "paused", "interrupted"].includes(r.outcome || r.status) && (r.counts as any).checkpoint &&
              <Link to={`/live?run=${r.id}`}><Button icon={<PlayCircle className="size-4" />}>Resume scan</Button></Link>}
            <Link to={`/scan/new?from=${r.id}`}><Button icon={<SlidersHorizontal className="size-4" />}>Rerun with adjusted scope</Button></Link>
            <Link to={`/live?run=${r.id}`}><Button variant="ghost" icon={<PlayCircle className="size-4" />}>Replay activity</Button></Link>
          </div>
          <Tabs value={tab} onChange={setTab} items={[
            { id: "overview", label: "Overview" }, { id: "functional", label: "Function Checks" }, { id: "devices", label: "Device Testing" },
            { id: "visual", label: "Visual Review" }, { id: "a11y", label: "Accessibility" }, { id: "perf", label: "Performance" }, { id: "tech", label: "Technical details" }]} />
          {tab === "overview" && (ins.data ? <Overview r={r} x={ins.data} go={(p) => nav(p)} /> : <Loading />)}
          {tab === "tech" && <Technical r={r} x={ins.data} />}
          <EmbeddedCtx.Provider value={true}>
            <Suspense fallback={<Loading />}>
              {tab === "functional" && <Functional />}
              {tab === "devices" && <Responsive />}
              {tab === "visual" && <Visual />}
              {tab === "a11y" && <AccessibilityPage />}
              {tab === "perf" && <PerformancePage />}
            </Suspense>
          </EmbeddedCtx.Provider>
        </>
      )}
    </RequireProject>
  );
}

function OutcomeBanner({ r }: { r: Run }) {
  const o = r.outcome || r.status;
  const sc = r.scope;
  const tone = o === "completed" ? "border-emerald-300 bg-emerald-50 dark:border-emerald-900 dark:bg-emerald-950/30"
    : o === "failed" ? "border-red-300 bg-red-50 dark:border-red-900 dark:bg-red-950/30" : "border-amber-300 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/30";
  const Icon = o === "completed" ? CheckCircle2 : o === "failed" ? XCircle : AlertTriangle;
  const title = { paused: "Scan paused: resume to continue from the checkpoint", completed: "Scan complete", partial: "Partial scan: not every selected check finished", cancelled: "Scan cancelled", failed: "Scan failed", interrupted: "Scan interrupted" }[o] || o;
  const skipped = stageStates(r, r.status, r.stage, r.counts).filter((s) => ["skipped", "partial", "failed", "cancelled"].includes(s.status));
  return (
    <section className={cx("rounded-xl border p-4", tone)} aria-label="Scan outcome">
      <div className="flex flex-wrap items-start gap-3">
        <Icon className="mt-0.5 size-5 shrink-0" aria-hidden />
        <div className="min-w-0 flex-1 space-y-1.5 text-sm">
          <div className="flex flex-wrap items-center gap-2"><b>{title}</b><RunStatus status={o} /><span className="text-xs text-[var(--muted)]">#{r.id} · {fmtDate(r.started_at || r.created_at)} · took {duration(r.started_at, r.finished_at)}</span></div>
          <p className="break-all text-xs">{r.start_url} · {r.mode === "read_only" ? "read-only" : r.mode}</p>
          {sc && <p className="text-xs">Scope: <b>{sc.crawled}</b> page(s) checked of {sc.discovered} found{sc.max_pages ? ` (limit ${sc.max_pages} pages, depth ${sc.max_depth})` : ""}
            {sc.limit_skipped ? `; ${sc.limit_skipped} left unchecked by the scope limit` : ""}{sc.failed ? `; ${sc.failed} failed to load` : ""}{sc.excluded ? `; ${sc.excluded} skipped or excluded` : ""}.</p>}
          {(r.outcome_reasons || []).map((x) => <p key={x.stage + x.message} className="text-xs"><b className="capitalize">{x.stage}:</b> {x.message}</p>)}
          {skipped.length > 0 && <p className="text-xs">Stages not fully run: {skipped.map((s) => `${s.label} (${s.status}${s.reason ? `: ${s.reason}` : ""})`).join(", ")}.</p>}
          {r.error && <p className="text-xs">{r.error}</p>}
        </div>
      </div>
      <div className="mt-3"><Stepper steps={stageStates(r, r.status, r.stage, r.counts)} /></div>
    </section>
  );
}

function Overview({ r, x, go }: { r: Run; x: Insights; go: (path: string) => void }) {
  const e = r.executions!;
  const sc = r.scope!;
  const c = r.counts;
  const verified = x.by_source_severity.deterministic || {};
  const suspected = x.by_source_severity.ai_suspected || {};
  const verifiedTotal = Object.values(verified).reduce((a, b) => a + b, 0);
  const suspectedTotal = Object.values(suspected).reduce((a, b) => a + b, 0);
  const kinds = { ...e.failure_kinds, ...x.failure_kinds };
  const siteFails = kinds.defect ?? (e.failed - (kinds.automation || 0) - (kinds.infrastructure || 0));
  const passRateDenom = e.passed + siteFails;
  const sevData = SEVERITIES.map((s) => ({ name: s, value: verified[s] || 0, color: severityColor(s) })).filter((d) => d.value);
  const outcomes = [
    { name: "Passed", value: e.passed, color: testStatusColor("Passed") },
    { name: "Failed: site issue", value: Math.max(0, siteFails), color: testStatusColor("Failed") },
    { name: "Failed: automation", value: kinds.automation || 0, color: "var(--accent)" },
    { name: "Failed: browser/network", value: kinds.infrastructure || 0, color: "var(--series-3)" },
    { name: "Blocked", value: e.blocked, color: testStatusColor("Blocked") },
    { name: "Needs manual check", value: e.manual, color: testStatusColor("Requires manual verification") },
    { name: "Skipped", value: e.skipped, color: "var(--status-info)" },
    { name: "Not executed", value: e.not_executed, color: "var(--grid)" },
    { name: "Pending (resumable)", value: (e as any).pending || 0, color: "var(--status-info)" },
    { name: "Cancelled", value: (e as any).cancelled || 0, color: "var(--muted)" },
  ];
  const devices = x.devices.map((d) => ({ name: `${d.browser} ${d.viewport}`.trim(), value: d.screenshots + Object.values(d.executions).reduce((a, b) => a + b, 0), color: "var(--series-1)" }));
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Headline icon={<Layers className="size-3.5" />} label="Coverage" value={`${pct(sc.crawled, sc.discovered)}%`}
          denom={`${sc.crawled} of ${sc.discovered} found pages checked`} hint="Pages checked divided by pages found. A scope limit keeps this below 100% deliberately." />
        <Headline icon={<Globe className="size-3.5" />} label="Pages checked" value={sc.crawled} denom={sc.max_pages ? `scope limit ${sc.max_pages}` : "no limit recorded"} />
        <Headline icon={<Bug className="size-3.5" />} label="Rule-verified issues" value={verifiedTotal}
          denom={`${suspectedTotal} AI-suspected · ${c.automation_errors ?? kinds.automation ?? 0} automation errors (not counted)`}
          hint="Unique issues found by deterministic checks, deduplicated across pages and devices. AI-suspected findings need human confirmation." />
        <Headline icon={<Gauge className="size-3.5" />} label="Pass rate" value={passRateDenom ? `${pct(e.passed, passRateDenom)}%` : "n/a"}
          denom={passRateDenom ? `${e.passed} passed of ${passRateDenom} conclusive tests · ${e.planned ?? "?"} planned` : "no conclusive test results"}
          hint="Passed ÷ (passed + failed on a website check). Automation errors, blocked and not-executed tests are excluded and shown separately." />
      </div>
      {!e.reconciled && e.unaccounted !== null && (
        <Notice tone="warning">{e.unaccounted} planned test execution(s) have no recorded result (scan recorded before full tracking).</Notice>
      )}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Issues by severity" subtitle={`${verifiedTotal} rule-verified unique issues`}>
          {sevData.length ? <SeverityDonut data={sevData} onPick={(s) => go(`/issues?run=${r.id}&severity=${s}&source=deterministic`)} /> : <Empty text="No rule-verified issues in this scan." />}
          {suspectedTotal > 0 && <p className="mt-2 text-xs text-[var(--muted)]">Plus {suspectedTotal} AI-suspected issue(s): <Link className="text-[var(--accent)] underline" to={`/issues?run=${r.id}&source=ai_suspected`}>review</Link></p>}
        </Card>
        <Card title="Test outcomes" subtitle={`All ${e.planned ?? e.terminal} planned test runs, including those never started`}>
          {e.terminal || (e as any).pending ? <StackedProportion data={outcomes} /> : <Empty text="No functional tests were planned in this scan." />}
          {(e.terminal > 0 || (e as any).pending > 0) && <p className="mt-3 text-xs text-[var(--muted)]">{e.pass_fail} pass/fail outcomes · {e.not_executed} not executed{e.started != null ? ` · ${e.started} started` : ""}.
            {" "}<Link className="text-[var(--accent)] underline" to={`/functional?run=${r.id}`}>See every test</Link></p>}
        </Card>
        <Card title="Pipeline completion" subtitle="Each stage against its own denominator">
          <Completion rows={[
            { label: "Pages checked", done: sc.crawled, total: sc.max_pages ?? sc.discovered, note: `of ${sc.max_pages ? "page limit" : "found"}` },
            { label: "Test runs finished", done: e.terminal - e.not_executed, total: e.planned, note: "of planned" },
            { label: "Page audits", done: Number(c.audits_done ?? 0), total: (c.audits_total as number) ?? null, note: "page × browser × device" },
          ]} />
        </Card>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Browser and device coverage" subtitle="Screenshots and test runs recorded per browser/device">
          <CategoryBars data={devices} height={Math.max(120, devices.length * 34)} denominator="screenshots + test runs" />
        </Card>
        <Card title="Milestones" subtitle="Recorded stage start times">
          {x.milestones.length ? (
            <ol className="relative ml-2 space-y-2 border-l border-[var(--border)] pl-4 text-xs">
              {x.milestones.map((m, i) => {
                const next = x.milestones[i + 1];
                return (
                  <li key={m.seq} className="relative">
                    <span className={cx("absolute top-1 -left-[21px] size-2.5 rounded-full", m.type === "error" ? "bg-[var(--status-critical)]" : m.type === "done" ? "bg-[var(--status-good)]" : "bg-[var(--accent)]")} aria-hidden />
                    <time className="text-[var(--muted)]">{new Date(m.at).toLocaleTimeString()}</time> <span>{m.message}</span>
                    {next && <span className="text-[var(--muted)]"> · {duration(m.at, next.at)}</span>}
                  </li>
                );
              })}
            </ol>
          ) : <Empty text="No milestones recorded." />}
        </Card>
      </div>
      <Card title="Issues by page and category" subtitle="Unique issues seen on each page. Select a cell to filter Issues.">
        <Heatmap rows={x.matrix} onPick={(cat) => go(`/issues?run=${r.id}&category=${cat}`)} />
      </Card>
      <Card title="Issue gallery" subtitle="Highest-severity issues with captured evidence">
        {x.gallery.length ? (
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-4">
            {x.gallery.map((g) => (
              <Link key={g.finding_id} to={`/issues?finding=${g.finding_id}`} className="group overflow-hidden rounded-lg border border-[var(--border)] hover:border-[var(--accent)]">
                <img src={evidenceUrl(g.evidence_id)} loading="lazy" alt={`Evidence for ${g.title}`} className="aspect-video w-full object-cover object-top transition-opacity group-hover:opacity-90" />
                <div className="space-y-1 p-2 text-xs">
                  <div className="flex flex-wrap items-center gap-1"><SeverityBadge severity={g.severity} />{g.source === "ai_suspected" && <Badge className="text-[var(--accent)]">AI-suspected</Badge>}</div>
                  <p className="line-clamp-2 font-medium">{g.title}</p>
                  <p className="truncate text-[var(--muted)]">{g.page} · {g.viewport}</p>
                </div>
              </Link>
            ))}
          </div>
        ) : <Empty text="No issues with screenshot evidence in this scan." />}
      </Card>
    </div>
  );
}

function Empty({ text }: { text: string }) { return <p className="py-6 text-center text-xs text-[var(--muted)]">{text}</p>; }

function SeverityDonut({ data, onPick }: { data: { name: string; value: number; color: string }[]; onPick: (s: string) => void }) {
  const [table, setTable] = useState(false);
  const total = data.reduce((a, b) => a + b.value, 0);
  return (
    <div>
      <div className="mb-1 flex justify-end"><button className="text-xs text-[var(--muted)] underline" onClick={() => setTable((t) => !t)}>{table ? "Chart" : "Table"} view</button></div>
      {table ? (
        <Table head={["Severity", "Issues"]}>{data.map((d) => <tr key={d.name}><Td><button className="underline" onClick={() => onPick(d.name)}>{d.name}</button></Td><Td className="tabular-nums">{d.value}</Td></tr>)}</Table>
      ) : (
        <div className="grid grid-cols-[150px_1fr] items-center gap-3">
          <div className="relative h-[150px]" role="img" aria-label={data.map((d) => `${d.name} ${d.value}`).join(", ")}>
            <ResponsiveContainer width="100%" height="100%">
              <PieChart>
                <Pie data={data} dataKey="value" nameKey="name" innerRadius={44} outerRadius={70} paddingAngle={2} stroke="var(--surface)" strokeWidth={2}
                  onClick={(d) => onPick((d as { name: string }).name)} className="cursor-pointer" isAnimationActive>
                  {data.map((d) => <Cell key={d.name} fill={d.color} />)}
                </Pie>
                <Tooltip contentStyle={{ background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12, color: "var(--text)" }} itemStyle={{ color: "var(--text)" }} />
              </PieChart>
            </ResponsiveContainer>
            <div className="pointer-events-none absolute inset-0 grid place-items-center text-center"><div><div className="text-lg font-semibold tabular-nums">{total}</div><div className="text-[10px] text-[var(--muted)]">issues</div></div></div>
          </div>
          <ul className="space-y-1 text-xs">
            {data.map((d) => <li key={d.name}><button className="flex w-full items-center gap-1.5 rounded px-1 hover:bg-[var(--surface-2)]" onClick={() => onPick(d.name)}>
              <SeverityBadge severity={d.name} /><span className="ml-auto tabular-nums">{d.value}</span></button></li>)}
          </ul>
        </div>
      )}
    </div>
  );
}

function Completion({ rows }: { rows: { label: string; done: number; total: number | null | undefined; note: string }[] }) {
  return (
    <ul className="space-y-3">
      {rows.map((row) => {
        const known = typeof row.total === "number" && row.total > 0;
        const p = known ? Math.min(100, pct(row.done, row.total as number)) : 0;
        return (
          <li key={row.label} className="text-xs">
            <div className="mb-1 flex justify-between"><span>{row.label}</span>
              <span className="tabular-nums text-[var(--muted)]">{known ? `${row.done} / ${row.total} ${row.note}` : row.total === 0 ? "not planned" : "not recorded"}</span></div>
            <div className="h-2 overflow-hidden rounded bg-[var(--grid)]" role="meter" aria-label={row.label} aria-valuemin={0} aria-valuemax={row.total || 0} aria-valuenow={row.done}>
              <div className="h-full rounded" style={{ width: `${p}%`, background: p >= 100 ? "var(--status-good)" : "var(--accent)", transition: "width 500ms ease" }} />
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function Heatmap({ rows, onPick }: { rows: Insights["matrix"]; onPick: (category: string) => void }) {
  const [table, setTable] = useState(false);
  const { pages, cats, max, get } = useMemo(() => {
    const byPage = new Map<string, number>();
    for (const r of rows) byPage.set(r.page, (byPage.get(r.page) || 0) + r.count);
    const pages = [...byPage.entries()].sort((a, b) => b[1] - a[1]).slice(0, 15).map(([p]) => p);
    const cats = [...new Set(rows.map((r) => r.category))].sort();
    const m = new Map(rows.map((r) => [`${r.page}|${r.category}`, r.count]));
    return { pages, cats, max: Math.max(1, ...rows.map((r) => r.count)), get: (p: string, c: string) => m.get(`${p}|${c}`) || 0 };
  }, [rows]);
  if (!rows.length) return <Empty text="No issues recorded per page." />;
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs text-[var(--muted)]"><span>Darker = more unique issues{pages.length === 15 ? " · top 15 pages" : ""}</span>
        <button className="underline" onClick={() => setTable((t) => !t)}>{table ? "Grid" : "Table"} view</button></div>
      {table ? (
        <Table head={["Page", "Category", "Issues"]}>{rows.map((r) => <tr key={r.page + r.category}><Td>{r.page}</Td><Td>{r.category.replace(/_/g, " ")}</Td><Td className="tabular-nums">{r.count}</Td></tr>)}</Table>
      ) : (
        <div className="scroll-thin overflow-x-auto">
          <table className="text-[11px]">
            <thead><tr><th />{cats.map((c) => <th key={c} className="px-1 pb-1 text-left font-medium whitespace-nowrap text-[var(--muted)]"><span className="inline-block max-w-24 truncate align-bottom" title={c}>{c.replace(/_/g, " ")}</span></th>)}</tr></thead>
            <tbody>
              {pages.map((p) => (
                <tr key={p}>
                  <th className="max-w-48 truncate pr-2 text-left font-normal" title={p}>{p}</th>
                  {cats.map((c) => {
                    const v = get(p, c);
                    return <td key={c} className="p-0.5"><button onClick={() => v && onPick(c)} disabled={!v} title={`${p} · ${c}: ${v}`} aria-label={`${p}, ${c}: ${v} issue(s)`}
                      className="grid h-7 w-full min-w-10 place-items-center rounded tabular-nums" style={{ background: v ? `color-mix(in srgb, var(--accent) ${18 + (v / max) * 72}%, var(--surface))` : "var(--surface-2)", color: v / max > 0.5 ? "white" : "var(--text)" }}>
                      {v || ""}</button></td>;
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Technical({ r, x }: { r: Run; x: Insights | null }) {
  const e = r.executions!;
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card title="Counter reconciliation" subtitle="Every planned test run has exactly one recorded status">
        <KeyValue items={[
          ["Planned test runs", e.planned ?? "not recorded"], ["Started", e.started ?? "not recorded"], ["Passed", e.passed], ["Failed (all kinds)", e.failed],
          ["  of which site issue", (x?.failure_kinds.defect ?? e.failure_kinds.defect) ?? "not classified"], ["  of which automation", (x?.failure_kinds.automation ?? e.failure_kinds.automation) ?? 0],
          ["  of which browser/network", (x?.failure_kinds.infrastructure ?? e.failure_kinds.infrastructure) ?? 0],
          ["Blocked", e.blocked], ["Skipped", e.skipped], ["Needs manual check", e.manual], ["Not executed", e.not_executed],
          ["Not-executed reasons", Object.entries(e.not_executed_reasons).map(([k, v]) => `${k.replace(/_/g, " ")}: ${v}`).join(", ") || "-"],
          ["Recorded total", e.terminal], ["Reconciled", e.reconciled ? "yes" : `no (${e.unaccounted} without result)`],
          ["Observations (raw)", String(r.counts.observations ?? "-")], ["Unique issues", String(r.counts.unique_defects ?? "-")],
          ["Page audits", `${r.counts.audits_done ?? 0} of ${r.counts.audits_total ?? "?"}${r.counts.audits_skipped ? ` (${r.counts.audits_skipped} skipped)` : ""}`],
        ]} />
      </Card>
      <Card title="Configuration" subtitle="As submitted (credentials are never stored here)">
        <pre className="scroll-thin max-h-96 overflow-auto rounded-lg bg-[var(--surface-2)] p-3 text-[11px]">{JSON.stringify(r.config, null, 2)}</pre>
        <p className="mt-2 text-xs text-[var(--muted)]">AI: {r.summary?.report_source ? `report written by ${r.summary.report_source}` : "no AI report recorded"}.</p>
      </Card>
    </div>
  );
}
