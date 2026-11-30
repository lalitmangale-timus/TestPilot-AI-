import { Plus } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, ErrorBox, Field, Input, Modal, Notice, PageHeader, Select, Table, Tabs, Td, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";

interface U { id: number; email: string; name: string; role: string; is_active: boolean; last_login_at?: string }

export default function Users() {
  const { can, me } = useApp();
  const toast = useToast();
  const [tab, setTab] = useState<"users" | "audit">("users");
  const d = useApi<{ items: U[]; roles: string[] }>("users");
  const [action, setAction] = useState("");
  const audit = useApi<{ total: number; items: { id: number; action: string; target_type?: string; target_id?: string; detail: Record<string, unknown>; user?: string; ip?: string; created_at: string }[] }>(
    tab === "audit" && can("audit.view") ? `audit-logs?page_size=200${action ? `&action=${action}` : ""}` : null, [tab, action]);
  const [form, setForm] = useState<null | { email: string; name: string; role: string }>(null);
  const [created, setCreated] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const admin = can("users.manage");
  const create = async () => {
    setError(null);
    try { const r = await api<{ temporary_password?: string; note: string }>("users", { body: form }); setForm(null); d.reload(); setCreated(r.temporary_password ? `Temporary password (shown once): ${r.temporary_password}` : r.note); }
    catch (e) { setError((e as Error).message); }
  };
  const patch = async (id: number, body: Record<string, unknown>) => { try { await api(`users/${id}`, { method: "PATCH", body }); d.reload(); toast("success", "User updated"); } catch (e) { toast("error", (e as Error).message); } };
  return (
    <>
      <PageHeader title="User management" description="Organization members and roles. Permissions are enforced server-side; projects are isolated per organization."
        actions={admin && <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setForm({ email: "", name: "", role: "QA Engineer" })}>Add user</Button>} />
      <Tabs value={tab} onChange={setTab} items={[{ id: "users", label: "Users" }, ...(can("audit.view") ? [{ id: "audit" as const, label: "Audit log" }] : [])]} />
      {created && <div className="mb-3"><Notice tone="warning">{created}</Notice></div>}
      {tab === "users" ? (
        <Card>
          <Table head={["Name", "Email", "Role", "Status", "Last sign-in", ""]}>
            {(d.data?.items || []).map((u) => <tr key={u.id}><Td>{u.name}{u.id === me?.id && <Badge className="ml-1">you</Badge>}</Td><Td>{u.email}</Td>
              <Td>{admin ? <Select aria-label={`Role for ${u.email}`} value={u.role} onChange={(e) => patch(u.id, { role: e.target.value })} className="w-40">{d.data!.roles.map((r) => <option key={r}>{r}</option>)}</Select> : u.role}</Td>
              <Td><Badge className={u.is_active ? "text-emerald-600" : "text-red-600"}>{u.is_active ? "active" : "deactivated"}</Badge></Td><Td>{fmtDate(u.last_login_at)}</Td>
              <Td>{admin && u.id !== me?.id && <Button size="sm" onClick={() => patch(u.id, { is_active: !u.is_active })}>{u.is_active ? "Deactivate" : "Reactivate"}</Button>}</Td></tr>)}
          </Table>
          <div className="mt-4 text-xs text-[var(--muted)]"><b>Roles:</b> Administrator (everything) · QA Manager (all projects, runs, triage, schedules, baselines) · QA Engineer (runs, cases, defects on member projects) · Developer (view, move defects to in-progress/resolved, comment) · Viewer (read-only).</div>
        </Card>
      ) : (
        <Card actions={<Input aria-label="Filter action" placeholder="Filter by action prefix (e.g. run.)" value={action} onChange={(e) => setAction(e.target.value)} className="w-64" />}>
          <Table head={["When", "User", "Action", "Target", "Detail", "IP"]}>
            {(audit.data?.items || []).map((a) => <tr key={a.id}><Td className="text-xs">{fmtDate(a.created_at)}</Td><Td>{a.user || "system"}</Td><Td className="font-mono text-xs">{a.action}</Td>
              <Td>{a.target_type} {a.target_id}</Td><Td className="max-w-96 truncate font-mono text-xs" title={JSON.stringify(a.detail)}>{JSON.stringify(a.detail)}</Td><Td>{a.ip}</Td></tr>)}
          </Table>
        </Card>
      )}
      <Modal open={!!form} onClose={() => setForm(null)} title="Add user" footer={<><Button onClick={() => setForm(null)}>Cancel</Button><Button variant="primary" onClick={create}>Add</Button></>}>
        {form && <div className="space-y-3">
          <Field label="Email"><Input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></Field>
          <Field label="Name"><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Role"><Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}>{(d.data?.roles || []).map((r) => <option key={r}>{r}</option>)}</Select></Field>
          <ErrorBox error={error} />
        </div>}
      </Modal>
    </>
  );
}
