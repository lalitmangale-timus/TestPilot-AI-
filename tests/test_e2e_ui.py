"""Browser E2E test of the built React UI against a real uvicorn server and the local fixture site.

Requires `frontend/dist` (run scripts/build-frontend.ps1). Screenshots are written to test-results/e2e/.
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import expect, sync_playwright

from fixtures.demo_site.server import FixtureServer

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test-results" / "e2e"
pytestmark = [pytest.mark.e2e, pytest.mark.browser]
# new journey routes plus every pre-existing route (old bookmarks must keep working)
PAGES = ["/", "/scan/new", "/assessments/new", "/projects", "/onboarding", "/results", "/issues", "/discovery", "/plans", "/cases", "/live",
         "/functional", "/responsive", "/visual", "/accessibility", "/performance", "/defects", "/agents", "/regression", "/history",
         "/reports", "/integrations", "/users", "/settings"]


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="module")
def server():
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        pytest.skip("frontend/dist not built")
    fx = FixtureServer(_free_port()).start()
    port = _free_port()
    tmp = Path(tempfile.mkdtemp(prefix="tp-e2e-"))
    env = dict(os.environ, TESTPILOT_ENV="development", TESTPILOT_STORAGE_DIR=str(tmp), TESTPILOT_DATABASE_URL=f"sqlite:///{(tmp / 'e2e.db').as_posix()}",
               TESTPILOT_INTERNAL_ALLOWLIST=f"127.0.0.1:{fx.port}", TESTPILOT_ALLOW_REGISTRATION="true", TESTPILOT_SCHEDULER_ENABLED="false")
    OUT.mkdir(parents=True, exist_ok=True)
    log = open(OUT / "server.log", "ab")
    base = f"http://127.0.0.1:{port}"
    state = {}

    def start():
        state["proc"] = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                                         cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        for _ in range(80):
            try:
                if httpx.get(base + "/ready", timeout=1).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
        state["proc"].kill()
        raise RuntimeError("server did not start; see test-results/e2e/server.log")

    def stop():
        state["proc"].terminate()
        try:
            state["proc"].wait(15)
        except subprocess.TimeoutExpired:
            state["proc"].kill()

    def restart():
        stop()
        start()

    start()
    yield {"base": base, "fixture": fx, "restart": restart}
    stop()
    log.close()
    fx.stop()


def test_full_ui_flow(server):
    OUT.mkdir(parents=True, exist_ok=True)
    base, fx = server["base"], server["fixture"]
    errors: list[str] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("console", lambda m: errors.append(f"{page.url}: {m.text}") if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(f"{page.url}: {e}"))
        page.goto(base + "/")
        # bootstrap registration
        page.get_by_label("Full name").fill("E2E Admin")
        page.get_by_label("Organization").fill("E2E Org")
        page.get_by_label("Email").fill("e2e@example.test")
        page.get_by_label("Password").fill("E2ePassword123")
        page.get_by_role("button", name="Create account").click()
        # no projects yet: the landing page is the guided onboarding
        expect(page.get_by_role("heading", name="Welcome to TestPilot AI")).to_be_visible()
        page.screenshot(path=str(OUT / "01-onboarding.png"))
        page.get_by_label("Project name").fill("Demo fixture")
        page.get_by_role("button", name="Create project").click()
        page.get_by_label("Website URL").fill(fx.base_url)
        page.get_by_text("Sandbox", exact=True).click()
        page.get_by_label("Who authorized testing?").fill("Local fixture owned by the QA team")
        page.get_by_label("I am authorized to test this website").check()
        page.get_by_role("button", name="Add website").click()
        page.get_by_text("Responsive / Device", exact=True).click()
        page.screenshot(path=str(OUT / "02-onboarding-goal.png"))
        page.get_by_role("button", name="Set up scan").click()
        # scan setup: visual cards, advanced collapsed; enable every non-AI check for broad coverage
        expect(page.get_by_role("heading", name="Start scan")).to_be_visible()
        expect(page.get_by_label("Start URL")).to_have_value(fx.base_url)
        page.get_by_role("button", name="Advanced settings").click()
        for cat in ("functional", "accessibility", "performance"):
            page.locator(f"#cat-{cat}").check()
        page.get_by_label("I am authorized to test this scope").check()
        page.screenshot(path=str(OUT / "03-scan-setup.png"), full_page=True)
        page.get_by_role("button", name="Launch scan").click()
        expect(page.get_by_role("heading", name="Live scan")).to_be_visible()
        expect(page.get_by_text(re.compile("Live stream connected|replay of recorded events"))).to_be_visible(timeout=15000)
        page.wait_for_timeout(6000)
        expect(page.locator("svg[aria-label^='Crawl map']")).to_be_visible()  # graph built from real discovery events
        page.screenshot(path=str(OUT / "04-live-running.png"))
        expect(page.locator("text=Run completed").first).to_be_visible(timeout=240000)
        page.wait_for_timeout(2000)
        page.screenshot(path=str(OUT / "05-live-done.png"), full_page=True)
        # reload replays recorded events without duplicates
        page.reload()
        expect(page.get_by_text("replay of recorded events")).to_be_visible(timeout=15000)
        assert page.locator("text=Run completed").count() == 1
        # results: honest outcome banner and charts
        page.get_by_role("button", name="View results").click()
        expect(page.get_by_text("Scan complete", exact=True)).to_be_visible()
        expect(page.get_by_text("Issues by severity")).to_be_visible()
        page.wait_for_timeout(1000)
        page.screenshot(path=str(OUT / "05b-results.png"), full_page=True)
        page.get_by_role("tab", name="Device Testing").click()
        page.wait_for_timeout(800)
        assert not page.get_by_role("alert").count()
        # every page renders without errors
        for i, path in enumerate(PAGES):
            page.goto(base + path)
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(500)
            assert page.locator("h1").first.is_visible(), path
            assert not page.get_by_role("alert").count() or path in ("/agents",), f"error alert on {path}: {page.get_by_role('alert').first.inner_text()}"
            page.screenshot(path=str(OUT / f"page-{i:02d}{path.replace('/', '_') or '_root'}.png"), full_page=True)
        # defects: deduplicated missing.js with 3 viewports
        page.goto(base + "/defects")
        page.get_by_label("Search defects").fill("missing.js")
        expect(page.get_by_text("Missing script resource (HTTP 404)")).to_be_visible()
        page.get_by_role("button", name="DEF-", exact=False).first.click()
        expect(page.get_by_text("Desktop 1440, Mobile 390, Tablet 768", exact=False)).to_be_visible()
        page.screenshot(path=str(OUT / "06-defect-detail.png"))
        page.get_by_label("Status").last.select_option("Confirmed")
        expect(page.get_by_text("status New → Confirmed", exact=False)).to_be_visible()
        page.keyboard.press("Escape")
        # report generation (download)
        page.goto(base + "/reports")
        page.get_by_label("Format").select_option("xlsx")
        with page.expect_download() as dl:
            page.get_by_role("button", name="Generate & download").click()
        path = dl.value.path()
        assert path and Path(path).stat().st_size > 2000
        # theme toggle persists
        page.get_by_role("button", name="Theme:", exact=False).click()  # system -> light
        page.get_by_role("button", name="Theme: light", exact=False).click()  # light -> dark
        page.wait_for_timeout(800)
        page.evaluate("localStorage.removeItem('tp-theme')")  # prove the server-side preference is used
        page.reload()
        page.wait_for_timeout(1500)
        assert page.evaluate("document.documentElement.classList.contains('dark')"), "dark theme preference not persisted"
        page.screenshot(path=str(OUT / "09-dark-reports.png"))
        page.goto(base + "/")
        page.wait_for_timeout(1500)
        page.screenshot(path=str(OUT / "07-overview-after.png"), full_page=True)
        mobile = browser.new_page(viewport={"width": 390, "height": 844})
        mobile.context.add_cookies(page.context.cookies())
        mobile.goto(base + "/defects")
        mobile.wait_for_timeout(1500)
        assert mobile.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1"), "app layout overflows on mobile"
        mobile.screenshot(path=str(OUT / "08-mobile-defects.png"))
        browser.close()
    real_errors = [e for e in errors if "favicon" not in e and "401" not in e]
    assert not real_errors, real_errors[:10]


def test_results_persist_across_server_restart(server):
    base = server["base"]
    c = httpx.Client(base_url=base)
    assert c.post("/api/v1/auth/login", json={"email": "e2e@example.test", "password": "E2ePassword123"}).status_code == 200
    before = c.get("/api/v1/runs").json()
    findings_before = c.get("/api/v1/findings?page_size=1").json()["total"]
    assert before["total"] >= 1 and findings_before > 0
    server["restart"]()
    after = c.get("/api/v1/runs").json()  # same session cookie: sessions are persisted server-side
    assert after["total"] == before["total"]
    assert after["items"][0]["status"] == before["items"][0]["status"] == "completed"
    assert c.get("/api/v1/findings?page_size=1").json()["total"] == findings_before
    ev = c.get(f"/api/v1/runs/{after['items'][0]['id']}/evidence?kind=screenshot").json()["items"]
    assert ev and c.get(ev[0]["url"]).status_code == 200
