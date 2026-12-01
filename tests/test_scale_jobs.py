"""10,000-case limits, generator scaling/deduplication and the durable job queue lifecycle.

The 10,000-job test drives the real persistence + queue code (enqueue, transactional claim,
lease, completion) with a synthetic no-op handler. It measures queue throughput, NOT browser
execution throughput.
"""
from __future__ import annotations

import threading
import time
from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select, update

from app.crawler.crawler import CrawledPage
from app.database.session import session_scope
from app.models import Project, RunJob
from app.schemas.assessment import AssessmentConfig
from app.services import jobs
from app.services.runs import create_run
from app.testing.generator import generate_cases
from tests.helpers import make_project, make_tenant

BASE = "https://example.com"


def _run_id() -> int:
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], BASE)
    with session_scope() as db:
        return create_run(db, db.get(Project, pid), AssessmentConfig(start_url=BASE + "/"), user_id=t["user_id"]).id


@pytest.mark.parametrize("n", [1, 9_999, 10_000])
def test_case_limit_boundaries_accepted(n):
    assert AssessmentConfig(start_url=BASE + "/", max_cases=n).max_cases == n


def test_case_limit_10001_rejected_and_long_duration_needs_long_running():
    with pytest.raises(ValidationError):
        AssessmentConfig(start_url=BASE + "/", max_cases=10_001)
    with pytest.raises(ValidationError):
        AssessmentConfig(start_url=BASE + "/", max_duration_s=7200)
    assert AssessmentConfig(start_url=BASE + "/", max_duration_s=7200, long_running=True).max_duration_s == 7200


def _page(path: str, links: int = 0, depth: int = 1) -> CrawledPage:
    url = BASE + path
    inv = {"links": [{"href": f"{BASE}/item/{i}", "text": f"Item {i}", "name": f"Item {i}", "visible": True, "in_nav": False}
                     for i in range(links)]}
    return CrawledPage(url=url, normalized=url, depth=depth, parent=BASE + "/", via="link", state="crawled", status=200,
                       final_url=url, inventory=inv)


def test_generator_respects_limit_templates_and_dedup():
    # 3,000 product pages from one template + a home page with 40 links
    pages = [_page("/", links=40, depth=0)] + [_page(f"/product/{i}", links=3) for i in range(3000)]
    cfg = AssessmentConfig(start_url=BASE + "/", max_cases=10_000, per_page_link_tests=50, pages_per_template=5)
    cases, skipped = generate_cases(pages, cfg)
    keys = [c["scenario_key"] for c in cases]
    assert len(keys) == len(set(keys)), "duplicate scenarios generated"
    smoke = [c for c in cases if c["title"].startswith("Page loads")]
    assert len(smoke) == 3001  # every page still gets a load test
    assert any("same page template" in s["reason"].lower() for s in skipped)
    # identical input -> identical cases (no randomness); duplicates of the same page are suppressed
    again, _ = generate_cases(pages + [_page("/product/1", links=3)], cfg)
    assert len(again) == len(cases)
    # the limit is a ceiling: high-priority cases are kept, the rest reported as skipped
    small, sk = generate_cases(pages, cfg.model_copy(update={"max_cases": 100}))
    assert len(small) == 100 and all(c["priority"] == "High" for c in small)
    assert any("limit (100)" in s["reason"] for s in sk)


def test_generator_never_pads_to_quota():
    cases, _ = generate_cases([_page("/", links=2, depth=0)], AssessmentConfig(start_url=BASE + "/", max_cases=10_000))
    assert 0 < len(cases) < 10


def test_execution_matrix_counts():
    cfg = AssessmentConfig(start_url=BASE + "/", browsers=["chromium", "firefox"], functional_all_viewports=True)
    assert len(cfg.browsers) * len(cfg.viewports) == 6  # 3 default viewports x 2 browsers per unique case


def test_ten_thousand_jobs_lifecycle_no_loss_no_duplicates():
    rid = _run_id()
    items = [(f"exec:{i}", {"i": i}, 2, i % 3) for i in range(10_000)]
    t0 = time.perf_counter()
    assert jobs.enqueue(rid, "exec", items) == 10_000
    enq_s = time.perf_counter() - t0
    assert jobs.enqueue(rid, "exec", items) == 0  # idempotent
    done: list[int] = []
    lock = threading.Lock()

    def worker(owner: str):
        while True:
            j = jobs.claim(rid, "exec", owner, 60)
            if j is None:
                return
            with session_scope() as db:
                assert jobs.complete(db, j["id"], owner, {"status": "Passed"})
            with lock:
                done.append(j["id"])

    t1 = time.perf_counter()
    threads = [threading.Thread(target=worker, args=(f"w{i}",)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    run_s = time.perf_counter() - t1
    assert len(done) == len(set(done)) == 10_000
    c = jobs.counts(rid)["exec"]
    assert c == {"done": 10_000}
    print(f"\nqueue throughput (synthetic no-op jobs, SQLite, 4 threads): enqueue 10k in {enq_s:.1f}s, "
          f"claim+complete 10k in {run_s:.1f}s = {10_000 / run_s:.0f} jobs/s")


def test_stale_lease_recovery_retry_backoff_and_cancel():
    rid = _run_id()
    jobs.enqueue(rid, "exec", [("a", {}, 2, 1), ("b", {}, 1, 2), ("c", {}, 1, 3)])
    a = jobs.claim(rid, "exec", "dead-worker", 60)
    assert a["key"] == "a" and not a["reclaimed"]
    # worker dies: its lease expires; another worker reclaims the ambiguous job
    with session_scope() as db:
        db.execute(update(RunJob).where(RunJob.id == a["id"]).values(lease_until=jobs.utcnow() - timedelta(seconds=1)))
    a2 = jobs.claim(rid, "exec", "w2", 60)
    assert a2["id"] == a["id"] and a2["reclaimed"] and a2["attempts"] == 2
    with session_scope() as db:
        assert not jobs.complete(db, a["id"], "dead-worker", {"status": "Passed"})  # lost lease: no duplicate outcome
    # infrastructure retry: attempts exhausted (2 of 2) -> no more retries
    assert not jobs.retry_later(a2["id"], "w2", "Infrastructure: boom")
    b = jobs.claim(rid, "exec", "w2", 60)
    assert b["key"] == "b"
    with session_scope() as db:
        db.execute(update(RunJob).where(RunJob.id == b["id"]).values(max_attempts=3))
    assert jobs.retry_later(b["id"], "w2", "Infrastructure: flaky network")
    live, wait = jobs.has_work(rid, "exec")
    assert live and wait and 0 < wait <= 2.5  # exponential backoff (2^1 s)
    assert jobs.claim(rid, "exec", "w2", 60)["key"] == "c"  # backoff job is not claimable yet
    assert jobs.cancel_pending(rid) == 1  # 'b' waiting in backoff
    c = jobs.counts(rid)["exec"]
    assert c.get("cancelled") == 1 and c.get("leased") == 2
    assert jobs.expire_leases(rid) == 2
    with session_scope() as db:
        n = db.scalar(select(func.count()).select_from(RunJob).where(RunJob.run_id == rid, RunJob.status == "leased",
                                                                     RunJob.lease_until < jobs.utcnow()))
    assert n == 2
