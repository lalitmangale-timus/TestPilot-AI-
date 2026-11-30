import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Checkbox, EmptyState, ErrorBox, Field, Input, Modal, Notice, PageHeader, Select, Table, Td, useToast } from "../components/ui";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate } from "../lib/format";
import { useApi } from "../lib/hooks";

interface Integ { id: number; kind: string; label: string; name: string; config: Record<string, string>; secret_set: boolean; enabled: boolean; auto_notify: boolean; project_id?: number | null;
  last_test_status?: string; last_test_detail?: string; last_test_at?: string }
interface Kinds { [k: string]: { label: string; fields: string[]; secret: string; issues: boolean } }

export default function Integrations() {
  const { can, projects } = useApp();
  const toast = useToast();
  const d = useApi<{ items: Integ[]; kinds: Kinds; ci: Record<string, string> }>("integrations");
  const [edit, setEdit] = useState<null | { id?: number; kind: string; name: string; config: Record<string, string>; secret: string; enabled: boolean; auto_notify: boolean; project_id: string }>(null);
  const [error, setError] = useState<string | null>(null);
  const [deliveries, setDeliveries] = useState<{ id: number; items: { id: number; action: string; status: string; response?: string; external_ref?: string; created_at: string }[] } | null>(null);
  const admin = can("integrations.manage");
  const kinds = d.data?.kinds || {};
  const save = async () => {
    if (!edit) return;
    setError(null);
    const body = { kind: edit.kind, name: edit.name, config: Object.fromEntries(Object.entries(edit.config).filter(([, v]) => v !== "")), secret: edit.secret || null,
      enabled: edit.enabled, auto_notify: edit.auto_notify, project_id: edit.project_id ? Number(edit.project_id) : null };
    try { if (edit.id) await api(`integrations/${edit.id}`, { method: "PUT", body }); else await api("integrations", { body }); setEdit(null); d.reload(); toast("success", "Integration saved"); }
    catch (e) { setError((e as Error).message); }
  };
  const test = async (id: number) => { const r = await api<{ ok: boolean; detail: string }>(`integrations/${id}/test`, { method: "POST" }); toast(r.ok ? "success" : "error", r.detail); d.reload(); };
  const testMsg = async (id: number) => {
    if (!confirm("This posts a real test message to the external system. Continue?")) return;
    try { const r = await api<{ ok: boolean; detail: string }>(`integrations/${id}/test-message`, { body: { confirm_external_write: true } }); toast(r.ok ? "success" : "error", r.detail); }
    catch (e) { toast("error", (e as Error).message); }
  };
  const showDeliveries = async (id: number) => setDeliveries({ id, items: (await api<{ items: [] }>(`integrations/${id}/deliveries`)).items });
  const del = async (id: number) => { if (!confirm("Delete integration and its stored credentials?")) return; await api(`integrations/${id}`, { method: "DELETE" }); d.reload(); };
  return (
    <>
      <PageHeader title="Integrations" description="Issue trackers, chat, email, webhooks and CI/CD. Connection tests make real calls; external writes require explicit approval."
        actions={admin && <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setEdit({ kind: "jira", name: "", config: {}, secret: "", enabled: true, auto_notify: false, project_id: "" })}>Add integration</Button>} />
      <Card title="Configured integrations">
        {!d.data?.items.length ? <EmptyState title="No integrations configured">Live verification requires your own Jira/GitHub/GitLab/Azure DevOps/Slack/Teams/SMTP credentials; nothing is faked.</EmptyState> : (
          <Table head={["Name", "Type", "Scope", "State", "Last connection test", ""]}>
            {d.data.items.map((i) => <tr key={i.id}><Td><b>{i.name}</b><div className="text-xs text-[var(--muted)]">{Object.entries(i.config).map(([k, v]) => `${k}: ${v}`).join(" · ")}</div></Td>
              <Td>{i.label}</Td><Td>{i.project_id ? projects.find((p) => p.id === i.project_id)?.name || `project ${i.project_id}` : "All projects"}</Td>
              <Td><Badge className={i.enabled ? "text-emerald-600" : ""}>{i.enabled ? "enabled" : "disabled"}</Badge> {i.auto_notify && <Badge>auto-notify</Badge>} {i.secret_set && <Badge>credential stored</Badge>}</Td>
              <Td className="max-w-72 text-xs"><Badge className={i.last_test_status === "ok" ? "text-emerald-600" : i.last_test_status ? "text-red-600" : ""}>{i.last_test_status || "never tested"}</Badge> {i.last_test_detail}<div className="text-[var(--muted)]">{fmtDate(i.last_test_at)}</div></Td>
              <Td>{admin && <div className="flex flex-wrap gap-1"><Button size="sm" onClick={() => test(i.id)}>Test connection</Button>
                {["slack", "teams", "email", "webhook"].includes(i.kind) && <Button size="sm" variant="ghost" onClick={() => testMsg(i.id)}>Send test message</Button>}
                <Button size="sm" variant="ghost" onClick={() => showDeliveries(i.id)}>Deliveries</Button>
                <Button size="sm" variant="ghost" onClick={() => setEdit({ id: i.id, kind: i.kind, name: i.name, config: i.config, secret: "", enabled: i.enabled, auto_notify: i.auto_notify, project_id: i.project_id ? String(i.project_id) : "" })}>Edit</Button>
                <Button size="sm" variant="ghost" aria-label="Delete" onClick={() => del(i.id)}><Trash2 className="size-3.5" /></Button></div>}</Td></tr>)}
          </Table>
        )}
      </Card>
      <Card title="CI/CD" className="mt-4" subtitle="Per-project token (create it under Projects)">
        <ul className="space-y-1 text-sm">{Object.entries(d.data?.ci || {}).map(([k, v]) => <li key={k}><b>{k}:</b> <code className="text-xs">{v}</code></li>)}</ul>
        <pre className="mt-3 overflow-x-auto rounded bg-[var(--surface-2)] p-3 text-xs">{`curl -X POST "$TESTPILOT/api/v1/ci/projects/$PROJECT/trigger" \\
  -H "X-TestPilot-Token: $TESTPILOT_TOKEN" -H "Content-Type: application/json" -d "{}"`}</pre>
      </Card>
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit integration" : "Add integration"} footer={<><Button onClick={() => setEdit(null)}>Cancel</Button><Button variant="primary" onClick={save}>Save</Button></>}>
        {edit && <div className="space-y-3">
          <Field label="Type"><Select value={edit.kind} disabled={!!edit.id} onChange={(e) => setEdit({ ...edit, kind: e.target.value, config: {} })}>{Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</Select></Field>
          <Field label="Name"><Input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></Field>
          {(kinds[edit.kind]?.fields || []).map((fld) => <Field key={fld} label={fld.replace(/_/g, " ")}><Input value={edit.config[fld] || ""} onChange={(e) => setEdit({ ...edit, config: { ...edit.config, [fld]: e.target.value } })} /></Field>)}
          <Field label={(kinds[edit.kind]?.secret || "secret").replace(/_/g, " ")} hint={edit.id ? "Leave blank to keep the stored value." : "Stored encrypted server-side; never shown again."}>
            <Input type="password" autoComplete="off" value={edit.secret} onChange={(e) => setEdit({ ...edit, secret: e.target.value })} /></Field>
          <Field label="Scope"><Select value={edit.project_id} onChange={(e) => setEdit({ ...edit, project_id: e.target.value })}><option value="">All projects</option>{projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</Select></Field>
          <Checkbox id="ien" checked={edit.enabled} onChange={(v) => setEdit({ ...edit, enabled: v })} label="Enabled" />
          {["slack", "teams", "email", "webhook"].includes(edit.kind) && <Checkbox id="iauto" checked={edit.auto_notify} onChange={(v) => setEdit({ ...edit, auto_notify: v })} label="Automatically notify on new defects / failed runs" description="Administrator approval for automatic external writes." />}
          <ErrorBox error={error} />
        </div>}
      </Modal>
      <Modal open={!!deliveries} onClose={() => setDeliveries(null)} title="Delivery log" wide>
        <Table head={["When", "Action", "Status", "Response", "Link"]}>{(deliveries?.items || []).map((x) => <tr key={x.id}><Td>{fmtDate(x.created_at)}</Td><Td>{x.action}</Td><Td>{x.status}</Td><Td className="max-w-96 text-xs">{x.response}</Td><Td>{x.external_ref && <a className="underline" href={x.external_ref} target="_blank" rel="noreferrer">open</a>}</Td></tr>)}</Table>
        {!deliveries?.items.length && <Notice>No deliveries yet.</Notice>}
      </Modal>
    </>
  );
}
