"""Evidence storage outside the database, addressed by opaque ids, with quotas and retention."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Evidence, new_uuid

EXT_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webm": "video/webm", "zip": "application/zip",
            "json": "application/json", "txt": "text/plain; charset=utf-8", "svg": "image/svg+xml"}


class QuotaExceeded(Exception):
    pass


def evidence_root() -> Path:
    root = get_settings().storage_dir / "evidence"
    root.mkdir(parents=True, exist_ok=True)
    return root


def project_usage_bytes(db: Session, project_id: int) -> int:
    return int(db.scalar(select(func.coalesce(func.sum(Evidence.size_bytes), 0)).where(Evidence.project_id == project_id)) or 0)


def save_evidence(db: Session, *, project_id: int, run_id: int | None, kind: str, data: bytes, ext: str,
                  page_url: str | None = None, browser: str | None = None, viewport: str | None = None,
                  meta: dict | None = None, enforce_quota: bool = True) -> Evidence:
    ext = ext.lower().lstrip(".")
    if ext not in EXT_MIME:
        raise ValueError(f"Unsupported evidence type {ext}")
    if enforce_quota:
        quota = get_settings().project_storage_quota_mb * 1024 * 1024
        if project_usage_bytes(db, project_id) + len(data) > quota:
            raise QuotaExceeded(f"Project storage quota ({get_settings().project_storage_quota_mb} MB) exceeded")
    eid = new_uuid()
    rel = Path(str(project_id)) / (str(run_id) if run_id else "misc") / f"{eid}.{ext}"
    path = evidence_root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    ev = Evidence(id=eid, project_id=project_id, run_id=run_id, kind=kind, rel_path=rel.as_posix(), mime=EXT_MIME[ext],
                  size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(), page_url=page_url, browser=browser,
                  viewport=viewport, meta=meta or {})
    db.add(ev)
    db.flush()
    return ev


def evidence_path(ev: Evidence) -> Path:
    root = evidence_root().resolve()
    p = (root / ev.rel_path).resolve()
    if root not in p.parents:
        raise PermissionError("Evidence path escapes storage root")
    return p


def read_evidence(ev: Evidence) -> bytes:
    return evidence_path(ev).read_bytes()


def delete_evidence(db: Session, ev: Evidence) -> None:
    try:
        evidence_path(ev).unlink(missing_ok=True)
    except PermissionError:
        pass
    db.delete(ev)


def purge_older_than(db: Session, project_id: int, days: int | None = None, keep_baselines: bool = True) -> int:
    from app.models import VisualBaseline
    days = days if days is not None else get_settings().evidence_retention_days
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    protected = set()
    if keep_baselines:
        protected = set(db.scalars(select(VisualBaseline.evidence_id).where(VisualBaseline.project_id == project_id,
                                                                           VisualBaseline.status.in_(["approved", "pending"]))))
    n = 0
    for ev in db.scalars(select(Evidence).where(Evidence.project_id == project_id, Evidence.created_at < cutoff)):
        if ev.id in protected or ev.kind == "logo":
            continue
        delete_evidence(db, ev)
        n += 1
    db.commit()
    return n
