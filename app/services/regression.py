"""Deterministic run-to-run regression comparison."""
from __future__ import annotations

from sqlalchemy import select

from app.database.session import session_scope
from app.models import Finding, Occurrence, PageRecord, Run, TestExecution, VisualComparison


def compare_runs(base_run_id: int, run_id: int) -> dict:
    with session_scope() as db:
        base = db.get(Run, base_run_id)
        cur = db.get(Run, run_id)
        if not base or not cur or base.project_id != cur.project_id:
            raise ValueError("Runs must exist and belong to the same project")

        def fset(rid):
            return set(db.scalars(select(Occurrence.finding_id).where(Occurrence.run_id == rid).distinct()))

        b, c = fset(base_run_id), fset(run_id)
        cur_pages = set(db.scalars(select(PageRecord.normalized_url).where(PageRecord.run_id == run_id,
                                                                            PageRecord.crawl_state == "crawled")))
        findings = {f.id: f for f in db.scalars(select(Finding).where(Finding.id.in_(b | c)))}

        def brief(fid):
            f = findings[fid]
            return {"id": f.id, "key": f.key, "title": f.title, "severity": f.severity, "category": f.category, "status": f.status}

        resolved, not_retested = [], []
        for fid in sorted(b - c):
            pages = set(db.scalars(select(Occurrence.page_url).where(Occurrence.finding_id == fid, Occurrence.run_id == base_run_id)))
            (resolved if not pages or pages & cur_pages else not_retested).append(brief(fid))

        def exec_map(rid):
            return {(e.case_id, e.browser, e.viewport): e.status for e in db.scalars(select(TestExecution).where(TestExecution.run_id == rid))}

        eb, ec = exec_map(base_run_id), exec_map(run_id)
        newly_failing = [k[0] for k, v in ec.items() if v == "Failed" and eb.get(k) == "Passed"]
        newly_passing = [k[0] for k, v in ec.items() if v == "Passed" and eb.get(k) == "Failed"]
        visual = [{"page_url": v.page_url, "browser": v.browser, "viewport": v.viewport, "pixel_diff_ratio": v.pixel_diff_ratio,
                   "ssim": v.ssim, "diff_evidence_id": v.diff_evidence_id, "current_evidence_id": v.current_evidence_id}
                  for v in db.scalars(select(VisualComparison).where(VisualComparison.run_id == run_id, VisualComparison.result == "changed"))]
        return {
            "base_run_id": base_run_id, "run_id": run_id,
            "counts": {"new": len(c - b), "resolved": len(resolved), "not_retested": len(not_retested),
                       "recurring": len(b & c), "newly_failing_tests": len(newly_failing),
                       "newly_passing_tests": len(newly_passing), "visual_changed": len(visual)},
            "new": [brief(f) for f in sorted(c - b)], "resolved": resolved, "not_retested": not_retested,
            "recurring": [brief(f) for f in sorted(b & c)], "newly_failing_case_ids": newly_failing,
            "newly_passing_case_ids": newly_passing, "visual_changes": visual,
        }
