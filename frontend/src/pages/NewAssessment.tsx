import { Accessibility, ChevronDown, FlaskConical, Gauge, HeartPulse, Monitor, Rocket, ShieldCheck, Smartphone, Sparkles, Tablet, type LucideIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { RequireProject } from "../components/pickers";
import { Badge, Button, Card, Checkbox, ErrorBox, Field, Hint, Input, Notice, PageHeader, Select, Textarea, cx, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp, useCurrentProject } from "../lib/app-state";
import { useApi } from "../lib/hooks";
import type { Run } from "../lib/types";

interface Preset { name: string; width: number; height: number; is_mobile: boolean; has_touch: boolean }
interface Provider { id: number; name: string; kind: string; model: string; vision_model: string; enabled: boolean; last_test_status?: string }

type Cat = "functional" | "responsive" | "visual" | "accessibility" | "performance" | "ai_analysis";
export const SCAN_TYPES: { id: string; label: string; desc: string; icon: LucideIcon; categories: Cat[]; devices: string; needsAI?: boolean }[] = [
  { id: "quick", label: "Quick Health Check", desc: "Pages load, links work, no script errors. Desktop only.", icon: HeartPulse, categories: ["functional"], devices: "desktop" },
  { id: "functional", label: "Functional", desc: "Navigation, links, tabs, menus, dialogs and form validation.", icon: FlaskConical, categories: ["functional"], devices: "desktop" },
  { id: "responsive", label: "Responsive / Device", desc: "Layout on desktop, tablet and mobile with screenshots.", icon: Smartphone, categories: ["responsive", "visual"], devices: "all" },
  { id: "accessibility", label: "Accessibility", desc: "Automated WCAG checks (axe-core) on each page.", icon: Accessibility, categories: ["accessibility"], devices: "desktop" },
  { id: "performance", label: "Performance", desc: "Lab load metrics: LCP, CLS, FCP, blocking time.", icon: Gauge, categories: ["performance"], devices: "desktop" },
  { id: "full_ai", label: "Full AI Audit", desc: "Everything above plus AI planning, test generation and analysis.", icon: Sparkles,
    categories: ["functional", "responsive", "visual", "accessibility", "performance", "ai_analysis"], devices: "all", needsAI: true },
];
/** Scan depth presets. Defaults are proposals shown before launch; everything stays editable under Advanced. */
export const MODES = [
  { id: "quick", label: "Quick Scan", desc: "Rule-based checks on the CPU. Up to 10 pages and 100 test cases.", pages: 10, depth: 2, cases: 100,
    executions: 300, duration: 600, long: false, links: 5, tpl: 2, ai: false, aiCases: 0 },
  { id: "smart", label: "Smart Scan", desc: "Recommended. Uses local GPU AI when available. Up to 50 pages and 1,000 test cases.", pages: 50, depth: 3,
    cases: 1000, executions: 3000, duration: 1800, long: false, links: 12, tpl: 5, ai: true, aiCases: 25 },
  { id: "deep", label: "Deep Scan", desc: "Broad coverage, up to 10,000 unique test cases. Long-running, resumable, runs without this tab open.",
    pages: 500, depth: 4, cases: 10000, executions: 30000, duration: 14400, long: true, links: 50, tpl: 20, ai: true, aiCases: 200 },
] as const;
interface Preflight {
  checks: { ok: boolean; label: string; detail: string }[]; ok: boolean; warnings: string[];
  estimate: { unique_cases_max: number; matrix_per_case: number; executions_max: number; audits_max: number; pages_max: number; note: string;
    runtime: null | { execution_upper_s: number; basis: string } };
  hardware: { gpu: { available: boolean; name?: string; vram_total_mb?: number | null; reason?: string }; disk?: { free_mb: number } };
  ai: { requested: boolean; model?: string; processing?: string; recommendation?: { model: string | null; reason: string } | null };
}
const SCOPES = [
  { id: "home", label: "Homepage only", desc: "Just the start page.", pages: 1, depth: 0 },
  { id: "key", label: "Key pages", desc: "Start page and pages it links to.", pages: 10, depth: 1 },
  { id: "site", label: "Entire authorized site", desc: "Follows links within the authorized origin, up to the page limit.", pages: 50, depth: 3 },
  { id: "custom", label: "Custom URLs", desc: "Only the pages you list.", pages: 0, depth: 0 },
] as const;
const DEVICES: { id: string; label: string; icon: LucideIcon; presets: string[] }[] = [
  { id: "desktop", label: "Desktop", icon: Monitor, presets: ["Desktop 1440"] },
  { id: "tablet", label: "Tablet", icon: Tablet, presets: ["Tablet 768"] },
  { id: "mobile", label: "Mobile", icon: Smartphone, presets: ["Mobile 390"] },
  { id: "all", label: "All devices", icon: Monitor, presets: ["Desktop 1440", "Tablet 768", "Mobile 390"] },
];
const CAT_LABEL: Record<Cat, string> = { functional: "Function checks", responsive: "Responsive layout", visual: "Screenshots & visual comparison",
  accessibility: "Accessibility", performance: "Performance", ai_analysis: "AI analysis" };
const AGENTS = ["discovery", "planning", "generation", "defect_analysis", "reporting", "regression", "self_healing"];

function Choice({ selected, disabled, onSelect, children, reason, name }: { selected: boolean; disabled?: boolean; onSelect: () => void; children: ReactNode; reason?: string; name: string }) {
  return (
    <label title={disabled ? reason : undefined} className={cx("relative flex rounded-xl border p-3 text-sm transition-colors",
      disabled ? "cursor-not-allowed opacity-55" : "cursor-pointer hover:bg-[var(--surface-2)]",
      selected ? "border-[var(--accent)] bg-[var(--accent-soft)] ring-1 ring-[var(--accent)]" : "border-[var(--border)]")}>
      <input type="radio" name={name} className="sr-only" checked={selected} disabled={disabled} onChange={onSelect} />
      <div className="min-w-0">{children}{disabled && reason && <span className="mt-1 block text-[11px] text-amber-700 dark:text-amber-400">{reason}</span>}</div>
    </label>
  );
}

export default function NewAssessment() {
  const project = useCurrentProject();
  const { refreshProjects, can } = useApp();
  const toast = useToast();
  const nav = useNavigate();
  const [params] = useSearchParams();
  const presets = useApi<{ items: Preset[] }>("viewport-presets");
  const providers = useApi<{ items: Provider[] }>("ai/providers");
  const fromRunId = Number(params.get("from")) || null;
  const fromRun = useApi<Run>(fromRunId ? `runs/${fromRunId}` : null, [fromRunId]);
  const enabledProviders = (providers.data?.items || []).filter((p) => p.enabled);
  const [type, setType] = useState(params.get("type") && SCAN_TYPES.some((t) => t.id === params.get("type")) ? params.get("type")! : "quick");
  const [scanMode, setScanMode] = useState<string>("smart");
  const [pre, setPre] = useState<Preflight | null>(null);
  const [preErr, setPreErr] = useState<string | null>(null)
  const [scope, setScope] = useState<string>("key");
  const [device, setDevice] = useState(SCAN_TYPES.find((t) => t.id === type)?.devices || "desktop");
  const [customUrls, setCustomUrls] = useState("");
  const [advanced, setAdvanced] = useState(false);
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [c, setC] = useState({
    start_url: params.get("url") || "", extra_origins: "", mode: "read_only", categories: ["functional"] as string[],
    browsers: ["chromium"] as string[], viewports: ["Desktop 1440"], custom_vp: "", landscape: false,
    provider_id: "" as string, agents: ["discovery", "planning", "generation", "defect_analysis", "reporting", "regression"], vision: false, max_ai_cases: 8,
    max_pages: 10, max_depth: 1, max_duration_s: 600, concurrency: 2, request_delay_ms: 0, page_timeout_ms: 20000, excluded: "",
    use_sitemap: true, allow_third_party_assets: true, capture_full_page: true, record_trace: false, record_video: false, retries: 1,
    visual_threshold: 0.01, cpu_slowdown: 1, network: "none", use_lighthouse: false, functional_all_viewports: false,
    max_cases: 1000, max_executions: 3000, browser_workers: 2, test_timeout_s: 120, long_running: false, crawl_budget_s: "" as number | "",
    execution_budget_s: "" as number | "", audit_budget_s: "" as number | "", per_page_link_tests: 12, pages_per_template: 5,
    processing: "auto", ai_timeout_s: "" as number | "",
    approve_state_changing: false, staging: { enabled: false, login_url: "", username_selector: "#username", password_selector: "#password", submit_selector: "button[type=submit]", username: "", password: "" },
  });
  const up = (patch: Partial<typeof c>) => setC((x) => ({ ...x, ...patch }));
  const toggle = (key: "categories" | "browsers" | "viewports" | "agents", v: string) => up({ [key]: c[key].includes(v) ? c[key].filter((y) => y !== v) : [...c[key], v] } as Partial<typeof c>);

  // defaults from the selected website
  useEffect(() => {
    if (project && !c.start_url && project.websites[0]) up({ start_url: project.websites[0].origin + "/" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project, c.start_url]);
  // preset choices write the real config fields; Advanced edits the same fields
  const applyType = (id: string) => {
    const t = SCAN_TYPES.find((x) => x.id === id)!;
    setType(id);
    setDevice(t.devices);
    up({ categories: [...t.categories], viewports: DEVICES.find((d) => d.id === t.devices)!.presets,
      provider_id: t.needsAI ? (c.provider_id || String(enabledProviders[0]?.id || "")) : c.provider_id });
  };
  const applyScope = (id: string, modeId = scanMode) => {
    setScope(id);
    const s = SCOPES.find((x) => x.id === id)!;
    const m = MODES.find((x) => x.id === modeId)!;
    if (id === "site") up({ max_pages: m.pages, max_depth: m.depth });
    else if (id !== "custom") up({ max_pages: s.pages, max_depth: s.depth });
    else up({ max_depth: 0 });
  };
  const applyMode = (id: string) => {
    const m = MODES.find((x) => x.id === id)!;
    setScanMode(id);
    const prov = m.ai ? enabledProviders[0] : undefined;
    up({ max_cases: m.cases, max_executions: m.executions, max_duration_s: m.duration, long_running: m.long, per_page_link_tests: m.links,
      pages_per_template: m.tpl, max_ai_cases: m.aiCases,
      ...(m.ai ? (prov ? { provider_id: String(prov.id), vision: !!prov.vision_model } : {}) : { provider_id: "", vision: false }) });
    if (scope === "site") applyScope("site", id);
  };
  const applyDevice = (id: string) => { setDevice(id); up({ viewports: DEVICES.find((d) => d.id === id)!.presets }); };
  useEffect(() => { applyType(type); applyScope(type === "quick" ? "key" : scope); applyMode("smart"); /* initial preset */ // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  // Smart/Deep use AI once providers have loaded (hybrid where available)
  useEffect(() => { if (providers.data && scanMode !== "quick" && !fromRunId) applyMode(scanMode); // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [providers.data]);
  // rerun with adjusted scope: start from a previous run's real configuration
  useEffect(() => {
    const cfg = fromRun.data?.config;
    if (!cfg) return;
    setAdvanced(true);
    setScope(cfg.seed_urls?.length ? "custom" : "site");
    setCustomUrls((cfg.seed_urls || []).join("\n"));
    up({ start_url: cfg.start_url, mode: cfg.mode, categories: cfg.categories, browsers: cfg.browsers,
      viewports: (cfg.viewports || []).map((v: { name: string }) => v.name), max_pages: cfg.max_pages, max_depth: cfg.max_depth,
      max_duration_s: cfg.max_duration_s, concurrency: cfg.concurrency, page_timeout_ms: cfg.page_timeout_ms, retries: cfg.retries,
      excluded: (cfg.excluded_patterns || []).join("\n"), extra_origins: (cfg.allowed_origins || []).slice(1).join(", "),
      provider_id: cfg.ai?.provider_id ? String(cfg.ai.provider_id) : "", max_cases: cfg.max_cases ?? 80, max_executions: cfg.max_executions ?? 1000,
      browser_workers: cfg.browser_workers ?? 2, test_timeout_s: cfg.test_timeout_s ?? 120, long_running: !!cfg.long_running,
      per_page_link_tests: cfg.per_page_link_tests ?? 12, pages_per_template: cfg.pages_per_template ?? 5, processing: cfg.ai?.processing || "auto" });
    if (cfg.scan_mode && cfg.scan_mode !== "custom") setScanMode(cfg.scan_mode);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromRun.data]);

  const authorized = project?.websites.filter((w) => w.authorized) || [];
  const startOrigin = useMemo(() => { try { return new URL(c.start_url).origin; } catch { return null; } }, [c.start_url]);
  const site = project?.websites.find((w) => w.origin === startOrigin);
  const isProduction = !site || site.environment === "production";
  const seeds = customUrls.split(/\s+/).map((s) => s.trim()).filter(Boolean);
  const effectivePages = scope === "custom" ? Math.min(200, seeds.length + 1) : c.max_pages;

  const buildConfig = () => {
    const vps = (presets.data?.items || []).filter((p) => c.viewports.includes(p.name))
      .map((p) => ({ name: p.name, width: p.width, height: p.height, is_mobile: p.is_mobile, has_touch: p.has_touch, landscape: c.landscape && p.is_mobile }));
    const m = c.custom_vp.match(/^\s*(\d{3,4})\s*[x×]\s*(\d{3,4})\s*$/);
    if (m) vps.push({ name: `Custom ${m[1]}x${m[2]}`, width: +m[1], height: +m[2], is_mobile: +m[1] < 800, has_touch: +m[1] < 800, landscape: false });
    const cats = c.provider_id ? c.categories : c.categories.filter((x) => x !== "ai_analysis");
    return {
      start_url: c.start_url.trim(), allowed_origins: c.extra_origins.split(/[\s,]+/).filter(Boolean), mode: c.mode, categories: cats,
      browsers: c.browsers, viewports: vps, max_pages: effectivePages, max_depth: scope === "custom" ? 0 : +c.max_depth, max_duration_s: +c.max_duration_s,
      concurrency: +c.concurrency, request_delay_ms: +c.request_delay_ms, page_timeout_ms: +c.page_timeout_ms,
      excluded_patterns: c.excluded.split("\n").map((s) => s.trim()).filter(Boolean), seed_urls: scope === "custom" ? seeds : [],
      use_sitemap: scope === "site" ? c.use_sitemap : false, allow_third_party_assets: c.allow_third_party_assets, capture_full_page: c.capture_full_page,
      record_trace: c.record_trace, record_video: c.record_video, retries: +c.retries, visual_threshold: +c.visual_threshold,
      functional_all_viewports: c.functional_all_viewports, approve_state_changing: c.mode === "staging" && c.approve_state_changing,
      performance: { cpu_slowdown: +c.cpu_slowdown, network: c.network, use_lighthouse: c.use_lighthouse },
      ai: { provider_id: c.provider_id ? Number(c.provider_id) : null, agents: c.agents, vision: c.vision, max_ai_cases: +c.max_ai_cases,
        processing: c.processing, request_timeout_s: c.ai_timeout_s === "" ? null : +c.ai_timeout_s },
      scan_mode: scanMode, max_cases: +c.max_cases, max_executions: +c.max_executions, long_running: c.long_running,
      browser_workers: +c.browser_workers, test_timeout_s: +c.test_timeout_s, per_page_link_tests: +c.per_page_link_tests,
      pages_per_template: +c.pages_per_template,
      crawl_budget_s: c.crawl_budget_s === "" ? null : +c.crawl_budget_s, execution_budget_s: c.execution_budget_s === "" ? null : +c.execution_budget_s,
      audit_budget_s: c.audit_budget_s === "" ? null : +c.audit_budget_s,
    };
  };
  // live preflight from the server: checks, ceilings, hardware/model availability (debounced)
  const cfgKey = JSON.stringify(buildConfig());
  useEffect(() => {
    if (!project || !startOrigin) return;
    const id = window.setTimeout(async () => {
      try { setPre(await api<Preflight>(`projects/${project.id}/preflight`, { body: { config: JSON.parse(cfgKey) } })); setPreErr(null); }
      catch (e) { setPre(null); setPreErr((e as Error).message); }
    }, 500);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cfgKey, project?.id]);

  const problems: string[] = [];
  if (!authorized.length) problems.push("Add an authorized website to this project first.");
  if (!startOrigin) problems.push("Enter a valid start URL.");
  else if (!authorized.some((w) => w.origin === startOrigin)) problems.push(`${startOrigin} is not an authorized website of this project.`);
  if (!c.categories.length) problems.push("Select at least one check.");
  if (!c.browsers.length) problems.push("Select at least one browser.");
  if (!c.viewports.length && !c.custom_vp) problems.push("Select at least one device.");
  if (scope === "custom" && !seeds.length) problems.push("List at least one custom URL.");
  if (type === "full_ai" && !c.provider_id) problems.push("Full AI Audit needs an AI provider.");
  if (!can("run.create")) problems.push("Your role cannot start scans.");
  if (c.max_duration_s > 3600 && !c.long_running) problems.push("Durations over 1 hour need long-running mode (Advanced → Limits).");
  if (preErr) problems.push(preErr);
  for (const ch of pre?.checks || []) if (!ch.ok && ["Authorized scope", "Network safety"].includes(ch.label)) problems.push(`${ch.label}: ${ch.detail}`);

  const launch = async () => {
    if (!project || submitting.current) return; // prevent duplicate submissions
    submitting.current = true;
    setBusy(true);
    setError(null);
    try {
      const body: Record<string, unknown> = { config: buildConfig(), authorization_confirmed: confirm };
      if (c.mode === "staging" && c.staging.enabled) {
        const { enabled: _e, ...s } = c.staging;
        void _e;
        body.staging_auth = s;
      }
      const run = await api<Run>(`projects/${project.id}/assessments`, { body });
      toast("success", `Scan #${run.id} queued`);
      await refreshProjects();
      nav(`/live?run=${run.id}`);
    } catch (e) {
      setError((e as Error).message);
      submitting.current = false;
    } finally {
      setBusy(false);
    }
  };

  const vpLabel = c.viewports.concat(c.custom_vp ? [`Custom ${c.custom_vp}`] : []).join(", ");
  return (
    <RequireProject>
      <PageHeader title="Start scan" description={<>Choose what to check, where, and on which devices. Scans stay inside the authorized website and are read-only by default.
        {fromRunId && <> Settings copied from <Link className="text-[var(--accent)] underline" to={`/results?run=${fromRunId}`}>scan #{fromRunId}</Link>.</>}</>} />
      {!authorized.length && (
        <div className="mb-4"><Notice tone="warning">This project has no authorized website yet. <Link className="underline" to="/projects">Add one in Projects</Link> before scanning.</Notice></div>
      )}
      <div className="grid gap-4 xl:grid-cols-[1fr_340px]">
        <div className="min-w-0 space-y-4">
          <Card title="1. What should we check?">
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3" role="radiogroup" aria-label="Scan type">
              {SCAN_TYPES.map((t) => {
                const noAI = !!t.needsAI && !enabledProviders.length;
                return (
                  <Choice key={t.id} name="scan-type" selected={type === t.id} disabled={noAI} onSelect={() => applyType(t.id)}
                    reason={noAI ? "Needs an enabled AI provider (AI Agents → Providers)." : undefined}>
                    <span className="flex items-center gap-2 font-medium"><t.icon className="size-4 text-[var(--accent)]" aria-hidden />{t.label}</span>
                    <span className="mt-1 block text-xs text-[var(--muted)]">{t.desc}</span>
                  </Choice>
                );
              })}
            </div>
          </Card>
          <Card title="2. Where?">
            <div className="space-y-3">
              <Field label="Start URL" htmlFor="start" hint={authorized.length ? `Authorized: ${authorized.map((w) => `${w.origin} (${w.environment})`).join(", ")}` : undefined}>
                <Input id="start" type="url" required value={c.start_url} onChange={(e) => up({ start_url: e.target.value })} placeholder="https://staging.example.com/" />
              </Field>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4" role="radiogroup" aria-label="Scope">
                {SCOPES.map((s) => (
                  <Choice key={s.id} name="scope" selected={scope === s.id} onSelect={() => applyScope(s.id)}>
                    <span className="font-medium">{s.label}</span>
                    <span className="mt-1 block text-xs text-[var(--muted)]">{s.desc}{s.id === "site" && <> Limit: {scope === "site" ? c.max_pages : s.pages} pages, depth {scope === "site" ? c.max_depth : s.depth}.</>}</span>
                  </Choice>
                ))}
              </div>
              {scope === "custom" && (
                <Field label="Pages to check (one URL per line)" hint="Each URL must be on the authorized website. Links on these pages are not followed.">
                  <Textarea rows={4} value={customUrls} onChange={(e) => setCustomUrls(e.target.value)} placeholder={`${startOrigin || "https://example.com"}/pricing\n${startOrigin || "https://example.com"}/contact`} />
                </Field>
              )}
            </div>
          </Card>
          <Card title="3. Which devices?">
            <div className="grid grid-cols-2 gap-2 lg:grid-cols-4" role="radiogroup" aria-label="Devices">
              {DEVICES.map((d) => (
                <Choice key={d.id} name="device" selected={device === d.id} onSelect={() => applyDevice(d.id)}>
                  <span className="flex items-center gap-2 font-medium"><d.icon className="size-4" aria-hidden />{d.label}</span>
                </Choice>
              ))}
            </div>
          </Card>
          <Card title="4. How thorough?">
            <div className="grid gap-2 md:grid-cols-3" role="radiogroup" aria-label="Scan mode">
              {MODES.map((m) => (
                <Choice key={m.id} name="scan-mode" selected={scanMode === m.id} onSelect={() => applyMode(m.id)}>
                  <span className="flex items-center gap-2 font-medium">{m.label}{m.id === "smart" && <Badge className="text-[var(--accent)]">Recommended</Badge>}</span>
                  <span className="mt-1 block text-xs text-[var(--muted)]">{m.desc}</span>
                  {m.ai && !enabledProviders.length && <span className="mt-1 block text-[11px] text-amber-700 dark:text-amber-400">No AI provider: runs rule-based only.</span>}
                </Choice>
              ))}
            </div>
          </Card>
          <section className="rounded-xl border border-[var(--border)] bg-[var(--surface)]">
            <button onClick={() => setAdvanced((a) => !a)} aria-expanded={advanced} className="flex w-full items-center justify-between px-4 py-3 text-sm font-semibold">
              Advanced settings <span className="flex items-center gap-2 text-xs font-normal text-[var(--muted)]">limits, browsers, AI, staging login
                <ChevronDown className={cx("size-4 transition-transform", advanced && "rotate-180")} aria-hidden /></span>
            </button>
            {advanced && <div className="space-y-6 border-t border-[var(--border)] p-4">
              <AdvancedSection title="Checks">
                <div className="grid gap-2 sm:grid-cols-2">
                  {(Object.keys(CAT_LABEL) as Cat[]).map((id) => <Checkbox key={id} id={`cat-${id}`} checked={c.categories.includes(id)} onChange={() => toggle("categories", id)}
                    label={CAT_LABEL[id]} description={id === "ai_analysis" && !c.provider_id ? "Requires an AI provider (below)" : undefined} />)}
                </div>
              </AdvancedSection>
              <AdvancedSection title="Limits">
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Field label="Max pages"><Input type="number" min={1} max={5000} value={c.max_pages} disabled={scope === "custom"} onChange={(e) => up({ max_pages: +e.target.value })} /></Field>
                  <Field label="Link depth"><Input type="number" min={0} max={10} value={c.max_depth} disabled={scope === "custom"} onChange={(e) => up({ max_depth: +e.target.value })} /></Field>
                  <Field label="Unique test cases (max)" hint="1 to 10,000. A ceiling, never a quota."><Input type="number" min={1} max={10000} value={c.max_cases} onChange={(e) => up({ max_cases: +e.target.value })} /></Field>
                  <Field label="Executions (max)" hint="Cases × browsers × devices"><Input type="number" min={1} max={100000} value={c.max_executions} onChange={(e) => up({ max_executions: +e.target.value })} /></Field>
                  <Field label="Overall time limit (s)" hint="Per attempt. When reached the scan is saved as partial and can be resumed."><Input type="number" min={30} max={259200} value={c.max_duration_s} onChange={(e) => up({ max_duration_s: +e.target.value })} /></Field>
                  <Field label="Crawl budget (s)" hint="Blank = overall limit"><Input type="number" min={30} value={c.crawl_budget_s} onChange={(e) => up({ crawl_budget_s: e.target.value === "" ? "" : +e.target.value })} /></Field>
                  <Field label="Test budget (s)" hint="Blank = overall limit"><Input type="number" min={30} value={c.execution_budget_s} onChange={(e) => up({ execution_budget_s: e.target.value === "" ? "" : +e.target.value })} /></Field>
                  <Field label="Audit budget (s)" hint="Audits run alongside tests"><Input type="number" min={30} value={c.audit_budget_s} onChange={(e) => up({ audit_budget_s: e.target.value === "" ? "" : +e.target.value })} /></Field>
                  <Field label="Per-test time limit (s)"><Input type="number" min={10} max={1800} value={c.test_timeout_s} onChange={(e) => up({ test_timeout_s: +e.target.value })} /></Field>
                  <Field label="Browser workers" hint="Parallel tests/audits (CPU-aware)"><Input type="number" min={1} max={8} value={c.browser_workers} onChange={(e) => up({ browser_workers: +e.target.value })} /></Field>
                  <Field label="Parallel crawl pages"><Input type="number" min={1} max={6} value={c.concurrency} onChange={(e) => up({ concurrency: +e.target.value })} /></Field>
                  <Field label="Link tests per page"><Input type="number" min={1} max={200} value={c.per_page_link_tests} onChange={(e) => up({ per_page_link_tests: +e.target.value })} /></Field>
                  <Field label="Pages per URL pattern" hint="Element tests per template, e.g. /product/{id}"><Input type="number" min={1} max={1000} value={c.pages_per_template} onChange={(e) => up({ pages_per_template: +e.target.value })} /></Field>
                  <Field label="Page timeout (ms)"><Input type="number" min={3000} max={90000} value={c.page_timeout_ms} onChange={(e) => up({ page_timeout_ms: +e.target.value })} /></Field>
                  <Field label="Delay between pages (ms)"><Input type="number" min={0} max={10000} value={c.request_delay_ms} onChange={(e) => up({ request_delay_ms: +e.target.value })} /></Field>
                  <Field label="Retries (network errors only)"><Input type="number" min={0} max={3} value={c.retries} onChange={(e) => up({ retries: +e.target.value })} /></Field>
                  <Field label="Visual diff threshold"><Input type="number" step="0.005" min={0} max={0.5} value={c.visual_threshold} onChange={(e) => up({ visual_threshold: +e.target.value })} /></Field>
                </div>
                <Field label="Excluded URL patterns (regex, one per line)"><Textarea rows={2} value={c.excluded} onChange={(e) => up({ excluded: e.target.value })} placeholder={"/blog/\n\\?print="} /></Field>
                <Checkbox id="lr" checked={c.long_running} onChange={(v) => up({ long_running: v })} label="Long-running scan"
                  description="Allows time limits over 1 hour. Progress is checkpointed; the scan keeps running in the background worker and can be paused or resumed." />
                <div className="flex flex-wrap gap-4">
                  <Checkbox id="sm" checked={c.use_sitemap} onChange={(v) => up({ use_sitemap: v })} label="Use sitemap.xml (entire-site scope)" />
                  <Checkbox id="fp" checked={c.capture_full_page} onChange={(v) => up({ capture_full_page: v })} label="Full-page screenshots" />
                  <Checkbox id="tr" checked={c.record_trace} onChange={(v) => up({ record_trace: v })} label="Playwright trace per test" />
                  <Checkbox id="vid" checked={c.record_video} onChange={(v) => up({ record_video: v })} label="Video per test" />
                </div>
              </AdvancedSection>
              <AdvancedSection title="Browsers and viewports">
                <div className="flex flex-wrap gap-4">
                  {["chromium", "firefox", "webkit"].map((b) => <Checkbox key={b} id={`b-${b}`} checked={c.browsers.includes(b)} onChange={() => toggle("browsers", b)} label={b[0].toUpperCase() + b.slice(1)} />)}
                </div>
                <div className="grid gap-2 sm:grid-cols-3">
                  {(presets.data?.items || []).map((p) => <Checkbox key={p.name} id={`vp-${p.name}`} checked={c.viewports.includes(p.name)} onChange={() => toggle("viewports", p.name)} label={p.name} description={`${p.width}×${p.height}${p.is_mobile ? " · touch" : ""}`} />)}
                </div>
                <div className="grid gap-4 md:grid-cols-2">
                  <Field label="Custom viewport (optional)" hint="Format 1280x720"><Input value={c.custom_vp} onChange={(e) => up({ custom_vp: e.target.value })} placeholder="1280x720" /></Field>
                  <div className="space-y-2 pt-6">
                    <Checkbox id="land" checked={c.landscape} onChange={(v) => up({ landscape: v })} label="Mobile/tablet in landscape" />
                    <Checkbox id="fav" checked={c.functional_all_viewports} onChange={(v) => up({ functional_all_viewports: v })} label="Run function checks on every device" description="Default: first device only." />
                  </div>
                </div>
                <div className="grid gap-4 md:grid-cols-3">
                  <Field label="CPU slowdown (Chromium)"><Input type="number" min={1} max={8} step={0.5} value={c.cpu_slowdown} onChange={(e) => up({ cpu_slowdown: +e.target.value })} /></Field>
                  <Field label="Network profile (Chromium)"><Select value={c.network} onChange={(e) => up({ network: e.target.value })}><option value="none">No throttling</option><option value="fast4g">Fast 4G</option><option value="slow4g">Slow 4G</option><option value="3g">3G</option></Select></Field>
                  <div className="pt-6"><Checkbox id="lh" checked={c.use_lighthouse} onChange={(v) => up({ use_lighthouse: v })} label="Also run Lighthouse" /></div>
                </div>
              </AdvancedSection>
              <AdvancedSection title="Safety and origins">
                <Field label="Execution mode" htmlFor="mode" hint={isProduction ? "Production websites always use a non-submitting mode." : undefined}>
                  <Select id="mode" value={c.mode} onChange={(e) => up({ mode: e.target.value })}>
                    <option value="read_only">Read-only (default): observe and navigate; writes and submissions blocked</option>
                    <option value="interactive">Authorized interactive: safe UI interactions and typing; still no submissions</option>
                    <option value="staging" disabled={isProduction}>Authenticated staging/sandbox: test accounts, approved state changes only</option>
                  </Select>
                </Field>
                {c.mode === "staging" && <Checkbox id="approve" checked={c.approve_state_changing} onChange={(v) => up({ approve_state_changing: v })}
                  label="Approve state-changing test steps for this run" description="Each state-changing case still needs reviewer approval. Purchases, messages, registrations, password resets, deletions and contact forms are never submitted automatically." />}
                <Field label="Additional authorized origins (optional)" hint="Must also be authorized websites of this project. Other origins are never crawled.">
                  <Input value={c.extra_origins} onChange={(e) => up({ extra_origins: e.target.value })} placeholder="https://cdn.example.com" />
                </Field>
                <Checkbox id="tp" checked={c.allow_third_party_assets} onChange={(v) => up({ allow_third_party_assets: v })} label="Load public third-party assets (fonts, CDNs)" description="Loaded for rendering only; never crawled or tested." />
              </AdvancedSection>
              <AdvancedSection title="AI provider">
                <Field label="AI provider" hint="Without a provider, planning and reports use labelled rule-based fallbacks.">
                  <Select value={c.provider_id} onChange={(e) => { up({ provider_id: e.target.value }); if (e.target.value && !c.categories.includes("ai_analysis")) toggle("categories", "ai_analysis"); }}>
                    <option value="">None (rule-based only)</option>
                    {enabledProviders.map((p) => <option key={p.id} value={p.id}>{p.name} ({p.kind} · {p.model || "no model"}){p.last_test_status ? ` · test ${p.last_test_status}` : ""}</option>)}
                  </Select>
                </Field>
                {c.provider_id && (
                  <>
                    <div className="grid gap-2 sm:grid-cols-3">{AGENTS.map((a) => <Checkbox key={a} id={`ag-${a}`} checked={c.agents.includes(a)} onChange={() => toggle("agents", a)} label={a.replace("_", " ")} />)}</div>
                    <div className="grid gap-4 md:grid-cols-2">
                      <Field label="Max AI-generated cases" hint="Generated in batches of up to 25; stops when scenarios run out"><Input type="number" min={0} max={2000} value={c.max_ai_cases} onChange={(e) => up({ max_ai_cases: +e.target.value })} /></Field>
                      <Field label="AI processing" hint="Where local (Ollama) models run. No automatic paid cloud fallback.">
                        <Select value={c.processing} onChange={(e) => up({ processing: e.target.value })}>
                          <option value="auto">Auto: GPU when it fits, CPU on GPU out-of-memory</option>
                          <option value="gpu">GPU only (skip AI steps if the GPU fails)</option>
                          <option value="cpu">CPU only</option>
                        </Select></Field>
                      <Field label="AI request timeout (s)" hint="Blank = provider setting"><Input type="number" min={10} max={1800} value={c.ai_timeout_s} onChange={(e) => up({ ai_timeout_s: e.target.value === "" ? "" : +e.target.value })} /></Field>
                      <div className="pt-6"><Checkbox id="vision" checked={c.vision} onChange={(v) => up({ vision: v })} label="AI visual review of screenshots" description="Needs a vision-capable model; results are labelled AI-suspected." /></div>
                    </div>
                    <Notice>Page content goes to the model as untrusted, redacted data. Credentials are never sent. AI-generated steps are validated and policy-checked.</Notice>
                  </>
                )}
              </AdvancedSection>
              <AdvancedSection title="Staging login">
                {c.mode !== "staging" ? <p className="text-xs text-[var(--muted)]">Available only in staging mode on a non-production website.</p> : (
                  <div className="space-y-3">
                    <Checkbox id="st" checked={c.staging.enabled} onChange={(v) => up({ staging: { ...c.staging, enabled: v } })} label="Log in with a dedicated test account" description="Encrypted server-side; never logged, shown in events, or sent to AI providers." />
                    {c.staging.enabled && (
                      <div className="grid gap-3 md:grid-cols-2">
                        {(["login_url", "username_selector", "password_selector", "submit_selector", "username"] as const).map((k) => (
                          <Field key={k} label={k.replace(/_/g, " ")}><Input value={c.staging[k]} onChange={(e) => up({ staging: { ...c.staging, [k]: e.target.value } })} /></Field>))}
                        <Field label="password"><Input type="password" autoComplete="off" value={c.staging.password} onChange={(e) => up({ staging: { ...c.staging, password: e.target.value } })} /></Field>
                      </div>
                    )}
                  </div>
                )}
              </AdvancedSection>
            </div>}
          </section>
        </div>
        <aside className="xl:sticky xl:top-0 xl:self-start">
          <Card title="Review">
            <dl className="space-y-2 text-[13px]">
              <Row k="Target">{c.start_url || "-"} {site && <Badge>{site.environment}</Badge>}</Row>
              <Row k="Checks">{c.categories.filter((x) => x !== "ai_analysis" || c.provider_id).map((x) => CAT_LABEL[x as Cat]).join(", ") || "-"}</Row>
              <Row k="Scope">{scope === "custom" ? `${seeds.length} custom URL(s) + start page` : `Up to ${c.max_pages} page(s), link depth ${c.max_depth}`}</Row>
              <Row k="Devices">{vpLabel || "-"} · {c.browsers.join(", ")}</Row>
              <Row k="Depth">{MODES.find((m) => m.id === scanMode)?.label}</Row>
              <Row k="Test cases">up to {Number(c.max_cases).toLocaleString()} unique{pre ? ` · up to ${pre.estimate.executions_max.toLocaleString()} executions (${pre.estimate.matrix_per_case} per case)` : ""}</Row>
              {pre && pre.estimate.audits_max > 0 && <Row k="Audits">up to {pre.estimate.audits_max.toLocaleString()} page × device checks</Row>}
              <Row k="Time limit">{c.max_duration_s >= 3600 ? `${(c.max_duration_s / 3600).toFixed(1)} h` : `${Math.round(c.max_duration_s / 60)} min`}{c.long_running ? " · long-running" : ""}<Hint text="If the limit is reached the scan stops, keeps what it found, and is marked partial. You can resume it with more time." /></Row>
              <Row k="Hardware">{pre ? (pre.hardware.gpu.available ? `${pre.hardware.gpu.name} (${Math.round((pre.hardware.gpu.vram_total_mb || 0) / 1024)} GB)` : "No GPU: AI on CPU") : "checking…"}{pre?.ai.model ? ` · ${pre.ai.model} (${pre.ai.processing})` : ""}</Row>
              <Row k="Mode">{c.mode === "read_only" ? "Read-only" : c.mode === "interactive" ? "Interactive (no submissions)" : "Staging"}</Row>
              <Row k="AI">{c.provider_id ? enabledProviders.find((p) => String(p.id) === c.provider_id)?.name || "provider" : "Not used (rule-based)"}</Row>
            </dl>
            <p className="mt-3 text-xs text-[var(--muted)]">{pre?.estimate.runtime
              ? <>Test time could reach about {Math.round(pre.estimate.runtime.execution_upper_s / 60)} min at most ({pre.estimate.runtime.basis}).</>
              : "No duration estimate yet: there is no measured history for this project, and scan time depends on the website."} {pre?.estimate.note}</p>
            {pre && (pre.checks.length > 0 || pre.warnings.length > 0) && (
              <ul className="mt-2 space-y-1 text-xs" aria-label="Preflight checks">
                {pre.checks.map((ch) => <li key={ch.label} className="flex gap-1.5">{ch.ok ? <span className="text-emerald-600" aria-hidden>✓</span> : <span className="text-amber-600" aria-hidden>!</span>}
                  <span><b>{ch.label}</b> <span className="sr-only">{ch.ok ? "passed" : "needs attention"}</span>: {ch.detail}</span></li>)}
                {pre.warnings.map((w) => <li key={w} className="text-amber-700 dark:text-amber-400">! {w}</li>)}
              </ul>
            )}
            <div className="mt-4 space-y-3 border-t border-[var(--border)] pt-4">
              {problems.length > 0 && <ul className="space-y-1 text-xs text-amber-700 dark:text-amber-400">{problems.map((p) => <li key={p}>• {p}</li>)}</ul>}
              <Checkbox id="confirm" checked={confirm} onChange={setConfirm}
                label={<span className="flex items-center gap-1.5"><ShieldCheck className="size-4" aria-hidden />I am authorized to test this scope</span>} />
              <ErrorBox error={error} />
              <Button variant="primary" className="w-full" loading={busy} disabled={!confirm || problems.length > 0} onClick={launch} icon={<Rocket className="size-4" />}>Launch scan</Button>
            </div>
          </Card>
        </aside>
      </div>
    </RequireProject>
  );
}

function AdvancedSection({ title, children }: { title: string; children: ReactNode }) {
  return <fieldset className="space-y-3"><legend className="mb-2 text-xs font-semibold tracking-wide text-[var(--muted)] uppercase">{title}</legend>{children}</fieldset>;
}
function Row({ k, children }: { k: string; children: ReactNode }) {
  return <div className="grid grid-cols-[84px_1fr] gap-2"><dt className="text-[var(--muted)]">{k}</dt><dd className="min-w-0 break-words">{children}</dd></div>;
}
