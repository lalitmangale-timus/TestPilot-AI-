"""End-to-end pipeline acceptance against the local intentional-defect fixture site."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.database.session import session_scope
from app.models import (AccessibilityResult, AgentRun, Evidence, Finding, Occurrence, PageRecord, PerformanceResult, Run,
                        RunEvent, TestCase, TestExecution, VisualBaseline, VisualComparison)
from app.schemas.assessment import AssessmentConfig
from app.services.runs import ScopeRejected, create_run
from app.workers.pipeline import run_pipeline
from tests.helpers import make_project, make_tenant

pytestmark = pytest.mark.browser


def _cfg(base, **kw):
    d = dict(start_url=base + "/", max_pages=12, max_depth=2, max_duration_s=600, concurrency=3,
             categories=["functional", "responsive", "visual", "accessibility", "performance"])
    d.update(kw)
    return AssessmentConfig(**d)


@pytest.fixture(scope="module")
def first_run(fixture_site):
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], fixture_site.base_url)
    with session_scope() as db:
        from app.models import Project
        run = create_run(db, db.get(Project, pid), _cfg(fixture_site.base_url), user_id=t["user_id"])
        rid = run.id
    import asyncio
    asyncio.run(run_pipeline(rid))
    return {"run_id": rid, "project_id": pid, "tenant": t}


def test_run_completed_with_real_counts(first_run):
    with session_scope() as db:
        run = db.get(Run, first_run["run_id"])
        assert run.status == "completed", (run.error, run.counts)
        c = run.counts
        assert c["pages_crawled"] >= 6
        assert c["cases_total"] > 5
        assert c["unique_defects"] > 0 and c["observations"] >= c["unique_defects"]
        events = db.scalars(select(RunEvent).where(RunEvent.run_id == run.id).order_by(RunEvent.seq)).all()
        assert [e.seq for e in events] == list(range(1, len(events) + 1))
        assert events[-1].type == "done"
        stages = [e.data.get("stage") for e in events if e.type == "stage"]
        assert stages[:2] == ["scope", "discovery"] and "audit" in stages


def test_discovery_respects_scope_and_skips_state_changing(first_run):
    with session_scope() as db:
        pages = {p.normalized_url.split(":", 2)[-1].split("/", 1)[-1]: p for p in
                 db.scalars(select(PageRecord).where(PageRecord.run_id == first_run["run_id"]))}
        paths = {"/" + k: v for k, v in pages.items()}
        assert paths["/logout"].crawl_state == "skipped" and "log" in paths["/logout"].skip_reason.lower()
        assert paths["/account/delete"].crawl_state == "skipped"
        assert paths["/hidden-from-nav"].discovered_via == "sitemap"
        assert paths["/broken-page"].status_code == 404
        assert paths["/about"].crawl_state == "crawled"
    from fixtures.demo_site.server import FixtureHandler
    hits = FixtureHandler.hits
    assert ("GET", "/logout") not in hits and ("GET", "/account/delete") not in hits
    assert not [h for h in hits if h[0] == "POST" and h[1] != "/hook"], "read-only mode must never send POST (/hook is the webhook integration test)"


def test_missing_js_deduplicated_across_pages_and_viewports(first_run):
    with session_scope() as db:
        f = [x for x in db.scalars(select(Finding).where(Finding.project_id == first_run["project_id"]))
             if "missing.js" in x.identity]
        assert len(f) == 1
        f = f[0]
        assert f.category == "failed_asset" and f.subtype == "script" and f.severity == "Medium"
        occ = db.scalars(select(Occurrence).where(Occurrence.finding_id == f.id)).all()
        assert len({o.viewport for o in occ}) == 3
        assert len({o.page_url for o in occ}) >= 4
        assert f.occurrence_count == len(occ)


def test_expected_defects_detected(first_run):
    with session_scope() as db:
        fs = db.scalars(select(Finding).where(Finding.project_id == first_run["project_id"])).all()
    by = lambda pred: [f for f in fs if pred(f)]  # noqa: E731
    assert by(lambda f: f.category == "broken_link" and "broken-page" in f.identity), "broken nav link"
    assert by(lambda f: f.category == "failed_asset" and "missing-photo" in f.identity), "broken image"
    assert by(lambda f: f.category == "layout" and f.subtype == "horizontal_overflow" and "products" in f.identity), "overflow"
    assert by(lambda f: f.category == "layout" and f.subtype == "overlap" and "features" in f.identity), "overlap"
    assert by(lambda f: f.category == "accessibility" and f.subtype == "label" and "phone" in f.identity), "missing label"
    assert by(lambda f: f.category == "js_error" and "undefinedAnalyticsInit" in f.description), "js error"
    assert by(lambda f: f.category == "failed_api_request" and "/api/data" in f.identity), "api 500"
    assert by(lambda f: f.category == "blocked_request" and "10.0.0.1" in f.identity), "private subresource blocked"
    assert by(lambda f: f.category == "layout" and f.subtype == "small_touch_target" and "tiny-btn" in f.identity)
    assert not by(lambda f: f.category == "broken_image" and "missing-photo" in f.identity), "image failure merged, not duplicated"


def test_healthy_page_has_no_false_positives(first_run):
    with session_scope() as db:
        occ = db.scalars(select(Occurrence).where(Occurrence.run_id == first_run["run_id"])).all()
        fids = {o.finding_id for o in occ if o.page_url.endswith("/healthy")}
        fs = db.scalars(select(Finding).where(Finding.id.in_(fids))).all()
    noisy = [f"{f.category}:{f.subtype}:{f.title}" for f in fs if f.category not in ("blocked_request",)]
    assert noisy == [], noisy


def test_executions_statuses_truthful(first_run):
    with session_scope() as db:
        ex = db.scalars(select(TestExecution).where(TestExecution.run_id == first_run["run_id"])).all()
        cases = {c.id: c for c in db.scalars(select(TestCase).where(TestCase.project_id == first_run["project_id"]))}
    statuses = {e.status for e in ex}
    assert "Passed" in statuses and "Failed" in statuses and "Blocked" in statuses
    for e in ex:
        if e.status != "Passed":
            assert e.reason, "non-pass statuses carry a reason"
    logout = [e for e in ex if "Log out" in cases[e.case_id].title]
    assert logout and all(e.status == "Blocked" for e in logout)
    tabs = [e for e in ex if cases[e.case_id].title.startswith("Tab ")]
    assert tabs and all(e.status == "Passed" for e in tabs), [(cases[e.case_id].title, e.reason) for e in tabs]
    req = [e for e in ex if cases[e.case_id].title.startswith("Required-field validation")]
    assert req and all(e.status == "Passed" for e in req)


def test_evidence_a11y_perf_and_baselines(first_run):
    rid = first_run["run_id"]
    with session_scope() as db:
        shots = db.scalars(select(Evidence).where(Evidence.run_id == rid, Evidence.kind == "screenshot")).all()
        assert len({s.viewport for s in shots}) >= 3
        assert db.scalars(select(Evidence).where(Evidence.run_id == rid, Evidence.kind == "annotated")).first()
        a11y = db.scalars(select(AccessibilityResult).where(AccessibilityResult.run_id == rid)).all()
        assert a11y and all(r.engine.startswith("axe-core") for r in a11y)
        perf = db.scalars(select(PerformanceResult).where(PerformanceResult.run_id == rid)).all()
        assert perf and all(p.source == "playwright-lab" for p in perf)
        assert any(p.metrics.get("fcp_ms") is not None for p in perf)
        assert all("speed_index_ms" in p.unavailable for p in perf), "Speed Index must be reported unavailable, never invented"
        bl = db.scalars(select(VisualBaseline).where(VisualBaseline.project_id == first_run["project_id"])).all()
        assert bl and not [b for b in bl if b.status == "approved"], "baselines are never auto-approved"
        keys = [(b.page_key, b.browser, b.viewport) for b in bl if b.status == "pending"]
        assert len(keys) == len(set(keys)), "one pending baseline per page/browser/viewport"
        agents = db.scalars(select(AgentRun).where(AgentRun.run_id == rid)).all()
        assert agents and all(a.provider_kind == "deterministic" for a in agents)
        assert all(a.is_fallback for a in agents if a.agent != "execution")


def test_visual_regression_after_baseline_approval(first_run, fixture_site):
    from datetime import datetime, timezone
    import asyncio
    pid = first_run["project_id"]
    with session_scope() as db:
        for b in db.scalars(select(VisualBaseline).where(VisualBaseline.project_id == pid, VisualBaseline.status == "pending")):
            b.status, b.approved_by_id, b.approved_at = "approved", first_run["tenant"]["user_id"], datetime.now(timezone.utc)
        from app.models import Project
        run = create_run(db, db.get(Project, pid), _cfg(fixture_site.base_url, max_pages=2, max_depth=0, use_sitemap=False,
                                                        categories=["visual", "responsive"]),
                         user_id=first_run["tenant"]["user_id"])
        rid = run.id
    fixture_site.set_variant("b")
    asyncio.run(run_pipeline(rid))
    with session_scope() as db:
        run = db.get(Run, rid)
        assert run.status == "completed", run.error
        comps = db.scalars(select(VisualComparison).where(VisualComparison.run_id == rid)).all()
        home = [c for c in comps if c.page_url.rstrip("/").endswith(str(fixture_site.port))]
        assert home and all(c.result == "changed" and c.diff_evidence_id for c in home)
        reg = run.summary.get("regression")
        assert reg and reg["counts"]["visual_changed"] >= 1


def test_unauthorized_origin_rejected(fixture_site):
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], fixture_site.base_url, authorized=False)
    with session_scope() as db:
        from app.models import Project
        with pytest.raises(ScopeRejected):
            create_run(db, db.get(Project, pid), _cfg(fixture_site.base_url), user_id=t["user_id"])
