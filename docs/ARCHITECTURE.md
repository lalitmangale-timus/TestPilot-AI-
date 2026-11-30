# TestPilot AI — Architecture

## Flow

```
URL + authorization ─► scope validation ─► discovery/crawler ─► AI discovery & planning ─► structured test cases
   (project website,     (SSRF guard,         (links, sitemap,      (or labelled              (rules + AI, schema
    recorded basis)       authorized origins)   redirects, SPA)       deterministic fallback)    validated, policy gated)
        │
        ▼
policy-gated browser execution ─► responsive / visual / accessibility / performance audits ─► vision agent (optional)
        │
        ▼
dedup by fingerprint ─► findings + occurrences ─► defect-analysis agent ─► regression compare ─► reporting agent
        │
        ▼
persisted results, evidence, live events (SSE) ─► dashboard, defect lifecycle, reports, integrations, schedules
```

The orchestrator is `app/workers/pipeline.py`. Each stage writes `RunEvent` rows; the UI streams them via
`GET /api/v1/runs/{id}/events?stream=true` (Server-Sent Events). Counts shown in the UI are those persisted by the
pipeline; no progress percentage is synthesised.

## Backend modules

| Package | Responsibility |
|---|---|
| `app/core` | settings (env `TESTPILOT_*`), redaction, encryption (Fernet from `TESTPILOT_SECRET_KEY`), guarded HTTP client |
| `app/security` | `url_guard` (SSRF), `auth` (scrypt passwords, sessions, CSRF, RBAC, project scoping, audit) |
| `app/models` | SQLAlchemy models (36 tables): tenancy, projects/websites, runs/events, pages/elements, plans/cases/versions/executions, findings/occurrences/comments/history, evidence, baselines/comparisons, a11y/perf results, AI providers/agent runs, integrations/deliveries, schedules, reports, settings, audit |
| `app/crawler` | URL normalisation, exclusion and state-changing heuristics; bounded crawler with sitemap/robots, SPA route capture, link checks |
| `app/testing` | browser manager and network policy, in-page inventory/layout scripts, action DSL + policy, executor with self-healing, deterministic generator, page audits, defect fingerprinting |
| `app/visual` | OpenCV pixel diff, SSIM, heatmaps, blank-region detection, annotation |
| `app/accessibility` | vendored axe-core 4.14.1, WCAG criterion mapping, manual-check list |
| `app/performance` | PerformanceObserver lab metrics, Chromium CPU/network throttling (CDP), optional Lighthouse CLI |
| `app/agents` | provider interface (Ollama/OpenAI/Anthropic), agent runner with budgets/retries/validation/fallbacks |
| `app/services` | evidence store, events, findings persistence, severity rules, regression comparison, run creation |
| `app/workers` | DB-backed queue + worker (in-process or `python -m app.workers.runner`), persistent scheduler |
| `app/integrations` | Jira, GitHub, GitLab, Azure DevOps, Slack, Teams, SMTP email, signed webhooks; automatic notifications |
| `app/reporting` | PDF (ReportLab), Excel (openpyxl), HTML (Jinja2, autoescaped), JSON, CSV, JUnit |
| `app/api/v1` | REST endpoints (OpenAPI at `/api/docs`) |
| `app/legacy` | original POC scan and page, preserved and repaired |

## Key decisions

* **Kept `app/` at the repository root** (instead of `backend/app`) so the original startup command keeps working.
* **One worker abstraction, two deployments.** Runs are rows in `runs` claimed atomically
  (`UPDATE … WHERE status='queued'`). Locally the API process runs the worker (`TESTPILOT_WORKER_MODE=inprocess`);
  in Docker a separate `worker` service runs it against PostgreSQL. No Redis/Celery is required; the queue,
  events and schedules are durable in the database. On restart, runs left `running` are marked `interrupted`
  (never silently resumed); scheduled runs retry up to `max_retries`.
* **Redirect-safe network policy.** Playwright route handlers do not see redirect hops (verified for all three
  engines). The policy fetches each hop with redirects disabled, validates it, then fulfils the final response
  (subresources) or lets the browser follow an already-validated chain (documents).
* **Findings vs occurrences.** `fingerprint = sha1(category | normalized identity | error signature)`. Cache-busting
  query parameters are dropped from resource identities, numbers are normalised in error messages. A missing script
  on 4 pages × 3 viewports × 3 browsers is one finding with 36 occurrences. Fingerprints are stable across runs, which
  powers regression comparison and reopening of resolved defects.
* **Deterministic first.** Rule-based tests, layout geometry checks, axe-core and browser metrics work without any AI.
  AI agents add plans, cases, causes and narratives; their results are labelled and never override deterministic facts.
* **Truthful states.** Test statuses: Passed, Failed, Skipped, Blocked, Not executed, Requires manual verification —
  every non-pass has a reason. Unavailable metrics are stored as `null` and listed under `unavailable`.

## AI agents

| Agent | Implementation |
|---|---|
| Discovery | LLM over redacted page inventory → `DiscoveryOut` (journeys, areas); fallback from navigation |
| Planning | LLM → `PlanningOut` (scenarios with verified/inferred basis, coverage gaps); fallback from rule-based cases + skipped checks |
| Generation | LLM → `GenerationOut`; each case re-validated with the step DSL and static policy; rejected cases logged with reasons; accepted AI cases are always `requires_review` with `inferred` expectations |
| Execution | deterministic allow-listed orchestrator (recorded as an agent run, provider `deterministic`) |
| Vision | vision model over downscaled screenshots → `ai_suspected_visual` findings (confidence capped at 0.6) |
| Defect analysis | LLM → possible cause + recommendation per fingerprint; unknown fingerprints ignored; labelled `ai:<model>` or `rule-based` |
| Self-healing | deterministic exact-name candidates first, then optional LLM; accepted only if exactly one visible element matches; assertions never healed; proposals recorded for review |
| Reporting | LLM summary over real numbers; template fallback |
| Regression | deterministic comparison + optional LLM narrative |

Every invocation is persisted in `agent_runs` (provider, model, prompt version, status, validated output, validation
errors, sanitized log, latency, tokens, cost when a price is configured). Budgets: 30 calls / 200k tokens per run.
Prompts wrap website data in `<untrusted_website_data>` and the system prompt instructs the model to treat it as data.
The defence does not rely on the model obeying: outputs cannot execute anything outside the validated DSL and policy.

## Security controls

| Control | Where |
|---|---|
| SSRF (scheme, credentials, IP literals incl. decimal/hex/octal/IPv6-mapped/NAT64, DNS results, metadata hosts) | `app/security/url_guard.py` |
| Browser egress policy (methods, scope, third-party assets, redirects, WebSockets, downloads, service workers) | `app/testing/browser.py` |
| Server-side fetch guard (sitemaps, link checks, integrations) | `app/core/http.py` |
| Authorization of targets | `websites` table with authorizer, time and basis; enforced at run creation, scheduling and in the pipeline |
| RBAC + tenant isolation | `app/security/auth.py` — every project lookup is org-scoped and returns 404 across tenants |
| Sessions/CSRF | HttpOnly SameSite=Lax cookie with hashed token; double-submit CSRF header on mutations |
| Secrets | Fernet-encrypted provider keys, integration tokens and staging credentials; never returned by the API or sent to AI |
| Redaction | `app/core/redact.py` for events, agent payloads/logs, audit details, report content |
| Output safety | Jinja2 autoescape + CSP on HTML reports; spreadsheet formula-injection neutralisation; evidence served with `nosniff` |
| Audit | `audit_logs` for auth, authorization, runs, defects, baselines, providers, integrations, reports, settings |

**Known limitation:** browsers resolve DNS themselves, so DNS rebinding between TestPilot's check and the browser's
lookup cannot be fully excluded in-process. Production deployments should add network-level egress controls for the
worker (e.g. firewall rules denying RFC1918/link-local destinations). Lighthouse runs its own Chrome outside the
request interceptor and is therefore opt-in and only used on already-validated URLs.

## Frontend

`frontend/src/pages/*` — 20 routed pages (Overview, New Assessment, Projects, Website Discovery, Test Plans, Test
Cases, Live Execution, Functional, Responsive, Visual Intelligence, Accessibility, Performance, Defect Management,
AI Agents, Regression Testing, Test History, Reports, Integrations, User Management, Settings) plus Login.
Shared shell in `layouts/AppLayout.tsx` (collapsible sidebar, top bar with project selector, breadcrumbs, theme
toggle persisted to the user profile). Charts follow a validated colour-blind-safe palette with table views.
