"""TestPilot AI application entry point.

Startup (unchanged from the POC):
    .\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090

* /                -> React platform UI (frontend/dist) when built, otherwise the legacy page
* /legacy          -> original single-page POC UI (repaired)
* /api/scan        -> original POC endpoint (kept, now with deduplicated defects)
* /api/v1/...      -> versioned REST API (OpenAPI at /api/docs)
* /health, /ready  -> liveness and readiness
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import PROJECT_ROOT, get_settings
from app.legacy.scan import legacy_scan
from app.security.url_guard import check_destination

log = logging.getLogger("testpilot")
LEGACY_HTML = Path(__file__).parent / "legacy" / "index.html"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
VERSION = "1.0.0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = get_settings()
    s.resolved_secret_key()
    if s.auto_migrate:
        from app.database.migrate import upgrade_to_head
        await asyncio.to_thread(upgrade_to_head)
    tasks: list[asyncio.Task] = []
    worker = None
    stop = asyncio.Event()
    if s.env != "test":
        from app.workers.queue import Worker, recover_interrupted
        if s.worker_mode == "inprocess":
            interrupted = await asyncio.to_thread(recover_interrupted, True)
            if interrupted:
                log.warning("Marked runs %s as interrupted after restart", interrupted)
            worker = Worker()
            tasks.append(asyncio.create_task(worker.run_forever(), name="worker"))
        from app.services.hardware import sampler
        tasks.append(asyncio.create_task(sampler(stop), name="hardware-sampler"))
        if s.scheduler_enabled:
            from app.workers.scheduler import scheduler_loop
            tasks.append(asyncio.create_task(scheduler_loop(stop=stop), name="scheduler"))
    yield
    stop.set()
    if worker:
        await worker.stop()
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="TestPilot AI", version=VERSION, lifespan=lifespan, docs_url="/api/docs", redoc_url=None,
              openapi_url="/api/openapi.json",
              description="Autonomous Software Quality Assurance. One URL. Intelligent Testing. Better Software.")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.url.path.startswith("/api/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    ct = response.headers.get("content-type", "")
    if ct.startswith(("text/html", "application/json", "text/csv", "text/plain")) and "charset" not in ct:
        response.headers["content-type"] = ct + "; charset=utf-8"
    return response


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    error_id = uuid.uuid4().hex[:10]
    log.exception("Unhandled error %s on %s %s", error_id, request.method, request.url.path)
    return JSONResponse({"detail": "Internal server error.", "error_id": error_id}, status_code=500)


# --- API v1 -------------------------------------------------------------------------
from app.api.v1 import ai, auth, cases, findings, platform, projects  # noqa: E402

api = APIRouter(prefix="/api/v1")
for r in (auth.router, projects.router, cases.router, findings.router, ai.router, platform.router):
    api.include_router(r)
app.include_router(api)


@app.get("/health", tags=["ops"])
async def health():
    return {"status": "ok", "version": VERSION}


@app.get("/ready", tags=["ops"])
async def ready():
    checks = {}
    try:
        from app.database.session import get_engine
        with get_engine().connect() as c:
            c.execute(text("SELECT 1"))
            ver = c.execute(text("SELECT version_num FROM alembic_version")).scalar()
        checks["database"] = {"ok": True, "migration": ver}
    except Exception as exc:  # noqa: BLE001
        checks["database"] = {"ok": False, "error": exc.__class__.__name__}
    try:
        probe = get_settings().storage_dir / ".ready"
        probe.write_text("ok", encoding="utf-8")
        checks["storage"] = {"ok": True}
    except OSError as exc:
        checks["storage"] = {"ok": False, "error": str(exc)[:100]}
    ok = all(c["ok"] for c in checks.values())
    return JSONResponse({"ready": ok, "checks": checks}, status_code=200 if ok else 503)


# --- Legacy POC (preserved) ---------------------------------------------------------
class Scan(BaseModel):
    url: str
    authorized: bool = False


def _legacy_page() -> HTMLResponse:
    return HTMLResponse(LEGACY_HTML.read_text(encoding="utf-8"), media_type="text/html; charset=utf-8")


@app.get("/legacy", response_class=HTMLResponse, include_in_schema=False)
async def legacy_home():
    return _legacy_page()


@app.post("/api/scan", tags=["legacy"])
async def scan(req: Scan):
    if not get_settings().legacy_scan_enabled:
        raise HTTPException(404, "Legacy scan endpoint is disabled.")
    if not req.authorized:
        raise HTTPException(400, "Confirm authorization first.")
    url = req.url.strip()
    g = await check_destination(url)
    if not g.allowed:
        raise HTTPException(400, f"URL rejected: {g.reason} Only public HTTP(S) URLs are allowed.")
    return await legacy_scan(url)


# --- Frontend (SPA) -----------------------------------------------------------------
@app.get("/{full_path:path}", include_in_schema=False)
async def spa(full_path: str):
    if full_path.startswith(("api/", "health", "ready")):
        raise HTTPException(404, "Not found")
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        return _legacy_page() if full_path in ("", "index.html") else JSONResponse(
            {"detail": "Frontend not built. Run scripts/build-frontend.ps1 or use /legacy."}, status_code=404)
    candidate = (FRONTEND_DIST / full_path).resolve()
    if full_path and FRONTEND_DIST.resolve() in candidate.parents and candidate.is_file():
        headers = {"Cache-Control": "public, max-age=31536000, immutable"} if "/assets/" in f"/{full_path}" else {}
        return FileResponse(candidate, headers=headers)
    return HTMLResponse(index.read_text(encoding="utf-8"), headers={"Cache-Control": "no-cache"})
