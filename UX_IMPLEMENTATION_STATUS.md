# UX implementation status (TestPilot_AI_UX_Master_Prompt.md)

Continuation checkpoint. Status: done | partial | todo.

| # | Task | Status | Files | Verification |
|---|------|--------|-------|--------------|
| 1 | Honest run outcome (`partial` on time limit), derived outcome for old runs, counter reconciliation, scope summary | done | app/services/run_outcome.py, app/workers/pipeline.py, app/api/common.py, app/reporting/builder.py | tests/test_run_outcome.py (observed 68-case pattern), tests/test_api.py |
| 2 | Per-stage status (pending/running/completed/partial/skipped/failed/cancelled), exec time budget reserved for audits, cancelled/time-limited jobs persisted as Not executed with reason, skipped audits counted | done | app/workers/pipeline.py | test_api::test_run_outcome_insights_and_graph_events |
| 3 | Crawl graph events: `crawling` event, `parent`, genuine `children` discovery edges, live discovered count | done | app/crawler/crawler.py | test_api graph-events assertion, e2e |
| 4 | Locator reliability: full accessible name (`__tpName`) for role locators; failure kind defect/automation/infrastructure; automation failures not reported as defects | done | app/testing/page_scripts.py, generator.py, executor.py, migrations/versions/20261202_* | tests/test_run_outcome.py |
| 5 | SSE resume via Last-Event-ID; client dedupes by seq; batched rendering | done | app/api/v1/projects.py, frontend LiveExecution.tsx | test_api::test_sse_resumes_after_last_event_id, e2e reload check |
| 6 | Run insights endpoint (page×category matrix, gallery, device coverage, failure kinds, milestones) | done | app/api/v1/projects.py | test_api |
| 7 | Custom-URL scope (`seed_urls`, must be inside authorized origins) | done | app/schemas/assessment.py, app/crawler/crawler.py | test_api::test_custom_urls_must_stay_in_scope |
| 8 | Navigation: 8 main items + collapsible Advanced Tools, RBAC-filtered, run context kept in links, route aliases | done | layouts/AppLayout.tsx, main.tsx | e2e visits all old + new routes |
| 9 | Onboarding (landing when no projects), Start Scan cards + Advanced + review panel, rerun with adjusted scope (`?from=`) | done | pages/Onboarding.tsx, pages/NewAssessment.tsx, Overview.tsx, Projects.tsx | e2e |
| 10 | Live Scan workspace: stepper, crawl graph (cluster/zoom/pan/fit/search/list/legend/details), snapshot preview per device, metrics with rings, activity/issues/screenshots/logs tabs | done | pages/LiveExecution.tsx, components/CrawlGraph.tsx | e2e |
| 11 | Results: outcome banner, 4 headline metrics, severity donut, outcome bar incl. not executed, device coverage, pipeline completion, heatmap, milestones, gallery, embedded tabs, next actions | done | pages/Results.tsx, components/ui.tsx (EmbeddedCtx) | e2e |
| 13 | Agents page: employee-style cards (AGT IDs), green/red working state, real pause/resume honoured by the worker (`GET/PUT /ai/agents`) | done | components/AgentCards.tsx, app/api/v1/ai.py, app/agents/agents.py, pipeline.py | test_api::test_agents_status_and_pause, test_ai::test_paused_agent_is_not_called |
| 12 | Theme/a11y polish (reduced motion, labels, table views), README | done | index.css, README.md | e2e dark theme + mobile overflow |

## Not done / limits
- No live video frames: the preview shows the latest real screenshot (labelled "Snapshot"); no extra capture loop was added.
- History status filter matches stored status; legacy runs whose derived outcome is `partial` still filter under `completed` (the badge shows `partial`).
- Graph for live scans comes from events; for finished scans from saved page records. Legacy scans have no `parent` in events but do in page records.
- Not verified: AI provider-backed Full AI Audit (needs a real key), screen-reader pass with a real assistive technology.

## Verification (2026-12-01)
- `pytest -m "not ollama"`: 103 passed, 2 deselected (Ollama). Baseline before changes: 91 passed.
- `tsc -b` and `vite build`: clean.
- Browser e2e (Chromium, local fixture site): onboarding -> scan setup -> live scan -> reload replay without duplicate events -> results -> every old and new route -> issue detail -> xlsx report -> dark theme persisted -> 390px mobile without horizontal overflow.
- Screenshots reviewed: test-results/e2e/05-live-done.png (site map), 05b-results.png, page-01_scan_new.png, 08-mobile-defects.png.
