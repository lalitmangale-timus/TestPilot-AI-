"""Test case management: CRUD, versioning, review, import/export, execution history and reruns."""
from __future__ import annotations

import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.common import Page, case_for, iso, ser_case, ser_run
from app.database.session import get_db
from app.models import Run, TestCase, TestCaseVersion, TestExecution
from app.reporting.builder import safe_cell
from app.schemas.assessment import AssessmentConfig
from app.security.auth import CurrentUser, audit, get_current_user, get_project_for
from app.security.url_guard import in_scope, origin_of
from app.services.findings import next_key
from app.services.runs import ScopeRejected, authorized_origins, create_run
from app.testing import actions as A

router = APIRouter(tags=["test cases"])


class CaseIn(BaseModel):
    title: str = Field(min_length=3, max_length=400)
    category: str = Field(default="functional", max_length=60)
    url: str = Field(max_length=2048)
    prerequisites: str = Field(default="", max_length=4000)
    test_data: dict = Field(default_factory=dict)
    steps: list[dict] = Field(default_factory=list, max_length=A.MAX_STEPS)
    expected_result: str = Field(min_length=3, max_length=4000)
    priority: str = Field(default="Medium", pattern="^(High|Medium|Low)$")
    tags: list[str] = Field(default_factory=list, max_length=20)
    requires_state_change: bool = False
    expectation_basis: str = Field(default="verified", pattern="^(verified|inferred)$")
    change_note: str = Field(default="", max_length=500)


def _validate_case(db: Session, project_id: int, body: CaseIn) -> list[dict]:
    allowed = authorized_origins(db, project_id)
    if not in_scope(body.url, allowed):
        raise HTTPException(422, f"Case URL origin {origin_of(body.url)} is not an authorized website of this project.")
    steps, issues = A.validate_steps(body.steps)
    rejects = [i for i in issues if i.decision == "reject"]
    if rejects:
        raise HTTPException(422, {"message": "Invalid steps", "issues": [i.model_dump() for i in rejects]})
    pol = A.static_policy(steps, mode="staging", allowed_origins=allowed, approve_state_changing=True, case_approved=True)
    blocks = [i for i in pol if i.decision == "block"]
    if blocks:
        raise HTTPException(422, {"message": "Steps violate scope policy", "issues": [i.model_dump() for i in blocks]})
    return [s.model_dump(exclude_none=True) for s in steps]


def _redact_test_data(d: dict) -> dict:
    from app.core.redact import redact_obj
    return redact_obj(d, redact_emails=False)


@router.get("/projects/{project_id}/cases")
def list_cases(project_id: int, pg: Page = Depends(), q: str | None = None, category: str | None = None,
               source: str | None = None, review_status: str | None = None, last_status: str | None = None,
               include_archived: bool = False, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    qry = select(TestCase).where(TestCase.project_id == p.id)
    if not include_archived:
        qry = qry.where(TestCase.archived.is_(False))
    if q:
        like = f"%{q}%"
        qry = qry.where(or_(TestCase.title.ilike(like), TestCase.key.ilike(like), TestCase.url.ilike(like)))
    for col, val in ((TestCase.category, category), (TestCase.source, source), (TestCase.review_status, review_status),
                     (TestCase.last_status, last_status)):
        if val:
            qry = qry.where(col == val)
    res = pg.apply(db, qry.order_by(TestCase.id))
    res["items"] = [ser_case(c) for c in res["items"]]
    return res


@router.post("/projects/{project_id}/cases", status_code=201)
def create_case(project_id: int, body: CaseIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "case.edit")
    steps = _validate_case(db, p.id, body)
    c = TestCase(project_id=p.id, key=next_key(db, p.id, "TC", TestCase, TestCase.key), title=body.title, category=body.category,
                 url=body.url, prerequisites=body.prerequisites, test_data=_redact_test_data(body.test_data), steps=steps,
                 expected_result=body.expected_result, priority=body.priority, tags=body.tags, source="manual",
                 requires_state_change=body.requires_state_change, expectation_basis=body.expectation_basis,
                 review_status="requires_review" if body.requires_state_change else "approved", created_by_id=cu.id)
    db.add(c)
    db.flush()
    db.add(TestCaseVersion(case_id=c.id, version=1, snapshot=ser_case(c), change_note=body.change_note or "Created", created_by_id=cu.id))
    audit(db, cu, "case.create", "case", c.id, {"title": c.title}, request)
    db.commit()
    return ser_case(c)


@router.get("/cases/{case_id}")
def get_case(case_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    c, _ = case_for(db, cu, case_id)
    versions = db.scalars(select(TestCaseVersion).where(TestCaseVersion.case_id == c.id).order_by(TestCaseVersion.version.desc())).all()
    execs = db.scalars(select(TestExecution).where(TestExecution.case_id == c.id).order_by(TestExecution.id.desc()).limit(50)).all()
    _, issues = A.validate_steps(c.steps)
    return {**ser_case(c),
            "versions": [{"version": v.version, "change_note": v.change_note, "created_at": iso(v.created_at)} for v in versions],
            "executions": [{"id": e.id, "run_id": e.run_id, "status": e.status, "reason": e.reason, "actual": e.actual_result,
                            "browser": e.browser, "viewport": e.viewport, "duration_ms": e.duration_ms, "attempts": e.attempts,
                            "case_version": e.case_version, "step_results": e.step_results, "evidence_ids": e.evidence_ids,
                            "healing": e.healing, "created_at": iso(e.created_at)} for e in execs],
            "validation": [i.model_dump() for i in issues]}


@router.put("/cases/{case_id}")
def update_case(case_id: int, body: CaseIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    c, p = case_for(db, cu, case_id, "case.edit")
    steps = _validate_case(db, p.id, body)
    c.title, c.category, c.url, c.prerequisites = body.title, body.category, body.url, body.prerequisites
    c.test_data, c.steps, c.expected_result = _redact_test_data(body.test_data), steps, body.expected_result
    c.priority, c.tags, c.requires_state_change = body.priority, body.tags, body.requires_state_change
    c.expectation_basis = body.expectation_basis
    if c.requires_state_change:
        c.review_status = "requires_review"
    c.version += 1
    db.add(TestCaseVersion(case_id=c.id, version=c.version, snapshot=ser_case(c), change_note=body.change_note or "Edited",
                           created_by_id=cu.id))
    audit(db, cu, "case.update", "case", c.id, {"version": c.version}, request)
    db.commit()
    return ser_case(c)


class ReviewIn(BaseModel):
    decision: str = Field(pattern="^(approved|rejected|requires_review)$")
    note: str = Field(default="", max_length=1000)


@router.post("/cases/{case_id}/review")
def review_case(case_id: int, body: ReviewIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    c, _ = case_for(db, cu, case_id, "case.review")
    c.review_status = body.decision
    if body.decision == "approved" and c.expectation_basis == "inferred" and body.note:
        c.expectation_basis = "verified"  # a reviewer confirmed the expectation against requirements
    audit(db, cu, "case.review", "case", c.id, body.model_dump(), request)
    db.commit()
    return ser_case(c)


@router.delete("/cases/{case_id}")
def archive_case(case_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    c, _ = case_for(db, cu, case_id, "case.edit")
    c.archived = True
    audit(db, cu, "case.archive", "case", c.id, {}, request)
    db.commit()
    return {"ok": True}


@router.get("/cases/{case_id}/versions/{version}")
def case_version(case_id: int, version: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    c, _ = case_for(db, cu, case_id)
    v = db.scalar(select(TestCaseVersion).where(TestCaseVersion.case_id == c.id, TestCaseVersion.version == version))
    if not v:
        raise HTTPException(404, "Version not found.")
    return {"version": v.version, "snapshot": v.snapshot, "change_note": v.change_note, "created_at": iso(v.created_at)}


class RerunIn(BaseModel):
    case_ids: list[int] = Field(min_length=1, max_length=200)
    config: AssessmentConfig | None = None


@router.post("/projects/{project_id}/cases/rerun", status_code=201)
def rerun_cases(project_id: int, body: RerunIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "run.create")
    cases = db.scalars(select(TestCase).where(TestCase.project_id == p.id, TestCase.id.in_(body.case_ids))).all()
    if len(cases) != len(set(body.case_ids)):
        raise HTTPException(404, "One or more cases not found in this project.")
    if body.config is None:
        last = db.scalar(select(Run).where(Run.project_id == p.id).order_by(Run.id.desc()))
        cfg = AssessmentConfig.model_validate(last.config) if last else AssessmentConfig(start_url=cases[0].url)
    else:
        cfg = body.config
    cfg = cfg.model_copy(update={"execute_case_ids": [c.id for c in cases], "categories": ["functional"], "max_pages": 1,
                                 "max_depth": 0, "use_sitemap": False, "generate_cases": False,
                                 "allowed_origins": sorted({origin_of(c.url) for c in cases} | set(cfg.allowed_origins))})
    try:
        run = create_run(db, p, cfg, user_id=cu.id, trigger="rerun")
    except ScopeRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, cu, "case.rerun", "run", run.id, {"cases": [c.key for c in cases]}, request)
    db.commit()
    return ser_run(run)


EXPORT_COLS = ["key", "title", "category", "url", "priority", "source", "review_status", "expectation_basis", "expected_result",
               "prerequisites", "steps", "tags", "version", "last_status"]


@router.get("/projects/{project_id}/cases/export")
def export_cases(project_id: int, fmt: str = "json", db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    cases = db.scalars(select(TestCase).where(TestCase.project_id == p.id, TestCase.archived.is_(False)).order_by(TestCase.id)).all()
    if fmt == "json":
        body = json.dumps({"project": p.name, "format": "testpilot.cases.v1", "cases": [ser_case(c) for c in cases]},
                          indent=2, ensure_ascii=False).encode("utf-8")
        return Response(body, media_type="application/json",
                        headers={"Content-Disposition": f'attachment; filename="testpilot-cases-{p.id}.json"'})
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(EXPORT_COLS)
        for c in cases:
            d = ser_case(c)
            w.writerow([safe_cell(json.dumps(d[k], ensure_ascii=False) if isinstance(d[k], (list, dict)) else d[k]) for k in EXPORT_COLS])
        return Response(("﻿" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="testpilot-cases-{p.id}.csv"'})
    raise HTTPException(422, "fmt must be json or csv")


@router.post("/projects/{project_id}/cases/import")
async def import_cases(project_id: int, file: UploadFile, request: Request, db: Session = Depends(get_db),
                       cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "case.edit")
    raw = await file.read(5_000_001)
    if len(raw) > 5_000_000:
        raise HTTPException(413, "Import file too large (max 5 MB).")
    text = raw.decode("utf-8-sig", "replace")
    items: list[dict] = []
    if (file.filename or "").lower().endswith(".csv"):
        for row in csv.DictReader(io.StringIO(text)):
            try:
                row["steps"] = json.loads(row.get("steps") or "[]")
                row["tags"] = json.loads(row.get("tags") or "[]")
            except json.JSONDecodeError:
                row["steps"] = None
            items.append({k: (v.lstrip("'") if isinstance(v, str) else v) for k, v in row.items()})
    else:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise HTTPException(422, f"Invalid JSON: {exc}") from exc
        items = data.get("cases", data) if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise HTTPException(422, "Expected a list of cases or {\"cases\": [...]}")
    created, errors = 0, []
    for i, it in enumerate(items[:500]):
        try:
            body = CaseIn(title=it.get("title", ""), category=it.get("category") or "functional", url=it.get("url", ""),
                          prerequisites=it.get("prerequisites") or "", steps=it.get("steps") or [],
                          expected_result=it.get("expected_result") or "", priority=it.get("priority") or "Medium",
                          tags=it.get("tags") or [], expectation_basis=it.get("expectation_basis") or "inferred",
                          change_note="Imported")
            steps = _validate_case(db, p.id, body)
        except HTTPException as exc:
            errors.append({"row": i + 1, "error": exc.detail})
            continue
        except Exception as exc:  # noqa: BLE001 - pydantic validation
            errors.append({"row": i + 1, "error": str(exc)[:300]})
            continue
        c = TestCase(project_id=p.id, key=next_key(db, p.id, "TC", TestCase, TestCase.key), title=body.title, category=body.category,
                     url=body.url, prerequisites=body.prerequisites, steps=steps, expected_result=body.expected_result,
                     priority=body.priority, tags=body.tags, source="manual", expectation_basis=body.expectation_basis,
                     review_status="requires_review", created_by_id=cu.id)
        db.add(c)
        db.flush()
        db.add(TestCaseVersion(case_id=c.id, version=1, snapshot=ser_case(c), change_note="Imported", created_by_id=cu.id))
        created += 1
    audit(db, cu, "case.import", "project", p.id, {"created": created, "errors": len(errors)}, request)
    db.commit()
    return {"created": created, "errors": errors, "note": "Imported cases require review before they are treated as approved."}


@router.post("/cases/validate")
def validate_steps_endpoint(body: dict, cu: CurrentUser = Depends(get_current_user)):
    steps, issues = A.validate_steps(body.get("steps"))
    return {"valid_steps": [s.model_dump(exclude_none=True) for s in steps], "issues": [i.model_dump() for i in issues]}


@router.get("/runs/{run_id}/executions")
def run_executions(run_id: int, status: str | None = None, page: int | None = None, page_size: int = 200,
                   db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Executions of a run. Pass ``page`` (1-based) for paginated access to large runs (10,000+ rows)."""
    from sqlalchemy import func
    from app.api.common import run_for
    run, p = run_for(db, cu, run_id)
    q = select(TestExecution).where(TestExecution.run_id == run.id)
    if status:
        q = q.where(TestExecution.status == status)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    q = q.order_by(TestExecution.id)
    if page:
        page_size = max(1, min(page_size, 1000))
        q = q.offset((page - 1) * page_size).limit(page_size)
    execs = db.scalars(q).all()
    cases = {c.id: c for c in db.scalars(select(TestCase).where(TestCase.id.in_({e.case_id for e in execs})))}
    counts: dict[str, int] = {}
    for st, n in db.execute(select(TestExecution.status, func.count()).where(TestExecution.run_id == run.id)
                            .group_by(TestExecution.status)).all():
        counts[st] = n
    return {"counts": counts, "total": total, "page": page, "page_size": page_size if page else None, "items": [{
        "id": e.id, "case_id": e.case_id, "case_key": cases[e.case_id].key if e.case_id in cases else None,
        "title": cases[e.case_id].title if e.case_id in cases else "", "category": cases[e.case_id].category if e.case_id in cases else "",
        "source": cases[e.case_id].source if e.case_id in cases else "", "status": e.status, "reason": e.reason,
        "actual": e.actual_result, "browser": e.browser, "viewport": e.viewport, "duration_ms": e.duration_ms,
        "attempts": e.attempts, "failure_kind": e.failure_kind, "step_results": e.step_results, "evidence_ids": e.evidence_ids, "healing": e.healing,
        "expected": cases[e.case_id].expected_result if e.case_id in cases else ""} for e in execs]}
