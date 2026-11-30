"""Defect management: list/filter/sort/search, details, lifecycle updates with history, bulk changes,
comments, evidence access and explicit sends to issue trackers."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session

from app.api.common import Page, evidence_for, finding_for, iso, ser_evidence, ser_finding
from app.core.crypto import decrypt_secret
from app.database.session import get_db
from app.integrations.adapters import KINDS, make_adapter
from app.models import (Comment, Evidence, Finding, FindingHistory, IntegrationConfig, IntegrationDelivery, Membership,
                        Occurrence, User)
from app.security.auth import CurrentUser, accessible_project_ids, audit, get_current_user, get_project_for
from app.services.evidence import delete_evidence, evidence_path, purge_older_than
from app.services.findings import STATUSES
from app.services.severity import SEVERITIES

router = APIRouter(tags=["findings"])
SEV_RANK = case({"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Informational": 4}, value=Finding.severity, else_=5)
SORTS = {"severity": SEV_RANK, "-severity": SEV_RANK.desc(), "detected": Finding.detected_at, "-detected": Finding.detected_at.desc(),
         "occurrences": Finding.occurrence_count, "-occurrences": Finding.occurrence_count.desc(), "key": Finding.id,
         "-updated": Finding.updated_at.desc()}


def _filtered(q, *, severity, status, category, source, search, run_id, assignee_id, db):
    if severity:
        q = q.where(Finding.severity.in_(severity.split(",")))
    if status:
        q = q.where(Finding.status.in_(status.split(",")))
    if category:
        q = q.where(Finding.category.in_(category.split(",")))
    if source:
        q = q.where(Finding.source == source)
    if assignee_id:
        q = q.where(Finding.assignee_id == assignee_id)
    if search:
        like = f"%{search}%"
        q = q.where(or_(Finding.title.ilike(like), Finding.description.ilike(like), Finding.key.ilike(like), Finding.identity.ilike(like)))
    if run_id:
        q = q.where(Finding.id.in_(select(Occurrence.finding_id).where(Occurrence.run_id == run_id)))
    return q


@router.get("/projects/{project_id}/findings")
def list_findings(project_id: int, pg: Page = Depends(), severity: str | None = None, status: str | None = None,
                  category: str | None = None, source: str | None = None, q: str | None = None, run_id: int | None = None,
                  assignee_id: int | None = None, sort: str = "severity", db: Session = Depends(get_db),
                  cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id)
    qry = _filtered(select(Finding).where(Finding.project_id == p.id), severity=severity, status=status, category=category,
                    source=source, search=q, run_id=run_id, assignee_id=assignee_id, db=db)
    res = pg.apply(db, qry.order_by(SORTS.get(sort, SEV_RANK), Finding.id))
    res["items"] = [ser_finding(f) for f in res["items"]]
    return res


@router.get("/findings")
def list_all_findings(pg: Page = Depends(), severity: str | None = None, status: str | None = None, category: str | None = None,
                      source: str | None = None, q: str | None = None, sort: str = "severity", db: Session = Depends(get_db),
                      cu: CurrentUser = Depends(get_current_user)):
    qry = _filtered(select(Finding).where(Finding.project_id.in_(accessible_project_ids(db, cu))), severity=severity, status=status,
                    category=category, source=source, search=q, run_id=None, assignee_id=None, db=db)
    res = pg.apply(db, qry.order_by(SORTS.get(sort, SEV_RANK), Finding.id))
    res["items"] = [ser_finding(f) for f in res["items"]]
    return res


@router.get("/findings/meta")
def findings_meta():
    return {"severities": SEVERITIES, "statuses": STATUSES}


@router.get("/findings/{finding_id}")
def get_finding(finding_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    f, _ = finding_for(db, cu, finding_id)
    occ = db.scalars(select(Occurrence).where(Occurrence.finding_id == f.id).order_by(Occurrence.id.desc()).limit(300)).all()
    ev_ids = [e for o in occ for e in (o.evidence_ids or [])]
    evs = {e.id: ser_evidence(e) for e in db.scalars(select(Evidence).where(Evidence.id.in_(set(ev_ids[:200]))))}
    users = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(
        {c.user_id for c in db.scalars(select(Comment).where(Comment.finding_id == f.id))} |
        {h.user_id for h in db.scalars(select(FindingHistory).where(FindingHistory.finding_id == f.id))} | {f.assignee_id or 0})))}
    return {**ser_finding(f, brief=False), "assignee_name": users.get(f.assignee_id),
            "affected_pages": sorted({o.page_url for o in occ})[:100], "affected_browsers": sorted({o.browser for o in occ if o.browser}),
            "affected_viewports": sorted({o.viewport for o in occ if o.viewport}),
            "occurrences": [{"id": o.id, "run_id": o.run_id, "page_url": o.page_url, "browser": o.browser, "viewport": o.viewport,
                             "element": o.element, "detail": o.detail, "evidence_ids": o.evidence_ids, "created_at": iso(o.created_at)} for o in occ],
            "evidence": [evs[e] for e in dict.fromkeys(ev_ids) if e in evs][:40],
            "comments": [{"id": c.id, "user": users.get(c.user_id), "body": c.body, "created_at": iso(c.created_at)}
                         for c in db.scalars(select(Comment).where(Comment.finding_id == f.id).order_by(Comment.id))],
            "history": [{"field": h.field, "old": h.old_value, "new": h.new_value, "note": h.note, "user": users.get(h.user_id),
                         "created_at": iso(h.created_at)} for h in db.scalars(select(FindingHistory).where(FindingHistory.finding_id == f.id).order_by(FindingHistory.id))],
            "deliveries": [{"id": d.id, "action": d.action, "status": d.status, "external_ref": d.external_ref, "created_at": iso(d.created_at)}
                           for d in db.scalars(select(IntegrationDelivery).where(IntegrationDelivery.finding_id == f.id))]}


class FindingPatch(BaseModel):
    status: str | None = None
    severity: str | None = None
    assignee_id: int | None = Field(default=None)
    clear_assignee: bool = False
    title: str | None = Field(default=None, max_length=500)
    recommendation: str | None = Field(default=None, max_length=4000)
    note: str = Field(default="", max_length=1000)


DEV_STATUSES = {"In progress", "Resolved", "Confirmed"}


def _apply_patch(db: Session, cu: CurrentUser, f: Finding, body: FindingPatch, role_can_edit: bool) -> list[str]:
    changed = []

    def track(field, old, new):
        if old != new:
            db.add(FindingHistory(finding_id=f.id, user_id=cu.id, field=field, old_value=str(old) if old is not None else None,
                                  new_value=str(new) if new is not None else None, note=body.note))
            changed.append(field)

    if body.status is not None:
        if body.status not in STATUSES:
            raise HTTPException(422, f"status must be one of {STATUSES}")
        if not role_can_edit and body.status not in DEV_STATUSES:
            raise HTTPException(403, "Your role can only move defects to Confirmed, In progress or Resolved.")
        track("status", f.status, body.status)
        f.status = body.status
        f.resolved_at = datetime.now(timezone.utc) if body.status == "Resolved" else (None if body.status in ("Reopened", "New") else f.resolved_at)
    if body.severity is not None:
        if not role_can_edit:
            raise HTTPException(403, "Your role cannot change severity.")
        if body.severity not in SEVERITIES:
            raise HTTPException(422, f"severity must be one of {SEVERITIES}")
        track("severity", f.severity, body.severity)
        if f.severity != body.severity:
            f.severity_rule = f"Manually set to {body.severity} by {cu.user.name}" + (f": {body.note}" if body.note else "")
            f.severity_overridden = True
        f.severity = body.severity
    if body.clear_assignee or body.assignee_id is not None:
        new = None if body.clear_assignee else body.assignee_id
        if new is not None and not db.scalar(select(Membership).where(Membership.user_id == new, Membership.org_id == cu.org.id)):
            raise HTTPException(422, "Assignee must be a member of your organization.")
        track("assignee", f.assignee_id, new)
        f.assignee_id = new
        if new and f.status == "New":
            track("status", f.status, "Assigned")
            f.status = "Assigned"
    if body.title is not None and role_can_edit:
        track("title", f.title, body.title)
        f.title = body.title
    if body.recommendation is not None and role_can_edit:
        track("recommendation", f.recommendation[:200], body.recommendation[:200])
        f.recommendation = body.recommendation
        f.possible_cause_source = f.possible_cause_source or "manual"
    return changed


@router.patch("/findings/{finding_id}")
def patch_finding(finding_id: int, body: FindingPatch, request: Request, db: Session = Depends(get_db),
                  cu: CurrentUser = Depends(get_current_user)):
    f, p = finding_for(db, cu, finding_id, "finding.triage")
    from app.security.auth import project_role, role_has
    can_edit = role_has(project_role(db, cu, p) or "Viewer", "finding.edit")
    changed = _apply_patch(db, cu, f, body, can_edit)
    audit(db, cu, "finding.update", "finding", f.id, {"fields": changed, **body.model_dump(exclude_none=True)}, request)
    db.commit()
    return ser_finding(f, brief=False)


class BulkIn(BaseModel):
    finding_ids: list[int] = Field(min_length=1, max_length=500)
    patch: FindingPatch


@router.post("/findings/bulk")
def bulk_update(body: BulkIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    from app.security.auth import project_role, role_has
    updated = 0
    for fid in body.finding_ids:
        f, p = finding_for(db, cu, fid, "finding.triage")
        _apply_patch(db, cu, f, body.patch, role_has(project_role(db, cu, p) or "Viewer", "finding.edit"))
        updated += 1
    audit(db, cu, "finding.bulk_update", "finding", None, {"ids": body.finding_ids[:50], **body.patch.model_dump(exclude_none=True)}, request)
    db.commit()
    return {"updated": updated}


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


@router.post("/findings/{finding_id}/comments", status_code=201)
def add_comment(finding_id: int, body: CommentIn, request: Request, db: Session = Depends(get_db),
                cu: CurrentUser = Depends(get_current_user)):
    f, _ = finding_for(db, cu, finding_id, "finding.comment")
    c = Comment(finding_id=f.id, user_id=cu.id, body=body.body)
    db.add(c)
    audit(db, cu, "finding.comment", "finding", f.id, {}, request)
    db.commit()
    return {"id": c.id, "user": cu.user.name, "body": c.body, "created_at": iso(c.created_at)}


class SendIn(BaseModel):
    integration_id: int
    confirm_external_write: bool = False


@router.post("/findings/{finding_id}/send")
async def send_to_integration(finding_id: int, body: SendIn, request: Request, db: Session = Depends(get_db),
                              cu: CurrentUser = Depends(get_current_user)):
    f, p = finding_for(db, cu, finding_id, "integration.send")
    if not body.confirm_external_write:
        raise HTTPException(422, "Sending creates an item in an external system. Confirm the external write explicitly.")
    integ = db.get(IntegrationConfig, body.integration_id)
    if not integ or integ.org_id != cu.org.id or (integ.project_id and integ.project_id != p.id):
        raise HTTPException(404, "Integration not found.")
    if not integ.enabled:
        raise HTTPException(409, "Integration is disabled.")
    detail = get_finding(finding_id, db, cu)
    adapter = make_adapter(integ.kind, integ.config, decrypt_secret(integ.secret_encrypted))
    try:
        if KINDS[integ.kind]["issues"] or integ.kind == "webhook":
            out = await adapter.create_issue(detail)
        else:
            out = await adapter.notify(f"[{f.severity}] {f.key} {f.title}", detail["description"][:1500], {"finding_id": f.id})
    except Exception as exc:  # noqa: BLE001
        from app.integrations.adapters import Outcome
        out = Outcome(False, f"{exc.__class__.__name__}: {str(exc)[:300]}")
    db.add(IntegrationDelivery(integration_id=integ.id, finding_id=f.id, action="create_issue", status="sent" if out.ok else "failed",
                               approved_by_id=cu.id, external_ref=out.external_ref, response=out.detail[:1000]))
    audit(db, cu, "finding.send", "finding", f.id, {"integration": integ.name, "ok": out.ok}, request)
    db.commit()
    if not out.ok:
        raise HTTPException(502, f"{integ.name}: {out.detail}")
    return {"ok": True, "detail": out.detail, "external_ref": out.external_ref}


# --- Evidence ------------------------------------------------------------------------
@router.get("/evidence/{evidence_id}")
def get_evidence(evidence_id: str, download: bool = False, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    ev = evidence_for(db, cu, evidence_id)
    path = evidence_path(ev)
    if not path.exists():
        raise HTTPException(410, "Evidence file is no longer available (retention or deletion).")
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff",
               "Content-Security-Policy": "default-src 'none'; img-src 'self'; media-src 'self'; sandbox"}
    return FileResponse(path, media_type=ev.mime, headers=headers,
                        filename=f"{ev.kind}-{ev.id}{path.suffix}" if download else None,
                        content_disposition_type="attachment" if download or ev.mime in ("application/zip",) else "inline")


@router.get("/evidence/{evidence_id}/meta")
def get_evidence_meta(evidence_id: str, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    return ser_evidence(evidence_for(db, cu, evidence_id))


@router.delete("/evidence/{evidence_id}")
def delete_ev(evidence_id: str, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    ev = evidence_for(db, cu, evidence_id, "evidence.manage")
    delete_evidence(db, ev)
    audit(db, cu, "evidence.delete", "evidence", evidence_id, {}, request)
    db.commit()
    return {"ok": True}


class PurgeIn(BaseModel):
    older_than_days: int = Field(ge=0, le=3650)


@router.post("/projects/{project_id}/evidence/purge")
def purge(project_id: int, body: PurgeIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = get_project_for(db, cu, project_id, "evidence.manage")
    n = purge_older_than(db, p.id, body.older_than_days)
    audit(db, cu, "evidence.purge", "project", p.id, {"deleted": n, "older_than_days": body.older_than_days}, request)
    db.commit()
    return {"deleted": n, "note": "Approved/pending visual baselines and logos are retained."}


@router.get("/projects/{project_id}/storage")
def storage_usage(project_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    from app.core.config import get_settings
    from app.services.evidence import project_usage_bytes
    p = get_project_for(db, cu, project_id)
    return {"used_bytes": project_usage_bytes(db, p.id), "quota_bytes": get_settings().project_storage_quota_mb * 1024 * 1024,
            "retention_days": get_settings().evidence_retention_days}
