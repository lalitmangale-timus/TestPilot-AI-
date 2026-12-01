"""Run outcome semantics, counter reconciliation, failure classification and locator names.

Includes the observed partial-run pattern: 638 discovered, 10 crawled, 68 planned
executions (19 passed, 20 failed, 29 not executed), 0/60 audits, previously shown as
"completed". Statuses are explicit fixture values, not assumptions.
"""
from app.crawler.crawler import CrawledPage
from app.schemas.assessment import AssessmentConfig
from app.services.run_outcome import TIME_LIMIT, derive_outcome, reconcile_cases, scope_summary
from app.testing import defects as D
from app.testing.executor import classify_failure
from app.testing.generator import generate_cases
from app.workers.pipeline import _not_executed_kind

OBSERVED = {
    "pages_discovered": 638, "pages_crawled": 10, "pages_capped": 620, "pages_skipped": 8, "pages_failed": 0,
    "cap_reasons": ["max_pages"], "crawl_capped": True,
    "executions_planned": 68,
    "case_results": {"Passed": 19, "Failed": 20, "Blocked": 0, "Skipped": 0, "Not executed": 29,
                     "Requires manual verification": 0},
    "audits_total": 60, "audits_done": 0, "observations": 130, "unique_defects": 94,
}


def test_observed_legacy_run_is_partial_not_completed():
    outcome, reasons = derive_outcome("completed", OBSERVED)
    assert outcome == "partial"
    assert any(r["stage"] == "audit" and "60" in r["message"] for r in reasons)


def test_observed_counts_reconcile_with_denominators():
    rec = reconcile_cases(OBSERVED)
    assert rec["planned"] == 68
    assert rec["pass_fail"] == 39  # shown as "39 pass/fail outcomes", never "68 executed"
    assert rec["not_executed"] == 29
    assert rec["passed"] + rec["failed"] + rec["blocked"] + rec["skipped"] + rec["not_executed"] + rec["manual"] == 68
    assert rec["unaccounted"] == 0 and rec["reconciled"]


def test_scope_limit_alone_is_not_partial():
    counts = {**OBSERVED, "audits_done": 60}
    outcome, reasons = derive_outcome("completed", counts)
    assert outcome == "completed" and reasons == []
    sc = scope_summary(counts)
    assert sc["discovered"] == 638 and sc["crawled"] == 10 and sc["limit_skipped"] == 620


def test_new_style_time_limit_reasons():
    counts = {**OBSERVED, "audits_done": 60, "not_executed_reasons": {TIME_LIMIT: 29}}
    outcome, reasons = derive_outcome("completed", counts)
    assert outcome == "partial"
    assert reasons[0]["stage"] == "execution" and "29" in reasons[0]["message"]
    # explicit status from the worker is kept, including recorded reasons
    stored = {**counts, "incomplete_reasons": [{"stage": "audit", "kind": TIME_LIMIT, "message": "x"}]}
    assert derive_outcome("partial", stored)[0] == "partial"
    assert derive_outcome("running", stored) == ("running", [])
    assert derive_outcome("cancelled", stored)[0] == "cancelled"


def test_unaccounted_planned_executions_make_run_partial():
    counts = {"executions_planned": 10, "case_results": {"Passed": 4}, "audits_total": 0, "audits_done": 0}
    outcome, reasons = derive_outcome("completed", counts)
    assert outcome == "partial" and reasons[0]["kind"] == "unfinished"


def test_not_executed_reason_kinds():
    assert _not_executed_kind("Run duration limit reached before this case") == TIME_LIMIT
    assert _not_executed_kind("Execution time budget used up (remaining time reserved for selected audits)") == TIME_LIMIT
    assert _not_executed_kind("Run cancelled before this test started") == "cancelled"
    assert _not_executed_kind("Case has no executable steps") == "no_steps"


def test_failure_classification_separates_automation_from_defects():
    assert classify_failure("Step 1 (click) failed: Element not found: role=link name='Products and serv'",
                            "Element not found: role=link name='Products and serv'") == "automation"
    assert classify_failure("Step 2 (assert_status) failed: HTTP status 404 not lt 400", "HTTP status 404 not lt 400") == "defect"
    assert classify_failure("Step 3 (assert_text) failed: Text 'Welcome' not found", "Text 'Welcome' not found") == "defect"
    assert classify_failure("Infrastructure: navigation timeout") == "infrastructure"
    assert classify_failure("Step 1 (click) timed out") == "automation"


def test_repeated_404_across_viewports_is_one_defect():
    obs = [D.http_failure_observation(url="https://example.com/missing.png", status=404, resource_type="image",
                                      is_main_document=False, page_url="https://example.com/", browser="chromium",
                                      viewport=vp) for vp in ("Desktop 1440", "Tablet 768", "Mobile 390")]
    deduped = D.deduplicate(obs)
    assert len(deduped) == 1
    assert len(deduped[0].occurrences) == 3 and len(deduped[0].viewports) == 3


def test_generated_locators_use_full_accessible_name():
    long_name = "Products and services for enterprise customers in regulated industries"
    cp = CrawledPage(url="https://example.com/", normalized="https://example.com/", depth=0, parent=None, via="start",
                     state="crawled", status=200, final_url="https://example.com/",
                     inventory={"links": [{"href": "https://example.com/products", "text": long_name, "name": long_name,
                                           "visible": True, "in_nav": True}]})
    cfg = AssessmentConfig(start_url="https://example.com/")
    cases, _ = generate_cases([cp], cfg)
    link_case = next(c for c in cases if "link" in c["tags"])
    loc = link_case["steps"][0]["locator"]
    assert loc["name"] == long_name and loc["exact"] is True
