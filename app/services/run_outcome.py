"""Honest run outcome and counter reconciliation.

A run that hit its time limit (or was otherwise cut short) before every selected
stage finished is *partial*, never *completed*. Deliberate scope limits (for
example "10 of 638 discovered pages selected by max_pages") are reported as
scope limits and do not by themselves make a run partial.

The same functions are used by the worker (to choose the final status) and by
the API (to derive an outcome for runs recorded before the ``partial`` status
existed), so the UI never has to guess.
"""
from __future__ import annotations

from typing import Any

PASSED, FAILED, SKIPPED, BLOCKED, NOT_EXECUTED, MANUAL = (
    "Passed", "Failed", "Skipped", "Blocked", "Not executed", "Requires manual verification")
TERMINAL_RUN_STATES = ("completed", "partial", "failed", "cancelled", "interrupted")
TIME_LIMIT = "time_limit"


def _i(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def reconcile_cases(counts: dict) -> dict:
    """Break planned executions into persisted terminal outcomes.

    ``planned`` is the page x browser x viewport job count; every planned job is
    persisted with a status (including "Not executed"), so the categories must
    add up to ``planned``. ``unaccounted`` is non-zero only for legacy runs whose
    cancelled jobs were not persisted.
    """
    cr = {k: _i(v) for k, v in (counts.get("case_results") or {}).items()}
    planned = counts.get("executions_planned")
    terminal = sum(cr.values())
    out = {
        "planned": _i(planned) if planned is not None else None,
        "passed": cr.get(PASSED, 0), "failed": cr.get(FAILED, 0), "blocked": cr.get(BLOCKED, 0),
        "skipped": cr.get(SKIPPED, 0), "not_executed": cr.get(NOT_EXECUTED, 0), "manual": cr.get(MANUAL, 0),
        "terminal": terminal,
        "pending": _i(counts.get("executions_pending")), "cancelled": _i(counts.get("executions_cancelled")),
        "pass_fail": cr.get(PASSED, 0) + cr.get(FAILED, 0),
        "started": _i(counts.get("executions_started")) if counts.get("executions_started") is not None else None,
        "failure_kinds": {k: _i(v) for k, v in (counts.get("failure_kinds") or {}).items()},
        "not_executed_reasons": {k: _i(v) for k, v in (counts.get("not_executed_reasons") or {}).items()},
    }
    out["unaccounted"] = (out["planned"] - terminal - out["pending"] - out["cancelled"]) if out["planned"] is not None else None
    out["reconciled"] = out["unaccounted"] in (0, None)
    return out


def incomplete_reasons(counts: dict) -> list[dict]:
    """Reasons a finished run did not complete every selected stage (empty = complete)."""
    reasons: list[dict] = []
    for r in counts.get("incomplete_reasons") or []:
        if isinstance(r, dict) and r not in reasons:
            reasons.append(r)
    have = {r.get("stage") for r in reasons}
    cap = counts.get("cap_reasons") or []
    if "max_duration" in cap and "discovery" not in have:
        reasons.append({"stage": "discovery", "kind": TIME_LIMIT,
                        "message": "Discovery stopped when the run time limit was reached."})
    rec = reconcile_cases(counts)
    ne_time = rec["not_executed_reasons"].get(TIME_LIMIT, 0)
    if ne_time and "execution" not in have:
        reasons.append({"stage": "execution", "kind": TIME_LIMIT,
                        "message": f"{ne_time} planned test execution(s) not started: time limit reached."})
    if rec["pending"] and "execution" not in have:
        reasons.append({"stage": "execution", "kind": TIME_LIMIT,
                        "message": f"{rec['pending']} planned test execution(s) not run yet; resume to continue."})
        have.add("execution")
    if rec["unaccounted"] and rec["unaccounted"] > 0 and "execution" not in have:
        reasons.append({"stage": "execution", "kind": "unfinished",
                        "message": f"{rec['unaccounted']} planned test execution(s) have no recorded result."})
    total, done = counts.get("audits_total"), counts.get("audits_done")
    if total is not None and _i(done) < _i(total) and "audit" not in have:
        skipped = _i(total) - _i(done)
        reasons.append({"stage": "audit", "kind": counts.get("audits_skip_reason") or TIME_LIMIT,
                        "message": f"{skipped} of {_i(total)} planned page audits did not run"
                                   + (" (time limit reached)." if (counts.get("audits_skip_reason") or TIME_LIMIT) == TIME_LIMIT else ".")})
    return reasons


def derive_outcome(status: str, counts: dict | None) -> tuple[str, list[dict]]:
    """Return (outcome, reasons). Outcome is the run status, except that a
    'completed' run with unfinished selected stages is reported as 'partial'."""
    counts = counts or {}
    if status in ("queued", "running", "paused"):
        return status, []
    reasons = incomplete_reasons(counts)
    if status == "completed" and reasons:
        return "partial", reasons
    return status, reasons


def scope_summary(counts: dict) -> dict:
    """Separate full-site discovery from the deliberately selected scope."""
    return {
        "discovered": _i(counts.get("pages_discovered")),
        "crawled": _i(counts.get("pages_crawled")),
        "failed": _i(counts.get("pages_failed")),
        "excluded": _i(counts.get("pages_skipped")),
        "limit_skipped": _i(counts.get("pages_capped")),
        "cap_reasons": counts.get("cap_reasons") or [],
    }
