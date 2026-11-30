"""Authentication, current user, organization and user management."""
from __future__ import annotations

import re
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.common import iso
from app.core.config import get_settings
from app.database.session import get_db
from app.models import ROLES, AuditLog, Membership, Organization, User, UserSession
from app.security.auth import (PERMISSIONS, SESSION_COOKIE, CurrentUser, audit, clear_session_cookies, create_session,
                               destroy_session, get_current_user, hash_password, require_perm, set_session_cookies,
                               validate_password_strength, verify_password)

router = APIRouter(tags=["auth"])
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")


class RegisterIn(BaseModel):
    email: str = Field(max_length=320)
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=10, max_length=200)
    organization: str = Field(min_length=2, max_length=200)

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("Invalid email address")
        return v


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)


def me_payload(db: Session, cu: CurrentUser) -> dict:
    orgs = [{"id": m.org_id, "name": m.org.name, "role": m.role} for m in cu.user.memberships]
    return {"id": cu.user.id, "email": cu.user.email, "name": cu.user.name, "role": cu.role,
            "organization": {"id": cu.org.id, "name": cu.org.name, "slug": cu.org.slug, "branding": cu.org.branding or {}},
            "organizations": orgs, "preferences": cu.user.preferences or {}, "csrf_token": cu.session.csrf_token,
            "permissions": sorted(PERMISSIONS.get(cu.role, []))}


@router.get("/auth/config")
def auth_config(db: Session = Depends(get_db)):
    users = db.scalar(select(func.count()).select_from(User)) or 0
    return {"registration_open": get_settings().allow_registration or users == 0, "bootstrap": users == 0}


@router.post("/auth/register", status_code=201)
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    users = db.scalar(select(func.count()).select_from(User)) or 0
    if users > 0 and not get_settings().allow_registration:
        raise HTTPException(403, "Self-registration is disabled. Ask an administrator to create your account.")
    err = validate_password_strength(body.password)
    if err:
        raise HTTPException(422, err)
    if db.scalar(select(User).where(User.email == body.email)):
        raise HTTPException(409, "An account with this email already exists.")
    slug_base = re.sub(r"[^a-z0-9]+", "-", body.organization.lower()).strip("-")[:60] or "org"
    slug = slug_base
    while db.scalar(select(Organization).where(Organization.slug == slug)):
        slug = f"{slug_base}-{secrets.token_hex(2)}"
    org = Organization(name=body.organization, slug=slug, branding={})
    user = User(email=body.email, name=body.name, password_hash=hash_password(body.password), preferences={"theme": "system"})
    db.add_all([org, user])
    db.flush()
    db.add(Membership(user_id=user.id, org_id=org.id, role="Administrator"))
    audit(db, None, "user.register", "user", user.id, {"email": body.email, "organization": org.name}, request, org_id=org.id)
    db.commit()
    token, csrf = create_session(db, user, org.id, request)
    set_session_cookies(response, token, csrf)
    return {"id": user.id, "email": user.email, "organization_id": org.id, "csrf_token": csrf}


_FAILED: dict[str, list[float]] = {}


@router.post("/auth/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    import time
    email = body.email.strip().lower()
    key = f"{email}|{request.client.host if request.client else ''}"
    now = time.time()
    attempts = [t for t in _FAILED.get(key, []) if now - t < 900]
    if len(attempts) >= 8:
        raise HTTPException(429, "Too many failed sign-in attempts. Try again in 15 minutes.")
    user = db.scalar(select(User).where(User.email == email))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        attempts.append(now)
        _FAILED[key] = attempts
        audit(db, None, "auth.login_failed", "user", user.id if user else None, {"email": email}, request,
              org_id=user.memberships[0].org_id if user and user.memberships else None)
        db.commit()
        raise HTTPException(401, "Invalid email or password.")
    _FAILED.pop(key, None)
    mem = user.memberships[0] if user.memberships else None
    if not mem:
        raise HTTPException(403, "Your account is not a member of any organization.")
    token, csrf = create_session(db, user, mem.org_id, request)
    audit(db, None, "auth.login", "user", user.id, {}, request, org_id=mem.org_id)
    db.commit()
    set_session_cookies(response, token, csrf)
    return {"ok": True, "csrf_token": csrf}


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    destroy_session(db, request.cookies.get(SESSION_COOKIE))
    clear_session_cookies(response)
    return {"ok": True}


@router.get("/auth/me")
def me(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    return me_payload(db, cu)


class MePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    preferences: dict | None = None


@router.patch("/auth/me")
def update_me(body: MePatch, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    user = db.get(User, cu.id)
    if body.name:
        user.name = body.name
    if body.preferences is not None:
        prefs = dict(user.preferences or {})
        theme = body.preferences.get("theme")
        if theme is not None:
            if theme not in ("light", "dark", "system"):
                raise HTTPException(422, "theme must be light, dark or system")
            prefs["theme"] = theme
        if "sidebar_collapsed" in body.preferences:
            prefs["sidebar_collapsed"] = bool(body.preferences["sidebar_collapsed"])
        user.preferences = prefs
    db.commit()
    cu.user = user
    return me_payload(db, cu)


class PasswordIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=10, max_length=200)


@router.post("/auth/change-password")
def change_password(body: PasswordIn, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    user = db.get(User, cu.id)
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(400, "Current password is incorrect.")
    err = validate_password_strength(body.new_password)
    if err:
        raise HTTPException(422, err)
    user.password_hash = hash_password(body.new_password)
    for s in db.scalars(select(UserSession).where(UserSession.user_id == user.id, UserSession.id != cu.session.id)):
        db.delete(s)
    audit(db, cu, "user.password_changed", "user", user.id, {}, request)
    db.commit()
    return {"ok": True}


# --- Organization & users ---------------------------------------------------------------
class OrgPatch(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=200)
    branding: dict | None = None


@router.get("/org")
def get_org(cu: CurrentUser = Depends(get_current_user)):
    return {"id": cu.org.id, "name": cu.org.name, "slug": cu.org.slug, "branding": cu.org.branding or {}}


@router.patch("/org")
def patch_org(body: OrgPatch, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("org.manage"))):
    org = db.get(Organization, cu.org.id)
    if body.name:
        org.name = body.name
    if body.branding is not None:
        b = dict(org.branding or {})
        color = body.branding.get("primary_color")
        if color is not None:
            if not re.match(r"^#[0-9a-fA-F]{6}$", color):
                raise HTTPException(422, "primary_color must be #RRGGBB")
            b["primary_color"] = color
        if "report_title" in body.branding:
            b["report_title"] = str(body.branding["report_title"] or "")[:120]
        org.branding = b
    audit(db, cu, "org.update", "org", org.id, body.model_dump(exclude_none=True), request)
    db.commit()
    return {"id": org.id, "name": org.name, "branding": org.branding}


@router.post("/org/logo")
async def upload_logo(file: UploadFile, request: Request, db: Session = Depends(get_db),
                      cu: CurrentUser = Depends(require_perm("org.manage"))):
    from app.models import Project
    from app.services.evidence import save_evidence
    data = await file.read(2_000_001)
    if len(data) > 2_000_000:
        raise HTTPException(413, "Logo must be at most 2 MB.")
    ext = {"image/png": "png", "image/jpeg": "jpg"}.get(file.content_type or "")
    if not ext:
        raise HTTPException(415, "Logo must be PNG or JPEG.")
    try:
        from PIL import Image
        import io
        Image.open(io.BytesIO(data)).verify()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(415, "File is not a valid image.") from exc
    project = db.scalar(select(Project).where(Project.org_id == cu.org.id).order_by(Project.id))
    if project is None:
        raise HTTPException(409, "Create a project before uploading a logo (logos are stored with project evidence).")
    ev = save_evidence(db, project_id=project.id, run_id=None, kind="logo", data=data, ext=ext, enforce_quota=False)
    org = db.get(Organization, cu.org.id)
    org.branding = {**(org.branding or {}), "logo_evidence_id": ev.id}
    audit(db, cu, "org.logo_uploaded", "evidence", ev.id, {}, request)
    db.commit()
    return {"logo_evidence_id": ev.id}


class UserCreate(BaseModel):
    email: str
    name: str = Field(min_length=1, max_length=200)
    role: str

    @field_validator("email")
    @classmethod
    def _email(cls, v):
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("Invalid email address")
        return v


class UserPatch(BaseModel):
    role: str | None = None
    is_active: bool | None = None
    name: str | None = Field(default=None, max_length=200)


def _ser_user(u: User, role: str) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "role": role, "is_active": u.is_active,
            "last_login_at": iso(u.last_login_at), "created_at": iso(u.created_at)}


@router.get("/users")
def list_users(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    rows = db.execute(select(User, Membership.role).join(Membership, Membership.user_id == User.id)
                      .where(Membership.org_id == cu.org.id).order_by(User.name)).all()
    return {"items": [_ser_user(u, r) for u, r in rows], "roles": ROLES}


@router.post("/users", status_code=201)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("users.manage"))):
    if body.role not in ROLES:
        raise HTTPException(422, f"Role must be one of {ROLES}")
    existing = db.scalar(select(User).where(User.email == body.email))
    temp = None
    if existing:
        if db.scalar(select(Membership).where(Membership.user_id == existing.id, Membership.org_id == cu.org.id)):
            raise HTTPException(409, "User is already a member of this organization.")
        user = existing
    else:
        temp = secrets.token_urlsafe(9) + "Aa1"
        user = User(email=body.email, name=body.name, password_hash=hash_password(temp), preferences={"theme": "system"})
        db.add(user)
        db.flush()
    db.add(Membership(user_id=user.id, org_id=cu.org.id, role=body.role))
    audit(db, cu, "user.create", "user", user.id, {"email": body.email, "role": body.role}, request)
    db.commit()
    return {**_ser_user(user, body.role), "temporary_password": temp,
            "note": "Share the temporary password through a secure channel; it is shown only once." if temp else "Existing account added."}


@router.patch("/users/{user_id}")
def patch_user(user_id: int, body: UserPatch, request: Request, db: Session = Depends(get_db),
               cu: CurrentUser = Depends(require_perm("users.manage"))):
    mem = db.scalar(select(Membership).where(Membership.user_id == user_id, Membership.org_id == cu.org.id))
    if not mem:
        raise HTTPException(404, "User not found.")
    if body.role is not None:
        if body.role not in ROLES:
            raise HTTPException(422, f"Role must be one of {ROLES}")
        if mem.role == "Administrator" and body.role != "Administrator":
            admins = db.scalar(select(func.count()).select_from(Membership).where(Membership.org_id == cu.org.id,
                                                                                  Membership.role == "Administrator"))
            if admins <= 1:
                raise HTTPException(409, "Cannot demote the last administrator.")
        mem.role = body.role
    user = db.get(User, user_id)
    if body.is_active is not None:
        if user_id == cu.id and not body.is_active:
            raise HTTPException(409, "You cannot deactivate your own account.")
        user.is_active = body.is_active
        if not body.is_active:
            for s in db.scalars(select(UserSession).where(UserSession.user_id == user_id)):
                db.delete(s)
    if body.name:
        user.name = body.name
    audit(db, cu, "user.update", "user", user_id, body.model_dump(exclude_none=True), request)
    db.commit()
    return _ser_user(user, mem.role)


@router.get("/audit-logs")
def audit_logs(page: int = 1, page_size: int = 50, action: str | None = None, db: Session = Depends(get_db),
               cu: CurrentUser = Depends(require_perm("audit.view"))):
    page_size = max(1, min(page_size, 200))
    q = select(AuditLog).where(AuditLog.org_id == cu.org.id)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(AuditLog.id.desc()).offset((max(page, 1) - 1) * page_size).limit(page_size)).all()
    names = {u.id: u.email for u in db.scalars(select(User).where(User.id.in_({r.user_id for r in rows if r.user_id})))}
    return {"total": total, "items": [{"id": r.id, "action": r.action, "target_type": r.target_type, "target_id": r.target_id,
                                       "detail": r.detail, "user": names.get(r.user_id), "ip": r.ip, "created_at": iso(r.created_at)}
                                      for r in rows]}
