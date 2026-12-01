"""Real-browser pause/resume and crash recovery on the local fixture site: finished work is never redone
and every planned execution ends with exactly one terminal outcome."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import func, select

from app.database.session import session_scope
from app.models import PageRecord, Project, Run, RunJob, TestExecution
from app.schemas.assessment import AssessmentConfig
from app.services.run_outcome import reconcile_cases
from app.services.runs import create_run
from app.workers.pipeline import run_pipeline
from app.workers.queue import recover_interrupted
from tests.helpers import make_project, make_tenant

pytestmark = pytest.mark.browser


def _new_run(base: str) -> int:
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], base)
    cfg = AssessmentConfig(start_url=base + "/", max_pages=8, max_depth=2, max_duration_s=600, concurrency=2, browser_workers=2,
                           categories=["functional", "accessibility"], per_page_link_tests=12)
    with session_scope() as db:
        return create_run(db, db.get(Project, pid), cfg, user_id=t["user_id"]).id


def _done_exec(rid: int) -> int:
    with session_scope() as db:
        return db.scalar(select(func.count()).select_from(RunJob).where(RunJob.run_id == rid, RunJob.kind == "exec",
                                                                       RunJob.status == "done")) or 0


async def _start_and_wait(rid: int, min_done: int):
    task = asyncio.create_task(run_pipeline(rid))
    for _ in range(1200):
        await asyncio.sleep(0.25)
        if await asyncio.to_thread(_done_exec, rid) >= min_done or task.done():
            break
    return task


def _resume(rid: int):
    with session_scope() as db:
        r = db.get(Run, rid)
        r.status, r.attempt, r.cancel_requested, r.pause_requested = "queued", r.attempt + 1, False, False


def _assert_exactly_once(rid: int):
    with session_scope() as db:
        run = db.get(Run, rid)
        execs = db.execute(select(TestExecution.case_id, TestExecution.browser, TestExecution.viewport)
                           .where(TestExecution.run_id == rid)).all()
        exec_jobs = db.scalar(select(func.count()).select_from(RunJob).where(RunJob.run_id == rid, RunJob.kind == "exec"))
        done_jobs = _done_exec(rid)
        pages = db.scalar(select(func.count()).select_from(PageRecord).where(PageRecord.run_id == rid))
    assert len(execs) == len(set(execs)), "duplicate terminal outcome for the same case/browser/viewport"
    assert len(execs) == done_jobs == exec_jobs == run.counts["executions_planned"]
    rec = reconcile_cases(run.counts)
    assert rec["reconciled"] and rec["pending"] == 0
    return run, pages


def test_pause_then_resume_completes_without_redoing_work(fixture_site):
    rid = _new_run(fixture_site.base_url)

    async def phase1():
        task = await _start_and_wait(rid, 3)
        with session_scope() as db:
            db.get(Run, rid).pause_requested = True
        await task
    asyncio.run(phase1())
    with session_scope() as db:
        run = db.get(Run, rid)
        assert run.status == "paused", (run.status, run.error)
        pending = run.counts["executions_pending"]
        pages_before = db.scalar(select(func.count()).select_from(PageRecord).where(PageRecord.run_id == rid))
    assert pending > 0, "pause landed after all work finished; increase fixture work"
    done_before = _done_exec(rid)
    _resume(rid)
    asyncio.run(run_pipeline(rid))
    run, pages_after = _assert_exactly_once(rid)
    assert run.status == "completed", (run.status, run.counts.get("incomplete_reasons"), run.error)
    assert pages_after == pages_before  # discovery was not repeated
    assert _done_exec(rid) > done_before
    assert run.counts["audits_done"] == run.counts["audits_total"] > 0


def test_worker_crash_recovery_then_resume(fixture_site):
    rid = _new_run(fixture_site.base_url)

    async def phase1():
        task = await _start_and_wait(rid, 2)
        task.cancel()  # simulate the worker process dying mid-run (leases left behind)
        try:
            await task
        except asyncio.CancelledError:
            pass
    asyncio.run(phase1())
    assert rid in recover_interrupted(all_running=True)
    with session_scope() as db:
        assert db.get(Run, rid).status == "interrupted"
    _resume(rid)
    asyncio.run(run_pipeline(rid))
    run, _ = _assert_exactly_once(rid)
    assert run.status == "completed", (run.status, run.counts.get("incomplete_reasons"), run.error)
