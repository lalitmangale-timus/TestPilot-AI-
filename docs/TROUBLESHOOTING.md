# Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `Port 8090 is already in use` | Another process listens on 8090. `scripts\start.ps1 -Port 8091`, or find it with `Get-NetTCPConnection -LocalPort 8090` (do not kill unrelated processes). |
| Runs stay `queued` | The worker is not running. Locally `TESTPILOT_WORKER_MODE` must be `inprocess` (default). With `external`, start `scripts\worker.ps1`. If you launch uvicorn from a script, do not pipe its output into an unread pipe (it blocks the process). |
| Run fails with "No pages could be crawled" / "Destination blocked" for a local site | Private/loopback addresses are blocked. Allow-list the exact `host:port`: `$env:TESTPILOT_INTERNAL_ALLOWLIST="127.0.0.1:8765"` before starting the server. |
| "Not an authorized website of this project" | Add the origin under **Projects → Authorized websites** and confirm authorization. |
| `Executable doesn't exist` / browser unavailable | `.\.venv\Scripts\python.exe -m playwright install chromium firefox webkit`. Unavailable engines are reported as *Skipped* with the reason, not as failures. |
| Mojibake (`â—ˆ`, `Â·`) | Fixed: pages are read as UTF-8 and served with `charset=utf-8`; the legacy page uses HTML entities. If you edit HTML, save as UTF-8. |
| Frontend shows "Frontend not built" | `.\scripts\build-frontend.ps1` (creates `frontend/dist`). |
| Database migration errors | `.\.venv\Scripts\python.exe -m app.database.migrate`. For a disposable local DB, stop the server and delete `storage\testpilot.db`. See docs/MIGRATIONS.md. |
| AI agents always "deterministic fallback" | No provider selected in the assessment, provider disabled, model not set, or Ollama unreachable. Check **AI Agents → Test connection**. Large local models can take 30–60 s on first call (model load); raise the provider timeout. |
| Ollama from Docker | Containers reach the host via `http://host.docker.internal:11434` (set by compose). Ensure Ollama listens on an address reachable from Docker (`OLLAMA_HOST=0.0.0.0` on the host) and keep it firewalled from other networks. |
| Lighthouse "not installed" | `cd tools; npm ci`. Lighthouse uses the Playwright Chromium binary via `CHROME_PATH`. |
| Docker build fails at `playwright install` with `libatomic.so.1` | Fixed in the Dockerfile (installs `libatomic1`). Rebuild with `docker compose build --no-cache app`. |
| Docker Desktop: `cannot find dockerDesktopLinuxEngine` | Start Docker Desktop and wait until the engine is running. |
| Evidence images return 410 | The file was removed by retention/purge. Baselines and logos are kept. |
| Session expires / 401 | Sessions last `TESTPILOT_SESSION_HOURS` (12). Sign in again. Changing your password signs out other sessions. |
| Scheduled runs do not start | `TESTPILOT_SCHEDULER_ENABLED=true` on exactly one process type (the API locally, the worker in Docker). Schedules skip when the previous run is still queued/running. |
