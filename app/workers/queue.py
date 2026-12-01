"""Database-backed run queue with bounded concurrency and restart recovery.

Runs are claimed atomically (``UPDATE ... WHERE status='queued'``), so the same
queue works for the in-process worker (local) and for one or more external
worker processes (``python -m app.workers.runner``) against PostgreSQL.
"""
from __future__ import annotations

import asyncio
import logging
import os
import socket
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from app.core.config import get_settings
from app.database.session import session_scope
from app.models import Run
from app.services.events import record_event

log = logging.getLogger("testpilot.queue")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
STALE_AFTER = timedelta(minutes=3)


def claim_next_run() -> int | None:
    with session_scope() as db:
        rid = db.scalar(select(Run.id).where(Run.status == "queued").order_by(Run.id).limit(1))
        if rid is None:
            return None
        res = db.execute(update(Run).where(Run.id == rid, Run.status == "queued")
                         .values(status="running", stage="starting", worker_id=WORKER_ID,
                                 heartbeat_at=datetime.now(timezone.utc)))
        return rid if res.rowcount == 1 else None


def recover_interrupted(all_running: bool = False) -> list[int]:
    """Mark runs left 'running' by a dead worker as interrupted (never silently resumed)."""
    now = datetime.now(timezone.utc)
    ids = []
    with session_scope() as db:
        for r in db.scalars(select(Run).where(Run.status == "running")):
            hb = r.heartbeat_at or r.started_at or r.created_at
            hb = hb if hb.tzinfo else hb.replace(tzinfo=timezone.utc)
            if all_running or now - hb > STALE_AFTER:
                r.status, r.stage, r.finished_at = "interrupted", "interrupted", now
                r.error = "Worker stopped during the run (server restart or crash). Partial results were kept; resume to continue from the last checkpoint."
                ids.append(r.id)
    for rid in ids:
        record_event(rid, "done", "Run interrupted by worker restart", {"status": "interrupted"}, level="error")
    return ids


class Worker:
    def __init__(self, max_concurrent: int | None = None, poll_s: float = 1.0):
        self.max = max_concurrent or get_settings().max_concurrent_runs
        self.poll_s = poll_s
        self.tasks: dict[int, asyncio.Task] = {}
        self._stop = asyncio.Event()

    async def run_forever(self):
        from app.workers.pipeline import run_pipeline
        log.info("Worker %s started (max %d concurrent runs)", WORKER_ID, self.max)
        while not self._stop.is_set():
            for rid, t in list(self.tasks.items()):
                if t.done():
                    self.tasks.pop(rid, None)
            while len(self.tasks) < self.max:
                rid = await asyncio.to_thread(claim_next_run)
                if rid is None:
                    break
                self.tasks[rid] = asyncio.create_task(run_pipeline(rid), name=f"run-{rid}")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_s)
            except asyncio.TimeoutError:
                pass

    async def stop(self, cancel_running: bool = True):
        self._stop.set()
        if cancel_running:
            for t in self.tasks.values():
                t.cancel()
            await asyncio.gather(*self.tasks.values(), return_exceptions=True)
