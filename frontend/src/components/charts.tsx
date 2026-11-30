// Charts follow the validated palette: status colours (with icon+label elsewhere) for severity/test state,
// categorical slots 1-3 for trends, a single axis, thin marks, recessive grid, tooltips, and a table view.
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { Button, Table, Td } from "./ui";

const axis = { stroke: "var(--muted)", fontSize: 11, tickLine: false, axisLine: { stroke: "var(--grid)" } } as const;
const tooltipStyle = { contentStyle: { background: "var(--surface)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12, color: "var(--text)" },
  labelStyle: { color: "var(--text)" }, itemStyle: { color: "var(--text)" }, cursor: { fill: "var(--surface-2)" } };

export interface BarDatum { name: string; value: number; color: string }

/** Horizontal bar chart for counts by category; category names are on the axis so colour is never the only cue. */
export function CategoryBars({ data, height = 190, unit = "", denominator }: { data: BarDatum[]; height?: number; unit?: string; denominator?: string }) {
  const [table, setTable] = useState(false);
  if (!data.length) return <p className="py-6 text-center text-xs text-[var(--muted)]">No data recorded yet.</p>;
  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-xs text-[var(--muted)]">
        <span>{denominator}</span>
        <button className="underline" onClick={() => setTable((t) => !t)}>{table ? "Chart" : "Table"} view</button>
      </div>
      {table ? (
        <Table head={["Category", "Count"]}>{data.map((d) => <tr key={d.name}><Td>{d.name}</Td><Td className="tabular-nums">{d.value}{unit}</Td></tr>)}</Table>
      ) : (
        <ResponsiveContainer width="100%" height={height}>
          <BarChart data={data} layout="vertical" margin={{ left: 8, right: 28, top: 4, bottom: 4 }} barCategoryGap={6}>
            <CartesianGrid horizontal={false} stroke="var(--grid)" />
            <XAxis type="number" allowDecimals={false} {...axis} />
            <YAxis type="category" dataKey="name" width={150} interval={0} {...axis} />
            <Tooltip {...tooltipStyle} formatter={(v) => [`${v}${unit}`, "Count"]} />
            <Bar dataKey="value" radius={[0, 4, 4, 0]} maxBarSize={18} label={{ position: "right", fill: "var(--text)", fontSize: 11 }}>
              {data.map((d) => <Cell key={d.name} fill={d.color} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}

export interface SeriesDef { key: string; label: string; color: string }

/** Multi-series line chart (<=3 series) with legend, tooltip and table view. */
export function TrendLines({ data, series, xKey, height = 220, valueFormat }: { data: Record<string, any>[]; series: SeriesDef[]; xKey: string; height?: number; valueFormat?: (v: number) => string }) {
  const [table, setTable] = useState(false);
  if (data.length < 2) return <p className="py-6 text-center text-xs text-[var(--muted)]">A trend needs at least two completed runs.</p>;
  return (
    <div>
      <div className="mb-1 flex justify-end"><Button size="sm" variant="ghost" onClick={() => setTable((t) => !t)}>{table ? "Chart" : "Table"} view</Button></div>
      {table ? (
        <Table head={[xKey, ...series.map((s) => s.label)]}>
          {data.map((d, i) => <tr key={i}><Td>{d[xKey]}</Td>{series.map((s) => <Td key={s.key} className="tabular-nums">{d[s.key] ?? "n/a"}</Td>)}</tr>)}
        </Table>
      ) : (
        <ResponsiveContainer width="100%" height={height}>
          <LineChart data={data} margin={{ left: 0, right: 16, top: 8, bottom: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--grid)" />
            <XAxis dataKey={xKey} {...axis} />
            <YAxis allowDecimals={false} {...axis} width={44} tickFormatter={valueFormat} />
            <Tooltip {...tooltipStyle} cursor={{ stroke: "var(--muted)", strokeDasharray: "3 3" }} formatter={(v) => (valueFormat && typeof v === "number" ? valueFormat(v) : (v ?? "n/a"))} />
            {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12, color: "var(--text)" }} iconType="plainline" />}
            {series.map((s) => <Line key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={s.color} strokeWidth={2}
              dot={{ r: 4, strokeWidth: 2, stroke: "var(--surface)", fill: s.color }} activeDot={{ r: 5 }} connectNulls={false} />)}
          </LineChart>
        </ResponsiveContainer>
      )}
    </div>
  );
}

/** Proportion bar (e.g. test outcomes); each segment is labelled in the legend with its count. */
export function StackedProportion({ data }: { data: BarDatum[] }) {
  const total = data.reduce((a, b) => a + b.value, 0);
  if (!total) return <p className="text-xs text-[var(--muted)]">No executions yet.</p>;
  return (
    <div>
      <div className="flex h-3 w-full gap-[2px] overflow-hidden rounded" role="img" aria-label={data.map((d) => `${d.name} ${d.value}`).join(", ")}>
        {data.filter((d) => d.value).map((d) => <div key={d.name} title={`${d.name}: ${d.value}`} style={{ width: `${(d.value / total) * 100}%`, background: d.color }} />)}
      </div>
      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
        {data.map((d) => <li key={d.name} className="flex items-center gap-1.5"><span className="inline-block size-2.5 rounded-sm" style={{ background: d.color }} />{d.name} <span className="tabular-nums text-[var(--muted)]">{d.value}</span></li>)}
      </ul>
    </div>
  );
}
