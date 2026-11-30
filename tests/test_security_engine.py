"""Engine safety and robustness: redirect SSRF, scope, action policy, self-healing, restart recovery, cross-browser."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.database.session import session_scope
from app.models import Finding, Occurrence, PageRecord, Project, Run, Schedule
from app.schemas.assessment import AssessmentConfig
from app.services.runs import create_run
from app.testing import actions as A
from app.testing.browser import BrowserManager
from app.testing.executor import BLOCKED, FAILED, MANUAL, PASSED, execute_case
from app.workers.pipeline import run_pipeline
from tests.helpers import ensure_db, make_project, make_tenant

ALLOWED = {"https://shop.example"}


# ---- static policy -------------------------------------------------------------------
def _v(steps):
    s, issues = A.validate_steps(steps)
    assert not [i for i in issues if i.decision == "reject"], issues
    return s


def test_policy_blocks_submission_outside_staging():
    steps = _v([{"action": "submit_form", "locator": {"strategy": "css", "value": "#f"}}, {"action": "assert_status", "value": 400}])
    for mode in ("read_only", "interactive"):
        assert [i for i in A.static_policy(steps, mode=mode, allowed_origins=ALLOWED, approve_state_changing=False, case_approved=True) if i.decision == "block"]
    rev = A.static_policy(steps, mode="staging", allowed_origins=ALLOWED, approve_state_changing=True, case_approved=False)
    assert [i for i in rev if i.decision == "review"], "unapproved state-changing case needs review"
    ok = A.static_policy(steps, mode="staging", allowed_origins=ALLOWED, approve_state_changing=True, case_approved=True)
    assert not [i for i in ok if i.decision in ("block", "review")]


def test_policy_scope_keys_and_fill():
    steps = _v([{"action": "navigate", "url": "https://evil.example/"}, {"action": "press", "key": "Enter"},
                {"action": "fill", "locator": {"strategy": "label", "value": "Email"}, "value": "a@b.c"}, {"action": "assert_status", "value": 400}])
    reasons = [i.reason for i in A.static_policy(steps, mode="read_only", allowed_origins=ALLOWED, approve_state_changing=False, case_approved=True)]
    assert any("outside the authorized scope" in r for r in reasons)
    assert any("Enter" in r for r in reasons)
    assert any("read-only" in r for r in reasons)


@pytest.mark.parametrize("bad", [
    {"action": "evaluate", "script": "1"},
    {"action": "click", "locator": {"strategy": "css", "value": "xpath=//a"}},
    {"action": "click", "locator": {"strategy": "css", "value": "a >> text=x"}},
    {"action": "click", "locator": {"strategy": "role", "value": "not-a-role"}},
    {"action": "click", "locator": {"strategy": "text", "value": "javascript:alert(1)"}},
    {"action": "wait", "ms": 600000},
    {"action": "screenshot", "name": "../../etc/passwd"},
    {"action": "navigate"},
])
def test_schema_rejects_unsafe_steps(bad):
    _, issues = A.validate_steps([bad])
    assert issues and issues[0].decision == "reject"


def test_runtime_click_decisions():
    kw = dict(mode="read_only", allowed_origins=ALLOWED, approve_state_changing=False, case_approved=True)
    assert A.runtime_click_decision({"tag": "a", "href": "https://shop.example/about", "text": "About"}, **kw)[0]
    assert not A.runtime_click_decision({"tag": "a", "href": "https://shop.example/logout", "text": "Bye"}, **kw)[0]
    assert not A.runtime_click_decision({"tag": "a", "href": "https://other.example/", "text": "x"}, **kw)[0]
    assert not A.runtime_click_decision({"tag": "button", "type": "submit", "in_form": True, "text": "Go"}, **kw)[0]
    assert not A.runtime_click_decision({"tag": "button", "type": "button", "text": "Delete item"}, **kw)[0]
    assert A.runtime_click_decision({"tag": "button", "role": "tab", "text": "Pro", "aria_expanded": None}, **kw)[0]
    assert not A.runtime_click_decision({"tag": "div", "onclick": True, "text": "Thing"}, **kw)[0]


# ---- browser-level checks -----------------------------------------------------------------
pytestmark_browser = pytest.mark.browser


def _cfg(base, **kw):
    d = dict(start_url=base + "/", viewports=[{"name": "Desktop 1440", "width": 1440, "height": 900}], max_pages=4, max_depth=1, use_sitemap=False)
    d.update(kw)
    return AssessmentConfig(**d)


@pytest.mark.browser
def test_redirect_ssrf_and_offscope_redirect_blocked(fixture_site):
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], fixture_site.base_url)
    with session_scope() as db:
        rid = create_run(db, db.get(Project, pid), _cfg(fixture_site.base_url, start_url=fixture_site.base_url + "/about",
                                                       categories=["responsive"], max_depth=1, max_pages=15), user_id=t["user_id"]).id
    asyncio.run(run_pipeline(rid))
    with session_scope() as db:
        assert db.get(Run, rid).status == "completed"
        fs = db.scalars(select(Finding).where(Finding.project_id == pid, Finding.category == "blocked_request")).all()
        reasons = " ".join(f.description for f in fs)
        assert any("169.254.169.254" in (f.identity + f.description) for f in fs), reasons
        assert "Redirect to blocked destination" in reasons
        partner = db.scalar(select(PageRecord).where(PageRecord.run_id == rid, PageRecord.normalized_url.like("%/partner")))
        assert partner and partner.crawl_state == "skipped" and "scope" in (partner.skip_reason or "").lower()


@pytest.mark.browser
async def test_self_healing_preserves_assertions(fixture_site):
    base = fixture_site.base_url
    cfg = _cfg(base)
    case = {"id": 1, "key": "TC-H", "url": base + "/features", "review_status": "approved", "expectation_basis": "verified",
            "steps": [{"action": "click", "locator": {"strategy": "css", "value": "#renamed-pro-tab"}, "description": "Click tab 'Pro'"},
                      {"action": "assert_attribute", "locator": {"strategy": "role", "value": "tab", "name": "Pro"}, "name": "aria-selected", "value": "true"}]}
    async with BrowserManager() as bm:
        res = await execute_case(bm, case, cfg, "chromium", cfg.viewports[0])
        assert res.status == PASSED, res.reason
        assert res.healing and res.healing[0]["healed"].startswith("role=tab") and res.healing[0]["original"] == "css='#renamed-pro-tab'"
        assert "self-healed" in res.actual
        bad = dict(case, steps=case["steps"][:1] + [{"action": "assert_attribute", "locator": {"strategy": "role", "value": "tab", "name": "Pro"},
                                                     "name": "aria-selected", "value": "maybe"}])
        res2 = await execute_case(bm, bad, cfg, "chromium", cfg.viewports[0])
        assert res2.status == FAILED, "healing must never turn a failing assertion into a pass"
        logout = dict(case, steps=[{"action": "click", "locator": {"strategy": "role", "value": "link", "name": "Log out"}},
                                   {"action": "assert_status", "value": 400}])
        res3 = await execute_case(bm, logout, cfg, "chromium", cfg.viewports[0])
        assert res3.status == BLOCKED
        noassert = dict(case, steps=[{"action": "navigate", "url": base + "/"}])
        assert (await execute_case(bm, noassert, cfg, "chromium", cfg.viewports[0])).status == MANUAL


def test_restart_recovery_marks_interrupted_and_schedule_retries(fixture_site):
    ensure_db()
    from app.workers.queue import recover_interrupted
    from app.workers.scheduler import tick
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], fixture_site.base_url)
    with session_scope() as db:
        s = Schedule(project_id=pid, name="retry", kind="daily", time_of_day="03:00", timezone="UTC",
                     config=_cfg(fixture_site.base_url).model_dump(mode="json"), max_retries=1,
                     next_run_at=datetime.now(timezone.utc) + timedelta(days=1))
        db.add(s)
        db.flush()
        run = create_run(db, db.get(Project, pid), _cfg(fixture_site.base_url), user_id=None, trigger="schedule", schedule_id=s.id)
        run.status = "running"
        run.heartbeat_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        s.last_run_id = run.id
        rid, sid = run.id, s.id
    assert rid in recover_interrupted()
    with session_scope() as db:
        r = db.get(Run, rid)
        assert r.status == "interrupted" and "restart" in r.error
        r.finished_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    created = tick()
    with session_scope() as db:
        retry = db.get(Run, created[-1])
        assert retry.attempt == 2 and retry.schedule_id == sid
        retry.status = "cancelled"
    assert not [x for x in tick() if x > created[-1]], "no retry beyond max_retries"


@pytest.mark.browser
def test_cross_browser_dedup_firefox_webkit(fixture_site):
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], fixture_site.base_url)
    with session_scope() as db:
        rid = create_run(db, db.get(Project, pid), _cfg(fixture_site.base_url, browsers=["chromium", "firefox", "webkit"], max_pages=2, max_depth=0,
                                                       categories=["functional", "responsive", "performance"]), user_id=t["user_id"]).id
    asyncio.run(run_pipeline(rid))
    with session_scope() as db:
        run = db.get(Run, rid)
        assert run.status == "completed", run.error
        f = [x for x in db.scalars(select(Finding).where(Finding.project_id == pid)) if "missing.js" in x.identity]
        assert len(f) == 1
        browsers = {o.browser for o in db.scalars(select(Occurrence).where(Occurrence.finding_id == f[0].id))}
        assert browsers == {"chromium", "firefox", "webkit"}, browsers
        from app.models import PerformanceResult, TestExecution
        perf = {p.browser: p for p in db.scalars(select(PerformanceResult).where(PerformanceResult.run_id == rid))}
        assert perf["chromium"].metrics.get("lcp_ms") is not None
        for b in ("firefox", "webkit"):  # either a real measurement or explicitly unavailable, never invented
            for k in ("lcp_ms", "cls", "tbt_ms"):
                assert (k in perf[b].unavailable) == (perf[b].metrics.get(k) is None)
        assert "speed_index_ms" in perf["webkit"].unavailable
        ex = db.scalars(select(TestExecution).where(TestExecution.run_id == rid)).all()
        assert {e.browser for e in ex} == {"chromium", "firefox", "webkit"}
