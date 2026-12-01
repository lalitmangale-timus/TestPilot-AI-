"""Durable, lease-based run job queue (SQLite locally, PostgreSQL in deployment).

* ``enqueue`` is idempotent: job keys are unique per run, existing keys are skipped.
* ``claim`` is transactional: a conditional UPDATE moves exactly one pending (or
  lease-expired) job to ``leased``; concurrent claimers cannot both win.
* ``complete`` only succeeds for the current lease holder, inside the caller's
  transaction, so the job's terminal result and its side effects commit together.
* Infrastructure failures are retried with bounded exponential backoff; business
  assertion failures are never retried here (callers decide).
* In-process claims are serialized with a lock so SQLite never sees competing writers.
"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Any, Iterable

from sqlalchemy import and_, func, insert, or_, select, update
from sqlalchemy.orm import Session

from app.database.session import session_scope
from app.models import RunJob

_lock = threading.Lock()
BACKOFF_CAP_S = 60
TERMINAL = ("done", "failed", "cancelled")


def utcnow() -> datetime:
    return datetime.utcnow()  # naive UTC: consistent comparisons on SQLite and PostgreSQL


def enqueue(run_id: int, kind: str, items: Iterable[tuple[str, dict, int, int]]) -> int:
    """items: (key, payload, max_attempts, priority). Returns the number of new jobs."""
    items = list(items)
    if not items:
        return 0
    with _lock, session_scope() as db:
        existing = set(db.scalars(select(RunJob.key).where(RunJob.run_id == run_id, RunJob.kind == kind)))
        rows = [{"run_id": run_id, "kind": kind, "key": k[:400], "payload": p, "max_attempts": max(1, m), "priority": pr,
                 "status": "pending", "attempts": 0, "persisted": False, "updated_at": utcnow()}
                for k, p, m, pr in items if k[:400] not in existing]
        seen: set[str] = set()
        rows = [r for r in rows if not (r["key"] in seen or seen.add(r["key"]))]
        for i in range(0, len(rows), 1000):
            db.execute(insert(RunJob), rows[i:i + 1000])
        return len(rows)


def _claimable(run_id: int, kind: str, now: datetime):
    return and_(RunJob.run_id == run_id, RunJob.kind == kind,
                or_(and_(RunJob.status == "pending", or_(RunJob.next_attempt_at.is_(None), RunJob.next_attempt_at <= now)),
                    and_(RunJob.status == "leased", RunJob.lease_until < now)))


def claim(run_id: int, kind: str, owner: str, lease_s: float) -> dict | None:
    """Lease one job. ``reclaimed`` is True when the previous lease expired mid-flight (ambiguous outcome)."""
    now = utcnow()
    with _lock, session_scope() as db:
        rows = db.execute(select(RunJob.id, RunJob.status).where(_claimable(run_id, kind, now))
                          .order_by(RunJob.priority, RunJob.id).limit(5)).all()
        for jid, prev in rows:
            res = db.execute(update(RunJob).where(RunJob.id == jid, _claimable(run_id, kind, now))
                             .values(status="leased", lease_owner=owner, lease_until=now + timedelta(seconds=lease_s),
                                     attempts=RunJob.attempts + 1, updated_at=now))
            if res.rowcount == 1:
                j = db.get(RunJob, jid)
                return {"id": j.id, "key": j.key, "kind": j.kind, "payload": j.payload, "attempts": j.attempts,
                        "max_attempts": j.max_attempts, "reclaimed": prev == "leased"}
    return None


def complete(db: Session, job_id: int, owner: str, result: dict, observations: list | None = None,
             status: str = "done") -> bool:
    """Mark a leased job terminal inside the caller's transaction. False if the lease was lost."""
    res = db.execute(update(RunJob).where(RunJob.id == job_id, RunJob.lease_owner == owner, RunJob.status == "leased")
                     .values(status=status, result=result, observations=observations or None, lease_until=None,
                             updated_at=utcnow()))
    return res.rowcount == 1


def retry_later(job_id: int, owner: str, error: str) -> bool:
    """Requeue an infrastructure failure with exponential backoff. False when attempts are exhausted."""
    with _lock, session_scope() as db:
        j = db.get(RunJob, job_id)
        if j is None or j.lease_owner != owner or j.status != "leased" or j.attempts >= j.max_attempts:
            return False
        delay = min(BACKOFF_CAP_S, 2 ** j.attempts)
        j.status, j.lease_owner, j.lease_until = "pending", None, None
        j.next_attempt_at = utcnow() + timedelta(seconds=delay)
        j.error, j.updated_at = error[:1000], utcnow()
        return True


def release(job_id: int, owner: str) -> None:
    """Give a leased job back untouched (e.g. paused before starting it)."""
    with _lock, session_scope() as db:
        db.execute(update(RunJob).where(RunJob.id == job_id, RunJob.lease_owner == owner, RunJob.status == "leased")
                   .values(status="pending", lease_owner=None, lease_until=None, attempts=RunJob.attempts - 1))


def heartbeat(owner: str, lease_s: float) -> int:
    with _lock, session_scope() as db:
        return db.execute(update(RunJob).where(RunJob.lease_owner == owner, RunJob.status == "leased")
                          .values(lease_until=utcnow() + timedelta(seconds=lease_s))).rowcount


def expire_leases(run_id: int) -> int:
    """On restart of a run every old lease belongs to a dead worker: make them reclaimable now."""
    with _lock, session_scope() as db:
        return db.execute(update(RunJob).where(RunJob.run_id == run_id, RunJob.status == "leased")
                          .values(lease_until=utcnow() - timedelta(seconds=1))).rowcount


def cancel_pending(run_id: int) -> int:
    with _lock, session_scope() as db:
        return db.execute(update(RunJob).where(RunJob.run_id == run_id, RunJob.status == "pending")
                          .values(status="cancelled", updated_at=utcnow())).rowcount


def counts(run_id: int) -> dict[str, dict[str, int]]:
    with session_scope() as db:
        rows = db.execute(select(RunJob.kind, RunJob.status, func.count()).where(RunJob.run_id == run_id)
                          .group_by(RunJob.kind, RunJob.status)).all()
    out: dict[str, dict[str, int]] = {}
    for k, s, n in rows:
        out.setdefault(k, {})[s] = n
    return out


def has_work(run_id: int, kind: str) -> tuple[bool, float | None]:
    """(work remains, seconds until the earliest backoff expires or None)."""
    now = utcnow()
    with session_scope() as db:
        live = db.scalar(select(func.count()).select_from(RunJob).where(
            RunJob.run_id == run_id, RunJob.kind == kind, RunJob.status.in_(["pending", "leased"]))) or 0
        nxt = db.scalar(select(func.min(RunJob.next_attempt_at)).where(
            RunJob.run_id == run_id, RunJob.kind == kind, RunJob.status == "pending", RunJob.next_attempt_at > now))
    return live > 0, ((nxt - now).total_seconds() if nxt else None)


def take_unpersisted(db: Session, run_id: int) -> list[dict[str, Any]]:
    """Observations of finished jobs not yet turned into findings; marks them persisted in the caller's transaction."""
    rows = db.execute(select(RunJob.id, RunJob.observations).where(
        RunJob.run_id == run_id, RunJob.status == "done", RunJob.persisted.is_(False))).all()
    obs: list[dict] = []
    for _, o in rows:
        obs.extend(o or [])
    if rows:
        ids = [r[0] for r in rows]
        for i in range(0, len(ids), 900):
            db.execute(update(RunJob).where(RunJob.id.in_(ids[i:i + 900])).values(persisted=True))
    return obs
