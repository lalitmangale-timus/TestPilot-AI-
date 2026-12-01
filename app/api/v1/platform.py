"""Visual baselines, integrations, schedules, reports, dashboard, settings and CI triggers."""
from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.common import iso, run_for, ser_run
from app.core.config import get_settings
from app.core.crypto import decrypt_secret, encrypt_secret
from app.database.session import get_db
from app.integrations.adapters import KINDS, make_adapter, validate_config
from app.models import (AgentRun, AppSetting, Evidence, Finding, IntegrationConfig, IntegrationDelivery, Occurrence,
                        PageRecord, PerformanceResult, Project, Report, Run, Schedule, TestCase, TestExecution,
                        VisualBaseline)
from app.reporting.builder import FORMATS, EXT, build_report, report_path
from app.schemas.assessment import AssessmentConfig
from app.security.auth import CurrentUser, accessible_project_ids, audit, get_current_user, get_project_for, require_perm
from app.services.runs import ScopeRejected, create_run
from app.services.severity import DEFAULT_RULES, load_rules, validate_rules
from app.workers.scheduler import compute_next, validate_tz

router = APIRouter(tags=["platform"])


# --- Visual baselines ---------------------------------------------------------------
@router.get("/projects/{project_id}/baselines")
def list_baselines(project_id: int, status: str | None = None, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    q = select(VisualBaseline).where(VisualBaseline.project_id == p.id)
    if status:
        q = q.where(VisualBaseline.status == status)
    rows = db.scalars(q.order_by(VisualBaseline.page_key, VisualBaseline.browser, VisualBaseline.viewport, VisualBaseline.id.desc())).all()
    return {"items": [{"id": b.id, "page_key": b.page_key, "browser": b.browser, "viewport": b.viewport, "status": b.status,
                       "evidence_id": b.evidence_id, "source_run_id": b.source_run_id, "approved_at": iso(b.approved_at),
                       "ignore_regions": b.ignore_regions, "threshold": b.threshold, "created_at": iso(b.created_at)} for b in rows]}


class BaselineAction(BaseModel):
    action: str = Field(pattern="^(approve|reject)$")
    note: str = Field(default="", max_length=500)


@router.post("/baselines/{baseline_id}/review")
def review_baseline(baseline_id: int, body: BaselineAction, request: Request, db: Session = Depends(get_db),
                    cu: CurrentUser = Depends(get_current_user)):
    b = db.get(VisualBaseline, baseline_id)
    if not b:
        raise HTTPException(404, "Baseline not found.")
    get_project_for(db, cu, b.project_id, "baseline.approve")
    if body.action == "approve":
        for old in db.scalars(select(VisualBaseline).where(VisualBaseline.project_id == b.project_id, VisualBaseline.page_key == b.page_key,
                                                           VisualBaseline.browser == b.browser, VisualBaseline.viewport == b.viewport,
                                                           VisualBaseline.status == "approved", VisualBaseline.id != b.id)):
            old.status = "superseded"
        b.status, b.approved_by_id, b.approved_at = "approved", cu.id, datetime.now(timezone.utc)
    else:
        b.status = "rejected"
    audit(db, cu, f"baseline.{body.action}", "baseline", b.id, {"page": b.page_key, "note": body.note}, request)
    db.commit()
    return {"id": b.id, "status": b.status}


@router.post("/runs/{run_id}/baselines/promote")
def promote_from_run(run_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Create pending baselines from a run's screenshots (e.g. after an intended change). Still requires approval."""
    run, p = run_for(db, cu, run_id, "baseline.approve")
    from app.crawler.crawler import path_key
    shots = db.scalars(select(Evidence).where(Evidence.run_id == run.id, Evidence.kind == "fullpage")).all()
    if not shots:  # viewport screenshots from audits (exclude test-case screenshots)
        shots = [e for e in db.scalars(select(Evidence).where(Evidence.run_id == run.id, Evidence.kind == "screenshot"))
                 if not (e.meta or {}).get("case")]
    n = 0
    for ev in shots:
        if not ev.page_url:
            continue
        for old in db.scalars(select(VisualBaseline).where(VisualBaseline.project_id == p.id, VisualBaseline.page_key == path_key(ev.page_url),
                                                           VisualBaseline.browser == ev.browser, VisualBaseline.viewport == ev.viewport,
                                                           VisualBaseline.status == "pending")):
            old.status = "superseded"
        db.add(VisualBaseline(project_id=p.id, page_key=path_key(ev.page_url), browser=ev.browser or "", viewport=ev.viewport or "",
                              evidence_id=ev.id, status="pending", source_run_id=run.id))
        n += 1
    audit(db, cu, "baseline.promote", "run", run.id, {"count": n}, request)
    db.commit()
    return {"created_pending": n}


class RegionsIn(BaseModel):
    ignore_regions: list[dict] = Field(default_factory=list, max_length=30)
    threshold: float | None = Field(default=None, ge=0, le=0.5)


@router.put("/baselines/{baseline_id}/regions")
def set_regions(baseline_id: int, body: RegionsIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    b = db.get(VisualBaseline, baseline_id)
    if not b:
        raise HTTPException(404, "Baseline not found.")
    get_project_for(db, cu, b.project_id, "baseline.approve")
    regions = []
    for r in body.ignore_regions:
        try:
            regions.append({k: max(0, int(r[k])) for k in ("x", "y", "w", "h")})
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(422, "Each region needs integer x, y, w, h") from exc
    b.ignore_regions = regions
    if body.threshold is not None:
        b.threshold = body.threshold
    audit(db, cu, "baseline.regions", "baseline", b.id, {"regions": len(regions), "threshold": b.threshold}, request)
    db.commit()
    return {"id": b.id, "ignore_regions": b.ignore_regions, "threshold": b.threshold}


@router.get("/projects/{project_id}/screenshots")
def screenshot_history(project_id: int, page_key: str | None = None, limit: int = 200, db: Session = Depends(get_db),
                       cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    q = select(Evidence).where(Evidence.project_id == p.id, Evidence.kind.in_(["screenshot", "fullpage", "annotated", "diff"]))
    if page_key:
        q = q.where(Evidence.page_url.like(f"%{page_key}"))
    rows = db.scalars(q.order_by(Evidence.created_at.desc()).limit(min(limit, 500))).all()
    from app.api.common import ser_evidence
    return {"items": [{**ser_evidence(e), "run_id": e.run_id} for e in rows]}


# --- Integrations ------------------------------------------------------------------
class IntegrationIn(BaseModel):
    kind: str
    name: str = Field(min_length=1, max_length=120)
    config: dict = Field(default_factory=dict)
    secret: str | None = Field(default=None, max_length=2000)
    enabled: bool = False
    auto_notify: bool = False
    project_id: int | None = None


def ser_integration(i: IntegrationConfig) -> dict:
    return {"id": i.id, "kind": i.kind, "label": KINDS.get(i.kind, {}).get("label", i.kind), "name": i.name, "config": i.config,
            "secret_set": bool(i.secret_encrypted), "enabled": i.enabled, "auto_notify": i.auto_notify, "project_id": i.project_id,
            "last_test_status": i.last_test_status, "last_test_detail": i.last_test_detail, "last_test_at": iso(i.last_test_at)}


@router.get("/integrations")
def list_integrations(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    rows = db.scalars(select(IntegrationConfig).where(IntegrationConfig.org_id == cu.org.id).order_by(IntegrationConfig.id)).all()
    return {"items": [ser_integration(i) for i in rows], "kinds": KINDS,
            "ci": {"trigger": "POST /api/v1/ci/projects/{project_id}/trigger (header X-TestPilot-Token)",
                   "status": "GET /api/v1/ci/runs/{run_id} (same header)", "junit": "GET /api/v1/ci/runs/{run_id}/junit"}}


def _apply_integration(db: Session, cu: CurrentUser, i: IntegrationConfig, body: IntegrationIn):
    err = validate_config(body.kind, body.config)
    if err:
        raise HTTPException(422, err)
    if body.project_id is not None:
        get_project_for(db, cu, body.project_id)
    i.kind, i.name, i.config, i.enabled, i.auto_notify, i.project_id = body.kind, body.name, body.config, body.enabled, body.auto_notify, body.project_id
    if body.secret:
        i.secret_encrypted = encrypt_secret(body.secret)


@router.post("/integrations", status_code=201)
def create_integration(body: IntegrationIn, request: Request, db: Session = Depends(get_db),
                       cu: CurrentUser = Depends(require_perm("integrations.manage"))):
    i = IntegrationConfig(org_id=cu.org.id)
    _apply_integration(db, cu, i, body)
    db.add(i)
    db.flush()
    audit(db, cu, "integration.create", "integration", i.id, {**body.model_dump(exclude={"secret"}), "secret_set": bool(body.secret)}, request)
    db.commit()
    return ser_integration(i)


@router.put("/integrations/{iid}")
def update_integration(iid: int, body: IntegrationIn, request: Request, db: Session = Depends(get_db),
                       cu: CurrentUser = Depends(require_perm("integrations.manage"))):
    i = db.get(IntegrationConfig, iid)
    if not i or i.org_id != cu.org.id:
        raise HTTPException(404, "Integration not found.")
    _apply_integration(db, cu, i, body)
    audit(db, cu, "integration.update", "integration", i.id, {**body.model_dump(exclude={"secret"}), "secret_changed": bool(body.secret)}, request)
    db.commit()
    return ser_integration(i)


@router.delete("/integrations/{iid}")
def delete_integration(iid: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("integrations.manage"))):
    i = db.get(IntegrationConfig, iid)
    if not i or i.org_id != cu.org.id:
        raise HTTPException(404, "Integration not found.")
    db.delete(i)
    audit(db, cu, "integration.delete", "integration", iid, {}, request)
    db.commit()
    return {"ok": True}


@router.post("/integrations/{iid}/test")
async def test_integration(iid: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("integrations.manage"))):
    i = db.get(IntegrationConfig, iid)
    if not i or i.org_id != cu.org.id:
        raise HTTPException(404, "Integration not found.")
    try:
        out = await make_adapter(i.kind, i.config, decrypt_secret(i.secret_encrypted)).test_connection()
    except Exception as exc:  # noqa: BLE001
        from app.integrations.adapters import Outcome
        out = Outcome(False, f"{exc.__class__.__name__}: {str(exc)[:300]}")
    i.last_test_status, i.last_test_detail, i.last_test_at = ("ok" if out.ok else "failed"), out.detail[:1000], datetime.now(timezone.utc)
    db.add(IntegrationDelivery(integration_id=i.id, action="test", status="sent" if out.ok else "failed", approved_by_id=cu.id, response=out.detail[:1000]))
    audit(db, cu, "integration.test", "integration", i.id, {"ok": out.ok}, request)
    db.commit()
    return {"ok": out.ok, "detail": out.detail}


class TestMessageIn(BaseModel):
    confirm_external_write: bool = False


@router.post("/integrations/{iid}/test-message")
async def test_message(iid: int, body: TestMessageIn, request: Request, db: Session = Depends(get_db),
                       cu: CurrentUser = Depends(require_perm("integrations.manage"))):
    i = db.get(IntegrationConfig, iid)
    if not i or i.org_id != cu.org.id:
        raise HTTPException(404, "Integration not found.")
    if not body.confirm_external_write:
        raise HTTPException(422, "Sending a test message writes to an external system; confirm explicitly.")
    out = await make_adapter(i.kind, i.config, decrypt_secret(i.secret_encrypted)).notify(
        "TestPilot AI test message", f"Integration '{i.name}' is configured correctly.", {"test": True})
    db.add(IntegrationDelivery(integration_id=i.id, action="notify", status="sent" if out.ok else "failed", approved_by_id=cu.id, response=out.detail[:1000]))
    audit(db, cu, "integration.test_message", "integration", i.id, {"ok": out.ok}, request)
    db.commit()
    return {"ok": out.ok, "detail": out.detail}


@router.get("/integrations/{iid}/deliveries")
def deliveries(iid: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    i = db.get(IntegrationConfig, iid)
    if not i or i.org_id != cu.org.id:
        raise HTTPException(404, "Integration not found.")
    rows = db.scalars(select(IntegrationDelivery).where(IntegrationDelivery.integration_id == iid).order_by(IntegrationDelivery.id.desc()).limit(100)).all()
    return {"items": [{"id": d.id, "action": d.action, "status": d.status, "finding_id": d.finding_id, "run_id": d.run_id,
                       "external_ref": d.external_ref, "response": d.response, "created_at": iso(d.created_at)} for d in rows]}


# --- Schedules --------------------------------------------------------------------
class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(once|daily|weekly|interval)$")
    run_at: datetime | None = None
    time_of_day: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    weekdays: list[int] = Field(default_factory=list)
    interval_minutes: int | None = Field(default=None, ge=5, le=60 * 24 * 31)
    timezone: str = "UTC"
    config: AssessmentConfig
    enabled: bool = True
    max_retries: int = Field(default=1, ge=0, le=5)
    notify_new_defects: bool = True


def ser_schedule(s: Schedule) -> dict:
    return {"id": s.id, "project_id": s.project_id, "name": s.name, "kind": s.kind, "run_at": iso(s.run_at), "time_of_day": s.time_of_day,
            "weekdays": s.weekdays, "interval_minutes": s.interval_minutes, "timezone": s.timezone, "config": s.config, "enabled": s.enabled,
            "max_retries": s.max_retries, "notify_new_defects": s.notify_new_defects, "next_run_at": iso(s.next_run_at),
            "last_run_at": iso(s.last_run_at), "last_run_id": s.last_run_id, "last_outcome": s.last_outcome}


def _apply_schedule(db: Session, s: Schedule, body: ScheduleIn, project: Project):
    err = validate_tz(body.timezone)
    if err:
        raise HTTPException(422, err)
    if body.kind == "once" and not body.run_at:
        raise HTTPException(422, "One-time schedules need run_at.")
    if body.kind in ("daily", "weekly") and not body.time_of_day:
        raise HTTPException(422, "Daily/weekly schedules need time_of_day (HH:MM).")
    if body.kind == "weekly" and (not body.weekdays or any(d not in range(7) for d in body.weekdays)):
        raise HTTPException(422, "Weekly schedules need weekdays (0=Monday .. 6=Sunday).")
    if body.kind == "interval" and not body.interval_minutes:
        raise HTTPException(422, "Interval schedules need interval_minutes (>= 5).")
    from app.services.runs import authorized_origins
    missing = [o for o in body.config.allowed_origins if o not in authorized_origins(db, project.id)]
    if missing:
        raise HTTPException(422, f"Cannot schedule tests of unauthorized targets: {', '.join(missing)}")
    if body.config.mode == "staging":
        raise HTTPException(422, "Staging runs with credentials cannot be scheduled; credentials are not stored for schedules.")
    s.name, s.kind, s.run_at, s.time_of_day, s.weekdays = body.name, body.kind, body.run_at, body.time_of_day, body.weekdays
    s.interval_minutes, s.timezone, s.config, s.enabled = body.interval_minutes, body.timezone, body.config.model_dump(mode="json"), body.enabled
    s.max_retries, s.notify_new_defects = body.max_retries, body.notify_new_defects
    s.next_run_at = compute_next(s, datetime.now(timezone.utc)) if body.enabled else None


@router.get("/projects/{project_id}/schedules")
def list_schedules(project_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    return {"items": [ser_schedule(s) for s in db.scalars(select(Schedule).where(Schedule.project_id == p.id).order_by(Schedule.id))],
            "scheduler_enabled": get_settings().scheduler_enabled}


@router.get("/schedules")
def list_all_schedules(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    ids = accessible_project_ids(db, cu)
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.id.in_(ids)))}
    return {"items": [{**ser_schedule(s), "project_name": names.get(s.project_id)}
                      for s in db.scalars(select(Schedule).where(Schedule.project_id.in_(ids)).order_by(Schedule.next_run_at))],
            "scheduler_enabled": get_settings().scheduler_enabled}


@router.post("/projects/{project_id}/schedules", status_code=201)
def create_schedule(project_id: int, body: ScheduleIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "schedule.manage")
    s = Schedule(project_id=p.id, created_by_id=cu.id)
    _apply_schedule(db, s, body, p)
    db.add(s)
    db.flush()
    audit(db, cu, "schedule.create", "schedule", s.id, {"name": s.name, "kind": s.kind}, request)
    db.commit()
    return ser_schedule(s)


@router.put("/schedules/{sid}")
def update_schedule(sid: int, body: ScheduleIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    s = db.get(Schedule, sid)
    if not s:
        raise HTTPException(404, "Schedule not found.")
    p = get_project_for(db, cu, s.project_id, "schedule.manage")
    _apply_schedule(db, s, body, p)
    audit(db, cu, "schedule.update", "schedule", s.id, {"name": s.name}, request)
    db.commit()
    return ser_schedule(s)


@router.delete("/schedules/{sid}")
def delete_schedule(sid: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    s = db.get(Schedule, sid)
    if not s:
        raise HTTPException(404, "Schedule not found.")
    get_project_for(db, cu, s.project_id, "schedule.manage")
    db.delete(s)
    audit(db, cu, "schedule.delete", "schedule", sid, {}, request)
    db.commit()
    return {"ok": True}


@router.post("/schedules/{sid}/run-now", status_code=201)
def run_now(sid: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    s = db.get(Schedule, sid)
    if not s:
        raise HTTPException(404, "Schedule not found.")
    p = get_project_for(db, cu, s.project_id, "run.create")
    last = db.get(Run, s.last_run_id) if s.last_run_id else None
    if last and last.status in ("queued", "running"):
        raise HTTPException(409, f"Previous run #{last.id} is still {last.status}; overlapping runs are prevented.")
    try:
        run = create_run(db, p, AssessmentConfig.model_validate(s.config), user_id=cu.id, trigger="schedule", schedule_id=s.id)
    except ScopeRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    s.last_run_id, s.last_run_at, s.last_outcome = run.id, datetime.now(timezone.utc), f"manually queued run #{run.id}"
    audit(db, cu, "schedule.run_now", "schedule", s.id, {"run_id": run.id}, request)
    db.commit()
    return ser_run(run)


# --- Reports ---------------------------------------------------------------------
class ReportIn(BaseModel):
    format: str
    template: str = Field(default="technical", pattern="^(technical|executive)$")
    run_id: int | None = None


@router.post("/projects/{project_id}/reports", status_code=201)
def create_report(project_id: int, body: ReportIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "report.create")
    if body.format not in FORMATS:
        raise HTTPException(422, f"format must be one of {sorted(FORMATS)}")
    run = None
    if body.run_id is not None:
        run, rp = run_for(db, cu, body.run_id)
        if rp.id != p.id:
            raise HTTPException(422, "Run belongs to a different project.")
    rep = build_report(db, p, run, body.format, body.template, cu.id)
    audit(db, cu, "report.create", "report", rep.id, {"format": body.format, "run_id": body.run_id}, request)
    db.commit()
    return ser_report(rep)


def ser_report(r: Report) -> dict:
    return {"id": r.id, "project_id": r.project_id, "run_id": r.run_id, "format": r.format, "template": r.template,
            "size_bytes": r.size_bytes, "created_at": iso(r.created_at), "download_url": f"/api/v1/reports/{r.id}/download"}


@router.get("/projects/{project_id}/reports")
def list_reports(project_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    return {"items": [ser_report(r) for r in db.scalars(select(Report).where(Report.project_id == p.id).order_by(Report.created_at.desc()).limit(200))],
            "formats": sorted(FORMATS)}


@router.get("/reports/{report_id}/download")
def download_report(report_id: str, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    r = db.get(Report, report_id)
    if not r:
        raise HTTPException(404, "Report not found.")
    p = get_project_for(db, cu, r.project_id)
    path = report_path(r)
    if not path.exists():
        raise HTTPException(410, "Report file no longer available.")
    audit(db, cu, "report.download", "report", r.id, {}, request)
    db.commit()
    name = f"testpilot-{p.name.replace(' ', '_')[:40]}-{r.run_id or 'project'}-{r.template}.{EXT.get(r.format, r.format)}"
    return FileResponse(path, media_type=FORMATS[r.format], filename=name,
                        headers={"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:"})


# --- Dashboard ------------------------------------------------------------------
@router.get("/dashboard")
def dashboard(project_id: int | None = None, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    ids = accessible_project_ids(db, cu)
    if project_id is not None:
        get_project_for(db, cu, project_id)
        ids = [project_id]
    runs_q = select(Run).where(Run.project_id.in_(ids))
    run_ids = [r for r in db.scalars(select(Run.id).where(Run.project_id.in_(ids)))]
    sev = dict(db.execute(select(Finding.severity, func.count()).where(Finding.project_id.in_(ids)).group_by(Finding.severity)).all())
    status = dict(db.execute(select(Finding.status, func.count()).where(Finding.project_id.in_(ids)).group_by(Finding.status)).all())
    open_statuses = ["New", "Confirmed", "Assigned", "In progress", "Reopened"]
    open_sev = dict(db.execute(select(Finding.severity, func.count()).where(Finding.project_id.in_(ids), Finding.status.in_(open_statuses))
                               .group_by(Finding.severity)).all())
    cat = dict(db.execute(select(Finding.category, func.count()).where(Finding.project_id.in_(ids)).group_by(Finding.category)).all())
    exec_status = dict(db.execute(select(TestExecution.status, func.count()).where(TestExecution.run_id.in_(run_ids)).group_by(TestExecution.status)).all()) if run_ids else {}
    cases = dict(db.execute(select(TestCase.source, func.count()).where(TestCase.project_id.in_(ids), TestCase.archived.is_(False)).group_by(TestCase.source)).all())
    latest = db.scalars(runs_q.where(Run.status.in_(["completed", "partial"])).order_by(Run.id.desc()).limit(1)).first() or         db.scalars(runs_q.where(Run.status.in_(["cancelled", "failed", "interrupted"])).order_by(Run.id.desc()).limit(1)).first()
    coverage = None
    if latest:
        pages = db.execute(select(PageRecord.crawl_state, func.count()).where(PageRecord.run_id == latest.id).group_by(PageRecord.crawl_state)).all()
        pc = dict(pages)
        bv = db.execute(select(TestExecution.browser, TestExecution.viewport, func.count()).where(TestExecution.run_id == latest.id)
                        .group_by(TestExecution.browser, TestExecution.viewport)).all()
        ev_bv = db.execute(select(Evidence.browser, Evidence.viewport, func.count()).where(Evidence.run_id == latest.id, Evidence.kind == "screenshot",
                                                                                         Evidence.browser.is_not(None)).group_by(Evidence.browser, Evidence.viewport)).all()
        crawled = pc.get("crawled", 0)
        discovered = sum(pc.values())
        coverage = {"run_id": latest.id, "pages_crawled": crawled, "pages_discovered": discovered, "page_states": pc,
                    "capped": (latest.counts or {}).get("crawl_capped"), "cases_total": (latest.counts or {}).get("cases_total"),
                    "executions": [{"browser": b, "viewport": v, "count": n} for b, v, n in bv],
                    "audited": [{"browser": b, "viewport": v, "screenshots": n} for b, v, n in ev_bv]}
    recent = db.scalars(runs_q.order_by(Run.id.desc()).limit(10)).all()
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.id.in_(ids)))}
    trend_runs = db.scalars(runs_q.where(Run.status == "completed").order_by(Run.id.desc()).limit(12)).all()[::-1]
    trend = []
    for r in trend_runs:
        occ_sev = dict(db.execute(select(Finding.severity, func.count(func.distinct(Finding.id))).join(Occurrence, Occurrence.finding_id == Finding.id)
                                  .where(Occurrence.run_id == r.id).group_by(Finding.severity)).all())
        perf = db.scalars(select(PerformanceResult).where(PerformanceResult.run_id == r.id, PerformanceResult.source == "playwright-lab")).all()
        lcps = [x.metrics.get("lcp_ms") for x in perf if x.metrics.get("lcp_ms") is not None]
        fcps = [x.metrics.get("fcp_ms") for x in perf if x.metrics.get("fcp_ms") is not None]
        trend.append({"run_id": r.id, "date": iso(r.finished_at), "by_severity": occ_sev, "unique_defects": (r.counts or {}).get("unique_defects"),
                      "new_defects": (r.counts or {}).get("new_defects"), "passed": ((r.counts or {}).get("case_results") or {}).get("Passed"),
                      "failed": ((r.counts or {}).get("case_results") or {}).get("Failed"),
                      "median_lcp_ms": sorted(lcps)[len(lcps) // 2] if lcps else None,
                      "median_fcp_ms": sorted(fcps)[len(fcps) // 2] if fcps else None,
                      "visual_changed": (r.counts or {}).get("visual_changed", 0)})
    agents = dict(db.execute(select(AgentRun.status, func.count()).where(AgentRun.project_id.in_(ids)).group_by(AgentRun.status)).all())
    return {
        "projects": len(ids), "assessments": len(run_ids),
        "runs_by_status": dict(db.execute(select(Run.status, func.count()).where(Run.project_id.in_(ids)).group_by(Run.status)).all()),
        "pages_discovered_total": db.scalar(select(func.count()).select_from(PageRecord).where(PageRecord.run_id.in_(run_ids))) if run_ids else 0,
        "cases_by_source": cases, "executions_by_status": exec_status,
        "findings_total": sum(sev.values()), "findings_by_severity": sev, "open_findings_by_severity": open_sev,
        "findings_by_status": status, "findings_by_category": cat,
        "unique_open": sum(open_sev.values()), "resolved": status.get("Resolved", 0),
        "coverage": coverage, "agent_activity": agents, "trend": trend,
        "recent_runs": [{**ser_run(r, brief=True), "project_name": names.get(r.project_id)} for r in recent],
    }


# --- Settings ------------------------------------------------------------------
@router.get("/settings")
async def get_app_settings(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    s = get_settings()
    from app.agents.providers import discover_ollama
    from app.performance.metrics import chromium_path, lighthouse_command
    from app.accessibility.axe import axe_version
    oll = await discover_ollama()
    return {"environment": s.env, "registration_open": s.allow_registration, "worker_mode": s.worker_mode,
            "max_concurrent_runs": s.max_concurrent_runs, "scheduler_enabled": s.scheduler_enabled,
            "hard_limits": {"max_pages": s.hard_max_pages, "max_depth": s.hard_max_depth, "max_duration_s": s.hard_max_duration_s},
            "internal_allowlist": sorted(s.internal_allowlist_set), "storage_quota_mb": s.project_storage_quota_mb,
            "evidence_retention_days": s.evidence_retention_days, "database": "sqlite" if s.is_sqlite else "postgresql",
            "engines": {"axe_core": axe_version(), "lighthouse_available": bool(lighthouse_command() and chromium_path()),
                        "ollama": {"available": oll["available"], "models": [m["name"] for m in oll["models"]], "base_url": oll["base_url"]}},
            "severity_rules": load_rules(db, cu.org.id), "severity_rules_customized": load_rules(db, cu.org.id) is not DEFAULT_RULES,
            "note": "Network allowlist, limits and storage settings are environment variables (admin controlled)."}


@router.put("/settings/severity-rules")
def put_rules(body: dict, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("settings.manage"))):
    rules = body.get("rules")
    if body.get("reset"):
        row = db.scalar(select(AppSetting).where(AppSetting.org_id == cu.org.id, AppSetting.key == "severity_rules"))
        if row:
            db.delete(row)
        audit(db, cu, "settings.severity_rules_reset", "settings", None, {}, request)
        db.commit()
        return {"rules": DEFAULT_RULES}
    err = validate_rules(rules)
    if err:
        raise HTTPException(422, err)
    row = db.scalar(select(AppSetting).where(AppSetting.org_id == cu.org.id, AppSetting.key == "severity_rules"))
    if row:
        row.value = rules
    else:
        db.add(AppSetting(org_id=cu.org.id, key="severity_rules", value=rules))
    audit(db, cu, "settings.severity_rules", "settings", None, {"count": len(rules)}, request)
    db.commit()
    return {"rules": rules, "note": "New rules apply to newly classified findings; manual overrides are kept."}


@router.get("/system/browsers")
async def browser_support(cu: CurrentUser = Depends(get_current_user)):
    from app.testing.browser import BrowserManager
    out = {}
    async with BrowserManager() as bm:
        for e in ("chromium", "firefox", "webkit"):
            b = await bm.get(e)
            out[e] = {"available": b is not None, "version": b.version if b else None, "error": bm.unsupported.get(e)}
    return out


# --- CI/CD -----------------------------------------------------------------------
def _ci_project(db: Session, project_id: int, token: str | None) -> Project:
    p = db.get(Project, project_id)
    if not p or not p.ci_token_hash or not token or not hmac.compare_digest(p.ci_token_hash, hashlib.sha256(token.encode()).hexdigest()):
        raise HTTPException(401, "Invalid CI token.")
    return p


class CITriggerIn(BaseModel):
    config: AssessmentConfig | None = None


@router.post("/ci/projects/{project_id}/trigger", status_code=201)
def ci_trigger(project_id: int, body: CITriggerIn, request: Request, x_testpilot_token: str | None = Header(default=None),
               db: Session = Depends(get_db)):
    p = _ci_project(db, project_id, x_testpilot_token)
    cfg = body.config
    if cfg is None:
        last = db.scalar(select(Run).where(Run.project_id == p.id, Run.trigger != "ci").order_by(Run.id.desc()))
        if not last:
            raise HTTPException(422, "No previous run to reuse; provide a config.")
        cfg = AssessmentConfig.model_validate(last.config)
    if cfg.mode == "staging":
        raise HTTPException(422, "CI triggers cannot run staging mode (no credential handling in CI triggers).")
    try:
        run = create_run(db, p, cfg, user_id=None, trigger="ci")
    except ScopeRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    from app.security.auth import audit as _audit
    _audit(db, None, "ci.trigger", "run", run.id, {"project_id": p.id}, request, org_id=p.org_id)
    db.commit()
    return {"run_id": run.id, "status": run.status, "status_url": f"/api/v1/ci/runs/{run.id}"}


@router.get("/ci/runs/{run_id}")
def ci_status(run_id: int, x_testpilot_token: str | None = Header(default=None), db: Session = Depends(get_db)):
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    _ci_project(db, run.project_id, x_testpilot_token)
    c = run.counts or {}
    return {"run_id": run.id, "status": run.status, "stage": run.stage, "new_defects": c.get("new_defects"),
            "unique_defects": c.get("unique_defects"), "case_results": c.get("case_results"),
            "passed_gate": run.status == "completed" and not (c.get("case_results") or {}).get("Failed")}


@router.get("/ci/runs/{run_id}/junit")
def ci_junit(run_id: int, x_testpilot_token: str | None = Header(default=None), db: Session = Depends(get_db)):
    run = db.get(Run, run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    p = _ci_project(db, run.project_id, x_testpilot_token)
    from app.reporting.builder import collect, render_junit
    from fastapi.responses import Response
    return Response(render_junit(collect(db, p, run)), media_type="application/xml")
