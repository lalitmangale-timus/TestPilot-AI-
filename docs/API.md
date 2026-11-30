# REST API (v1)

Interactive OpenAPI docs: **http://127.0.0.1:8090/api/docs** (schema at `/api/openapi.json`).

Conventions
* Base path `/api/v1`. JSON in/out, UTF-8. Errors: `{"detail": "..."}` (validation errors list field paths).
* Auth: session cookie `tp_session` from `POST /auth/login` or `/auth/register`. Mutating requests must send
  `X-CSRF-Token` equal to the `tp_csrf` cookie (returned as `csrf_token` too).
* Lists: `?page=1&page_size=50` (max 200) → `{total, page, page_size, items}`.
* Cross-tenant or inaccessible resources return **404**; insufficient role returns **403**.

| Area | Endpoints |
|---|---|
| Ops | `GET /health`, `GET /ready` |
| Auth | `GET /auth/config`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `GET/PATCH /auth/me`, `POST /auth/change-password` |
| Org & users | `GET/PATCH /org`, `POST /org/logo`, `GET/POST /users`, `PATCH /users/{id}`, `GET /audit-logs` |
| Projects | `GET/POST /projects`, `GET/PATCH/DELETE /projects/{id}`, `POST/DELETE /projects/{id}/websites[/{wid}]`, `GET/PUT/DELETE /projects/{id}/members[/{uid}]`, `POST /projects/{id}/ci-token`, `GET /projects/{id}/storage`, `POST /projects/{id}/evidence/purge` |
| Assessments & runs | `POST /projects/{id}/assessments`, `GET /projects/{id}/runs`, `GET /runs`, `GET /runs/{id}`, `POST /runs/{id}/cancel`, `POST /runs/{id}/rerun`, `GET /runs/{id}/events[?after=&stream=true]` (SSE), `GET /viewport-presets` |
| Discovery | `GET /runs/{id}/pages` (pages, graph edges, inventory totals), `GET /pages/{id}/elements`, `GET /runs/{id}/plan` |
| Test cases | `GET/POST /projects/{id}/cases`, `GET/PUT/DELETE /cases/{id}`, `POST /cases/{id}/review`, `GET /cases/{id}/versions/{v}`, `GET /projects/{id}/cases/export?fmt=json|csv`, `POST /projects/{id}/cases/import`, `POST /projects/{id}/cases/rerun`, `POST /cases/validate`, `GET /runs/{id}/executions` |
| Findings | `GET /projects/{id}/findings` (filters: severity, status, category, source, q, run_id, assignee_id, sort), `GET /findings`, `GET/PATCH /findings/{id}`, `POST /findings/bulk`, `POST /findings/{id}/comments`, `POST /findings/{id}/send`, `GET /findings/meta` |
| Evidence | `GET /evidence/{id}[?download=true]`, `GET /evidence/{id}/meta`, `DELETE /evidence/{id}`, `GET /runs/{id}/evidence` |
| Visual | `GET /projects/{id}/baselines`, `POST /baselines/{id}/review`, `PUT /baselines/{id}/regions`, `POST /runs/{id}/baselines/promote`, `GET /runs/{id}/visual`, `GET /projects/{id}/screenshots` |
| A11y / perf | `GET /runs/{id}/accessibility`, `GET /runs/{id}/performance` |
| Regression | `GET /runs/{id}/regression[?base_run_id=]` |
| AI | `GET /ai/discover`, `GET/POST /ai/providers`, `PUT/DELETE /ai/providers/{id}`, `POST /ai/providers/{id}/test`, `GET /ai/providers/{id}/models`, `GET /ai/agent-runs`, `GET /ai/metrics`, `GET /runs/{id}/agents` |
| Integrations | `GET/POST /integrations`, `PUT/DELETE /integrations/{id}`, `POST /integrations/{id}/test`, `POST /integrations/{id}/test-message`, `GET /integrations/{id}/deliveries` |
| Schedules | `GET/POST /projects/{id}/schedules`, `GET /schedules`, `PUT/DELETE /schedules/{id}`, `POST /schedules/{id}/run-now` |
| Reports | `POST /projects/{id}/reports` (`format`: pdf, xlsx, html, json, csv, junit; `template`: technical, executive), `GET /projects/{id}/reports`, `GET /reports/{id}/download` |
| Dashboard & settings | `GET /dashboard[?project_id=]`, `GET /settings`, `PUT /settings/severity-rules`, `GET /system/browsers` |
| CI/CD (token auth) | `POST /ci/projects/{id}/trigger`, `GET /ci/runs/{id}`, `GET /ci/runs/{id}/junit` — header `X-TestPilot-Token` |
| Legacy POC | `POST /api/scan` (unversioned, preserved), page `/legacy` |

## Example: launch an assessment

```bash
curl -c jar -H "Content-Type: application/json" -d '{"email":"admin@example.local","password":"..."}' http://127.0.0.1:8090/api/v1/auth/login
CSRF=$(grep tp_csrf jar | awk '{print $7}')
curl -b jar -H "X-CSRF-Token: $CSRF" -H "Content-Type: application/json" \
  -d '{"authorization_confirmed": true, "config": {"start_url": "http://127.0.0.1:8765/", "max_pages": 10}}' \
  http://127.0.0.1:8090/api/v1/projects/1/assessments
curl -b jar -N "http://127.0.0.1:8090/api/v1/runs/1/events?stream=true"
```

`config` fields (all bounded and validated): `start_url`, `allowed_origins`, `excluded_patterns`, `max_pages` (≤200),
`max_depth` (≤6), `max_duration_s` (≤3600), `request_delay_ms`, `concurrency` (≤6), `page_timeout_ms`, `use_sitemap`,
`browsers` (chromium/firefox/webkit), `viewports` [{name,width,height,is_mobile,has_touch,device_scale_factor,landscape}],
`categories` (functional, responsive, visual, accessibility, performance, ai_analysis), `mode`
(read_only/interactive/staging), `approve_state_changing` (staging only), `allow_third_party_assets`,
`check_external_links`, `headless`, `capture_full_page`, `record_video`, `record_trace`, `retries`,
`functional_all_viewports`, `visual_threshold`, `performance` {cpu_slowdown, network, use_lighthouse},
`ai` {provider_id, agents, vision, max_ai_cases, max_vision_images}. Optional top-level `staging_auth`
(staging mode only; encrypted at rest).
