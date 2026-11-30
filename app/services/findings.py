"""Persist deduplicated defects as project findings with per-run occurrences."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Finding, FindingHistory, Occurrence, Project
from app.services.severity import classify, load_rules
from app.testing.defects import DedupedDefect

OPEN_STATUSES = {"New", "Confirmed", "Assigned", "In progress", "Reopened"}
STATUSES = ["New", "Confirmed", "Assigned", "In progress", "Resolved", "Reopened", "False positive", "Accepted"]


def next_key(db: Session, project_id: int, prefix: str, model, col) -> str:
    n = db.scalar(select(func.count()).select_from(model).where(model.project_id == project_id)) or 0
    while True:
        n += 1
        key = f"{prefix}-{n:04d}"
        if not db.scalar(select(model.id).where(model.project_id == project_id, col == key)):
            return key


def persist_findings(db: Session, project: Project, run_id: int, defects: list[DedupedDefect],
                     occurrence_cap: int = 200) -> dict:
    rules = load_rules(db, project.org_id)
    new = recurring = reopened = 0
    ids: list[int] = []
    now = datetime.now(timezone.utc)
    for d in defects:
        f = db.scalar(select(Finding).where(Finding.project_id == project.id, Finding.fingerprint == d.fingerprint))
        if f is None:
            sev, why = classify(rules, d.category, d.subtype, d.impact, d.source)
            first = d.occurrences[0]
            f = Finding(project_id=project.id, key=next_key(db, project.id, "DEF", Finding, Finding.key), fingerprint=d.fingerprint,
                        title=d.title[:500], description=d.description, category=d.category, subtype=d.subtype or "",
                        severity=sev, severity_rule=why, confidence=d.confidence, source=d.source, status="New",
                        wcag=d.wcag, identity=d.identity[:2000], signature=d.signature[:500], first_run_id=run_id,
                        last_run_id=run_id, detected_at=now, occurrence_count=0,
                        expected=_expected(d.category), actual=d.description[:2000],
                        reproduction_steps=[f"Open {first.page_url} in {first.browser or 'a browser'} at viewport {first.viewport or 'any'}.",
                                            _repro_hint(d)])
            db.add(f)
            db.flush()
            new += 1
        else:
            recurring += 1
            if f.status == "Resolved":
                db.add(FindingHistory(finding_id=f.id, field="status", old_value="Resolved", new_value="Reopened",
                                      note=f"Defect observed again in run #{run_id}"))
                f.status = "Reopened"
                f.resolved_at = None
                reopened += 1
            f.last_run_id = run_id
            f.confidence = max(f.confidence, d.confidence)
            if not f.severity_overridden:
                sev, why = classify(rules, d.category, d.subtype, d.impact, d.source)
                f.severity, f.severity_rule = sev, why
        for o in d.occurrences[:occurrence_cap]:
            db.add(Occurrence(finding_id=f.id, run_id=run_id, page_url=o.page_url, browser=o.browser, viewport=o.viewport,
                              element=o.element, detail=o.detail, evidence_ids=o.evidence_ids))
        f.occurrence_count = (f.occurrence_count or 0) + min(len(d.occurrences), occurrence_cap)
        ids.append(f.id)
    db.flush()
    return {"new": new, "recurring": recurring, "reopened": reopened, "finding_ids": ids}


def _expected(category: str) -> str:
    return {
        "failed_asset": "All referenced resources load successfully (HTTP 2xx/3xx).",
        "broken_link": "Internal links lead to pages that load successfully.",
        "navigation_failure": "The page loads with a non-error HTTP status.",
        "failed_api_request": "Data requests succeed.",
        "js_error": "No uncaught JavaScript exceptions occur.",
        "layout": "Content fits the viewport without overlap, clipping or off-screen controls.",
        "accessibility": "Content satisfies the automated accessibility rule.",
        "performance": "Lab metric within the 'good' or 'needs improvement' range.",
        "functional": "The test case's expected result is met.",
        "visual_regression": "Rendering matches the approved baseline within the threshold.",
        "broken_image": "Images render.",
    }.get(category, "No defect observed.")


def _repro_hint(d: DedupedDefect) -> str:
    o = d.occurrences[0]
    if d.category in ("failed_asset", "failed_api_request", "network_failure"):
        return f"Open browser developer tools (Network tab) and observe the request to {d.identity}."
    if d.category == "js_error":
        return "Open the browser console and observe the uncaught exception after load."
    if d.category in ("layout", "broken_image") and o.element:
        return f"Inspect element {o.element} at the listed viewport."
    if d.category == "accessibility" and o.element:
        return f"Run axe-core or inspect element {o.element}."
    if d.category == "functional":
        return "Execute the linked test case steps."
    return "Observe the behaviour described."
