import { ArrowLeft, ArrowRight, Rocket } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { RequireProject } from "../components/pickers";
import { Badge, Button, Card, Checkbox, ErrorBox, Field, Input, Notice, PageHeader, Select, Textarea, cx, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp, useCurrentProject } from "../lib/app-state";
import { useApi } from "../lib/hooks";
import type { Run } from "../lib/types";

interface Preset { name: string; width: number; height: number; is_mobile: boolean; has_touch: boolean }
interface Provider { id: number; name: string; kind: string; model: string; vision_model: string; enabled: boolean; last_test_status?: string }

const STEPS = ["Project & URL", "Authorization & scope", "Categories", "Browsers & viewports", "AI agents", "Staging account", "Limits & exclusions", "Review & launch"];
const CATS = [["functional", "Functional", "Navigation, links, forms validation, tabs, dialogs, history"], ["responsive", "Responsive", "Layout geometry: overflow, overlap, clipping, touch targets"],
  ["visual", "Visual", "Screenshots and baseline comparison"], ["accessibility", "Accessibility", "axe-core automated checks (WCAG subset)"],
  ["performance", "Performance", "Lab metrics: LCP, CLS, FCP, TBT, requests"], ["ai_analysis", "AI analysis", "Provider-backed agents (requires an AI provider)"]] as const;
const AGENTS = ["discovery", "planning", "generation", "defect_analysis", "reporting", "regression", "self_healing"];

export default function NewAssessment() {
  const project = useCurrentProject();
  const { refreshProjects } = useApp();
  const toast = useToast();
  const nav = useNavigate();
  const presets = useApi<{ items: Preset[] }>("viewport-presets");
  const providers = useApi<{ items: Provider[] }>("ai/providers");
  const [advanced, setAdvanced] = useState(false);
  const [step, setStep] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [c, setC] = useState({
    start_url: "", extra_origins: "", mode: "read_only", categories: ["functional", "responsive", "visual", "accessibility", "performance"] as string[],
    browsers: ["chromium"] as string[], viewports: ["Desktop 1440", "Tablet 768", "Mobile 390"], custom_vp: "", landscape: false,
    provider_id: "" as string, agents: ["discovery", "planning", "generation", "defect_analysis", "reporting", "regression"], vision: false, max_ai_cases: 8,
    max_pages: 10, max_depth: 2, max_duration_s: 600, concurrency: 2, request_delay_ms: 0, page_timeout_ms: 20000, excluded: "",
    use_sitemap: true, allow_third_party_assets: true, capture_full_page: true, record_trace: false, record_video: false, retries: 1,
    visual_threshold: 0.01, cpu_slowdown: 1, network: "none", use_lighthouse: false, functional_all_viewports: false,
    approve_state_changing: false, staging: { enabled: false, login_url: "", username_selector: "#username", password_selector: "#password", submit_selector: "button[type=submit]", username: "", password: "" },
  });
  useEffect(() => {
    if (project && !c.start_url && project.websites[0]) setC((x) => ({ ...x, start_url: project.websites[0].origin + "/" }));
  }, [project, c.start_url]);
  const up = (patch: Partial<typeof c>) => setC((x) => ({ ...x, ...patch }));
  const toggle = (key: "categories" | "browsers" | "viewports" | "agents", v: string) => up({ [key]: c[key].includes(v) ? c[key].filter((y) => y !== v) : [...c[key], v] } as Partial<typeof c>);
  const authorizedOrigins = project?.websites.filter((w) => w.authorized).map((w) => w.origin) || [];
  const startOrigin = useMemo(() => { try { return new URL(c.start_url).origin; } catch { return null; } }, [c.start_url]);
  const isStagingEnv = project?.websites.find((w) => w.origin === startOrigin)?.environment !== "production";

  const buildConfig = () => {
    const vps = (presets.data?.items || []).filter((p) => c.viewports.includes(p.name))
      .map((p) => ({ name: p.name, width: p.width, height: p.height, is_mobile: p.is_mobile, has_touch: p.has_touch, landscape: c.landscape && p.is_mobile }));
    const m = c.custom_vp.match(/^\s*(\d{3,4})\s*[x×]\s*(\d{3,4})\s*$/);
    if (m) vps.push({ name: `Custom ${m[1]}x${m[2]}`, width: +m[1], height: +m[2], is_mobile: +m[1] < 800, has_touch: +m[1] < 800, landscape: false });
    const cats = c.provider_id ? c.categories : c.categories.filter((x) => x !== "ai_analysis");
    return {
      start_url: c.start_url.trim(), allowed_origins: c.extra_origins.split(/[\s,]+/).filter(Boolean), mode: c.mode, categories: cats,
      browsers: c.browsers, viewports: vps, max_pages: +c.max_pages, max_depth: +c.max_depth, max_duration_s: +c.max_duration_s, concurrency: +c.concurrency,
      request_delay_ms: +c.request_delay_ms, page_timeout_ms: +c.page_timeout_ms, excluded_patterns: c.excluded.split("\n").map((s) => s.trim()).filter(Boolean),
      use_sitemap: c.use_sitemap, allow_third_party_assets: c.allow_third_party_assets, capture_full_page: c.capture_full_page,
      record_trace: c.record_trace, record_video: c.record_video, retries: +c.retries, visual_threshold: +c.visual_threshold,
      functional_all_viewports: c.functional_all_viewports, approve_state_changing: c.mode === "staging" && c.approve_state_changing,
      performance: { cpu_slowdown: +c.cpu_slowdown, network: c.network, use_lighthouse: c.use_lighthouse },
      ai: { provider_id: c.provider_id ? Number(c.provider_id) : null, agents: c.agents, vision: c.vision, max_ai_cases: +c.max_ai_cases },
    };
  };

  const launch = async () => {
    if (!project) return;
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
      toast("success", `Assessment #${run.id} queued`);
      await refreshProjects();
      nav(`/live?run=${run.id}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const sections: Record<number, React.ReactNode> = {
    0: (
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Project"><Input value={project?.name || ""} disabled /></Field>
        <Field label="Start URL" htmlFor="start" hint={authorizedOrigins.length ? `Authorized origins: ${authorizedOrigins.join(", ")}` : "No authorized website yet — add one under Projects."}>
          <Input id="start" type="url" required value={c.start_url} onChange={(e) => up({ start_url: e.target.value })} placeholder="https://staging.example.com/" />
        </Field>
      </div>
    ),
    1: (
      <div className="space-y-4">
        <Field label="Execution mode" htmlFor="mode">
          <Select id="mode" value={c.mode} onChange={(e) => up({ mode: e.target.value })}>
            <option value="read_only">Read-only (default): observe and navigate safely; writes and submissions blocked</option>
            <option value="interactive">Authorized interactive: safe UI interactions and typing; still no submissions</option>
            <option value="staging" disabled={!isStagingEnv}>Authenticated staging/sandbox: test accounts, approved state changes only</option>
          </Select>
        </Field>
        {c.mode === "staging" && <Checkbox id="approve" checked={c.approve_state_changing} onChange={(v) => up({ approve_state_changing: v })}
          label="Approve state-changing test steps for this run" description="Each state-changing case still requires reviewer approval. Purchases, messages, registrations, password resets, deletions and contact forms are never submitted automatically." />}
        <Field label="Additional authorized origins (optional)" hint="Must also be authorized websites of this project. Other origins are never crawled.">
          <Input value={c.extra_origins} onChange={(e) => up({ extra_origins: e.target.value })} placeholder="https://cdn.example.com" />
        </Field>
        <Checkbox id="tp" checked={c.allow_third_party_assets} onChange={(v) => up({ allow_third_party_assets: v })} label="Load public third-party assets (fonts, CDNs)" description="Loaded for rendering only; never crawled or tested. Private/metadata destinations are always blocked." />
      </div>
    ),
    2: (
      <div className="grid gap-2 sm:grid-cols-2">
        {CATS.map(([id, label, desc]) => <Checkbox key={id} id={`cat-${id}`} checked={c.categories.includes(id)} onChange={() => toggle("categories", id)} label={label} description={desc} />)}
      </div>
    ),
    3: (
      <div className="space-y-4">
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
            <Checkbox id="fav" checked={c.functional_all_viewports} onChange={(v) => up({ functional_all_viewports: v })} label="Run functional cases on every viewport" description="Default: first viewport only (responsive checks always run on all)." />
          </div>
        </div>
      </div>
    ),
    4: (
      <div className="space-y-4">
        <Field label="AI provider" hint="Without a provider, agents use labelled deterministic fallbacks. Non-AI testing always works.">
          <Select value={c.provider_id} onChange={(e) => { up({ provider_id: e.target.value }); if (e.target.value && !c.categories.includes("ai_analysis")) toggle("categories", "ai_analysis"); }}>
            <option value="">None — deterministic only</option>
            {(providers.data?.items || []).filter((p) => p.enabled).map((p) => <option key={p.id} value={p.id}>{p.name} ({p.kind} · {p.model || "no model"}){p.last_test_status ? ` · test ${p.last_test_status}` : ""}</option>)}
          </Select>
        </Field>
        {c.provider_id && (
          <>
            <div className="grid gap-2 sm:grid-cols-3">{AGENTS.map((a) => <Checkbox key={a} id={`ag-${a}`} checked={c.agents.includes(a)} onChange={() => toggle("agents", a)} label={a.replace("_", " ")} />)}</div>
            <div className="grid gap-4 md:grid-cols-2">
              <Field label="Max AI-generated cases"><Input type="number" min={0} max={50} value={c.max_ai_cases} onChange={(e) => up({ max_ai_cases: +e.target.value })} /></Field>
              <div className="pt-6"><Checkbox id="vision" checked={c.vision} onChange={(v) => up({ vision: v })} label="Vision analysis of screenshots" description="Requires a vision-capable model; findings are labelled AI-suspected." /></div>
            </div>
            <Notice>Website content is sent to the model as untrusted data (redacted). AI-generated steps are schema-validated and policy-checked; unsafe steps are rejected and logged.</Notice>
          </>
        )}
      </div>
    ),
    5: c.mode !== "staging" ? <Notice>Test accounts are only used in staging mode against a non-production website.</Notice> : (
      <div className="space-y-3">
        <Checkbox id="st" checked={c.staging.enabled} onChange={(v) => up({ staging: { ...c.staging, enabled: v } })} label="Log in with a dedicated test account" description="Credentials are encrypted server-side, never logged and never sent to AI providers." />
        {c.staging.enabled && (
          <div className="grid gap-3 md:grid-cols-2">
            {(["login_url", "username_selector", "password_selector", "submit_selector", "username"] as const).map((k) => (
              <Field key={k} label={k.replace(/_/g, " ")}><Input value={c.staging[k]} onChange={(e) => up({ staging: { ...c.staging, [k]: e.target.value } })} /></Field>))}
            <Field label="password"><Input type="password" autoComplete="off" value={c.staging.password} onChange={(e) => up({ staging: { ...c.staging, password: e.target.value } })} /></Field>
          </div>
        )}
      </div>
    ),
    6: (
      <div className="space-y-4">
        <div className="grid gap-4 md:grid-cols-4">
          <Field label="Max pages"><Input type="number" min={1} max={200} value={c.max_pages} onChange={(e) => up({ max_pages: +e.target.value })} /></Field>
          <Field label="Max depth"><Input type="number" min={0} max={6} value={c.max_depth} onChange={(e) => up({ max_depth: +e.target.value })} /></Field>
          <Field label="Max duration (s)"><Input type="number" min={30} max={3600} value={c.max_duration_s} onChange={(e) => up({ max_duration_s: +e.target.value })} /></Field>
          <Field label="Concurrency"><Input type="number" min={1} max={6} value={c.concurrency} onChange={(e) => up({ concurrency: +e.target.value })} /></Field>
          <Field label="Delay between pages (ms)"><Input type="number" min={0} max={10000} value={c.request_delay_ms} onChange={(e) => up({ request_delay_ms: +e.target.value })} /></Field>
          <Field label="Page timeout (ms)"><Input type="number" min={3000} max={90000} value={c.page_timeout_ms} onChange={(e) => up({ page_timeout_ms: +e.target.value })} /></Field>
          <Field label="Retries"><Input type="number" min={0} max={3} value={c.retries} onChange={(e) => up({ retries: +e.target.value })} /></Field>
          <Field label="Visual diff threshold"><Input type="number" step="0.005" min={0} max={0.5} value={c.visual_threshold} onChange={(e) => up({ visual_threshold: +e.target.value })} /></Field>
        </div>
        <Field label="Excluded URL patterns (regex, one per line)"><Textarea rows={3} value={c.excluded} onChange={(e) => up({ excluded: e.target.value })} placeholder={"/blog/\n\\?print="} /></Field>
        <div className="grid gap-4 md:grid-cols-3">
          <Field label="CPU slowdown (Chromium)"><Input type="number" min={1} max={8} step={0.5} value={c.cpu_slowdown} onChange={(e) => up({ cpu_slowdown: +e.target.value })} /></Field>
          <Field label="Network profile (Chromium)"><Select value={c.network} onChange={(e) => up({ network: e.target.value })}><option value="none">No throttling</option><option value="fast4g">Fast 4G</option><option value="slow4g">Slow 4G</option><option value="3g">3G</option></Select></Field>
          <div className="space-y-2 pt-6"><Checkbox id="lh" checked={c.use_lighthouse} onChange={(v) => up({ use_lighthouse: v })} label="Also run Lighthouse" description="Runs outside TestPilot's request interception; only for already-authorized URLs." /></div>
        </div>
        <div className="flex flex-wrap gap-4">
          <Checkbox id="sm" checked={c.use_sitemap} onChange={(v) => up({ use_sitemap: v })} label="Use sitemap.xml" />
          <Checkbox id="fp" checked={c.capture_full_page} onChange={(v) => up({ capture_full_page: v })} label="Full-page screenshots" />
          <Checkbox id="tr" checked={c.record_trace} onChange={(v) => up({ record_trace: v })} label="Playwright trace per test" />
          <Checkbox id="vid" checked={c.record_video} onChange={(v) => up({ record_video: v })} label="Video per test" />
        </div>
      </div>
    ),
    7: (
      <div className="space-y-3">
        <pre className="scroll-thin max-h-80 overflow-auto rounded-lg bg-[var(--surface-2)] p-3 text-xs">{JSON.stringify(buildConfig(), null, 2)}</pre>
        <Checkbox id="confirm" checked={confirm} onChange={setConfirm} label="I confirm I am authorized to test this scope with the selected mode." />
      </div>
    ),
  };
  const visible = advanced ? STEPS.map((_, i) => i) : [0, 2, 3, 7];
  const pos = visible.indexOf(step);
  return (
    <RequireProject>
      <PageHeader title="New assessment" description="Configure a bounded, authorized assessment. Defaults are a small same-origin, read-only crawl."
        actions={<div className="flex rounded-lg border border-[var(--border)] p-0.5 text-sm">
          {["Quick", "Advanced"].map((m) => <button key={m} onClick={() => { setAdvanced(m === "Advanced"); setStep(0); }}
            className={cx("rounded-md px-3 py-1", (m === "Advanced") === advanced ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--muted)]")}>{m}</button>)}
        </div>} />
      <div className="grid gap-4 lg:grid-cols-[220px_1fr]">
        <ol className="flex gap-1 overflow-x-auto lg:flex-col">
          {visible.map((i, n) => (
            <li key={i}><button onClick={() => setStep(i)} className={cx("flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm whitespace-nowrap",
              i === step ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]" : "text-[var(--muted)] hover:bg-[var(--surface-2)]")}>
              <Badge>{n + 1}</Badge>{STEPS[i]}</button></li>
          ))}
        </ol>
        <Card title={STEPS[step]}>
          {sections[step]}
          <div className="mt-5 space-y-3">
            <ErrorBox error={error} />
            <div className="flex justify-between">
              <Button disabled={pos <= 0} onClick={() => setStep(visible[pos - 1])} icon={<ArrowLeft className="size-4" />}>Back</Button>
              {pos < visible.length - 1 ? <Button variant="primary" onClick={() => setStep(visible[pos + 1])}>Next <ArrowRight className="size-4" /></Button>
                : <Button variant="primary" loading={busy} disabled={!confirm || !c.start_url || !c.browsers.length || !c.viewports.length && !c.custom_vp} onClick={launch} icon={<Rocket className="size-4" />}>Launch assessment</Button>}
            </div>
          </div>
        </Card>
      </div>
    </RequireProject>
  );
}
