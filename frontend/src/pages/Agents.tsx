import { Plug, Plus, Search, Trash2 } from "lucide-react";
import { useState } from "react";
import { Badge, Button, Card, Checkbox, EmptyState, ErrorBox, Field, Input, Loading, Modal, Notice, PageHeader, Select, Table, Tabs, Td, useToast } from "../components/ui";
import { AgentCards } from "../components/AgentCards";
import { api } from "../lib/api";
import { useApp } from "../lib/app-state";
import { fmtDate, fmtMs } from "../lib/format";
import { useApi } from "../lib/hooks";
import type { Paged } from "../lib/types";

interface Provider { id: number; name: string; kind: string; base_url: string; model: string; vision_model: string; api_key_set: boolean; api_key_hint?: string;
  temperature: number; max_tokens: number; timeout_s: number; context_limit: number; retries: number; enabled: boolean; is_default: boolean;
  agents_enabled: Record<string, boolean>; cost_per_1k_input?: number | null; cost_per_1k_output?: number | null; last_test_status?: string; last_test_detail?: string; last_test_at?: string }
interface AgentRun { id: number; run_id?: number; agent: string; provider_kind: string; model: string; prompt_version: string; status: string; is_fallback: boolean;
  output: Record<string, unknown>; validation_errors: string[]; log: Record<string, unknown>[]; error?: string; latency_ms: number; tokens_in?: number; tokens_out?: number; cost_usd?: number; created_at: string }
interface ModelInfo { name: string; vision: boolean | null; completion: boolean; parameter_size?: string; capabilities: string[] }

const AGENT_DOCS: [string, string][] = [["discovery", "Interprets page inventory, functional areas, prioritised journeys"], ["planning", "Positive/negative/edge scenarios, coverage gaps, verified vs inferred"],
  ["generation", "Schema-valid steps with allowlisted actions; unsafe output rejected"], ["execution", "Deterministic allowlisted orchestrator (no LLM)"],
  ["vision", "Screenshot analysis; results labelled AI-suspected"], ["defect_analysis", "Possible causes and fixes (suggestions, not facts)"],
  ["self_healing", "Alternative locators validated to exactly one visible element; assertions unchanged"], ["reporting", "Executive and technical summaries from real numbers"],
  ["regression", "Narrative over the deterministic run comparison"]];
const blank = { name: "Local Ollama", kind: "ollama", base_url: "", model: "", vision_model: "", api_key: "", temperature: 0.1, max_tokens: 2048, timeout_s: 180,
  context_limit: 8192, retries: 1, enabled: true, is_default: true, cost_per_1k_input: "", cost_per_1k_output: "" };

export default function Agents() {
  const { can } = useApp();
  const toast = useToast();
  const [tab, setTab] = useState<"providers" | "activity" | "metrics">("providers");
  const providers = useApi<{ items: Provider[]; agents: string[] }>("ai/providers");
  const discover = useApi<{ available: boolean; base_url: string; models: ModelInfo[]; error?: string }>("ai/discover");
  const [agentFilter, setAgentFilter] = useState("");
  const runs = useApi<Paged<AgentRun>>(tab === "activity" ? `ai/agent-runs?page_size=100${agentFilter ? `&agent=${agentFilter}` : ""}` : null, [tab, agentFilter]);
  const metrics = useApi<{ items: { agent: string; status: string; provider_kind: string; count: number; avg_latency_ms: number; tokens_in?: number; tokens_out?: number; cost_usd?: number }[]; note: string }>(tab === "metrics" ? "ai/metrics" : null, [tab]);
  const [edit, setEdit] = useState<null | { id?: number; f: typeof blank }>(null);
  const [error, setError] = useState<string | null>(null);
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [testing, setTesting] = useState<number | null>(null);
  const [view, setView] = useState<AgentRun | null>(null);
  const admin = can("ai.manage");

  const save = async () => {
    if (!edit) return;
    setError(null);
    const body = { ...edit.f, base_url: edit.f.base_url || null, api_key: edit.f.api_key || null,
      cost_per_1k_input: edit.f.cost_per_1k_input === "" ? null : Number(edit.f.cost_per_1k_input), cost_per_1k_output: edit.f.cost_per_1k_output === "" ? null : Number(edit.f.cost_per_1k_output) };
    try {
      if (edit.id) await api(`ai/providers/${edit.id}`, { method: "PUT", body }); else await api("ai/providers", { body });
      setEdit(null); providers.reload(); toast("success", "Provider saved");
    } catch (e) { setError((e as Error).message); }
  };
  const test = async (id: number) => {
    setTesting(id);
    try { const r = await api<{ ok: boolean; detail: string }>(`ai/providers/${id}/test`, { method: "POST" }); toast(r.ok ? "success" : "error", r.detail); providers.reload(); }
    catch (e) { toast("error", (e as Error).message); } finally { setTesting(null); }
  };
  const loadModels = async (id: number) => {
    try { setModels((await api<{ items: ModelInfo[] }>(`ai/providers/${id}/models`)).items); } catch (e) { toast("error", (e as Error).message); }
  };
  const remove = async (id: number) => { if (!confirm("Delete this provider?")) return; await api(`ai/providers/${id}`, { method: "DELETE" }); providers.reload(); };
  return (
    <>
      <PageHeader title="AI agents" description="Provider-backed agents with typed outputs, retries, budgets and schema validation. Every run is logged; deterministic fallbacks are labelled as such."
        actions={admin && <Button variant="primary" icon={<Plus className="size-4" />} onClick={() => setEdit({ f: { ...blank } })}>Add provider</Button>} />
      <Tabs value={tab} onChange={setTab} items={[{ id: "providers", label: "Providers & agents" }, { id: "activity", label: "Agent activity" }, { id: "metrics", label: "Usage metrics" }]} />
      {tab === "providers" && (
        <div className="space-y-4">
          <Card title="Local Ollama discovery" subtitle={discover.data?.base_url}>
            {discover.loading ? <Loading label="Contacting Ollama" /> : discover.data?.available ? (
              <div className="flex flex-wrap gap-2">{discover.data.models.map((m) => <Badge key={m.name}>{m.name}{m.parameter_size && ` · ${m.parameter_size}`}{m.vision && " · vision"}{!m.completion && " · embedding only"}</Badge>)}</div>
            ) : <Notice tone="warning">Ollama not reachable ({discover.data?.error}). Non-AI testing still works; agents will use deterministic fallbacks.</Notice>}
          </Card>
          <Card title="Providers">
            {providers.loading ? <Loading /> : !providers.data?.items.length ? <EmptyState title="No AI provider configured" icon={<Plug className="size-6" />}>Add the local Ollama provider (no paid API needed) or an OpenAI/Anthropic key. Keys stay server-side and encrypted.</EmptyState> : (
              <Table head={["Name", "Kind", "Model", "Vision model", "Key", "Last test", ""]}>
                {providers.data.items.map((p) => (
                  <tr key={p.id}><Td><b>{p.name}</b> {p.is_default && <Badge>default</Badge>} {!p.enabled && <Badge>disabled</Badge>}<div className="text-xs text-[var(--muted)]">{p.base_url}</div></Td>
                    <Td>{p.kind}</Td><Td>{p.model || <span className="text-amber-600">not set</span>}</Td><Td>{p.vision_model || "-"}</Td><Td>{p.api_key_set ? p.api_key_hint : "-"}</Td>
                    <Td className="max-w-64 text-xs"><Badge className={p.last_test_status === "ok" ? "text-emerald-600" : p.last_test_status ? "text-red-600" : ""}>{p.last_test_status || "never"}</Badge> {p.last_test_detail}<div className="text-[var(--muted)]">{fmtDate(p.last_test_at)}</div></Td>
                    <Td>{admin && <div className="flex flex-wrap gap-1">
                      <Button size="sm" loading={testing === p.id} onClick={() => test(p.id)}>Test connection</Button>
                      <Button size="sm" variant="ghost" icon={<Search className="size-3.5" />} onClick={() => loadModels(p.id)}>Models</Button>
                      <Button size="sm" variant="ghost" onClick={() => setEdit({ id: p.id, f: { ...blank, ...p, api_key: "", cost_per_1k_input: p.cost_per_1k_input ?? "", cost_per_1k_output: p.cost_per_1k_output ?? "" } as typeof blank })}>Edit</Button>
                      <Button size="sm" variant="ghost" aria-label="Delete" onClick={() => remove(p.id)}><Trash2 className="size-3.5" /></Button></div>}</Td></tr>
                ))}
              </Table>
            )}
            {models && <div className="mt-3"><b className="text-sm">Available models</b><div className="mt-1 flex flex-wrap gap-2">{models.map((m) => <Badge key={m.name}>{m.name}{m.vision ? " · vision" : ""}</Badge>)}</div></div>}
          </Card>
          <Card title="Agents">
            <AgentCards canManage={admin} refreshKey={JSON.stringify((providers.data?.items || []).map((p) => [p.id, p.enabled, p.model, p.vision_model, p.last_test_status]))} />
            <div className="mt-4" />
            <Notice>Safety: website content is wrapped as untrusted data and redacted (emails, tokens, credentials). Agents cannot run code, choose network destinations or touch files; generated steps go through the same allowlist and policy gate as manual cases.</Notice>
          </Card>
        </div>
      )}
      {tab === "activity" && (
        <Card title="Agent runs" actions={<Select aria-label="Agent" value={agentFilter} onChange={(e) => setAgentFilter(e.target.value)} className="w-44"><option value="">All agents</option>{AGENT_DOCS.map(([a]) => <option key={a}>{a}</option>)}</Select>}>
          {runs.loading && !runs.data ? <Loading /> : <ErrorBox error={runs.error} />}
          <Table head={["When", "Run", "Agent", "Status", "Provider / model", "Prompt", "Latency", "Tokens in/out", "Validation"]}>
            {(runs.data?.items || []).map((a) => <tr key={a.id} className="cursor-pointer hover:bg-[var(--surface-2)]" onClick={() => setView(a)}>
              <Td className="text-xs">{fmtDate(a.created_at)}</Td><Td>{a.run_id ? `#${a.run_id}` : "-"}</Td><Td>{a.agent}</Td>
              <Td><Badge className={a.status === "succeeded" ? "text-emerald-600" : a.status === "failed_fallback" ? "text-red-600" : "text-[var(--muted)]"}>{a.status === "fallback" ? "deterministic fallback" : a.status.replace("_", " ")}</Badge></Td>
              <Td>{a.provider_kind}{a.model && ` · ${a.model}`}</Td><Td className="text-xs">{a.prompt_version}</Td><Td>{a.latency_ms ? fmtMs(a.latency_ms) : "-"}</Td>
              <Td className="tabular-nums">{a.tokens_in ?? "-"} / {a.tokens_out ?? "-"}</Td><Td>{a.validation_errors.length ? <Badge className="text-amber-600">{a.validation_errors.length} issue(s)</Badge> : "-"}</Td></tr>)}
          </Table>
        </Card>
      )}
      {tab === "metrics" && (
        <Card title="Usage, latency and errors" subtitle={metrics.data?.note}>
          <Table head={["Agent", "Provider", "Status", "Calls", "Avg latency", "Tokens in", "Tokens out", "Cost (USD)"]}>
            {(metrics.data?.items || []).map((m, i) => <tr key={i}><Td>{m.agent}</Td><Td>{m.provider_kind}</Td><Td>{m.status}</Td><Td>{m.count}</Td><Td>{m.avg_latency_ms ? fmtMs(m.avg_latency_ms) : "-"}</Td>
              <Td>{m.tokens_in ?? "-"}</Td><Td>{m.tokens_out ?? "-"}</Td><Td>{m.cost_usd != null ? m.cost_usd.toFixed(4) : "unknown"}</Td></tr>)}
          </Table>
        </Card>
      )}
      <Modal open={!!view} onClose={() => setView(null)} title={view ? `${view.agent} · ${view.status}` : ""} wide>
        {view && <div className="space-y-3 text-sm">
          {view.error && <ErrorBox error={view.error} />}
          {view.validation_errors.length > 0 && <div><b>Validation / policy rejections</b><ul className="list-disc pl-5 text-xs">{view.validation_errors.map((v, i) => <li key={i}>{v}</li>)}</ul></div>}
          <div><b>Validated output</b><pre className="scroll-thin mt-1 max-h-80 overflow-auto rounded bg-[var(--surface-2)] p-2 text-xs">{JSON.stringify(view.output, null, 2)}</pre></div>
          <div><b>Sanitized log</b><pre className="mt-1 rounded bg-[var(--surface-2)] p-2 text-xs">{JSON.stringify(view.log, null, 2)}</pre></div>
        </div>}
      </Modal>
      <Modal open={!!edit} onClose={() => setEdit(null)} title={edit?.id ? "Edit provider" : "Add AI provider"} wide footer={<><Button onClick={() => setEdit(null)}>Cancel</Button><Button variant="primary" onClick={save}>Save</Button></>}>
        {edit && <div className="grid gap-3 md:grid-cols-3">
          <Field label="Name"><Input value={edit.f.name} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, name: e.target.value } })} /></Field>
          <Field label="Kind"><Select value={edit.f.kind} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, kind: e.target.value } })}><option value="ollama">Ollama (local)</option><option value="openai">OpenAI</option><option value="anthropic">Anthropic</option></Select></Field>
          <Field label="Base URL" hint="Blank = provider default. Private URLs only for the admin-configured Ollama."><Input value={edit.f.base_url} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, base_url: e.target.value } })} /></Field>
          <Field label="Model" hint={edit.f.kind === "ollama" ? `Discovered: ${(discover.data?.models || []).filter((m) => m.completion).map((m) => m.name).join(", ") || "none"}` : "Use 'Models' after saving to list available models."}>
            {edit.f.kind === "ollama" && discover.data?.models.length ? <Select value={edit.f.model} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, model: e.target.value } })}><option value="">Select…</option>{discover.data.models.filter((m) => m.completion).map((m) => <option key={m.name}>{m.name}</option>)}</Select>
              : <Input value={edit.f.model} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, model: e.target.value } })} />}</Field>
          <Field label="Vision model (optional)">{edit.f.kind === "ollama" && discover.data?.models.length ? <Select value={edit.f.vision_model} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, vision_model: e.target.value } })}><option value="">None</option>{discover.data.models.filter((m) => m.vision).map((m) => <option key={m.name}>{m.name}</option>)}</Select>
            : <Input value={edit.f.vision_model} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, vision_model: e.target.value } })} />}</Field>
          <Field label="API key" hint={edit.id ? "Leave blank to keep the stored key." : "Stored encrypted; never returned."}><Input type="password" autoComplete="off" value={edit.f.api_key} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, api_key: e.target.value } })} disabled={edit.f.kind === "ollama"} /></Field>
          {(["temperature", "max_tokens", "timeout_s", "context_limit", "retries", "cost_per_1k_input", "cost_per_1k_output"] as const).map((k) =>
            <Field key={k} label={k.replace(/_/g, " ")}><Input type="number" step="any" value={edit.f[k]} onChange={(e) => setEdit({ ...edit, f: { ...edit.f, [k]: e.target.value === "" ? "" : Number(e.target.value) } })} /></Field>)}
          <div className="flex flex-col gap-2 pt-6"><Checkbox id="pen" checked={edit.f.enabled} onChange={(v) => setEdit({ ...edit, f: { ...edit.f, enabled: v } })} label="Enabled" />
            <Checkbox id="pdef" checked={edit.f.is_default} onChange={(v) => setEdit({ ...edit, f: { ...edit.f, is_default: v } })} label="Default provider" /></div>
          <div className="md:col-span-3"><ErrorBox error={error} /></div>
        </div>}
      </Modal>
    </>
  );
}
