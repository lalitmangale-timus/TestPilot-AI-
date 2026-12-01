"""Automatic new-defect notifications (only for integrations an administrator set to auto_notify)."""
from __future__ import annotations

import logging

from sqlalchemy import or_, select

from app.core.crypto import decrypt_secret
from app.database.session import session_scope
from app.integrations.adapters import make_adapter
from app.models import IntegrationConfig, IntegrationDelivery, Project, Run, Schedule

log = logging.getLogger("testpilot.notify")
NOTIFY_KINDS = {"slack", "teams", "email", "webhook"}


async def notify_run_finished(run_id: int) -> int:
    with session_scope() as db:
        run = db.get(Run, run_id)
        if not run or run.status not in ("completed", "partial", "failed"):
            return 0
        new = int((run.counts or {}).get("new_defects") or 0)
        if run.trigger == "schedule" and run.schedule_id:
            sch = db.get(Schedule, run.schedule_id)
            if sch and not sch.notify_new_defects:
                return 0
        if new == 0 and run.status != "failed":
            return 0
        project = db.get(Project, run.project_id)
        integ = db.scalars(select(IntegrationConfig).where(
            IntegrationConfig.org_id == project.org_id, IntegrationConfig.enabled.is_(True), IntegrationConfig.auto_notify.is_(True),
            IntegrationConfig.kind.in_(NOTIFY_KINDS),
            or_(IntegrationConfig.project_id.is_(None), IntegrationConfig.project_id == project.id))).all()
        targets = [(i.id, i.kind, dict(i.config or {}), decrypt_secret(i.secret_encrypted)) for i in integ]
        title = f"TestPilot: run #{run.id} {run.status} for {project.name}"
        sev = (run.summary or {}).get("stats", {}).get("by_severity", {})
        text = (f"{new} new defect(s). Severity: " + ", ".join(f"{k} {v}" for k, v in sev.items()) if new
                else f"Run failed: {run.error or 'see events'}")
        payload = {"run_id": run.id, "project_id": project.id, "status": run.status, "counts": run.counts}
    sent = 0
    for iid, kind, cfg, secret in targets:
        try:
            out = await make_adapter(kind, cfg, secret).notify(title, text, payload)
        except Exception as exc:  # noqa: BLE001
            from app.integrations.adapters import Outcome
            out = Outcome(False, f"{exc.__class__.__name__}: {str(exc)[:200]}")
        with session_scope() as db:
            db.add(IntegrationDelivery(integration_id=iid, run_id=run_id, action="notify", status="sent" if out.ok else "failed",
                                       response=out.detail[:1000]))
        sent += int(out.ok)
    return sent
