# TestPilot AI — Implementation status

Last updated: 2026-12-01. Specification: `TestPilot_AI_Master_Development_Prompt.md`.

Legend: **✅ Verified** = implemented and exercised by an automated test or an executed command listed below ·
**🟡 Implemented, unverified** = code exists but has not been exercised against the real external system ·
**⛔ Blocked** = needs something only the user can provide · **⏳ Pending** = not implemented.

## Test evidence (actual results)

| Command | Result |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -m "not ollama"` (SQLite) | **91 passed**, 2 deselected, 0 failed (185 s) |
| `.\.venv\Scripts\python.exe -m pytest -m ollama -s` (real local Ollama, `qwen3.5:9b`) | **2 passed**: discovery + generation agents succeeded (0 validation errors); vision agent succeeded |
| `TESTPILOT_TEST_DATABASE_URL=postgresql+psycopg://…` + `pytest tests/test_api.py tests/test_pipeline_fixture.py tests/test_security_engine.py` (PostgreSQL 17 in Docker) | **48 passed** |
| `alembic upgrade head` / `alembic check` / `downgrade base` / `upgrade head` on SQLite and PostgreSQL 17 | all succeeded, "No new upgrade operations detected", 36 tables |
| `cd frontend; npx tsc -b; npx vite build` | 0 type errors (TypeScript 7.0.2), build succeeded |
| `pytest tests/test_e2e_ui.py` (real uvicorn + built UI + Chromium) | **2 passed**: full UI flow over all 20 pages with no console errors; results persist across a server restart |
| `pytest tests/test_lighthouse.py` | passed — Lighthouse 13.6.0 measured LCP/CLS/FCP/TBT/Speed Index on the fixture |
| PowerShell scripts parse check; `scripts\seed-demo.ps1` run twice on a temp DB | 0 parse errors; seed idempotent |
| Server startup `python -m uvicorn app.main:app --host 127.0.0.1 --port 8090` | `/health` ok, UTF-8 page served, worker started |
| Docker image build + compose stack | see "Deployment" below |

Test files: `tests/test_phase1_baseline.py` (33), `test_pipeline_fixture.py` (9), `test_api.py` (24),
`test_ai.py` (7 mocked + 2 real-Ollama), `test_security_engine.py` (15), `test_e2e_ui.py` (2), `test_lighthouse.py` (1).

## Gate 1 — Stabilize POC

| Feature | Status | Evidence |
|---|---|---|
| UTF-8 end to end, mojibake fixed (`◈ · ×`) | ✅ | `test_legacy_page_utf8_no_mojibake`; JSON/CSV/HTML reports UTF-8 (CSV with BOM) |
| Defect dedup by stable fingerprint, occurrences preserved | ✅ | `test_dedup_*`; fixture: missing JS = 1 finding across pages × 3 viewports × 3 browsers |
| Separate categories: navigation failure, failed asset, failed API, network failure, blocked request, JS error, console | ✅ | `test_expected_defects_detected` |
| Legacy `/api/scan` and page preserved (now `/legacy`), JSON export download, screenshots | ✅ | `test_legacy_scan_against_fixture_dedups_missing_js` (download fixed: object URL no longer revoked before click) |
| Input validation, timeouts, retries, browser cleanup | ✅ | URL guard tests; executor retries on infrastructure errors only |
| Port 8090 kept; configurable port | ✅ | `scripts\start.ps1 -Port` |

## Gate 2 — Database, crawler, structured cases, safe executor, live progress

| Feature | Status | Evidence |
|---|---|---|
| Normalized schema (36 tables), Alembic migrations, SQLite + PostgreSQL | ✅ | migration commands above |
| Bounded same-origin crawler: links, sitemap.xml/robots, redirects, SPA routes, metadata, inventory, page graph | ✅ | `test_discovery_respects_scope_and_skips_state_changing` (sitemap-only page found, 404 recorded) |
| Limits: pages, depth, duration, delay, concurrency, timeouts, exclusions, allowed origins; capped crawls reported as capped | ✅ | Discovery page shows cap notice; `crawl_capped`/`cap_reasons` |
| Read-only mode: write requests blocked, state-changing URLs skipped and logged | ✅ | fixture `/logout`, `/account/delete` never requested; no POST reached the fixture |
| Interactive / staging modes, approvals, forbidden form purposes | ✅ (policy) / 🟡 (staging login against a real app) | `test_policy_*`; staging login implemented, not exercised against a real login form |
| Structured cases with allow-listed DSL, deterministic assertions, verified vs inferred expectations | ✅ | `test_schema_rejects_unsafe_steps`, generator cases |
| Statuses Passed/Failed/Skipped/Blocked/Not executed/Requires manual verification with reasons | ✅ | `test_executions_statuses_truthful`, `test_self_healing_preserves_assertions` |
| Test case CRUD, versions, review, import/export JSON/CSV, rerun | ✅ | `test_case_crud_validation_and_export` |
| Chromium/Firefox/WebKit, isolated contexts, screenshots, optional trace/video, retries, cancellation, deadlines | ✅ (trace/video 🟡) | `test_cross_browser_dedup_firefox_webkit`, `test_cancel_running_run_keeps_partial_results`; trace/video code paths not covered by a test |
| Live progress events (SSE) | ✅ | `test_sse_stream_replays_events`, E2E live page |

## Gate 3 — AI providers and agents

| Feature | Status | Evidence |
|---|---|---|
| Unified provider interface: Ollama, OpenAI, Anthropic (structured JSON output) | ✅ Ollama (real) · ✅ OpenAI/Anthropic request/response contracts (mocked) · 🟡 live OpenAI/Anthropic | `test_openai_and_anthropic_contracts`; live calls need user API keys |
| Model discovery (no assumed names), connection test, latency/token/cost metrics | ✅ | `/ai/discover`, provider test (real Ollama 42 s cold start) |
| Discovery, Planning, Generation, Vision, Defect analysis, Self-healing, Reporting, Regression agents; Execution as deterministic orchestrator | ✅ | mocked pipeline test covers all LLM agents except vision; real Ollama: discovery, generation, vision |
| Schema validation, retries, budgets, labelled deterministic fallbacks | ✅ | `test_agent_validation_failure_falls_back_and_is_labelled` |
| Unsafe AI output rejected (metadata navigation, `evaluate`, delete-account click, selector-engine escape) | ✅ | `test_pipeline_with_mock_ai_rejects_unsafe_generated_cases` (4 of 5 rejected and logged) |
| Prompt injection handling + redaction before AI | ✅ | `test_prompt_is_framed_as_untrusted_and_redacted`; fixture page contains an injection payload |
| Self-healing audited, assertions never healed | ✅ | `test_self_healing_preserves_assertions` (fixed a fuzzy-match bug found by this test) |

## Gate 4 — Visual, accessibility, performance

| Feature | Status | Evidence |
|---|---|---|
| Viewport presets 1920/1440/1366/768/390/360 + custom, landscape, touch | ✅ | wizard + `Viewport` schema |
| DOM/CSS checks: overflow, overlap, clipping, off-screen/invisible controls, small touch targets, broken/distorted images, unusable menus; OpenCV blank regions; annotated screenshots | ✅ | fixture overflow/overlap/touch-target detected; healthy page has 0 false positives |
| Intended overlays excluded (fixed/sticky) | ✅ | cookie banner/header not flagged |
| AI-suspected visual issues separated from deterministic findings | ✅ | `ai_suspected_visual` category, confidence ≤ 0.6 |
| Visual baselines (explicit approval), pixel + SSIM diff, heatmaps, ignore regions, threshold, stabilization, history, side-by-side + draggable comparison | ✅ | `test_visual_regression_after_baseline_approval` (variant B detected) |
| axe-core 4.14.1, WCAG criterion mapping, manual-check list, no compliance claims | ✅ | missing label on `#phone` detected |
| Lab performance: LCP/CLS/FCP/TBT/TTFB/load/requests/bytes/slow requests; CPU/network throttling (Chromium); unavailable metrics reported as null | ✅ | `test_evidence_a11y_perf_and_baselines`, cross-browser test |
| Lighthouse integration (optional) | ✅ | `test_lighthouse_metrics_on_fixture` |

## Gate 5 — Enterprise UI, projects, defects, reports, regression

| Feature | Status | Evidence |
|---|---|---|
| 20 routed pages, collapsible sidebar, breadcrumbs, light/dark (persisted to profile), toasts, loading/empty/error states, responsive layout | ✅ | E2E visits all pages, checks console errors, mobile overflow, theme persistence |
| Dashboard with real counts and denominators | ✅ | `test_dashboard_counts_match_database` |
| Assessment wizard (quick/advanced, 8 steps) | ✅ | E2E launches a run through the wizard |
| Defect lifecycle: severities, statuses, assignee, history, comments, bulk, filters/sort/search, editable explainable severity rules | ✅ | `test_finding_lifecycle_history_bulk_comments` |
| Reports PDF/Excel/HTML/JSON/CSV/JUnit with branding, limitations, formula-injection protection, access control | ✅ | `test_reports_all_formats_open_correctly` (PDF text extracted, XLSX re-opened) |
| Regression: new/resolved/not-retested/recurring defects, test outcome changes, visual changes | ✅ | regression summary in visual regression test |
| Auth (scrypt, sessions, CSRF), registration toggle, RBAC (5 roles), tenant isolation, audit log | ✅ | `test_csrf_*`, `test_rbac_*`, `test_tenant_isolation`, `test_audit_log_records_sensitive_actions` |

## Gate 6 — Integrations, scheduling, deployment

| Feature | Status | Evidence |
|---|---|---|
| Webhook (HMAC-signed) | ✅ | real local delivery in `test_webhook_integration_real_local_delivery` |
| Jira, GitHub, GitLab, Azure DevOps, Slack, Teams, SMTP email adapters with connection tests, explicit approval for external writes, delivery log | 🟡 | implemented; not verified against live services (requires your credentials) |
| Automatic new-defect notifications (admin-enabled `auto_notify`) | 🟡 | code path implemented; not exercised end-to-end |
| CI/CD trigger/status/JUnit with per-project token | ✅ | `test_ci_trigger_and_junit` |
| Persistent scheduler: once/daily/weekly/interval, time zones, overlap prevention, retries, restart recovery | ✅ | `test_schedules_validation_and_tick`, `test_restart_recovery_marks_interrupted_and_schedule_retries` |
| Docker image + Compose (PostgreSQL, API, worker, optional demo site), health checks, volumes | see below | |
| Windows PowerShell scripts (install/start/test/seed/fixture/worker/frontend) | ✅ parse + seed executed · 🟡 `install.ps1` not re-run end to end on a clean machine | |

## Deployment

| Item | Status | Evidence |
|---|---|---|
| `docker compose build` (node build stage + Python 3.12 + Chromium/Firefox/WebKit) | ✅ | image `testpilot-ai:latest` 5.7 GB (first attempt failed on missing `libatomic1`; fixed in Dockerfile) |
| `docker compose --profile demo up -d` (PostgreSQL 17, API, separate worker, demo site) | ✅ | all four services healthy; `/ready` reported database migration `5b6dfa503612` |
| Assessment through the containerized API + worker on PostgreSQL, 3 browsers × 3 viewports | ✅ | run completed: 8 pages, 31 cases, 93 executions (78 passed, 9 failed, 6 blocked), 63/63 audits, 24 unique defects from 219 observations; missing JS = 1 defect, 55 occurrences |
| PDF report in container | ✅ | 418 KB PDF generated |
| Ollama reachable from containers via `host.docker.internal` | ✅ | `/ai/discover` available from the container |
| Verification stack removed afterwards | ✅ | `docker compose -p tpverify down -v` (the built image is kept locally) |

## Known limitations

* DNS rebinding cannot be fully prevented in-process because browsers resolve DNS themselves; add network-level egress
  rules for workers in production (see docs/ARCHITECTURE.md).
* Lighthouse runs its own Chrome outside TestPilot's request interception (opt-in, only for validated URLs).
* Pause/resume of a running assessment is not supported (cancel keeps partial results); the UI does not show a pause button.
* Overlap and blank-region detection are heuristics (confidence 0.7 and 0.4); AI vision results are suggestions.
* Automated accessibility checks cover a subset of WCAG 2.2; results never certify compliance.
* Speed Index requires Lighthouse; LCP/CLS/TBT availability depends on the browser engine and is reported per result.
* Login rate limiting is per process (in memory); use a reverse proxy rate limit for multi-instance deployments.
* SQLite → PostgreSQL data copy is not automated.
* The live Timus Consulting website was not tested (no permission was given); all verification used the local fixture.

## Continuation points (if work resumes)

1. Verify live integrations with real credentials (Jira, GitHub, GitLab, Azure DevOps, Slack, Teams, SMTP) and record results here.
2. Verify OpenAI/Anthropic providers with real keys (`AI Agents → Test connection`).
3. Exercise staging mode against a real sandbox login form and an approved state-changing case.
4. Add a test for trace/video evidence capture and for automatic notifications.
5. Optional: per-run object storage backend (S3-compatible) for evidence in multi-node deployments.
