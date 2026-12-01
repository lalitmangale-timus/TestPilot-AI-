// Real hardware / local-AI telemetry (GET /system/hardware). Unknown values are shown as "n/a", never estimated.
import { Cpu, Gauge, HardDrive, MemoryStick, Thermometer, Zap } from "lucide-react";
import { useEffect } from "react";
import { useApi } from "../lib/hooks";
import { TrendLines } from "./charts";
import { Badge, Card, Hint, KeyValue, Loading, Notice, cx } from "./ui";

export interface Hw {
  cpu: { percent: number; cores_logical: number; cores_physical: number } | null;
  ram: { total_mb: number; used_mb: number; percent: number } | null;
  disk?: { free_mb: number; total_mb: number };
  gpu: { available: boolean; reason?: string; name?: string; vram_total_mb?: number | null; vram_used_mb?: number | null; utilization_pct?: number | null; temperature_c?: number | null; driver?: string };
  ollama: { available: boolean; reason?: string; base_url: string; installed?: { name: string; size_mb: number; parameter_size?: string; vision: boolean }[];
    loaded?: { name: string; size_mb: number; vram_mb: number; gpu_offload_pct: number | null; processor: string | null }[] };
  ai_mode: string;
  recommendation: { model: string | null; vision?: boolean; reason: string } | null;
  history: { ts: number; cpu: number | null; ram: number | null; gpu: number | null; vram_mb: number | null; temp: number | null }[];
  notes: Record<string, string>;
}

function Ring({ value, label, sub }: { value: number | null | undefined; label: string; sub?: string }) {
  const size = 44, r = 18, c = 2 * Math.PI * r;
  const known = typeof value === "number";
  const v = known ? Math.max(0, Math.min(100, value as number)) : 0;
  const color = !known ? "var(--grid)" : v >= 90 ? "var(--status-critical)" : v >= 70 ? "var(--status-warning)" : "var(--accent)";
  return (
    <div className="flex items-center gap-2" title={sub}>
      <svg width={size} height={size} viewBox="0 0 44 44" role="img" aria-label={known ? `${label} ${Math.round(v)} percent` : `${label} unavailable`}>
        <circle cx="22" cy="22" r={r} fill="none" stroke="var(--grid)" strokeWidth="5" />
        <circle cx="22" cy="22" r={r} fill="none" stroke={color} strokeWidth="5" strokeLinecap="round" strokeDasharray={`${(v / 100) * c} ${c}`}
          transform="rotate(-90 22 22)" style={{ transition: "stroke-dasharray 500ms ease" }} />
        <text x="22" y="26" textAnchor="middle" fontSize="11" fill="var(--text)" fontWeight="600">{known ? Math.round(v) : "n/a"}</text>
      </svg>
      <div className="text-[11px] leading-tight"><div className="font-medium">{label}</div>{sub && <div className="text-[var(--muted)]">{sub}</div>}</div>
    </div>
  );
}

export function useHardware(active: boolean, intervalMs = 5000) {
  const hw = useApi<Hw>(active ? "system/hardware" : null, [active]);
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => void hw.reload(), intervalMs);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, intervalMs]);
  return hw;
}

export function HardwareStrip({ hw, aiExpected }: { hw: Hw | null; aiExpected: boolean }) {
  if (!hw) return null;
  const loaded = hw.ollama.loaded?.[0];
  const vramPct = hw.gpu.available && hw.gpu.vram_total_mb && hw.gpu.vram_used_mb != null ? (hw.gpu.vram_used_mb / hw.gpu.vram_total_mb) * 100 : null;
  const fallback = aiExpected && (!hw.ollama.available || (loaded && loaded.gpu_offload_pct !== null && loaded.gpu_offload_pct < 99));
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2" aria-label="Hardware">
      <Ring value={hw.cpu?.percent} label="CPU" sub={hw.cpu ? `${hw.cpu.cores_logical} threads` : "unavailable"} />
      <Ring value={hw.ram?.percent} label="RAM" sub={hw.ram ? `${(hw.ram.used_mb / 1024).toFixed(1)} / ${(hw.ram.total_mb / 1024).toFixed(0)} GB` : "unavailable"} />
      <Ring value={hw.gpu.available ? hw.gpu.utilization_pct : null} label="GPU" sub={hw.gpu.available ? "system-wide" : "not detected"} />
      <Ring value={vramPct} label="VRAM" sub={hw.gpu.available && hw.gpu.vram_used_mb != null ? `${(hw.gpu.vram_used_mb / 1024).toFixed(1)} / ${((hw.gpu.vram_total_mb || 0) / 1024).toFixed(0)} GB` : "n/a"} />
      <div className="text-[11px] leading-tight">
        <div className="flex items-center gap-1 font-medium"><Zap className="size-3.5" aria-hidden />AI: {loaded ? loaded.name : hw.ollama.available ? "no model loaded" : "Ollama offline"}</div>
        <div className="text-[var(--muted)]">{loaded?.processor ? `running on ${loaded.processor}` : hw.ai_mode}{hw.gpu.temperature_c != null ? ` · ${hw.gpu.temperature_c} °C` : ""}</div>
      </div>
      {fallback && <Badge className="text-amber-700 dark:text-amber-400" title="The model is not fully on the GPU or Ollama is unavailable; AI steps are slower or use rule-based fallbacks.">CPU / fallback</Badge>}
    </div>
  );
}

export function HardwareDetails() {
  const hw = useHardware(true);
  if (hw.loading && !hw.data) return <Loading label="Reading hardware" />;
  const d = hw.data;
  if (!d) return <Notice tone="warning">Hardware telemetry unavailable.</Notice>;
  const hist = d.history.map((h) => ({ t: new Date(h.ts * 1000).toLocaleTimeString(), cpu: h.cpu, gpu: h.gpu }));
  return (
    <div className="space-y-4">
      <HardwareStrip hw={d} aiExpected={false} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={<span className="flex items-center gap-2"><Cpu className="size-4" />CPU, memory and disk</span>}>
          <KeyValue items={[["CPU", d.cpu ? `${d.cpu.percent}% · ${d.cpu.cores_physical} cores / ${d.cpu.cores_logical} threads` : "unavailable"],
            ["RAM", d.ram ? `${d.ram.used_mb} / ${d.ram.total_mb} MB (${d.ram.percent}%)` : "unavailable"],
            ["Disk (evidence)", d.disk ? `${d.disk.free_mb} MB free` : "unavailable"],
            ["Used for", "crawling, DOM extraction, rule-based test generation, browser tests, accessibility/performance checks, reports"]]} />
        </Card>
        <Card title={<span className="flex items-center gap-2"><Gauge className="size-4" />GPU</span>} subtitle={d.notes.gpu_utilization}>
          {d.gpu.available ? <KeyValue items={[["Name", d.gpu.name], ["VRAM", `${d.gpu.vram_used_mb ?? "n/a"} / ${d.gpu.vram_total_mb ?? "n/a"} MB`],
            ["Utilization", d.gpu.utilization_pct != null ? `${d.gpu.utilization_pct}% (system-wide)` : "n/a"],
            ["Temperature", d.gpu.temperature_c != null ? <span className="flex items-center gap-1"><Thermometer className="size-3.5" />{d.gpu.temperature_c} °C</span> : "n/a"],
            ["Driver", d.gpu.driver || "n/a"], ["Used for", "local AI inference through Ollama only (browsers stay on CPU)"]]} />
            : <Notice tone="warning">No NVIDIA GPU detected: {d.gpu.reason}. AI runs on CPU when enabled.</Notice>}
        </Card>
        <Card title={<span className="flex items-center gap-2"><Zap className="size-4" />Local AI (Ollama)</span>} subtitle={d.notes.ai_mode}>
          {!d.ollama.available ? <Notice tone="warning">Ollama is not reachable at {d.ollama.base_url}: {d.ollama.reason}. Scans still run; AI steps use labelled rule-based fallbacks.</Notice> : (
            <div className="space-y-3 text-xs">
              <div><b>Loaded now:</b> {d.ollama.loaded?.length ? d.ollama.loaded.map((m) => <Badge key={m.name} className="ml-1">{m.name} · {m.processor ?? "unknown"} · {m.vram_mb} MB VRAM</Badge>) : " none (models load on first use)"}</div>
              <div><b>Installed:</b> <span className="inline-flex flex-wrap gap-1">{(d.ollama.installed || []).map((m) => <Badge key={m.name}>{m.name}{m.parameter_size ? ` · ${m.parameter_size}` : ""}{m.vision ? " · vision" : ""} · {(m.size_mb / 1024).toFixed(1)} GB</Badge>)}</span></div>
              {d.recommendation && <div className={cx("rounded-lg border p-2", d.recommendation.model ? "border-[var(--border)]" : "border-amber-400")}>
                <b>Suggested model:</b> {d.recommendation.model || "none"} {d.recommendation.vision && "(multimodal)"} · {d.recommendation.reason}
                <Hint text="Chosen from models already installed, by real VRAM. TestPilot never downloads models on its own." /></div>}
            </div>
          )}
        </Card>
        <Card title={<span className="flex items-center gap-2"><HardDrive className="size-4" /><MemoryStick className="size-4" />Recent utilization</span>} subtitle="Sampled every 5 s, last 10 minutes">
          <TrendLines data={hist} xKey="t" valueFormat={(v) => `${v}%`} series={[{ key: "cpu", label: "CPU %", color: "var(--series-1)" }, { key: "gpu", label: "GPU % (system-wide)", color: "var(--series-2)" }]} />
        </Card>
      </div>
    </div>
  );
}
