"""Projects, authorized websites, members, assessments, runs and live events."""
from __future__ import annotations

import asyncio
import hashlib
import json
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.common import Page, iso, run_for, ser_evidence, ser_run
from app.database.session import SessionLocal, get_db
from app.models import (ROLES, AccessibilityResult, AgentRun, ElementRecord, Evidence, PageLink, PageRecord,
                        PerformanceResult, Project, ProjectMember, Run, RunEvent, TestPlan, User, VisualComparison, Website)
from app.schemas.assessment import VIEWPORT_PRESETS, AssessmentConfig, StagingAuth
from app.security.auth import CurrentUser, accessible_project_ids, audit, get_current_user, get_project_for, require_perm
from app.security.url_guard import check_destination, origin_of, validate_url_syntax
from app.services.runs import ScopeRejected, create_run

router = APIRouter(tags=["projects"])


class ProjectIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    description: str = Field(default="", max_length=2000)


class WebsiteIn(BaseModel):
    url: str = Field(max_length=2048)
    environment: str = Field(default="production", pattern="^(production|staging|sandbox|local)$")
    authorization_note: str = Field(min_length=3, max_length=2000,
                                    description="Who authorized testing and on what basis (required).")
    confirm_authorized: bool = False


class MemberIn(BaseModel):
    user_id: int
    role: str


def ser_project(db: Session, p: Project) -> dict:
    last = db.scalar(select(Run).where(Run.project_id == p.id).order_by(Run.id.desc()))
    from app.models import Finding
    open_f = db.scalar(select(func.count()).select_from(Finding).where(
        Finding.project_id == p.id, Finding.status.in_(["New", "Confirmed", "Assigned", "In progress", "Reopened"])))
    return {"id": p.id, "name": p.name, "description": p.description, "owner_id": p.owner_id, "archived": p.archived,
            "created_at": iso(p.created_at),
            "websites": [{"id": w.id, "origin": w.origin, "environment": w.environment, "authorized": w.authorized_at is not None,
                          "authorized_at": iso(w.authorized_at), "authorization_note": w.authorization_note} for w in p.websites],
            "last_run": ser_run(last, brief=True) if last else None, "open_findings": open_f,
            "runs": db.scalar(select(func.count()).select_from(Run).where(Run.project_id == p.id)),
            "ci_enabled": bool(p.ci_token_hash)}


@router.get("/projects")
def list_projects(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    ids = accessible_project_ids(db, cu)
    rows = db.scalars(select(Project).where(Project.id.in_(ids)).order_by(Project.name)).all()
    return {"items": [ser_project(db, p) for p in rows]}


@router.post("/projects", status_code=201)
def create_project(body: ProjectIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("project.create"))):
    if db.scalar(select(Project).where(Project.org_id == cu.org.id, Project.name == body.name)):
        raise HTTPException(409, "A project with this name already exists.")
    p = Project(org_id=cu.org.id, name=body.name, description=body.description, owner_id=cu.id)
    db.add(p)
    db.flush()
    db.add(ProjectMember(project_id=p.id, user_id=cu.id, role="QA Manager" if cu.role != "Administrator" else "Administrator"))
    audit(db, cu, "project.create", "project", p.id, {"name": p.name}, request)
    db.commit()
    return ser_project(db, p)


@router.get("/projects/{project_id}")
def get_project(project_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    return ser_project(db, get_project_for(db, cu, project_id))


@router.patch("/projects/{project_id}")
def patch_project(project_id: int, body: ProjectIn, request: Request, db: Session = Depends(get_db),
                  cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "project.manage")
    p.name, p.description = body.name, body.description
    audit(db, cu, "project.update", "project", p.id, body.model_dump(), request)
    db.commit()
    return ser_project(db, p)


@router.delete("/projects/{project_id}")
def archive_project(project_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Archives (soft-deletes) a project. Data and evidence are kept until purged by retention."""
    p = get_project_for(db, cu, project_id, "project.manage")
    p.archived = True
    audit(db, cu, "project.archive", "project", p.id, {}, request)
    db.commit()
    return {"ok": True, "archived": True}


@router.post("/projects/{project_id}/websites", status_code=201)
async def add_website(project_id: int, body: WebsiteIn, request: Request, db: Session = Depends(get_db),
                      cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "project.manage")
    ok, reason = validate_url_syntax(body.url)
    if not ok:
        raise HTTPException(422, reason)
    if not body.confirm_authorized:
        raise HTTPException(422, "You must confirm you are authorized to test this website.")
    origin = origin_of(body.url)
    g = await check_destination(origin + "/")
    if not g.allowed:
        raise HTTPException(422, f"Website rejected by network safety policy: {g.reason}")
    if db.scalar(select(Website).where(Website.project_id == p.id, Website.origin == origin)):
        raise HTTPException(409, "Website already added to this project.")
    w = Website(project_id=p.id, origin=origin, environment=body.environment, authorized_by_id=cu.id,
                authorized_at=datetime.now(timezone.utc), authorization_note=body.authorization_note)
    db.add(w)
    audit(db, cu, "website.authorize", "project", p.id, {"origin": origin, "environment": body.environment,
                                                          "note": body.authorization_note}, request)
    db.commit()
    return ser_project(db, p)


@router.delete("/projects/{project_id}/websites/{website_id}")
def remove_website(project_id: int, website_id: int, request: Request, db: Session = Depends(get_db),
                   cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "project.manage")
    w = db.get(Website, website_id)
    if not w or w.project_id != p.id:
        raise HTTPException(404, "Website not found.")
    db.delete(w)
    audit(db, cu, "website.remove", "project", p.id, {"origin": w.origin}, request)
    db.commit()
    return ser_project(db, p)


@router.get("/projects/{project_id}/members")
def list_members(project_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    rows = db.execute(select(ProjectMember, User).join(User, User.id == ProjectMember.user_id)
                      .where(ProjectMember.project_id == p.id)).all()
    return {"items": [{"user_id": u.id, "email": u.email, "name": u.name, "role": m.role} for m, u in rows]}


@router.put("/projects/{project_id}/members")
def upsert_member(project_id: int, body: MemberIn, request: Request, db: Session = Depends(get_db),
                  cu: CurrentUser = Depends(get_current_user)):
    from app.models import Membership
    p = get_project_for(db, cu, project_id, "project.manage")
    if body.role not in ROLES:
        raise HTTPException(422, f"Role must be one of {ROLES}")
    if not db.scalar(select(Membership).where(Membership.user_id == body.user_id, Membership.org_id == p.org_id)):
        raise HTTPException(404, "User is not in this organization.")
    m = db.scalar(select(ProjectMember).where(ProjectMember.project_id == p.id, ProjectMember.user_id == body.user_id))
    if m:
        m.role = body.role
    else:
        db.add(ProjectMember(project_id=p.id, user_id=body.user_id, role=body.role))
    audit(db, cu, "project.member_set", "project", p.id, body.model_dump(), request)
    db.commit()
    return list_members(project_id, db, cu)


@router.delete("/projects/{project_id}/members/{user_id}")
def remove_member(project_id: int, user_id: int, request: Request, db: Session = Depends(get_db),
                  cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "project.manage")
    m = db.scalar(select(ProjectMember).where(ProjectMember.project_id == p.id, ProjectMember.user_id == user_id))
    if m:
        db.delete(m)
        audit(db, cu, "project.member_remove", "project", p.id, {"user_id": user_id}, request)
        db.commit()
    return {"ok": True}


@router.post("/projects/{project_id}/ci-token")
def rotate_ci_token(project_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "project.manage")
    token = "tpci_" + secrets.token_urlsafe(32)
    p.ci_token_hash = hashlib.sha256(token.encode()).hexdigest()
    audit(db, cu, "project.ci_token_rotated", "project", p.id, {}, request)
    db.commit()
    return {"token": token, "note": "Shown once. Store it as a CI secret.",
            "usage": f"POST /api/v1/ci/projects/{p.id}/trigger with header X-TestPilot-Token"}


# --- Assessments & runs ------------------------------------------------------------------
class AssessmentIn(BaseModel):
    config: AssessmentConfig
    staging_auth: StagingAuth | None = None
    authorization_confirmed: bool = False


@router.get("/viewport-presets")
def viewport_presets():
    return {"items": [{"name": n, "width": w, "height": h, "is_mobile": m, "has_touch": m} for n, (w, h, m) in VIEWPORT_PRESETS.items()]}


@router.post("/projects/{project_id}/assessments", status_code=201)
async def create_assessment(project_id: int, body: AssessmentIn, request: Request, db: Session = Depends(get_db),
                            cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "run.create")
    if not body.authorization_confirmed:
        raise HTTPException(422, "Confirm that you are authorized to test the configured scope.")
    g = await check_destination(body.config.start_url)
    if not g.allowed:
        raise HTTPException(422, f"Start URL rejected by network safety policy: {g.reason}")
    if body.config.ai.provider_id is not None:
        from app.models import AIProvider
        prov = db.get(AIProvider, body.config.ai.provider_id)
        if not prov or prov.org_id != cu.org.id:
            raise HTTPException(422, "AI provider not found.")
    try:
        run = create_run(db, p, body.config, user_id=cu.id, staging_auth=body.staging_auth)
    except ScopeRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, cu, "run.create", "run", run.id, {"start_url": body.config.start_url, "mode": body.config.mode,
                                                 "staging_auth": body.staging_auth is not None}, request)
    db.commit()
    return ser_run(run)


@router.get("/projects/{project_id}/runs")
def list_runs(project_id: int, pg: Page = Depends(), status: str | None = None, db: Session = Depends(get_db),
              cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    q = select(Run).where(Run.project_id == p.id)
    if status:
        q = q.where(Run.status == status)
    res = pg.apply(db, q.order_by(Run.id.desc()))
    res["items"] = [ser_run(r, brief=True) for r in res["items"]]
    return res


@router.get("/runs")
def list_all_runs(pg: Page = Depends(), status: str | None = None, db: Session = Depends(get_db),
                  cu: CurrentUser = Depends(get_current_user)):
    q = select(Run).where(Run.project_id.in_(accessible_project_ids(db, cu)))
    if status:
        q = q.where(Run.status == status)
    res = pg.apply(db, q.order_by(Run.id.desc()))
    names = {p.id: p.name for p in db.scalars(select(Project).where(Project.id.in_({r.project_id for r in res["items"]})))}
    res["items"] = [{**ser_run(r, brief=True), "project_name": names.get(r.project_id)} for r in res["items"]]
    return res


@router.get("/runs/{run_id}")
def get_run(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, p = run_for(db, cu, run_id)
    return {**ser_run(run), "project_name": p.name}


RESUMABLE = ("partial", "paused", "interrupted")


class ResumeIn(BaseModel):
    max_duration_s: int | None = Field(default=None, ge=30, le=259_200)  # budget for the resumed attempt
    long_running: bool | None = None


@router.post("/runs/{run_id}/pause")
def pause_run(run_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Stop claiming new jobs; tests already running finish, then the run is checkpointed as 'paused'."""
    run, _ = run_for(db, cu, run_id, "run.cancel")
    if run.status != "running":
        raise HTTPException(409, f"Only a running scan can be paused (this one is {run.status}).")
    run.pause_requested = True
    audit(db, cu, "run.pause", "run", run.id, {}, request)
    db.commit()
    from app.services.events import record_event
    record_event(run.id, "log", f"Pause requested by {cu.user.name}: no new tests start; running tests finish first", {"pause": True}, level="warning")
    return ser_run(run)


@router.post("/runs/{run_id}/resume")
def resume_run(run_id: int, request: Request, body: ResumeIn | None = None, db: Session = Depends(get_db),
               cu: CurrentUser = Depends(get_current_user)):
    """Continue a partial/paused/interrupted run from its checkpoint (finished work is never redone)."""
    run, _ = run_for(db, cu, run_id, "run.create")
    if run.status not in RESUMABLE:
        raise HTTPException(409, f"A {run.status} scan cannot be resumed.")
    if not (run.counts or {}).get("checkpoint"):
        raise HTTPException(409, "This scan has no checkpoint (recorded before resumable scans existed). Use Rerun instead.")
    if body and (body.max_duration_s or body.long_running is not None):
        upd = {**(run.config or {})}
        if body.max_duration_s:
            upd["max_duration_s"] = body.max_duration_s
        if body.long_running is not None:
            upd["long_running"] = body.long_running
        try:
            run.config = AssessmentConfig.model_validate(upd).model_dump()
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(422, str(exc)[:300]) from exc
    run.status, run.stage, run.finished_at, run.error = "queued", "queued", None, None
    run.cancel_requested = run.pause_requested = False
    run.attempt = (run.attempt or 1) + 1
    audit(db, cu, "run.resume", "run", run.id, {"attempt": run.attempt, "max_duration_s": (run.config or {}).get("max_duration_s")}, request)
    db.commit()
    from app.services.events import record_event
    record_event(run.id, "log", f"Resume requested by {cu.user.name} (attempt {run.attempt})", {"resume": True})
    return ser_run(run)


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id, "run.cancel")
    if run.status not in ("queued", "running", *RESUMABLE):
        raise HTTPException(409, f"Run is already {run.status}.")
    run.cancel_requested = True
    if run.status != "running":
        if run.status in RESUMABLE:
            from app.services.jobs import cancel_pending
            db.commit()
            cancel_pending(run.id)
        run.status, run.stage, run.finished_at = "cancelled", "cancelled", datetime.now(timezone.utc)
    audit(db, cu, "run.cancel", "run", run.id, {}, request)
    db.commit()
    from app.services.events import record_event
    record_event(run.id, "log", f"Cancellation requested by {cu.user.name}", {"cancel": True}, level="warning")
    return ser_run(run)


@router.post("/runs/{run_id}/rerun", status_code=201)
def rerun(run_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    old, p = run_for(db, cu, run_id, "run.create")
    if old.secret_blob:
        raise HTTPException(409, "Runs with staging credentials must be re-created with credentials re-entered.")
    try:
        run = create_run(db, p, AssessmentConfig.model_validate(old.config), user_id=cu.id, trigger="rerun")
    except ScopeRejected as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, cu, "run.rerun", "run", run.id, {"from": run_id}, request)
    db.commit()
    return ser_run(run)


@router.get("/runs/{run_id}/events")
async def run_events(run_id: int, request: Request, after: int = 0, stream: bool = Query(False),
                     db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Run events. `stream=true` returns Server-Sent Events; otherwise JSON events after `after`.
    A reconnecting EventSource sends Last-Event-ID; the stream resumes after it so events are not replayed."""
    run_for(db, cu, run_id)
    try:
        after = max(after, int(request.headers.get("last-event-id") or 0))
    except ValueError:
        pass

    def fetch(since: int, limit: int = 500):
        with SessionLocal() as s:
            rows = s.scalars(select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > since)
                             .order_by(RunEvent.seq).limit(limit)).all()
            run = s.get(Run, run_id)
            return [{"seq": e.seq, "type": e.type, "level": e.level, "message": e.message, "data": e.data,
                     "created_at": iso(e.created_at)} for e in rows], (run.status if run else "unknown"), (run.counts if run else {}), (run.stage if run else "")

    if not stream:
        events, status, counts, stage = await asyncio.to_thread(fetch, after)
        return {"events": events, "status": status, "counts": counts, "stage": stage}

    async def gen():
        last = after
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            events, status, counts, stage = await asyncio.to_thread(fetch, last)
            for e in events:
                last = e["seq"]
                yield f"id: {e['seq']}\nevent: run_event\ndata: {json.dumps(e)}\n\n"
            yield f"event: status\ndata: {json.dumps({'status': status, 'counts': counts, 'stage': stage})}\n\n"
            if status not in ("queued", "running") and not events:
                yield "event: end\ndata: {}\n\n"
                break
            idle = idle + 1 if not events else 0
            await asyncio.sleep(1.0 if idle < 30 else 3.0)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/runs/{run_id}/pages")
def run_pages(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    pages = db.scalars(select(PageRecord).where(PageRecord.run_id == run.id).order_by(PageRecord.depth, PageRecord.id)).all()
    ids = {p.id: p.normalized_url for p in pages}
    links = db.scalars(select(PageLink).where(PageLink.run_id == run.id)).all()
    by_norm = {p.normalized_url: p.id for p in pages}
    from app.crawler.normalize import normalize_url
    edges, external = [], 0
    seen = set()
    for l in links:
        if not l.in_scope:
            external += 1
            continue
        try:
            tgt = by_norm.get(normalize_url(l.to_url))
        except ValueError:
            tgt = None
        if tgt and (l.from_page_id, tgt) not in seen:
            seen.add((l.from_page_id, tgt))
            edges.append({"from": l.from_page_id, "to": tgt})
    states: dict[str, int] = {}
    for p in pages:
        states[p.crawl_state] = states.get(p.crawl_state, 0) + 1
    totals: dict[str, int] = {}
    for p in pages:
        for k, v in (p.inventory_counts or {}).items():
            totals[k] = totals.get(k, 0) + int(v or 0)
    return {"pages": [{"id": p.id, "url": p.url, "normalized_url": p.normalized_url, "final_url": p.final_url,
                       "status": p.status_code, "title": p.title, "depth": p.depth, "parent_url": p.parent_url,
                       "via": p.discovered_via, "state": p.crawl_state, "reason": p.skip_reason,
                       "redirect_chain": p.redirect_chain, "meta": p.meta, "counts": p.inventory_counts, "load_ms": p.load_ms}
                      for p in pages],
            "edges": edges, "external_links": external, "states": states, "inventory_totals": totals,
            "capped": (run.counts or {}).get("crawl_capped"), "cap_reasons": (run.counts or {}).get("cap_reasons", [])}


class PreflightIn(BaseModel):
    config: AssessmentConfig


@router.post("/projects/{project_id}/preflight")
async def preflight(project_id: int, body: PreflightIn, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Checks and upper-bound estimates before launch. Counts are ceilings from the configuration, not predictions."""
    from app.models import AIProvider, TestExecution
    from app.services import hardware
    from app.services.runs import admin_caps, authorized_origins, clamped_fields
    p = get_project_for(db, cu, project_id, "run.create")
    cfg = body.config
    checks: list[dict] = []
    add = lambda ok, label, detail="": checks.append({"ok": ok, "label": label, "detail": detail})  # noqa: E731
    auth = authorized_origins(db, p.id)
    out_of_scope = [o for o in cfg.allowed_origins if o not in auth]
    add(not out_of_scope, "Authorized scope", "All origins are authorized websites of this project." if not out_of_scope
        else f"Not authorized: {', '.join(out_of_scope)}")
    g = await check_destination(cfg.start_url)
    add(g.allowed, "Network safety", "Start URL passes the network safety policy." if g.allowed else g.reason)
    clamps = clamped_fields(cfg)
    if clamps:
        add(False, "Administrator limits", "; ".join(f"{k} {a} -> {b}" for k, (a, b) in clamps.items()))
    functional = "functional" in cfg.categories
    audits = bool(set(cfg.categories) & {"responsive", "visual", "accessibility", "performance"})
    matrix = len(cfg.browsers) * (len(cfg.viewports) if cfg.functional_all_viewports else 1)
    cases_max = min(cfg.max_cases, admin_caps()["max_cases"]) if functional else 0
    exec_max = min(cfg.max_executions, cases_max * matrix) if functional else 0
    audits_max = min(cfg.max_pages, admin_caps()["max_pages"]) * len(cfg.browsers) * len(cfg.viewports) if audits else 0
    # runtime: only from this project's measured history; otherwise say it is unknown
    avg_ms = db.scalar(select(func.avg(TestExecution.duration_ms)).join(Run, Run.id == TestExecution.run_id)
                       .where(Run.project_id == p.id, TestExecution.duration_ms > 0))
    n_hist = db.scalar(select(func.count()).select_from(TestExecution).join(Run, Run.id == TestExecution.run_id)
                       .where(Run.project_id == p.id, TestExecution.duration_ms > 0)) or 0
    runtime = None
    if avg_ms and n_hist >= 10 and exec_max:
        secs = exec_max * (avg_ms / 1000) / max(1, cfg.browser_workers - (1 if audits and cfg.browser_workers > 1 else 0))
        runtime = {"execution_upper_s": round(secs), "basis": f"{n_hist} earlier test executions on this project averaged "
                   f"{avg_ms / 1000:.1f} s; real time depends on the site, discovery and audits"}
    gpu = await asyncio.to_thread(hardware.gpu_info)
    snap = await asyncio.to_thread(hardware._cpu_ram)
    wants_ai = "ai_analysis" in cfg.categories or cfg.ai.vision
    ai: dict = {"requested": wants_ai}
    if wants_ai:
        prov = db.get(AIProvider, cfg.ai.provider_id) if cfg.ai.provider_id else None
        if not prov or prov.org_id != cu.org.id or not prov.enabled:
            add(False, "AI provider", "No enabled AI provider selected; AI steps will use labelled rule-based fallbacks.")
        elif prov.kind == "ollama":
            ol = await hardware.ollama_info(prov.base_url)
            have = {m["name"] for m in ol.get("installed", [])}
            ok = ol.get("available") and prov.model in have
            add(bool(ok), "Local AI model", f"{prov.model} installed in Ollama" if ok else
                (f"Ollama unavailable: {ol.get('reason')}" if not ol.get("available") else f"Model {prov.model} is not installed"))
            ai.update({"provider": prov.name, "model": prov.model, "processing": cfg.ai.processing,
                       "recommendation": hardware.recommend_model(ol.get("installed", []), gpu) if ol.get("available") else None})
        else:
            add(True, "AI provider", f"{prov.kind} ({prov.model}). Evidence is sent to this external provider; cost limits apply.")
    free = (snap.get("disk") or {}).get("free_mb")
    if free is not None:
        add(free > 2048, "Disk space", f"{free} MB free for evidence")
    env = next((w.environment for w in p.websites if cfg.start_url.startswith(w.origin)), None)
    warnings = []
    if env == "production" and exec_max > 500:
        warnings.append("High-volume scan against a production website. Prefer a staging or local copy for large test counts.")
    if cfg.max_duration_s > 3600:
        warnings.append("Long-running scan: it continues in the background worker without this browser tab and can be paused or resumed.")
    return {"checks": checks, "ok": all(c["ok"] for c in checks if c["label"] in ("Authorized scope", "Network safety")),
            "estimate": {"unique_cases_max": cases_max, "matrix_per_case": matrix, "executions_max": exec_max,
                         "audits_max": audits_max, "pages_max": cfg.max_pages, "runtime": runtime,
                         "note": "Ceilings from your settings. Actual counts depend on what discovery finds; cases are never padded."},
            "budgets": {"overall_s": cfg.max_duration_s, "crawl_s": cfg.crawl_budget_s, "execution_s": cfg.execution_budget_s,
                        "audit_s": cfg.audit_budget_s, "per_test_s": cfg.test_timeout_s, "browser_workers": cfg.browser_workers},
            "hardware": {"gpu": gpu, **snap}, "ai": ai, "warnings": warnings, "admin_caps": admin_caps()}


@router.get("/system/hardware")
async def system_hardware(cu: CurrentUser = Depends(get_current_user)):
    from app.services import hardware
    snap = await hardware.snapshot()
    rec = hardware.recommend_model(snap["ollama"].get("installed", []), snap["gpu"]) if snap["ollama"].get("available") else None
    return {**snap, "recommendation": rec, "history": list(hardware.HISTORY),
            "notes": {"gpu_utilization": "System-wide GPU utilization from nvidia-smi; not attributable to TestPilot alone.",
                      "ai_mode": "From Ollama /api/ps: share of the loaded model held in GPU memory."}}


@router.get("/runs/{run_id}/jobs")
def run_jobs(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    from app.services import jobs as J
    run_for(db, cu, run_id)
    return {"counts": J.counts(run_id)}


@router.get("/runs/{run_id}/insights")
def run_insights(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Aggregates for the Results view, computed from persisted records only."""
    from app.models import Finding, Occurrence, TestExecution
    from app.crawler.crawler import path_key
    run, _ = run_for(db, cu, run_id)
    occ = db.execute(select(Occurrence.finding_id, Occurrence.page_url, Occurrence.browser, Occurrence.viewport,
                            Occurrence.evidence_ids).where(Occurrence.run_id == run.id)).all()
    fids = {o.finding_id for o in occ}
    findings = {f.id: f for f in db.scalars(select(Finding).where(Finding.id.in_(fids)))} if fids else {}
    matrix: dict[tuple[str, str], set] = {}
    gallery: dict[int, dict] = {}
    by_sev: dict[str, dict[str, int]] = {}
    for o in occ:
        f = findings.get(o.finding_id)
        if not f:
            continue
        try:
            page = path_key(o.page_url) if o.page_url else "(site-wide)"
        except Exception:  # noqa: BLE001
            page = o.page_url or "(site-wide)"
        matrix.setdefault((page, f.category), set()).add(f.id)
        if o.evidence_ids and f.id not in gallery:
            gallery[f.id] = {"finding_id": f.id, "key": f.key, "title": f.title, "severity": f.severity, "category": f.category,
                             "source": f.source, "page": page, "browser": o.browser, "viewport": o.viewport,
                             "evidence_id": o.evidence_ids[0]}
    for f in findings.values():
        by_sev.setdefault(f.source or "deterministic", {})
        by_sev[f.source or "deterministic"][f.severity] = by_sev[f.source or "deterministic"].get(f.severity, 0) + 1
    sev_rank = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Informational": 4}
    gal = sorted(gallery.values(), key=lambda g: (sev_rank.get(g["severity"], 9), g["finding_id"]))[:24]
    # device coverage: audits (screenshots) and functional executions per browser x viewport
    shots = db.execute(select(Evidence.browser, Evidence.viewport, func.count()).where(
        Evidence.run_id == run.id, Evidence.kind == "screenshot").group_by(Evidence.browser, Evidence.viewport)).all()
    execs = db.execute(select(TestExecution.browser, TestExecution.viewport, TestExecution.status, func.count()).where(
        TestExecution.run_id == run.id).group_by(TestExecution.browser, TestExecution.viewport, TestExecution.status)).all()
    kinds = db.execute(select(TestExecution.failure_kind, func.count()).where(
        TestExecution.run_id == run.id, TestExecution.status == "Failed").group_by(TestExecution.failure_kind)).all()
    devices: dict[str, dict] = {}
    for b, v, n in shots:
        if b or v:
            devices.setdefault(f"{b} {v}".strip(), {"browser": b, "viewport": v, "screenshots": 0, "executions": {}})["screenshots"] += n
    for b, v, st, n in execs:
        d = devices.setdefault(f"{b} {v}".strip(), {"browser": b, "viewport": v, "screenshots": 0, "executions": {}})
        d["executions"][st] = d["executions"].get(st, 0) + n
    # milestones: first event of each stage plus the final event (genuine timestamps)
    ms_rows = db.execute(select(RunEvent.seq, RunEvent.type, RunEvent.message, RunEvent.data, RunEvent.created_at).where(
        RunEvent.run_id == run.id, RunEvent.type.in_(["stage", "done", "error"])).order_by(RunEvent.seq)).all()
    milestones, seen = [], set()
    for seq, typ, msg, data, at in ms_rows:
        key = (data or {}).get("stage") if typ == "stage" else typ
        if key in seen:
            continue
        seen.add(key)
        milestones.append({"seq": seq, "type": typ, "stage": key, "message": msg, "at": iso(at)})
    return {"matrix": [{"page": p, "category": c, "count": len(ids)} for (p, c), ids in sorted(matrix.items())],
            "gallery": gal, "by_source_severity": by_sev, "devices": list(devices.values()),
            "failure_kinds": {(k or "unclassified"): n for k, n in kinds}, "milestones": milestones,
            "findings_total": len(findings)}


@router.get("/pages/{page_id}/elements")
def page_elements(page_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = db.get(PageRecord, page_id)
    if not p:
        raise HTTPException(404, "Page not found.")
    run_for(db, cu, p.run_id)
    els = db.scalars(select(ElementRecord).where(ElementRecord.page_id == p.id)).all()
    return {"items": [{"id": e.id, "kind": e.kind, "selector": e.selector, "text": e.text, "attrs": e.attrs} for e in els]}


@router.get("/runs/{run_id}/plan")
def run_plan(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    tp = db.scalar(select(TestPlan).where(TestPlan.run_id == run.id).order_by(TestPlan.id.desc()))
    if not tp:
        return {"plan": None}
    return {"plan": {"id": tp.id, "title": tp.title, "source": tp.source, "content": tp.content, "created_at": iso(tp.created_at)}}


@router.get("/runs/{run_id}/evidence")
def run_evidence(run_id: int, kind: str | None = None, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    q = select(Evidence).where(Evidence.run_id == run.id)
    if kind:
        q = q.where(Evidence.kind == kind)
    return {"items": [ser_evidence(e) for e in db.scalars(q.order_by(Evidence.created_at)).all()]}


@router.get("/runs/{run_id}/accessibility")
def run_a11y(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    from app.accessibility.axe import MANUAL_CHECKS
    rows = db.scalars(select(AccessibilityResult).where(AccessibilityResult.run_id == run.id)).all()
    return {"items": [{"id": r.id, "page_url": r.page_url, "browser": r.browser, "viewport": r.viewport, "engine": r.engine,
                       "violations": r.violations, "passes": r.passes, "incomplete": r.incomplete, "inapplicable": r.inapplicable,
                       "by_impact": r.by_impact, "rules": r.rules} for r in rows],
            "manual_checks": MANUAL_CHECKS,
            "disclaimer": "Automated checks (axe-core) cover only part of WCAG 2.2. Results do not certify compliance."}


@router.get("/runs/{run_id}/performance")
def run_perf(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    rows = db.scalars(select(PerformanceResult).where(PerformanceResult.run_id == run.id)).all()
    return {"items": [{"id": r.id, "page_url": r.page_url, "browser": r.browser, "viewport": r.viewport, "source": r.source,
                       "profile": r.profile, "metrics": r.metrics, "unavailable": r.unavailable} for r in rows],
            "disclaimer": "Lab measurements from a controlled browser, not real-user (field) data. Unavailable metrics are shown as null."}


@router.get("/runs/{run_id}/visual")
def run_visual(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    from app.models import VisualBaseline
    comps = db.scalars(select(VisualComparison).where(VisualComparison.run_id == run.id)).all()
    bl = {b.id: b for b in db.scalars(select(VisualBaseline).where(VisualBaseline.id.in_({c.baseline_id for c in comps})))}
    return {"items": [{"id": c.id, "page_url": c.page_url, "browser": c.browser, "viewport": c.viewport, "result": c.result,
                       "pixel_diff_ratio": c.pixel_diff_ratio, "ssim": c.ssim, "threshold": c.threshold,
                       "size_changed": c.size_changed, "current_evidence_id": c.current_evidence_id,
                       "diff_evidence_id": c.diff_evidence_id,
                       "baseline_evidence_id": bl[c.baseline_id].evidence_id if c.baseline_id in bl else None,
                       "baseline_id": c.baseline_id} for c in comps]}


@router.get("/runs/{run_id}/agents")
def run_agents(run_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    run, _ = run_for(db, cu, run_id)
    rows = db.scalars(select(AgentRun).where(AgentRun.run_id == run.id).order_by(AgentRun.id)).all()
    from app.api.v1.ai import ser_agent_run
    return {"items": [ser_agent_run(a) for a in rows]}


@router.get("/runs/{run_id}/regression")
def run_regression(run_id: int, base_run_id: int | None = None, db: Session = Depends(get_db),
                   cu: CurrentUser = Depends(get_current_user)):
    run, p = run_for(db, cu, run_id)
    from app.services.regression import compare_runs
    if base_run_id is None:
        prev = db.scalar(select(Run).where(Run.project_id == p.id, Run.id < run.id, Run.status == "completed").order_by(Run.id.desc()))
        if not prev:
            return {"comparison": None, "reason": "No earlier completed run in this project."}
        base_run_id = prev.id
    base, bp = run_for(db, cu, base_run_id)
    if bp.id != p.id:
        raise HTTPException(422, "Runs belong to different projects.")
    return {"comparison": compare_runs(base_run_id, run.id)}
