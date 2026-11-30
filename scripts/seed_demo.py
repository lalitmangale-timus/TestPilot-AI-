"""Seed a local demo: admin account, organization, demo project authorized for the local fixture site,
and (if reachable) a local Ollama provider using a discovered model. Idempotent.

    .\\.venv\\Scripts\\python.exe scripts\\seed_demo.py --email admin@example.local [--password ...] [--fixture-port 8765]
"""
from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.agents.providers import discover_ollama  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.database.migrate import upgrade_to_head  # noqa: E402
from app.database.session import session_scope  # noqa: E402
from app.models import AIProvider, Membership, Organization, Project, ProjectMember, User, Website  # noqa: E402
from app.security.auth import hash_password, validate_password_strength  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", default="admin@example.local")
    ap.add_argument("--password", default=None, help="omit to generate one (printed once)")
    ap.add_argument("--org", default="Demo Organization")
    ap.add_argument("--fixture-port", type=int, default=8765)
    a = ap.parse_args()
    upgrade_to_head()
    password = a.password or (secrets.token_urlsafe(10) + "Aa1")
    err = validate_password_strength(password)
    if err:
        sys.exit(err)
    origin = f"http://127.0.0.1:{a.fixture_port}"
    created_pw = None
    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == a.email.lower()))
        if user is None:
            org = Organization(name=a.org, slug="demo-" + secrets.token_hex(3), branding={})
            user = User(email=a.email.lower(), name="Demo Admin", password_hash=hash_password(password), preferences={"theme": "system"})
            db.add_all([org, user])
            db.flush()
            db.add(Membership(user_id=user.id, org_id=org.id, role="Administrator"))
            db.flush()
            created_pw = password
        mem = db.scalar(select(Membership).where(Membership.user_id == user.id))
        org_id = mem.org_id
        proj = db.scalar(select(Project).where(Project.org_id == org_id, Project.name == "Demo fixture site"))
        if proj is None:
            proj = Project(org_id=org_id, name="Demo fixture site", description="Local intentional-defect website (fixtures/demo_site)", owner_id=user.id)
            db.add(proj)
            db.flush()
            db.add(ProjectMember(project_id=proj.id, user_id=user.id, role="Administrator"))
        if not db.scalar(select(Website).where(Website.project_id == proj.id, Website.origin == origin)):
            db.add(Website(project_id=proj.id, origin=origin, environment="local", authorized_by_id=user.id,
                           authorized_at=datetime.now(timezone.utc), authorization_note="Local demo fixture started by scripts/fixture-site.ps1"))
        oll = asyncio.run(discover_ollama())
        model = next((m["name"] for m in oll["models"] if m["completion"] and "embed" not in m["name"]), None) if oll["available"] else None
        vision = next((m["name"] for m in oll["models"] if m.get("vision")), "") if oll["available"] else ""
        if model and not db.scalar(select(AIProvider).where(AIProvider.org_id == org_id, AIProvider.kind == "ollama")):
            db.add(AIProvider(org_id=org_id, name="Local Ollama", kind="ollama", base_url=get_settings().ollama_base_url, model=model,
                              vision_model=vision, timeout_s=300, max_tokens=2048, context_limit=8192, retries=1, is_default=True, agents_enabled={}))
    print(f"Database: {get_settings().database_url.split('@')[-1]}")
    print(f"Admin: {a.email}" + (f"  password: {created_pw}  (shown once; change it in Settings)" if created_pw else "  (existing account, password unchanged)"))
    print(f"Project 'Demo fixture site' authorized for {origin}")
    allow = get_settings().internal_allowlist_set
    if f"127.0.0.1:{a.fixture_port}" not in allow:
        print(f"NOTE: set TESTPILOT_INTERNAL_ALLOWLIST=127.0.0.1:{a.fixture_port} before starting the server, or the fixture is blocked as a private address.")
    print("Ollama:", f"provider configured with model {model}" if model else "not available - agents will use deterministic fallbacks")


if __name__ == "__main__":
    main()
