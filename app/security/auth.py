"""Password hashing, sessions, CSRF and role-based access control.

* Passwords: scrypt (stdlib) with per-user salt; constant-time comparison.
* Sessions: random 256-bit token in an HttpOnly, SameSite=Lax cookie; only its
  SHA-256 hash is stored server-side.
* CSRF: double-submit token. Mutating requests authenticated by cookie must send
  the X-CSRF-Token header matching the session's CSRF token.
* RBAC: org roles. Administrators and QA Managers see all org projects; other
  roles only see projects they are members of. Every project lookup is scoped by
  organization so cross-tenant ids return 404 rather than leaking existence.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Iterable

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.database.session import get_db
from app.models import AuditLog, Membership, Organization, Project, ProjectMember, User, UserSession

SESSION_COOKIE = "tp_session"
CSRF_COOKIE = "tp_csrf"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# --- Permissions --------------------------------------------------------------------
PERMISSIONS: dict[str, set[str]] = {
    "Administrator": {"*"},
    "QA Manager": {"project.create", "project.manage", "project.view", "run.create", "run.cancel", "case.edit",
                   "case.review", "finding.edit", "finding.triage", "finding.comment", "report.create",
                   "schedule.manage", "baseline.approve", "integration.send", "evidence.manage", "agents.run"},
    "QA Engineer": {"project.view", "run.create", "run.cancel", "case.edit", "finding.edit", "finding.comment",
                    "report.create", "baseline.approve", "integration.send", "agents.run"},
    "Developer": {"project.view", "finding.triage", "finding.comment", "report.create"},
    "Viewer": {"project.view"},
}
ORG_WIDE_ROLES = {"Administrator", "QA Manager"}


def role_has(role: str, perm: str) -> bool:
    perms = PERMISSIONS.get(role, set())
    return "*" in perms or perm in perms


# --- Passwords ----------------------------------------------------------------------
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1, "dklen": 64}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$%d$%d$%d$%s$%s" % (_SCRYPT["n"], _SCRYPT["r"], _SCRYPT["p"],
                                      base64.b64encode(salt).decode(), base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
                            dklen=len(base64.b64decode(dk_b64)))
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


def validate_password_strength(password: str) -> str | None:
    if len(password) < 10:
        return "Password must be at least 10 characters."
    if password.lower() == password or password.upper() == password or not any(c.isdigit() for c in password):
        return "Password must mix upper and lower case letters and include a digit."
    return None


# --- Sessions -----------------------------------------------------------------------
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(db: Session, user: User, org_id: int, request: Request | None = None) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    db.add(UserSession(
        token_hash=_hash_token(token), csrf_token=csrf, user_id=user.id, org_id=org_id,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=get_settings().session_hours),
        ip=(request.client.host if request and request.client else None),
        user_agent=(request.headers.get("user-agent", "")[:300] if request else None),
    ))
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    return token, csrf


def set_session_cookies(response, token: str, csrf: str) -> None:
    s = get_settings()
    max_age = s.session_hours * 3600
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                        max_age=max_age, path="/")
    response.set_cookie(CSRF_COOKIE, csrf, httponly=False, samesite="lax", secure=s.cookie_secure,
                        max_age=max_age, path="/")


def clear_session_cookies(response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def destroy_session(db: Session, token: str | None) -> None:
    if not token:
        return
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(token)))
    if sess:
        db.delete(sess)
        db.commit()


class CurrentUser:
    def __init__(self, user: User, org: Organization, role: str, session: UserSession):
        self.user = user
        self.org = org
        self.role = role
        self.session = session

    @property
    def id(self) -> int:
        return self.user.id

    def can(self, perm: str) -> bool:
        return role_has(self.role, perm)

    def require(self, perm: str) -> None:
        if not self.can(perm):
            raise HTTPException(403, f"Your role ({self.role}) does not permit this action ({perm}).")


def _as_aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def get_current_user(request: Request, db: Session = Depends(get_db)) -> CurrentUser:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "Not authenticated.")
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == _hash_token(token)))
    if not sess or _as_aware(sess.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(401, "Session expired. Please sign in again.")
    if request.method not in SAFE_METHODS:
        header = request.headers.get("x-csrf-token", "")
        if not header or not hmac.compare_digest(header, sess.csrf_token):
            raise HTTPException(403, "CSRF token missing or invalid.")
    user = db.get(User, sess.user_id)
    if not user or not user.is_active:
        raise HTTPException(401, "Account disabled.")
    mem = db.scalar(select(Membership).where(Membership.user_id == user.id, Membership.org_id == sess.org_id))
    if not mem:
        raise HTTPException(401, "No organization membership.")
    org = db.get(Organization, sess.org_id)
    return CurrentUser(user, org, mem.role, sess)


def require_perm(perm: str):
    def dep(cu: CurrentUser = Depends(get_current_user)) -> CurrentUser:
        cu.require(perm)
        return cu
    return dep


# --- Project scoping ----------------------------------------------------------------
def project_role(db: Session, cu: CurrentUser, project: Project) -> str | None:
    if project.org_id != cu.org.id:
        return None
    if cu.role in ORG_WIDE_ROLES:
        return cu.role
    pm = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project.id, ProjectMember.user_id == cu.id))
    if not pm:
        return None
    # effective role is the lower privilege of org role and project role
    order = ["Viewer", "Developer", "QA Engineer", "QA Manager", "Administrator"]
    return order[min(order.index(pm.role) if pm.role in order else 0, order.index(cu.role) if cu.role in order else 0)]


def get_project_for(db: Session, cu: CurrentUser, project_id: int, perm: str = "project.view") -> Project:
    project = db.get(Project, project_id)
    role = project_role(db, cu, project) if project else None
    if not project or role is None:
        raise HTTPException(404, "Project not found.")
    if not role_has(role, perm):
        raise HTTPException(403, f"Your project role ({role}) does not permit this action ({perm}).")
    return project


def accessible_project_ids(db: Session, cu: CurrentUser) -> list[int]:
    q = select(Project.id).where(Project.org_id == cu.org.id)
    if cu.role not in ORG_WIDE_ROLES:
        q = q.join(ProjectMember, ProjectMember.project_id == Project.id).where(ProjectMember.user_id == cu.id)
    return list(db.scalars(q))


# --- Audit --------------------------------------------------------------------------
def audit(db: Session, cu: CurrentUser | None, action: str, target_type: str | None = None,
          target_id: str | int | None = None, detail: dict | None = None, request: Request | None = None,
          org_id: int | None = None) -> None:
    from app.core.redact import redact_obj
    db.add(AuditLog(
        org_id=org_id if org_id is not None else (cu.org.id if cu else None),
        user_id=cu.id if cu else None, action=action, target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        detail=redact_obj(detail or {}, redact_emails=False),
        ip=(request.client.host if request and request.client else None),
    ))


def roles_list() -> Iterable[str]:
    return PERMISSIONS.keys()
