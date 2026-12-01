"""Shared API helpers: pagination, serializers and ownership checks."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Evidence, Finding, Project, Run, TestCase
from app.security.auth import CurrentUser, get_project_for


class Page:
    def __init__(self, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
        self.page = page
        self.page_size = page_size

    def apply(self, db: Session, q) -> dict[str, Any]:
        total = db.scalar(select(func.count()).select_from(q.order_by(None).subquery())) or 0
        items = db.scalars(q.offset((self.page - 1) * self.page_size).limit(self.page_size)).all()
        return {"total": total, "page": self.page, "page_size": self.page_size, "items": items}


def iso(dt):
    return dt.isoformat() if dt else None


def run_for(db: Session, cu: CurrentUser, run_id: int, perm: str = "project.view") -> tuple[Run, Project]:
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    project = get_project_for(db, cu, run.project_id, perm)
    return run, project


def finding_for(db: Session, cu: CurrentUser, fid: int, perm: str = "project.view") -> tuple[Finding, Project]:
    f = db.get(Finding, fid)
    if not f:
        raise HTTPException(404, "Finding not found.")
    return f, get_project_for(db, cu, f.project_id, perm)


def case_for(db: Session, cu: CurrentUser, cid: int, perm: str = "project.view") -> tuple[TestCase, Project]:
    c = db.get(TestCase, cid)
    if not c:
        raise HTTPException(404, "Test case not found.")
    return c, get_project_for(db, cu, c.project_id, perm)


def evidence_for(db: Session, cu: CurrentUser, eid: str, perm: str = "project.view") -> Evidence:
    ev = db.get(Evidence, eid)
    if not ev:
        raise HTTPException(404, "Evidence not found.")
    get_project_for(db, cu, ev.project_id, perm)
    return ev


def ser_run(r: Run, brief: bool = False) -> dict:
    cfg = r.config or {}
    d = {"id": r.id, "project_id": r.project_id, "status": r.status, "stage": r.stage, "trigger": r.trigger,
         "start_url": cfg.get("start_url"), "mode": cfg.get("mode"), "created_at": iso(r.created_at),
         "started_at": iso(r.started_at), "finished_at": iso(r.finished_at), "counts": r.counts or {},
         "error": r.error, "cancel_requested": r.cancel_requested, "attempt": r.attempt, "schedule_id": r.schedule_id}
    from app.services.run_outcome import derive_outcome, reconcile_cases, scope_summary
    counts = r.counts or {}
    d["outcome"], d["outcome_reasons"] = derive_outcome(r.status, counts)
    d["scope"] = {**scope_summary(counts), "max_pages": cfg.get("max_pages"), "max_depth": cfg.get("max_depth"),
                  "max_duration_s": cfg.get("max_duration_s")}
    d["executions"] = reconcile_cases(counts)
    if not brief:
        safe_cfg = dict(cfg)
        d["config"] = safe_cfg
        d["summary"] = r.summary or {}
        d["staging_auth_configured"] = bool(r.secret_blob)
    return d


def ser_finding(f: Finding, brief: bool = True) -> dict:
    d = {"id": f.id, "key": f.key, "project_id": f.project_id, "title": f.title, "category": f.category, "subtype": f.subtype,
         "severity": f.severity, "status": f.status, "confidence": round(f.confidence, 2), "source": f.source,
         "occurrence_count": f.occurrence_count, "assignee_id": f.assignee_id, "detected_at": iso(f.detected_at),
         "resolved_at": iso(f.resolved_at), "last_run_id": f.last_run_id, "first_run_id": f.first_run_id,
         "updated_at": iso(f.updated_at), "wcag": f.wcag}
    if not brief:
        d.update({"description": f.description, "severity_rule": f.severity_rule, "severity_overridden": f.severity_overridden,
                  "reproduction_steps": f.reproduction_steps, "expected": f.expected, "actual": f.actual,
                  "possible_cause": f.possible_cause, "possible_cause_source": f.possible_cause_source,
                  "recommendation": f.recommendation, "identity": f.identity, "signature": f.signature,
                  "fingerprint": f.fingerprint, "linked_case_ids": f.linked_case_ids})
    return d


def ser_case(c: TestCase) -> dict:
    return {"id": c.id, "key": c.key, "project_id": c.project_id, "title": c.title, "category": c.category, "url": c.url,
            "prerequisites": c.prerequisites, "test_data": c.test_data, "steps": c.steps, "expected_result": c.expected_result,
            "priority": c.priority, "review_status": c.review_status, "source": c.source,
            "expectation_basis": c.expectation_basis, "requires_state_change": c.requires_state_change, "version": c.version,
            "tags": c.tags, "archived": c.archived, "last_status": c.last_status, "created_at": iso(c.created_at),
            "updated_at": iso(c.updated_at), "plan_id": c.plan_id}


def ser_evidence(e: Evidence) -> dict:
    return {"id": e.id, "kind": e.kind, "mime": e.mime, "size_bytes": e.size_bytes, "page_url": e.page_url,
            "browser": e.browser, "viewport": e.viewport, "meta": e.meta, "created_at": iso(e.created_at),
            "url": f"/api/v1/evidence/{e.id}"}
