// Agent "employee cards": real paused state, provider readiness and last recorded call.
// Play/pause changes the org-wide agent state used by scans started afterwards.
import { AnimatePresence, motion, useReducedMotion } from "framer-motion";
import { ClipboardList, Compass, Eye, FileText, GitCompareArrows, Pause, Play, PlayCircle, Stethoscope, Wand2, Wrench, type LucideIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { fmtMs } from "../lib/format";
import { useApi } from "../lib/hooks";
import { cx, ErrorBox, Loading, useToast } from "./ui";

interface AgentState {
  agent: string; agent_id: string; paused: boolean; pausable: boolean; not_pausable_reason?: string | null; uses_ai: boolean; provider_ready: boolean;
  needs_vision_model?: boolean;
  calls: number; succeeded: number; fallback: number; failed: number;
  last: null | { status: string; at: string; latency_ms: number; model: string; provider_kind: string; run_id?: number | null; error: string };
}

const META: Record<string, { name: string; role: string; icon: LucideIcon; duty: string }> = {
  discovery: { name: "Discovery Agent", role: "Site explorer", icon: Compass, duty: "Interprets the page inventory, functional areas and the most important user journeys." },
  planning: { name: "Planning Agent", role: "Test strategist", icon: ClipboardList, duty: "Plans positive, negative and edge scenarios and spots coverage gaps (verified vs inferred)." },
  generation: { name: "Generation Agent", role: "Test author", icon: Wand2, duty: "Writes schema-valid test steps using allowlisted actions; unsafe output is rejected." },
  execution: { name: "Execution Agent", role: "Test runner", icon: PlayCircle, duty: "Runs every test deterministically through the safety policy. Uses no AI." },
  vision: { name: "Vision Agent", role: "Visual reviewer", icon: Eye, duty: "Looks at screenshots for visual problems. Its findings are labelled AI-suspected." },
  defect_analysis: { name: "Defect Analyst", role: "Root-cause advisor", icon: Stethoscope, duty: "Suggests possible causes and fixes. Suggestions, not facts." },
  self_healing: { name: "Self-healing Agent", role: "Locator mechanic", icon: Wrench, duty: "Finds alternative locators that match exactly one visible element; assertions never change." },
  reporting: { name: "Reporting Agent", role: "Report writer", icon: FileText, duty: "Writes executive and technical summaries using only the real numbers." },
  regression: { name: "Regression Agent", role: "Change narrator", icon: GitCompareArrows, duty: "Explains the deterministic comparison between two scans in plain language." },
};

function ago(iso: string) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

/** Working state shown as green (working) or red (not working), always with a text label. */
function stateOf(a: AgentState): { ok: boolean; label: string; detail: string } {
  if (a.paused) return { ok: false, label: "Paused", detail: "Paused by an administrator. New scans use its rule-based fallback." };
  if (a.needs_vision_model) return { ok: false, label: "Needs vision model", detail: "Set a vision-capable model (e.g. qwen3.5:9b) in the provider's Vision model field." };
  if (a.uses_ai && !a.provider_ready) return { ok: false, label: "Offline", detail: "No enabled AI provider with a model. Scans use its rule-based fallback." };
  if (a.last?.status === "failed_fallback") return { ok: false, label: "Last call failed", detail: a.last.error || "The provider call failed; the fallback was used." };
  return { ok: true, label: "Active", detail: a.uses_ai ? "Ready. Runs when a scan uses AI." : "Ready. Runs every functional test." };
}

export function AgentCards({ canManage, refreshKey }: { canManage: boolean; refreshKey?: string }) {
  const data = useApi<{ items: AgentState[]; providers: number; providers_ready: number }>("ai/agents", [refreshKey]);
  // keep status and "last call" current without a page reload
  useEffect(() => { const id = window.setInterval(() => void data.reload(), 15000); return () => window.clearInterval(id); // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const toast = useToast();
  const reduce = useReducedMotion();
  const [busy, setBusy] = useState<string | null>(null);

  const toggle = async (a: AgentState) => {
    setBusy(a.agent);
    try {
      await api(`ai/agents/${a.agent}`, { method: "PUT", body: { enabled: a.paused } });
      toast("success", `${META[a.agent]?.name || a.agent} ${a.paused ? "resumed" : "paused"}. Applies to scans started from now on.`);
      await data.reload();
    } catch (e) { toast("error", (e as Error).message); } finally { setBusy(null); }
  };

  if (data.loading && !data.data) return <Loading label="Loading agents" />;
  if (data.error) return <ErrorBox error={data.error} onRetry={data.reload} />;
  const items = data.data!.items;
  const working = items.filter((a) => stateOf(a).ok).length;
  return (
    <div>
      <p className="mb-3 text-xs text-[var(--muted)]" aria-live="polite">
        <span className="font-medium text-[var(--text)]">{working} of {items.length}</span> agents working · {data.data!.providers_ready} AI provider(s) ready.
        Pausing affects new scans only; a scan already running keeps its settings.
      </p>
      <motion.ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" initial="hidden" animate="show"
        variants={{ hidden: {}, show: { transition: { staggerChildren: reduce ? 0 : 0.05 } } }}>
        {items.map((a) => {
          const m = META[a.agent] || { name: a.agent, role: "Agent", icon: Wrench, duty: "" };
          const st = stateOf(a);
          const canToggle = canManage && a.pausable;
          const why = !canManage ? "Only administrators can pause agents." : a.not_pausable_reason || undefined;
          return (
            <motion.li key={a.agent} variants={{ hidden: { opacity: 0, y: reduce ? 0 : 10 }, show: { opacity: 1, y: 0 } }}
              whileHover={reduce ? undefined : { y: -3 }} transition={{ duration: 0.25 }}
              className={cx("relative overflow-hidden rounded-xl border bg-[var(--surface)] p-4 shadow-sm transition-shadow hover:shadow-md",
                st.ok ? "border-emerald-500/40" : "border-red-500/40")}>
              <span className={cx("absolute inset-y-0 left-0 w-1", st.ok ? "bg-emerald-500" : "bg-red-500")} aria-hidden />
              <div className="flex items-start gap-3">
                <div className={cx("relative grid size-12 shrink-0 place-items-center rounded-full",
                  st.ok ? "bg-emerald-500/10 text-emerald-600 dark:text-emerald-400" : "bg-red-500/10 text-red-600 dark:text-red-400")}>
                  <m.icon className="size-6" aria-hidden />
                  <span className={cx("absolute -right-0.5 -bottom-0.5 size-3.5 rounded-full border-2 border-[var(--surface)]", st.ok ? "bg-emerald-500" : "bg-red-500")} aria-hidden>
                    {st.ok && <span className="tp-ping absolute inset-0 rounded-full bg-emerald-500" />}
                  </span>
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <h3 className="text-sm font-semibold">{m.name}</h3>
                    <span className="rounded border border-[var(--border)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] tracking-wider text-[var(--muted)]" title="Agent ID">{a.agent_id}</span>
                  </div>
                  <p className="text-xs text-[var(--muted)]">{m.role}{!a.uses_ai && " · no AI"}</p>
                  <span title={st.detail} className={cx("mt-1.5 inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[11px] font-medium",
                    st.ok ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" : "bg-red-500/10 text-red-700 dark:text-red-300")}>
                    <span className={cx("size-1.5 rounded-full", st.ok ? "tp-pulse bg-emerald-500" : "bg-red-500")} aria-hidden />{st.label}
                  </span>
                </div>
                <motion.button whileTap={reduce ? undefined : { scale: 0.9 }} onClick={() => canToggle && void toggle(a)} disabled={!canToggle || busy === a.agent}
                  aria-label={`${a.paused ? "Resume" : "Pause"} ${m.name}`} title={why || (a.paused ? "Resume agent" : "Pause agent")}
                  className={cx("grid size-10 shrink-0 place-items-center rounded-full border transition-colors disabled:cursor-not-allowed disabled:opacity-40",
                    a.paused ? "border-emerald-500/50 text-emerald-600 hover:bg-emerald-500/10 dark:text-emerald-400" : "border-[var(--border)] text-[var(--text)] hover:bg-[var(--surface-2)]")}>
                  <AnimatePresence mode="wait" initial={false}>
                    <motion.span key={a.paused ? "play" : "pause"} initial={{ scale: 0.4, opacity: 0, rotate: reduce ? 0 : -90 }} animate={{ scale: 1, opacity: 1, rotate: 0 }}
                      exit={{ scale: 0.4, opacity: 0, rotate: reduce ? 0 : 90 }} transition={{ duration: 0.18 }}>
                      {a.paused ? <Play className="size-4 fill-current" aria-hidden /> : <Pause className="size-4 fill-current" aria-hidden />}
                    </motion.span>
                  </AnimatePresence>
                </motion.button>
              </div>
              <p className="mt-3 text-xs leading-relaxed">{m.duty}</p>
              <dl className="mt-3 grid grid-cols-3 gap-2 border-t border-[var(--border)] pt-3 text-center">
                <div><dt className="text-[10px] text-[var(--muted)] uppercase">Calls</dt><dd className="text-sm font-semibold tabular-nums">{a.calls}</dd></div>
                <div><dt className="text-[10px] text-[var(--muted)] uppercase">AI answered</dt><dd className="text-sm font-semibold tabular-nums">{a.succeeded}</dd></div>
                <div><dt className="text-[10px] text-[var(--muted)] uppercase">Fallback</dt><dd className="text-sm font-semibold tabular-nums">{a.fallback}</dd></div>
              </dl>
              <p className="mt-2 truncate text-[11px] text-[var(--muted)]" title={a.last?.error || undefined}>
                {a.last ? <>Last call {ago(a.last.at)} · {a.last.status === "fallback" ? "rule-based fallback" : a.last.status.replace("_", " ")}
                  {a.last.latency_ms ? ` · ${fmtMs(a.last.latency_ms)}` : ""}{a.last.model ? ` · ${a.last.model}` : ""}</> : "No calls recorded yet"}
              </p>
            </motion.li>
          );
        })}
      </motion.ul>
    </div>
  );
}
