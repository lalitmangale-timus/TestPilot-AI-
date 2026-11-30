import { FolderOpen } from "lucide-react";
import { useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApp, useCurrentProject } from "../lib/app-state";
import { useApi } from "../lib/hooks";
import { fmtDate } from "../lib/format";
import type { Paged, Run } from "../lib/types";
import { EmptyState, Select } from "./ui";

/** Run selector bound to ?run= in the URL; defaults to the latest run of the current project. */
export function useRunSelection(filter?: (r: Run) => boolean) {
  const { projectId } = useApp();
  const [params, setParams] = useSearchParams();
  const runs = useApi<Paged<Run>>(projectId ? `projects/${projectId}/runs?page_size=100` : null, [projectId]);
  const list = (runs.data?.items || []).filter(filter || (() => true));
  const fromUrl = Number(params.get("run")) || null;
  const runId = fromUrl && list.some((r) => r.id === fromUrl) ? fromUrl : list[0]?.id ?? null;
  useEffect(() => {
    if (runId && runId !== fromUrl && list.length) {
      const p = new URLSearchParams(params);
      p.set("run", String(runId));
      setParams(p, { replace: true });
    }
  }, [runId, fromUrl, list.length, params, setParams]);
  const setRunId = (id: number) => { const p = new URLSearchParams(params); p.set("run", String(id)); setParams(p); };
  return { runs: list, runId, setRunId, loading: runs.loading, reload: runs.reload };
}

export function RunPicker({ runs, runId, onChange, label = "Run" }: { runs: Run[]; runId: number | null; onChange: (id: number) => void; label?: string }) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="text-[var(--muted)]">{label}</span>
      <Select aria-label={label} value={runId ?? ""} onChange={(e) => onChange(Number(e.target.value))} className="w-72">
        {runs.map((r) => <option key={r.id} value={r.id}>#{r.id} · {r.status} · {fmtDate(r.created_at)}</option>)}
      </Select>
    </label>
  );
}

export function RequireProject({ children }: { children: React.ReactNode }) {
  const p = useCurrentProject();
  if (!p) {
    return (
      <EmptyState title="No project selected" icon={<FolderOpen className="size-6" aria-hidden />} action={<Link className="text-sm text-[var(--accent)] underline" to="/projects">Create or select a project</Link>}>
        Projects hold authorized websites, runs, test cases and defects.
      </EmptyState>
    );
  }
  return <>{children}</>;
}

export function NoRuns() {
  return (
    <EmptyState title="No assessments yet for this project" action={<Link className="text-sm text-[var(--accent)] underline" to="/assessments/new">Start a new assessment</Link>}>
      Results appear here once a run has executed. Nothing is shown until real data exists.
    </EmptyState>
  );
}
