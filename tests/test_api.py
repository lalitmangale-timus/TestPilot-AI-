"""API integration tests: auth, CSRF, RBAC, tenant isolation, evidence, findings, reports, schedules, CI, integrations."""
from __future__ import annotations

import asyncio
import io
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database.session import session_scope
from app.main import app
from app.models import Run
from app.workers.pipeline import run_pipeline
from tests.helpers import ensure_db


class Client:
    def __init__(self):
        self.c = TestClient(app)
        self.csrf = None

    def _h(self):
        return {"X-CSRF-Token": self.csrf} if self.csrf else {}

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, **kw):
        return self.c.post(url, headers={**self._h(), **kw.pop("headers", {})}, **kw)

    def put(self, url, **kw):
        return self.c.put(url, headers=self._h(), **kw)

    def patch(self, url, **kw):
        return self.c.patch(url, headers=self._h(), **kw)

    def delete(self, url, **kw):
        return self.c.delete(url, headers=self._h(), **kw)

    def register(self, email, org, password="Sup3rSecretPass"):
        r = self.c.post("/api/v1/auth/register", json={"email": email, "name": email.split("@")[0], "password": password, "organization": org})
        assert r.status_code == 201, r.text
        self.csrf = r.json()["csrf_token"]
        return r.json()

    def login(self, email, password):
        r = self.c.post("/api/v1/auth/login", json={"email": email, "password": password})
        if r.status_code == 200:
            self.csrf = r.json()["csrf_token"]
        return r


@pytest.fixture(scope="module")
def admin():
    ensure_db()
    a = Client()
    a.register("admin-a@example.test", "Org A")
    return a


@pytest.fixture(scope="module")
def project(admin, fixture_site):
    r = admin.post("/api/v1/projects", json={"name": "Fixture", "description": "local fixture"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = admin.post(f"/api/v1/projects/{pid}/websites", json={"url": fixture_site.base_url, "environment": "local",
                                                             "authorization_note": "Local test fixture owned by us", "confirm_authorized": True})
    assert r.status_code == 201, r.text
    return pid


@pytest.fixture(scope="module")
def completed_run(admin, project, fixture_site):
    cfg = {"start_url": fixture_site.base_url + "/", "max_pages": 6, "max_depth": 1, "concurrency": 3,
           "viewports": [{"name": "Desktop 1440", "width": 1440, "height": 900}, {"name": "Mobile 390", "width": 390, "height": 844, "is_mobile": True, "has_touch": True}],
           "categories": ["functional", "responsive", "accessibility", "performance", "visual"]}
    r = admin.post(f"/api/v1/projects/{project}/assessments", json={"config": cfg, "authorization_confirmed": True})
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    asyncio.run(run_pipeline(rid))
    return rid


def test_csrf_required_for_mutations(admin):
    r = admin.c.post("/api/v1/projects", json={"name": "NoCsrf"})
    assert r.status_code == 403 and "CSRF" in r.json()["detail"]


def test_unauthenticated_blocked():
    c = TestClient(app)
    assert c.get("/api/v1/projects").status_code == 401
    assert c.get("/api/v1/dashboard").status_code == 401


def test_registration_closed_after_bootstrap_when_disabled(monkeypatch, admin):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "allow_registration", False)
    c = TestClient(app)
    r = c.post("/api/v1/auth/register", json={"email": "x@example.test", "name": "x", "password": "Sup3rSecretPass", "organization": "XX Org"})
    assert r.status_code == 403


def test_login_logout_and_bad_password(admin):
    c = Client()
    assert c.login("admin-a@example.test", "wrong-password").status_code == 401
    assert c.login("admin-a@example.test", "Sup3rSecretPass").status_code == 200
    assert c.get("/api/v1/auth/me").json()["role"] == "Administrator"
    assert c.post("/api/v1/auth/logout").status_code == 200
    assert c.get("/api/v1/auth/me").status_code == 401


def test_theme_preference_persisted(admin):
    r = admin.patch("/api/v1/auth/me", json={"preferences": {"theme": "dark"}})
    assert r.status_code == 200 and r.json()["preferences"]["theme"] == "dark"
    assert admin.get("/api/v1/auth/me").json()["preferences"]["theme"] == "dark"


def test_website_authorization_rules(admin, project):
    r = admin.post(f"/api/v1/projects/{project}/websites", json={"url": "http://10.1.2.3/", "authorization_note": "x" * 5, "confirm_authorized": True})
    assert r.status_code == 422 and "safety" in r.json()["detail"]
    r = admin.post(f"/api/v1/projects/{project}/websites", json={"url": "https://example.com/", "authorization_note": "note"})
    assert r.status_code == 422


def test_assessment_requires_authorized_scope(admin, project):
    r = admin.post(f"/api/v1/projects/{project}/assessments",
                   json={"config": {"start_url": "https://example.com/"}, "authorization_confirmed": True})
    assert r.status_code == 422 and "authorized" in r.json()["detail"]
    r = admin.post(f"/api/v1/projects/{project}/assessments",
                   json={"config": {"start_url": "http://169.254.169.254/latest"}, "authorization_confirmed": True})
    assert r.status_code == 422


def test_run_results_endpoints(admin, completed_run):
    run = admin.get(f"/api/v1/runs/{completed_run}").json()
    assert run["status"] == "completed", run.get("error")
    ev = admin.get(f"/api/v1/runs/{completed_run}/events").json()
    assert ev["events"] and ev["events"][-1]["type"] == "done"
    pages = admin.get(f"/api/v1/runs/{completed_run}/pages").json()
    assert len([p for p in pages["pages"] if p["state"] == "crawled"]) >= 3 and pages["edges"]
    ex = admin.get(f"/api/v1/runs/{completed_run}/executions").json()
    assert sum(ex["counts"].values()) == len(ex["items"]) > 0
    assert admin.get(f"/api/v1/runs/{completed_run}/accessibility").json()["items"]
    perf = admin.get(f"/api/v1/runs/{completed_run}/performance").json()
    assert perf["items"] and "lab" in perf["disclaimer"].lower()
    assert admin.get(f"/api/v1/runs/{completed_run}/plan").json()["plan"]["content"]["skipped_checks"]
    agents = admin.get(f"/api/v1/runs/{completed_run}/agents").json()["items"]
    assert agents and all(a["status"] in ("fallback", "succeeded") for a in agents)


def test_sse_stream_replays_events(admin, completed_run):
    with admin.c.stream("GET", f"/api/v1/runs/{completed_run}/events?stream=true") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = b"".join(r.iter_bytes()).decode()
    assert "event: run_event" in body and "event: end" in body


def test_evidence_served_with_access_control(admin, completed_run):
    items = admin.get(f"/api/v1/runs/{completed_run}/evidence?kind=screenshot").json()["items"]
    assert items
    r = admin.get(items[0]["url"])
    assert r.status_code == 200 and r.headers["content-type"] in ("image/png", "image/jpeg") and len(r.content) > 1000
    assert TestClient(app).get(items[0]["url"]).status_code == 401
    assert admin.get("/api/v1/evidence/" + "0" * 32).status_code == 404
    assert admin.get("/api/v1/evidence/..%2F..%2Fsecret").status_code in (404, 422)


def test_tenant_isolation(admin, project, completed_run):
    other = Client()
    other.register("admin-b@example.test", "Org B")
    assert other.get(f"/api/v1/projects/{project}").status_code == 404
    assert other.get(f"/api/v1/runs/{completed_run}").status_code == 404
    findings = admin.get(f"/api/v1/projects/{project}/findings").json()["items"]
    assert other.get(f"/api/v1/findings/{findings[0]['id']}").status_code == 404
    ev = admin.get(f"/api/v1/runs/{completed_run}/evidence").json()["items"][0]
    assert other.get(ev["url"]).status_code == 404
    assert other.get("/api/v1/projects").json()["items"] == []
    assert other.get("/api/v1/dashboard").json()["findings_total"] == 0
    assert other.post(f"/api/v1/projects/{project}/assessments", json={"config": {"start_url": "https://example.com/"},
                                                                       "authorization_confirmed": True}).status_code == 404


def test_rbac_viewer_and_developer(admin, project):
    r = admin.post("/api/v1/users", json={"email": "viewer@example.test", "name": "Viewer", "role": "Viewer"})
    assert r.status_code == 201
    vpw = r.json()["temporary_password"]
    r = admin.post("/api/v1/users", json={"email": "dev@example.test", "name": "Dev", "role": "Developer"})
    dpw = r.json()["temporary_password"]
    v = Client()
    assert v.login("viewer@example.test", vpw).status_code == 200
    assert v.get(f"/api/v1/projects/{project}").status_code == 404  # not a member yet
    uid = v.get("/api/v1/auth/me").json()["id"]
    assert admin.put(f"/api/v1/projects/{project}/members", json={"user_id": uid, "role": "Viewer"}).status_code == 200
    assert v.get(f"/api/v1/projects/{project}").status_code == 200
    assert v.post(f"/api/v1/projects/{project}/assessments", json={"config": {"start_url": "https://x.test/"}, "authorization_confirmed": True}).status_code == 403
    assert v.post("/api/v1/projects", json={"name": "Nope"}).status_code == 403
    assert v.post("/api/v1/users", json={"email": "z@example.test", "name": "z", "role": "Viewer"}).status_code == 403
    d = Client()
    d.login("dev@example.test", dpw)
    did = d.get("/api/v1/auth/me").json()["id"]
    admin.put(f"/api/v1/projects/{project}/members", json={"user_id": did, "role": "Developer"})
    f = d.get(f"/api/v1/projects/{project}/findings").json()["items"][0]
    assert d.patch(f"/api/v1/findings/{f['id']}", json={"status": "In progress"}).status_code == 200
    assert d.patch(f"/api/v1/findings/{f['id']}", json={"severity": "Critical"}).status_code == 403
    assert d.patch(f"/api/v1/findings/{f['id']}", json={"status": "False positive"}).status_code == 403


def test_finding_lifecycle_history_bulk_comments(admin, project):
    items = admin.get(f"/api/v1/projects/{project}/findings?sort=severity").json()["items"]
    sev_order = ["Critical", "High", "Medium", "Low", "Informational"]
    assert [sev_order.index(i["severity"]) for i in items] == sorted(sev_order.index(i["severity"]) for i in items)
    f = items[0]
    r = admin.patch(f"/api/v1/findings/{f['id']}", json={"severity": "Low", "note": "cosmetic only"})
    assert r.json()["severity_overridden"] and "Manually set" in r.json()["severity_rule"]
    admin.post(f"/api/v1/findings/{f['id']}/comments", json={"body": "Investigating"})
    ids = [i["id"] for i in items[:3]]
    assert admin.post("/api/v1/findings/bulk", json={"finding_ids": ids, "patch": {"status": "Confirmed"}}).json()["updated"] == 3
    d = admin.get(f"/api/v1/findings/{f['id']}").json()
    assert d["comments"][0]["body"] == "Investigating" and any(h["field"] == "severity" for h in d["history"])
    assert d["occurrences"] and d["affected_viewports"]
    filt = admin.get(f"/api/v1/projects/{project}/findings?status=Confirmed").json()
    assert filt["total"] >= 3
    srch = admin.get(f"/api/v1/projects/{project}/findings?q=missing.js").json()
    assert srch["total"] == 1


def test_reports_all_formats_open_correctly(admin, project, completed_run):
    from openpyxl import load_workbook
    from pypdf import PdfReader
    for fmt in ("pdf", "xlsx", "html", "json", "csv", "junit"):
        r = admin.post(f"/api/v1/projects/{project}/reports", json={"format": fmt, "run_id": completed_run})
        assert r.status_code == 201, r.text
        dl = admin.get(r.json()["download_url"])
        assert dl.status_code == 200 and len(dl.content) > 200, fmt
        if fmt == "pdf":
            text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(dl.content)).pages)
            assert "Unique defect register" in text and "Executive summary" in text
        elif fmt == "xlsx":
            wb = load_workbook(io.BytesIO(dl.content))
            assert {"Summary", "Defects", "Test results", "Pages", "Accessibility", "Performance", "Limitations"} <= set(wb.sheetnames)
            assert wb["Defects"].max_row > 1
        elif fmt == "json":
            d = json.loads(dl.content)
            assert d["defects"] and d["methodology"] and d["limitations"]
        elif fmt == "html":
            assert b"<!doctype html>" in dl.content and b"charset=\"utf-8\"" in dl.content
        elif fmt == "csv":
            assert dl.content.startswith(b"\xef\xbb\xbfkey,title")
        elif fmt == "junit":
            assert b"<testsuite" in dl.content
    assert TestClient(app).get(r.json()["download_url"]).status_code == 401


def test_formula_injection_sanitised():
    from app.reporting.builder import safe_cell
    assert safe_cell("=HYPERLINK(\"http://evil\")").startswith("'")
    assert safe_cell("+1") == "'+1" and safe_cell("normal") == "normal"


def test_case_crud_validation_and_export(admin, project, fixture_site):
    base = fixture_site.base_url
    bad = {"title": "Evil", "url": base + "/", "expected_result": "x" * 5,
           "steps": [{"action": "click", "locator": {"strategy": "css", "value": "javascript:alert(1)"}}]}
    assert admin.post(f"/api/v1/projects/{project}/cases", json=bad).status_code == 422
    out = {"title": "Out of scope", "url": base + "/", "expected_result": "nope",
           "steps": [{"action": "navigate", "url": "https://example.com/"}, {"action": "assert_status", "value": 400}]}
    assert admin.post(f"/api/v1/projects/{project}/cases", json=out).status_code == 422
    eval_step = {"title": "Eval", "url": base + "/", "expected_result": "nope", "steps": [{"action": "evaluate", "script": "fetch('/x')"}]}
    assert admin.post(f"/api/v1/projects/{project}/cases", json=eval_step).status_code == 422
    good = {"title": "About page has heading", "url": base + "/about", "expected_result": "Heading 'About us' visible",
            "steps": [{"action": "navigate", "url": base + "/about"},
                      {"action": "assert_visible", "locator": {"strategy": "role", "value": "heading", "name": "About us"}}]}
    r = admin.post(f"/api/v1/projects/{project}/cases", json=good)
    assert r.status_code == 201
    cid = r.json()["id"]
    good["title"] = "About page has its heading"
    good["change_note"] = "rename"
    assert admin.put(f"/api/v1/cases/{cid}", json=good).json()["version"] == 2
    assert len(admin.get(f"/api/v1/cases/{cid}").json()["versions"]) == 2
    exp = admin.get(f"/api/v1/projects/{project}/cases/export?fmt=json")
    assert exp.status_code == 200 and json.loads(exp.content)["cases"]
    csvb = admin.get(f"/api/v1/projects/{project}/cases/export?fmt=csv").content
    imp = admin.post(f"/api/v1/projects/{project}/cases/import", files={"file": ("cases.json", exp.content, "application/json")})
    assert imp.status_code == 200 and imp.json()["created"] > 0
    assert csvb.startswith(b"\xef\xbb\xbf")
    rr = admin.post(f"/api/v1/projects/{project}/cases/rerun", json={"case_ids": [cid]})
    assert rr.status_code == 201
    asyncio.run(run_pipeline(rr.json()["id"]))
    ex = admin.get(f"/api/v1/runs/{rr.json()['id']}/executions").json()
    assert [e["status"] for e in ex["items"]] == ["Passed"], ex


def test_cancel_queued_run(admin, project, fixture_site):
    r = admin.post(f"/api/v1/projects/{project}/assessments", json={"config": {"start_url": fixture_site.base_url + "/"}, "authorization_confirmed": True})
    rid = r.json()["id"]
    c = admin.post(f"/api/v1/runs/{rid}/cancel")
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    assert admin.post(f"/api/v1/runs/{rid}/cancel").status_code == 409


def test_cancel_running_run_keeps_partial_results(admin, project, fixture_site):
    r = admin.post(f"/api/v1/projects/{project}/assessments",
                   json={"config": {"start_url": fixture_site.base_url + "/", "max_pages": 20, "request_delay_ms": 400,
                                    "concurrency": 1}, "authorization_confirmed": True})
    rid = r.json()["id"]

    async def go():
        t = asyncio.create_task(run_pipeline(rid))
        await asyncio.sleep(4)
        with session_scope() as db:
            db.get(Run, rid).cancel_requested = True
        await t
    asyncio.run(go())
    run = admin.get(f"/api/v1/runs/{rid}").json()
    assert run["status"] == "cancelled"
    assert run["counts"].get("pages_crawled", 0) >= 1


def test_dashboard_counts_match_database(admin, project):
    d = admin.get(f"/api/v1/dashboard?project_id={project}").json()
    total = admin.get(f"/api/v1/projects/{project}/findings?page_size=1").json()["total"]
    assert d["findings_total"] == total
    assert sum(d["findings_by_severity"].values()) == total
    assert d["coverage"]["pages_discovered"] >= d["coverage"]["pages_crawled"] > 0


def test_schedules_validation_and_tick(admin, project, fixture_site):
    cfg = {"start_url": fixture_site.base_url + "/", "max_pages": 1, "max_depth": 0}
    assert admin.post(f"/api/v1/projects/{project}/schedules", json={"name": "bad tz", "kind": "daily", "time_of_day": "02:00",
                                                                     "timezone": "Mars/Base", "config": cfg}).status_code == 422
    assert admin.post(f"/api/v1/projects/{project}/schedules", json={"name": "unauth", "kind": "daily", "time_of_day": "02:00",
                                                                     "config": {"start_url": "https://example.com/"}}).status_code == 422
    r = admin.post(f"/api/v1/projects/{project}/schedules", json={"name": "Nightly", "kind": "daily", "time_of_day": "02:30",
                                                                  "timezone": "Asia/Kolkata", "config": cfg})
    assert r.status_code == 201, r.text
    s = r.json()
    nxt = datetime.fromisoformat(s["next_run_at"])
    assert nxt > datetime.now(timezone.utc) and nxt.astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%H:%M") == "02:30"
    from app.models import Schedule
    from app.workers.scheduler import tick
    with session_scope() as db:
        db.get(Schedule, s["id"]).next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    created = tick()
    assert len(created) == 1
    with session_scope() as db:
        db.get(Schedule, s["id"]).next_run_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    assert tick() == [], "overlapping run must be skipped while previous is queued"
    with session_scope() as db:
        assert "skipped" in db.get(Schedule, s["id"]).last_outcome
        db.get(Run, created[0]).status = "cancelled"


def test_ci_trigger_and_junit(admin, project, completed_run):
    tok = admin.post(f"/api/v1/projects/{project}/ci-token").json()["token"]
    c = TestClient(app)
    assert c.post(f"/api/v1/ci/projects/{project}/trigger", json={}, headers={"X-TestPilot-Token": "bad"}).status_code == 401
    r = c.post(f"/api/v1/ci/projects/{project}/trigger", json={}, headers={"X-TestPilot-Token": tok})
    assert r.status_code == 201, r.text
    st = c.get(f"/api/v1/ci/runs/{r.json()['run_id']}", headers={"X-TestPilot-Token": tok}).json()
    assert st["status"] == "queued"
    j = c.get(f"/api/v1/ci/runs/{completed_run}/junit", headers={"X-TestPilot-Token": tok})
    assert j.status_code == 200 and b"<testsuite" in j.content
    with session_scope() as db:
        db.get(Run, r.json()["run_id"]).status = "cancelled"


def test_webhook_integration_real_local_delivery(admin, project, fixture_site):
    from fixtures.demo_site.server import FixtureHandler
    r = admin.post("/api/v1/integrations", json={"kind": "webhook", "name": "Local hook", "config": {"url": fixture_site.base_url + "/hook"},
                                                 "secret": "s3cret", "enabled": True})
    assert r.status_code == 201, r.text
    iid = r.json()["id"]
    assert r.json()["secret_set"] and "s3cret" not in json.dumps(r.json())
    before = len([h for h in FixtureHandler.hits if h == ("POST", "/hook")])
    t = admin.post(f"/api/v1/integrations/{iid}/test").json()
    assert t["ok"], t
    f = admin.get(f"/api/v1/projects/{project}/findings").json()["items"][0]
    assert admin.post(f"/api/v1/findings/{f['id']}/send", json={"integration_id": iid}).status_code == 422  # needs explicit confirmation
    s = admin.post(f"/api/v1/findings/{f['id']}/send", json={"integration_id": iid, "confirm_external_write": True})
    assert s.status_code == 200, s.text
    after = len([h for h in FixtureHandler.hits if h == ("POST", "/hook")])
    assert after - before == 2
    bad = admin.post("/api/v1/integrations", json={"kind": "webhook", "name": "Meta", "config": {"url": "http://169.254.169.254/x"}, "enabled": True})
    t = admin.post(f"/api/v1/integrations/{bad.json()['id']}/test").json()
    assert not t["ok"] and "blocked" in t["detail"].lower()


def test_ready_and_health():
    c = TestClient(app)
    assert c.get("/health").json()["status"] == "ok"
    r = c.get("/ready")
    assert r.status_code == 200 and r.json()["checks"]["database"]["migration"]


def test_audit_log_records_sensitive_actions(admin):
    logs = admin.get("/api/v1/audit-logs?page_size=200").json()["items"]
    actions = {l["action"] for l in logs}
    assert {"user.register", "project.create", "website.authorize", "run.create", "finding.update", "report.create"} <= actions
    assert not any("s3cret" in json.dumps(l) for l in logs)


def test_run_outcome_insights_and_graph_events(admin, completed_run):
    run = admin.get(f"/api/v1/runs/{completed_run}").json()
    assert run["outcome"] == "completed" and run["outcome_reasons"] == []
    e = run["executions"]
    assert e["reconciled"] and e["terminal"] == e["planned"]
    assert e["passed"] + e["failed"] + e["blocked"] + e["skipped"] + e["not_executed"] + e["manual"] == e["planned"]
    stages = run["counts"]["stages"]
    assert stages["discovery"]["status"] == "completed" and stages["report"]["status"] == "completed"
    assert stages["vision"]["status"] == "skipped" and stages["vision"]["reason"]
    assert run["scope"]["crawled"] >= 3
    ins = admin.get(f"/api/v1/runs/{completed_run}/insights").json()
    assert ins["matrix"] and ins["devices"] and ins["milestones"][-1]["type"] == "done"
    assert all(g["evidence_id"] for g in ins["gallery"])
    # crawl events carry genuine discovery edges: every child's parent is a crawled page
    events = admin.get(f"/api/v1/runs/{completed_run}/events").json()["events"]
    crawled = {ev["data"]["url"] for ev in events if ev["type"] == "page" and ev["data"].get("state") == "crawled"}
    children = [(ev["data"]["url"], ch["url"]) for ev in events if ev["type"] == "page" for ch in ev["data"].get("children", [])]
    assert children and all(parent in crawled for parent, _ in children)


def test_sse_resumes_after_last_event_id(admin, completed_run):
    with admin.c.stream("GET", f"/api/v1/runs/{completed_run}/events?stream=true", headers={"Last-Event-ID": "3"}) as r:
        body = b"".join(r.iter_bytes()).decode()
    ids = [int(line[4:]) for line in body.splitlines() if line.startswith("id: ")]
    assert ids and min(ids) == 4 and len(ids) == len(set(ids))


def test_custom_urls_must_stay_in_scope():
    import pytest as _pt
    from pydantic import ValidationError
    from app.schemas.assessment import AssessmentConfig
    cfg = AssessmentConfig(start_url="https://example.com/", seed_urls=["https://example.com/a", "https://example.com/a", ""])
    assert cfg.seed_urls == ["https://example.com/a"]
    with _pt.raises(ValidationError):
        AssessmentConfig(start_url="https://example.com/", seed_urls=["https://evil.example.net/x"])


def test_agents_status_and_pause(admin):
    r = admin.get("/api/v1/ai/agents").json()
    ids = [a["agent_id"] for a in r["items"]]
    assert len(ids) == len(set(ids)) == 9 and ids[0] == "AGT-101"
    exe = next(a for a in r["items"] if a["agent"] == "execution")
    assert not exe["pausable"] and not exe["uses_ai"]
    assert admin.put("/api/v1/ai/agents/execution", json={"enabled": False}).status_code == 409
    if not r["providers"]:
        assert admin.put("/api/v1/ai/agents/planning", json={"enabled": False}).status_code == 409
        pr = admin.post("/api/v1/ai/providers", json={"name": "pause-test", "kind": "ollama", "model": "m", "enabled": False})
        assert pr.status_code == 201, pr.text
    assert admin.put("/api/v1/ai/agents/planning", json={"enabled": False}).json()["paused"] is True
    assert next(a for a in admin.get("/api/v1/ai/agents").json()["items"] if a["agent"] == "planning")["paused"]
    admin.put("/api/v1/ai/agents/planning", json={"enabled": True})
    assert not next(a for a in admin.get("/api/v1/ai/agents").json()["items"] if a["agent"] == "planning")["paused"]
    assert admin.put("/api/v1/ai/agents/nope", json={"enabled": True}).status_code == 404
