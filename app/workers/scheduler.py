"""Persistent scheduler: one-time, daily, weekly and interval schedules with time zones,
overlap prevention, retries and restart recovery (state lives in the database)."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, update

from app.database.session import session_scope
from app.models import Project, Run, Schedule
from app.schemas.assessment import AssessmentConfig
from app.services.events import record_event
from app.services.runs import ScopeRejected, create_run

log = logging.getLogger("testpilot.scheduler")


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def validate_tz(name: str) -> str | None:
    try:
        ZoneInfo(name)
        return None
    except (ZoneInfoNotFoundError, ValueError):
        return f"Unknown time zone {name!r}"


def compute_next(s: Schedule, after: datetime) -> datetime | None:
    after = _aware(after)
    tz = ZoneInfo(s.timezone or "UTC")
    if s.kind == "once":
        ra = _aware(s.run_at)
        return ra if ra and ra > after else None
    if s.kind == "interval":
        return after + timedelta(minutes=max(5, s.interval_minutes or 60))
    hh, mm = (int(x) for x in (s.time_of_day or "02:00").split(":"))
    local = after.astimezone(tz)
    for add in range(0, 8):
        day = (local + timedelta(days=add)).date()
        cand = datetime.combine(day, dtime(hh, mm), tzinfo=tz)
        if cand <= local:
            continue
        if s.kind == "weekly" and s.weekdays and cand.weekday() not in s.weekdays:
            continue
        return cand.astimezone(timezone.utc)
    return None


def tick(now: datetime | None = None) -> list[int]:
    """Process due schedules once. Returns ids of runs created."""
    now = _aware(now) or datetime.now(timezone.utc)
    created: list[int] = []
    with session_scope() as db:
        due = db.scalars(select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at.is_not(None),
                                                Schedule.next_run_at <= now)).all()
        due_ids = [(s.id, s.next_run_at) for s in due]
    for sid, old_next in due_ids:
        with session_scope() as db:
            s = db.get(Schedule, sid)
            nxt = compute_next(s, now)
            # claim atomically so two scheduler processes never both fire
            res = db.execute(update(Schedule).where(Schedule.id == sid, Schedule.next_run_at == old_next)
                             .values(next_run_at=nxt, enabled=(nxt is not None) if s.kind == "once" else True))
            if res.rowcount != 1:
                continue
            s.last_run_at = now
            last = db.get(Run, s.last_run_id) if s.last_run_id else None
            if last and last.status in ("queued", "running"):
                s.last_outcome = f"skipped: previous run #{last.id} still {last.status}"
                continue
            project = db.get(Project, s.project_id)
            try:
                cfg = AssessmentConfig.model_validate(s.config)
                run = create_run(db, project, cfg, user_id=s.created_by_id, trigger="schedule", schedule_id=s.id)
                s.last_run_id = run.id
                s.last_outcome = f"queued run #{run.id}"
                created.append(run.id)
            except (ScopeRejected, ValueError) as exc:
                s.last_outcome = f"not started: {str(exc)[:200]}"
    for rid in created:
        record_event(rid, "log", "Run queued by schedule", {"trigger": "schedule"})
    created += _retry_failed(now)
    return created


def _retry_failed(now: datetime) -> list[int]:
    created = []
    with session_scope() as db:
        for s in db.scalars(select(Schedule).where(Schedule.enabled.is_(True), Schedule.last_run_id.is_not(None))):
            last = db.get(Run, s.last_run_id)
            if not last or last.status not in ("failed", "interrupted") or last.attempt > s.max_retries:
                continue
            if last.trigger != "schedule":
                continue
            fin = _aware(last.finished_at)
            if fin and now - fin < timedelta(minutes=2):
                continue  # small backoff
            project = db.get(Project, s.project_id)
            try:
                run = create_run(db, project, AssessmentConfig.model_validate(s.config), user_id=s.created_by_id,
                                 trigger="schedule", schedule_id=s.id, attempt=last.attempt + 1)
            except (ScopeRejected, ValueError) as exc:
                s.last_outcome = f"retry not started: {str(exc)[:200]}"
                continue
            s.last_run_id = run.id
            s.last_outcome = f"retry {run.attempt} queued as run #{run.id}"
            created.append(run.id)
    return created


def recover_schedules() -> None:
    """On startup, recompute missing next_run_at values (e.g. after downtime)."""
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        for s in db.scalars(select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at.is_(None))):
            s.next_run_at = compute_next(s, now)


async def scheduler_loop(interval_s: float = 15.0, stop: asyncio.Event | None = None):
    recover_schedules()
    stop = stop or asyncio.Event()
    while not stop.is_set():
        try:
            ids = await asyncio.to_thread(tick)
            if ids:
                log.info("Scheduler queued runs %s", ids)
        except Exception:  # noqa: BLE001
            log.exception("Scheduler tick failed")
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_s)
        except asyncio.TimeoutError:
            pass
