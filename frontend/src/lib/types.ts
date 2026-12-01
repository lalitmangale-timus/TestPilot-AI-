export type Counts = Record<string, unknown> & {
  pages_crawled?: number; pages_discovered?: number; cases_total?: number; unique_defects?: number; new_defects?: number;
  audits_total?: number; audits_done?: number; observations?: number; crawl_capped?: boolean; cap_reasons?: string[];
  case_results?: Record<string, number>; executions_planned?: number; cases_rejected?: number; checks_skipped?: number;
};

export interface Run {
  id: number; project_id: number; project_name?: string; status: string; stage: string; trigger: string; start_url: string;
  mode: string; created_at: string; started_at?: string; finished_at?: string; counts: Counts; error?: string | null;
  cancel_requested: boolean; config?: Record<string, any>; summary?: Record<string, any>; attempt?: number;
  /** Honest outcome: a "completed" run whose selected stages were cut short is "partial". */
  staging_auth_configured?: boolean;
  outcome?: string; outcome_reasons?: { stage: string; kind: string; message: string }[];
  scope?: { discovered: number; crawled: number; failed: number; excluded: number; limit_skipped: number; cap_reasons: string[];
    max_pages?: number; max_depth?: number; max_duration_s?: number };
  executions?: { planned: number | null; passed: number; failed: number; blocked: number; skipped: number; not_executed: number;
    manual: number; terminal: number; pass_fail: number; started: number | null; unaccounted: number | null; reconciled: boolean;
    failure_kinds: Record<string, number>; not_executed_reasons: Record<string, number> };
}

export interface StageState { status: string; reason?: string; [k: string]: unknown }

export interface Website { id: number; origin: string; environment: string; authorized: boolean; authorized_at?: string; authorization_note: string }
export interface Project {
  id: number; name: string; description: string; websites: Website[]; last_run?: Run | null; open_findings: number; runs: number;
  ci_enabled: boolean; archived: boolean; created_at: string;
}

export interface Me {
  id: number; email: string; name: string; role: string; permissions: string[]; preferences: { theme?: string; sidebar_collapsed?: boolean };
  organization: { id: number; name: string; slug: string; branding: Record<string, string> }; csrf_token: string;
}

export interface Finding {
  id: number; key: string; project_id: number; title: string; category: string; subtype: string; severity: string; status: string;
  confidence: number; source: string; occurrence_count: number; assignee_id?: number | null; detected_at: string; wcag: string[];
  description?: string; severity_rule?: string; reproduction_steps?: string[]; expected?: string; actual?: string;
  possible_cause?: string; possible_cause_source?: string; recommendation?: string; severity_overridden?: boolean;
}

export interface Evidence { id: string; kind: string; mime: string; page_url?: string; browser?: string; viewport?: string; url: string; meta: Record<string, any>; created_at: string }

export interface Paged<T> { total: number; page: number; page_size: number; items: T[] }

export const SEVERITIES = ["Critical", "High", "Medium", "Low", "Informational"] as const;
export const FINDING_STATUSES = ["New", "Confirmed", "Assigned", "In progress", "Resolved", "Reopened", "False positive", "Accepted"];
export const TEST_STATUSES = ["Passed", "Failed", "Blocked", "Skipped", "Not executed", "Requires manual verification"];
