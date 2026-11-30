"""Test helpers: database setup and tenant/project factories."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from app.database.migrate import upgrade_to_head
from app.database.session import session_scope
from app.models import Membership, Organization, Project, User, Website
from app.security.auth import hash_password

_migrated = False


def ensure_db():
    global _migrated
    if not _migrated:
        upgrade_to_head()
        _migrated = True


def make_tenant(role: str = "Administrator", org_name: str | None = None) -> dict:
    ensure_db()
    suffix = uuid.uuid4().hex[:8]
    with session_scope() as db:
        org = Organization(name=org_name or f"Org {suffix}", slug=f"org-{suffix}")
        db.add(org)
        db.flush()
        u = User(email=f"user-{suffix}@example.test", name=f"User {suffix}", password_hash=hash_password("Password123!"))
        db.add(u)
        db.flush()
        db.add(Membership(user_id=u.id, org_id=org.id, role=role))
        return {"org_id": org.id, "user_id": u.id, "email": u.email, "password": "Password123!"}


def make_project(org_id: int, user_id: int, origin: str, environment: str = "local", authorized: bool = True) -> int:
    ensure_db()
    with session_scope() as db:
        p = Project(org_id=org_id, name=f"Project {uuid.uuid4().hex[:6]}", owner_id=user_id)
        db.add(p)
        db.flush()
        db.add(Website(project_id=p.id, origin=origin, environment=environment, authorized_by_id=user_id,
                       authorized_at=datetime.now(timezone.utc) if authorized else None, authorization_note="test fixture"))
        return p.id
