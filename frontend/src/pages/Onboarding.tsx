import { ArrowLeft, ArrowRight, CheckCircle2, Globe, Rocket, ShieldCheck } from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button, Card, Checkbox, ErrorBox, Field, Input, Notice, PageHeader, Textarea, cx } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import type { Project } from "../lib/types";
import { SCAN_TYPES } from "./NewAssessment";

const STEPS = ["Project", "Website", "Scan goal"];
const ENVS = [
  { id: "production", label: "Production", hint: "Live site. Scans stay read-only." },
  { id: "staging", label: "Staging", hint: "Pre-release copy of the site." },
  { id: "sandbox", label: "Sandbox", hint: "Disposable test environment." },
];

/** Short guided setup for a first (or additional) project. Reuses the existing project and website APIs. */
export default function Onboarding() {
  const { refreshProjects, setProjectId, can, projects } = useApp();
  const nav = useNavigate();
  const [step, setStep] = useState(0);
  const [firstProject] = useState(() => projects.length === 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [f, setF] = useState({ name: "", description: "", url: "", environment: "staging", note: "", confirm: false, goal: "quick" });
  const up = (p: Partial<typeof f>) => setF((x) => ({ ...x, ...p }));
  const urlOk = /^https?:\/\/[^\s/]+/i.test(f.url.trim());

  if (!can("project.create")) {
    return (
      <>
        <PageHeader title="Get started" />
        <Notice tone="warning">Your role cannot create projects. Ask an administrator or QA manager to add you to a project.</Notice>
      </>
    );
  }

  const createProject = async () => {
    setBusy(true); setError(null);
    try {
      // reuse the project if it was already created in this session (e.g. user went back a step)
      const p = project ?? await api<Project>("projects", { body: { name: f.name.trim(), description: f.description.trim() } });
      setProject(p);
      setProjectId(p.id);
      await refreshProjects();
      setStep(1);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const addWebsite = async () => {
    if (!project) return;
    setBusy(true); setError(null);
    try {
      const already = project.websites.some((w) => f.url.trim().startsWith(w.origin));
      if (!already) {
        const p = await api<Project>(`projects/${project.id}/websites`, {
          body: { url: f.url.trim(), environment: f.environment, authorization_note: f.note.trim(), confirm_authorized: f.confirm } });
        setProject(p);
      }
      await refreshProjects();
      setStep(2);
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const start = () => {
    const url = encodeURIComponent(f.url.trim());
    nav(`/scan/new?type=${f.goal}&url=${url}`);
  };

  return (
    <>
      <PageHeader title={firstProject ? "Welcome to TestPilot AI" : "Add a project"}
        description="Three short steps: name your project, add the website you are allowed to test, then pick what to check first." />
      <ol className="mb-4 flex flex-wrap gap-2" aria-label="Setup progress">
        {STEPS.map((s, i) => (
          <li key={s} aria-current={i === step ? "step" : undefined}
            className={cx("flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs",
              i === step ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]" : i < step ? "border-[var(--border)] text-[var(--text)]" : "border-dashed border-[var(--border)] text-[var(--muted)]")}>
            {i < step ? <CheckCircle2 className="size-3.5" aria-hidden /> : <span className="tabular-nums">{i + 1}</span>}{s}
          </li>
        ))}
      </ol>
      <Card className="max-w-2xl">
        {step === 0 && (
          <div className="space-y-4">
            <Field label="Project name" htmlFor="ob-name" hint="Usually the product or website name.">
              <Input id="ob-name" autoFocus value={f.name} onChange={(e) => up({ name: e.target.value })} placeholder="Customer portal" maxLength={200} />
            </Field>
            <Field label="Description (optional)"><Textarea rows={2} value={f.description} onChange={(e) => up({ description: e.target.value })} /></Field>
            <ErrorBox error={error} />
            <div className="flex justify-end">
              <Button variant="primary" loading={busy} disabled={f.name.trim().length < 2} onClick={createProject}>
                {project ? "Continue" : "Create project"} <ArrowRight className="size-4" aria-hidden />
              </Button>
            </div>
          </div>
        )}
        {step === 1 && (
          <div className="space-y-4">
            <Field label="Website URL" htmlFor="ob-url" hint="TestPilot only visits pages on this website's origin.">
              <Input id="ob-url" type="url" autoFocus value={f.url} onChange={(e) => up({ url: e.target.value })} placeholder="https://staging.example.com" />
            </Field>
            {f.url && !urlOk && <p className="text-xs text-red-600 dark:text-red-400">Enter a full address starting with http:// or https://</p>}
            <fieldset>
              <legend className="mb-1.5 text-[13px] font-medium">Environment</legend>
              <div className="grid gap-2 sm:grid-cols-3">
                {ENVS.map((e) => (
                  <label key={e.id} className={cx("cursor-pointer rounded-lg border p-3 text-sm", f.environment === e.id ? "border-[var(--accent)] bg-[var(--accent-soft)]" : "border-[var(--border)] hover:bg-[var(--surface-2)]")}>
                    <input type="radio" name="env" className="sr-only" checked={f.environment === e.id} onChange={() => up({ environment: e.id })} />
                    <span className="flex items-center gap-1.5 font-medium"><Globe className="size-3.5" aria-hidden />{e.label}</span>
                    <span className="mt-0.5 block text-xs text-[var(--muted)]">{e.hint}</span>
                  </label>
                ))}
              </div>
            </fieldset>
            <Field label="Who authorized testing?" hint="For example: 'Owner Jane Doe, ticket QA-123'. Stored in the audit log.">
              <Input value={f.note} onChange={(e) => up({ note: e.target.value })} />
            </Field>
            <Checkbox id="ob-confirm" checked={f.confirm} onChange={(v) => up({ confirm: v })}
              label={<span className="flex items-center gap-1.5"><ShieldCheck className="size-4" aria-hidden />I am authorized to test this website</span>}
              description="Private, loopback and cloud-metadata addresses are always blocked." />
            <ErrorBox error={error} />
            <div className="flex justify-between">
              <Button onClick={() => setStep(0)} icon={<ArrowLeft className="size-4" />}>Back</Button>
              <Button variant="primary" loading={busy} disabled={!urlOk || !f.confirm || f.note.trim().length < 3} onClick={addWebsite}>
                Add website <ArrowRight className="size-4" aria-hidden />
              </Button>
            </div>
          </div>
        )}
        {step === 2 && (
          <div className="space-y-4">
            <p className="text-sm">Project <b>{project?.name}</b> is ready. What would you like to check first? You can change this on the next screen.</p>
            <div className="grid gap-2 sm:grid-cols-2">
              {SCAN_TYPES.filter((t) => t.id !== "full_ai").map((t) => (
                <label key={t.id} className={cx("cursor-pointer rounded-lg border p-3 text-sm", f.goal === t.id ? "border-[var(--accent)] bg-[var(--accent-soft)]" : "border-[var(--border)] hover:bg-[var(--surface-2)]")}>
                  <input type="radio" name="goal" className="sr-only" checked={f.goal === t.id} onChange={() => up({ goal: t.id })} />
                  <span className="flex items-center gap-1.5 font-medium"><t.icon className="size-4" aria-hidden />{t.label}</span>
                  <span className="mt-0.5 block text-xs text-[var(--muted)]">{t.desc}</span>
                </label>
              ))}
            </div>
            <div className="flex justify-between">
              <Button onClick={() => setStep(1)} icon={<ArrowLeft className="size-4" />}>Back</Button>
              <Button variant="primary" onClick={start} icon={<Rocket className="size-4" />}>Set up scan</Button>
            </div>
          </div>
        )}
      </Card>
    </>
  );
}
