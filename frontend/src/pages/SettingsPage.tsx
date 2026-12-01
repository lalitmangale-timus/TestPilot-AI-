import { useEffect, useState } from "react";
import { Badge, Button, Card, ErrorBox, Field, Input, KeyValue, Loading, Notice, PageHeader, Select, Tabs, Textarea, useToast } from "../components/ui";
import { HardwareDetails } from "../components/HardwarePanel";
import { api, evidenceUrl } from "../lib/api";
import { useApp } from "../lib/app-state";
import { useApi } from "../lib/hooks";

interface Sys { environment: string; registration_open: boolean; worker_mode: string; max_concurrent_runs: number; scheduler_enabled: boolean; hard_limits: Record<string, number>;
  internal_allowlist: string[]; storage_quota_mb: number; evidence_retention_days: number; database: string; severity_rules: unknown[]; severity_rules_customized: boolean; note: string;
  engines: { axe_core: string; lighthouse_available: boolean; ollama: { available: boolean; models: string[]; base_url: string } } }

export default function SettingsPage() {
  const { me, theme, setTheme, can, refreshMe } = useApp();
  const toast = useToast();
  const [tab, setTab] = useState<"profile" | "organization" | "severity" | "system" | "hardware">(() => (new URLSearchParams(window.location.search).get("tab") === "hardware" ? "hardware" : "profile"));
  const sys = useApi<Sys>("settings");
  const browsers = useApi<Record<string, { available: boolean; version?: string; error?: string }>>(tab === "system" ? "system/browsers" : null, [tab]);
  const [name, setName] = useState(me?.name || "");
  const [pw, setPw] = useState({ current_password: "", new_password: "" });
  const [org, setOrg] = useState({ name: me?.organization.name || "", primary_color: me?.organization.branding.primary_color || "#3b5bdb", report_title: me?.organization.branding.report_title || "" });
  const [rules, setRules] = useState("");
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (sys.data) setRules(JSON.stringify(sys.data.severity_rules, null, 2)); }, [sys.data]);
  const run = async (fn: () => Promise<unknown>, ok: string) => { setErr(null); try { await fn(); toast("success", ok); } catch (e) { setErr((e as Error).message); } };
  const uploadLogo = async (f: File) => { const fd = new FormData(); fd.append("file", f); await run(() => api("org/logo", { form: fd }), "Logo uploaded"); await refreshMe(); };
  return (
    <>
      <PageHeader title="Settings" />
      <Tabs value={tab} onChange={setTab} items={[{ id: "profile", label: "Profile" }, { id: "organization", label: "Organization & branding" }, { id: "severity", label: "Severity rules" }, { id: "system", label: "System" }, { id: "hardware", label: "AI & Hardware" }]} />
      <ErrorBox error={err} />
      {tab === "hardware" && <HardwareDetails />}
      {tab === "profile" && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Profile and appearance">
            <div className="space-y-3">
              <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
              <Button onClick={() => run(async () => { await api("auth/me", { method: "PATCH", body: { name } }); await refreshMe(); }, "Profile saved")}>Save name</Button>
              <Field label="Theme" hint="Saved to your account."><Select value={theme} onChange={(e) => setTheme(e.target.value as "light" | "dark" | "system")}><option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option></Select></Field>
            </div>
          </Card>
          <Card title="Change password">
            <div className="space-y-3">
              <Field label="Current password"><Input type="password" autoComplete="current-password" value={pw.current_password} onChange={(e) => setPw({ ...pw, current_password: e.target.value })} /></Field>
              <Field label="New password" hint="At least 10 characters, mixed case and a digit. Other sessions are signed out."><Input type="password" autoComplete="new-password" value={pw.new_password} onChange={(e) => setPw({ ...pw, new_password: e.target.value })} /></Field>
              <Button onClick={() => run(async () => { await api("auth/change-password", { body: pw }); setPw({ current_password: "", new_password: "" }); }, "Password changed")}>Change password</Button>
            </div>
          </Card>
        </div>
      )}
      {tab === "organization" && (
        <Card title="Organization and report branding">
          {!can("org.manage") ? <Notice>Only administrators can change organization settings.</Notice> : (
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-3">
                <Field label="Organization name"><Input value={org.name} onChange={(e) => setOrg({ ...org, name: e.target.value })} /></Field>
                <Field label="Report title"><Input value={org.report_title} onChange={(e) => setOrg({ ...org, report_title: e.target.value })} placeholder="Software Quality Assessment" /></Field>
                <Field label="Report accent colour"><Input type="color" value={org.primary_color} onChange={(e) => setOrg({ ...org, primary_color: e.target.value })} className="h-10 w-24 p-1" /></Field>
                <Button variant="primary" onClick={() => run(async () => { await api("org", { method: "PATCH", body: { name: org.name, branding: { primary_color: org.primary_color, report_title: org.report_title } } }); await refreshMe(); }, "Organization saved")}>Save</Button>
              </div>
              <div className="space-y-2">
                <Field label="Logo (PNG/JPEG, max 2 MB)"><input type="file" accept="image/png,image/jpeg" onChange={(e) => e.target.files?.[0] && uploadLogo(e.target.files[0])} aria-label="Upload logo" /></Field>
                {me?.organization.branding.logo_evidence_id && <img src={evidenceUrl(me.organization.branding.logo_evidence_id)} alt="Organization logo" className="max-h-16 rounded border border-[var(--border)] p-1" />}
              </div>
            </div>
          )}
        </Card>
      )}
      {tab === "severity" && (
        <Card title="Severity rules" subtitle="First matching rule wins. Match keys: category, subtype, impact, source. Manual overrides on defects are kept."
          actions={sys.data && <Badge>{sys.data.severity_rules_customized ? "customized" : "defaults"}</Badge>}>
          <Textarea rows={20} value={rules} onChange={(e) => setRules(e.target.value)} readOnly={!can("settings.manage")} aria-label="Severity rules JSON" />
          {can("settings.manage") && <div className="mt-3 flex gap-2">
            <Button variant="primary" onClick={() => run(async () => { await api("settings/severity-rules", { method: "PUT", body: { rules: JSON.parse(rules) } }); sys.reload(); }, "Rules saved")}>Save rules</Button>
            <Button onClick={() => run(async () => { await api("settings/severity-rules", { method: "PUT", body: { reset: true } }); sys.reload(); }, "Rules reset to defaults")}>Reset to defaults</Button>
          </div>}
        </Card>
      )}
      {tab === "system" && (sys.loading ? <Loading /> : sys.data && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Server configuration" subtitle={sys.data.note}>
            <KeyValue items={[["Environment", sys.data.environment], ["Database", sys.data.database], ["Worker", `${sys.data.worker_mode} · max ${sys.data.max_concurrent_runs} concurrent runs`],
              ["Scheduler", sys.data.scheduler_enabled ? "enabled" : "disabled"], ["Self-registration", sys.data.registration_open ? "open" : "closed"],
              ["Hard limits", Object.entries(sys.data.hard_limits).map(([k, v]) => `${k} ${v}`).join(", ")], ["Internal allowlist", sys.data.internal_allowlist.join(", ") || "none (private addresses blocked)"],
              ["Storage", `${sys.data.storage_quota_mb} MB per project · ${sys.data.evidence_retention_days} days retention`]]} />
          </Card>
          <Card title="Engines">
            <KeyValue items={[["axe-core", sys.data.engines.axe_core], ["Lighthouse", sys.data.engines.lighthouse_available ? "available" : "not installed"],
              ["Ollama", sys.data.engines.ollama.available ? `${sys.data.engines.ollama.base_url} · ${sys.data.engines.ollama.models.join(", ")}` : "not reachable"],
              ...Object.entries(browsers.data || {}).map(([b, v]) => [b, v.available ? `available ${v.version}` : `unavailable: ${v.error}`] as [string, string])]} />
            {browsers.loading && <Loading label="Checking browsers" />}
          </Card>
        </div>
      ))}
    </>
  );
}
