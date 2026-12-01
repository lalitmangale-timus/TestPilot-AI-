# TestPilot AI — Autonomous Software Quality Assurance

**One URL. Intelligent Testing. Better Software.**

TestPilot AI is a QA platform (not a penetration-testing tool). It crawls an **authorized** website within strict
limits, generates structured test cases (rule-based and AI-assisted), executes them safely with Playwright, audits
responsive layout, visual regressions, accessibility and performance, deduplicates defects, and produces reports.

* Backend: FastAPI, SQLAlchemy 2, Alembic, Playwright (Chromium/Firefox/WebKit), OpenCV/Pillow, axe-core, optional Lighthouse
* Frontend: React 19 + TypeScript, Vite, Tailwind CSS 4, Lucide, Recharts, Framer Motion
* AI: Ollama by default (local, no paid API). Optional OpenAI and Anthropic through one provider interface.
* Storage: SQLite locally, PostgreSQL in production. Evidence files live outside the database.

Current state, verified features and test evidence: **[IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md)**.
Design: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** · Troubleshooting: **[docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md)** ·
Database migrations: **[docs/MIGRATIONS.md](docs/MIGRATIONS.md)** · API: **[docs/API.md](docs/API.md)**

## Quick start (Windows PowerShell)

```powershell
cd "C:\Timus\Test AI\TestPilot AI (own-project)"
.\scripts\install.ps1                      # venv, Python deps, browsers, frontend build, migrations
.\scripts\seed-demo.ps1                    # demo admin + project authorized for the local fixture (prints a one-time password)
.\scripts\start.ps1 -WithFixture           # app on http://127.0.0.1:8090 + demo site on http://127.0.0.1:8765
```

The original startup command still works unchanged:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
```

Open http://127.0.0.1:8090. With no accounts yet, the first registration creates the organization administrator.
The original single-page POC remains available at http://127.0.0.1:8090/legacy (and `POST /api/scan`).

To test the local demo site the server must be started with its exact address allow-listed (private addresses are
blocked by default): `$env:TESTPILOT_INTERNAL_ALLOWLIST="127.0.0.1:8765"` — `start.ps1 -WithFixture` does this.

### User journey

1. **Get started** (shown automatically when you have no projects): name the project, add the website you are authorized to test (Production, Staging or Sandbox), pick a first goal.
2. **Start Scan**: pick a scan type card (Quick Health Check, Functional, Responsive/Device, Accessibility, Performance, Full AI Audit), a scope (homepage, key pages, entire authorized site up to a page limit, or custom URLs) and devices. Everything else is under *Advanced settings*. The review panel lists checks, scope and limits before launch.
3. **Live Scan**: stage stepper, a site map built from real discovery events, the latest real screenshot per device, live counters with honest denominators, and an activity feed. Technical logs are one tab away.
4. **Results**: outcome banner (complete / partial / cancelled / failed) with scope and missing stages, headline metrics, charts that drill into Issues, an issue gallery, and the existing Function Checks / Device Testing / Visual Review / Accessibility / Performance pages as tabs.
5. **Issues** and **Reports** as before. Other tools live under *Advanced Tools* in the sidebar. Old URLs (`/assessments/new`, `/defects`) redirect.

**Scan outcome semantics.** A scan that hits its time limit before every selected stage finishes is recorded as `partial`, never `completed`. Every planned test run is stored with a status (including *Not executed* with a reason), so the outcome counts always add up. Execution reserves part of the time budget for selected audits. Failed tests are classified as a suspected site issue, an automation problem (element could not be located; not reported as a defect), or a browser/network problem. Runs recorded before this change get a derived `outcome` from the API.

### Optional local AI (Ollama)

```powershell
ollama serve                     # if not already running
ollama pull <a model you choose> # TestPilot discovers installed models; it never assumes names
```

Then add the provider under **AI Agents → Add provider** (or run `seed-demo.ps1`, which configures a discovered model).
Without a model, all non-AI testing works and agents run clearly labelled deterministic fallbacks.

### Tests

```powershell
.\scripts\test.ps1               # frontend typecheck/build + all backend, browser and E2E tests (excludes real-Ollama tests)
.\scripts\test.ps1 -Quick        # fast unit/API subset without browsers
.\scripts\test.ps1 -WithOllama   # also exercises the real local model
```

Run against PostgreSQL instead of SQLite by setting `TESTPILOT_TEST_DATABASE_URL=postgresql+psycopg://...`.

### Docker (PostgreSQL + API + worker)

```powershell
Copy-Item .env.example .env      # then set TESTPILOT_SECRET_KEY and POSTGRES_PASSWORD in .env
docker compose up -d --build     # http://127.0.0.1:8090
docker compose --profile demo up -d   # adds the demo site as demo-site:8765 inside the network
```

## Safety model (summary)

* Only websites added to a project **and** explicitly authorized (with a recorded basis) can be crawled or tested.
* SSRF protection on every request the browser makes (subresources, iframes, redirects hop-by-hop, WebSockets) and on
  every server-side fetch. Private, loopback, link-local, metadata and reserved addresses (IPv4/IPv6 and alternate
  encodings) are blocked unless an administrator allow-lists an exact `host:port`.
* **Read-only mode is the default:** write requests and form submissions are blocked; potentially state-changing
  URLs (logout, delete, checkout …) are skipped and logged. Interactive and authenticated-staging modes are explicit,
  and purchases, messages, registrations, password resets, deletions and contact forms are never submitted automatically.
* Tests use an allow-listed step DSL validated by Pydantic. There is no eval, generated code, shell or file access.
* Website content is passed to AI as redacted, untrusted data. AI output is schema-validated and policy-gated;
  AI-suggested causes and AI-suspected visual issues are labelled as such.

## Repository layout

```
app/            FastAPI backend (api, agents, crawler, testing, visual, accessibility, performance, reporting,
                security, services, workers, integrations, models, schemas, database, legacy)
migrations/     Alembic migrations (SQLite + PostgreSQL)
frontend/       React + TypeScript UI (built into frontend/dist and served at /)
fixtures/       Local intentional-defect demo website
tests/          Unit, API, pipeline, security, AI-contract and browser E2E tests
scripts/        Windows PowerShell install/start/test/seed scripts
tools/          Node tools (axe-core source, optional Lighthouse)
docs/           Architecture, API, migrations, troubleshooting
storage/        Runtime data: SQLite DB, evidence, reports (git-ignored)
```

Use only on websites you are authorized to test.
