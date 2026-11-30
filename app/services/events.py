"""Run event persistence. Events are written to the database so SSE consumers in
any process (API or external worker) see genuine progress in order."""
from __future__ import annotations

import threading
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.redact import redact_obj, redact_text
from app.database.session import session_scope
from app.models import Run, RunEvent

_seq_lock = threading.Lock()
_seq_cache: dict[int, int] = {}


def _next_seq(db, run_id: int) -> int:
    with _seq_lock:
        if run_id not in _seq_cache:
            _seq_cache[run_id] = int(db.scalar(select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == run_id)) or 0)
        _seq_cache[run_id] += 1
        return _seq_cache[run_id]


def record_event(run_id: int, type_: str, message: str, data: dict | None = None, level: str = "info",
                 stage: str | None = None, counts: dict | None = None) -> int:
    for attempt in range(3):
        try:
            return _record(run_id, type_, message, data, level, stage, counts)
        except IntegrityError:
            forget_run(run_id)  # another process wrote events; resync sequence from the database
    raise RuntimeError("Could not record run event")


def _record(run_id, type_, message, data, level, stage, counts) -> int:
    with session_scope() as db:
        seq = _next_seq(db, run_id)
        db.add(RunEvent(run_id=run_id, seq=seq, type=type_, level=level, message=redact_text(message, redact_emails=True)[:2000],
                        data=redact_obj(data or {})))
        run = db.get(Run, run_id)
        if run is not None:
            run.heartbeat_at = datetime.now(timezone.utc)
            if stage:
                run.stage = stage
            if counts:
                merged = dict(run.counts or {})
                merged.update(counts)
                run.counts = merged
        return seq


def forget_run(run_id: int) -> None:
    with _seq_lock:
        _seq_cache.pop(run_id, None)
