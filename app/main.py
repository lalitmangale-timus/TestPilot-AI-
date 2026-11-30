"""TestPilot AI application entry point.

Startup (unchanged from the POC):
    .\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8090
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app.core.config import get_settings
from app.legacy.scan import legacy_scan
from app.security.url_guard import check_destination

LEGACY_HTML = Path(__file__).parent / "legacy" / "index.html"

app = FastAPI(title="TestPilot AI", version="1.0.0")


class Scan(BaseModel):
    url: str
    authorized: bool = False


def _legacy_page() -> HTMLResponse:
    return HTMLResponse(LEGACY_HTML.read_text(encoding="utf-8"), media_type="text/html; charset=utf-8")


@app.get("/legacy", response_class=HTMLResponse, include_in_schema=False)
async def legacy_home():
    return _legacy_page()


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def home():
    return _legacy_page()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/api/scan")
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
