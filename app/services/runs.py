"""Run creation shared by the API, the scheduler and CI triggers."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import encrypt_secret
from app.models import Project, Run, Website
from app.schemas.assessment import AssessmentConfig, StagingAuth


class ScopeRejected(Exception):
    pass


def authorized_origins(db: Session, project_id: int) -> set[str]:
    return {w.origin for w in db.scalars(select(Website).where(Website.project_id == project_id, Website.authorized_at.is_not(None)))}


def enforce_caps(cfg: AssessmentConfig) -> AssessmentConfig:
    s = get_settings()
    return cfg.model_copy(update={"max_pages": min(cfg.max_pages, s.hard_max_pages),
                                  "max_depth": min(cfg.max_depth, s.hard_max_depth),
                                  "max_duration_s": min(cfg.max_duration_s, s.hard_max_duration_s)})


def create_run(db: Session, project: Project, cfg: AssessmentConfig, *, user_id: int | None, trigger: str = "manual",
               schedule_id: int | None = None, staging_auth: StagingAuth | None = None, secret_blob: str | None = None,
               attempt: int = 1) -> Run:
    allowed = authorized_origins(db, project.id)
    missing = [o for o in cfg.allowed_origins if o not in allowed]
    if missing:
        raise ScopeRejected(f"Not an authorized website of this project: {', '.join(missing)}. Authorize it under Projects first.")
    cfg = enforce_caps(cfg)
    if staging_auth is not None:
        if cfg.mode != "staging":
            raise ScopeRejected("Test-account credentials are only accepted in staging mode.")
        secret_blob = encrypt_secret(staging_auth.model_dump_json())
        cfg = cfg.model_copy(update={"staging_auth_configured": True})
    run = Run(project_id=project.id, config=cfg.model_dump(mode="json"), secret_blob=secret_blob, status="queued",
              stage="queued", trigger=trigger, schedule_id=schedule_id, created_by_id=user_id, attempt=attempt,
              counts={}, summary={})
    db.add(run)
    db.flush()
    return run
