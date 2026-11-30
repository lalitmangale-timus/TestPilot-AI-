import { Globe, KeyRound, Plus, ShieldCheck, Trash2, UserPlus } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Checkbox, EmptyState, ErrorBox, Field, Input, Modal, Notice, PageHeader, RunStatus, Select, Table, Td, Textarea, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Project } from "../lib/types";

export default function Projects() {
  const { projects, refreshProjects, setProjectId, projectId, can } = useApp();
  const toast = useToast();
  const [creating, setCreating] = useState(false);
  const [form, setForm] = useState({ name: "", description: "" });
  const [error, setError] = useState<string | null>(null);
  const create = async () => {
    setError(null);
    try {
      const p = await api<Project>("projects", { body: form });
      await refreshProjects();
      setProjectId(p.id);
      setCreating(false);
      setForm({ name: "", description: "" });
      toast("success", "Project created");
    } catch (e) { setError((e as Error).message); }
  };
  const current = projects.find((p) => p.id === projectId);
  return (
    <>
      <PageHeader title="Projects" description="Each project owns its authorized websites, members, runs, test cases and defects."
        actions={can("project.create") && <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setCreating(true)}>New project</Button>} />
      {projects.length ? (
        <Card>
          <Table head={["Project", "Websites", "Last run", "Runs", "Open defects", ""]}>
            {projects.map((p) => (
              <tr key={p.id} className={p.id === projectId ? "bg-[var(--accent-soft)]/40" : ""}>
                <Td><div className="font-medium">{p.name}</div><div className="text-xs text-[var(--muted)]">{p.description}</div></Td>
                <Td>{p.websites.map((w) => <div key={w.id} className="text-xs">{w.origin} <Badge>{w.environment}</Badge></div>)}</Td>
                <Td>{p.last_run ? <span className="flex items-center gap-2"><RunStatus status={p.last_run.status} /><span className="text-xs">{fmtDate(p.last_run.created_at)}</span></span> : "-"}</Td>
                <Td className="tabular-nums">{p.runs}</Td><Td className="tabular-nums">{p.open_findings}</Td>
                <Td><Button size="sm" onClick={() => setProjectId(p.id)} disabled={p.id === projectId}>{p.id === projectId ? "Selected" : "Select"}</Button></Td>
              </tr>
            ))}
          </Table>
        </Card>
      ) : <EmptyState title="No projects yet">Create a project to begin.</EmptyState>}
      {current && <ProjectDetail project={current} />}
      <Modal open={creating} onClose={() => setCreating(false)} title="New project"
        footer={<><Button onClick={() => setCreating(false)}>Cancel</Button><Button variant="primary" onClick={create} disabled={form.name.length < 2}>Create</Button></>}>
        <div className="space-y-3">
          <Field label="Name" htmlFor="pname"><Input id="pname" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Description"><Textarea rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></Field>
          <ErrorBox error={error} />
        </div>
      </Modal>
    </>
  );
}

function ProjectDetail({ project }: { project: Project }) {
  const { refreshProjects, can } = useApp();
  const toast = useToast();
  const members = useApi<{ items: { user_id: number; email: string; name: string; role: string }[] }>(`projects/${project.id}/members`, [project.id]);
  const users = useApi<{ items: { id: number; email: string; name: string }[]; roles: string[] }>("users");
  const storage = useApi<{ used_bytes: number; quota_bytes: number; retention_days: number }>(`projects/${project.id}/storage`, [project.id]);
  const [site, setSite] = useState({ url: "", environment: "staging", authorization_note: "", confirm_authorized: false });
  const [member, setMember] = useState({ user_id: "", role: "QA Engineer" });
  const [token, setToken] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const manage = can("project.manage") || can("project.create");
  const addSite = async () => {
    setError(null);
    try {
      await api(`projects/${project.id}/websites`, { body: site });
      setSite({ url: "", environment: "staging", authorization_note: "", confirm_authorized: false });
      await refreshProjects();
      toast("success", "Website authorized");
    } catch (e) { setError((e as Error).message); }
  };
  const removeSite = async (id: number) => {
    if (!confirm("Remove this authorized website? Future runs against it will be rejected.")) return;
    await api(`projects/${project.id}/websites/${id}`, { method: "DELETE" });
    await refreshProjects();
  };
  const addMember = async () => {
    try { await api(`projects/${project.id}/members`, { method: "PUT", body: { user_id: Number(member.user_id), role: member.role } }); members.reload(); toast("success", "Member saved"); }
    catch (e) { toast("error", (e as Error).message); }
  };
  const rotate = async () => {
    if (!confirm("Generate a new CI token? Any existing token stops working.")) return;
    const r = await api<{ token: string }>(`projects/${project.id}/ci-token`, { method: "POST" });
    setToken(r.token);
    await refreshProjects();
  };
  return (
    <div className="mt-4 grid gap-4 lg:grid-cols-2">
      <Card title={<span className="flex items-center gap-2"><ShieldCheck className="size-4" /> Authorized websites — {project.name}</span>}
        subtitle="Only these origins can be crawled or tested. Authorization is recorded in the audit log.">
        <div className="space-y-2">
          {project.websites.map((w) => (
            <div key={w.id} className="flex items-start justify-between gap-2 rounded-lg border border-[var(--border)] p-2.5 text-sm">
              <div><div className="flex items-center gap-2 font-medium"><Globe className="size-3.5" />{w.origin} <Badge>{w.environment}</Badge></div>
                <div className="text-xs text-[var(--muted)]">Authorized {fmtDate(w.authorized_at)} — {w.authorization_note}</div></div>
              {manage && <Button size="sm" variant="ghost" aria-label="Remove website" onClick={() => removeSite(w.id)}><Trash2 className="size-4" /></Button>}
            </div>
          ))}
          {!project.websites.length && <p className="text-sm text-[var(--muted)]">No websites authorized yet.</p>}
        </div>
        {manage && (
          <div className="mt-4 space-y-3 border-t border-[var(--border)] pt-4">
            <div className="grid gap-3 md:grid-cols-[1fr_150px]">
              <Field label="Website URL"><Input type="url" value={site.url} onChange={(e) => setSite({ ...site, url: e.target.value })} placeholder="https://staging.example.com" /></Field>
              <Field label="Environment"><Select value={site.environment} onChange={(e) => setSite({ ...site, environment: e.target.value })}>
                {["production", "staging", "sandbox", "local"].map((x) => <option key={x}>{x}</option>)}</Select></Field>
            </div>
            <Field label="Authorization basis" hint="Who authorized testing, ticket/contract reference."><Input value={site.authorization_note} onChange={(e) => setSite({ ...site, authorization_note: e.target.value })} /></Field>
            <Checkbox id="auth-confirm" checked={site.confirm_authorized} onChange={(v) => setSite({ ...site, confirm_authorized: v })} label="I am authorized to test this website" />
            <ErrorBox error={error} />
            <Button variant="primary" onClick={addSite} disabled={!site.url || !site.confirm_authorized || site.authorization_note.length < 3}>Authorize website</Button>
            <Notice>Private, loopback and metadata addresses are blocked. Local fixtures need an exact admin allowlist entry (TESTPILOT_INTERNAL_ALLOWLIST).</Notice>
          </div>
        )}
      </Card>
      <div className="space-y-4">
        <Card title={<span className="flex items-center gap-2"><UserPlus className="size-4" /> Members</span>} subtitle="Administrators and QA Managers see all projects; others need membership.">
          <Table head={["Name", "Email", "Project role"]}>
            {(members.data?.items || []).map((m) => <tr key={m.user_id}><Td>{m.name}</Td><Td>{m.email}</Td><Td>{m.role}</Td></tr>)}
          </Table>
          {manage && (
            <div className="mt-3 flex flex-wrap items-end gap-2">
              <Select aria-label="User" value={member.user_id} onChange={(e) => setMember({ ...member, user_id: e.target.value })} className="w-56">
                <option value="">Select user…</option>{(users.data?.items || []).map((u) => <option key={u.id} value={u.id}>{u.name} ({u.email})</option>)}
              </Select>
              <Select aria-label="Role" value={member.role} onChange={(e) => setMember({ ...member, role: e.target.value })} className="w-40">
                {(users.data?.roles || []).map((r) => <option key={r}>{r}</option>)}
              </Select>
              <Button onClick={addMember} disabled={!member.user_id}>Add / update</Button>
            </div>
          )}
        </Card>
        <Card title={<span className="flex items-center gap-2"><KeyRound className="size-4" /> CI/CD and storage</span>}>
          <p className="text-sm">CI trigger: <code className="text-xs">POST /api/v1/ci/projects/{project.id}/trigger</code> with header <code className="text-xs">X-TestPilot-Token</code>. Status: <code className="text-xs">GET /api/v1/ci/runs/&#123;id&#125;</code>, JUnit: <code className="text-xs">/junit</code>.</p>
          <div className="mt-2 flex items-center gap-2">{manage && <Button size="sm" onClick={rotate}>{project.ci_enabled ? "Rotate CI token" : "Create CI token"}</Button>}<Badge>{project.ci_enabled ? "token configured" : "no token"}</Badge></div>
          {token && <Notice tone="warning">Copy this token now; it is shown once: <code className="break-all">{token}</code></Notice>}
          {storage.data && <p className="mt-3 text-xs text-[var(--muted)]">Evidence storage: {(storage.data.used_bytes / 1048576).toFixed(1)} MB of {(storage.data.quota_bytes / 1048576).toFixed(0)} MB quota · retention {storage.data.retention_days} days</p>}
        </Card>
      </div>
    </div>
  );
}
