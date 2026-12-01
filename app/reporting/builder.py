"""Report generation: PDF, Excel, HTML, JSON, CSV and JUnit XML.

All values are taken from persisted results; nothing is synthesised. HTML is
autoescaped, spreadsheet cells are protected against formula injection, and
report files are stored under the project's storage with opaque ids.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.redact import redact_obj
from app.models import (AccessibilityResult, Evidence, Finding, Occurrence, Organization, PageRecord, PerformanceResult,
                        Project, Report, Run, TestCase, TestExecution, VisualComparison, new_uuid)
from app.services.evidence import read_evidence

TEMPLATES = Path(__file__).parent / "templates"
SEV_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Informational": 4}
FORMATS = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
           "html": "text/html; charset=utf-8", "json": "application/json", "csv": "text/csv; charset=utf-8",
           "junit": "application/xml"}
EXT = {"junit": "xml"}
METHODOLOGY = [
    "Scope validation against the project's authorized websites and network safety policy (SSRF protection).",
    "Bounded same-origin crawl (links, sitemap.xml, redirects, SPA routes) with page/depth/duration limits.",
    "Structured test cases from deterministic rules and, when enabled, AI agents; every step schema-validated and policy-gated.",
    "Browser execution with Playwright in isolated contexts per test; read-only mode blocks write requests and form submissions.",
    "Responsive/layout checks via DOM/CSS geometry, screenshots per viewport, OpenCV image analysis and visual baselines.",
    "Automated accessibility checks with axe-core (subset of WCAG; not a certification).",
    "Lab performance metrics via browser Performance APIs (and Lighthouse when enabled); not real-user field data.",
    "Defects deduplicated by stable fingerprint; occurrences preserved per page, browser and viewport.",
]


def safe_cell(v: Any) -> Any:
    """Neutralise spreadsheet formula injection (=, +, -, @, tab, CR)."""
    if isinstance(v, str) and v and v[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _iso(dt):
    return dt.isoformat(timespec="seconds") if dt else None


def collect(db: Session, project: Project, run: Run | None, template: str = "technical") -> dict:
    org = db.get(Organization, project.org_id)
    if run is not None:
        fids = db.scalars(select(Occurrence.finding_id).where(Occurrence.run_id == run.id).distinct()).all()
        findings = db.scalars(select(Finding).where(Finding.id.in_(fids))).all()
    else:
        findings = db.scalars(select(Finding).where(Finding.project_id == project.id)).all()
    findings = sorted(findings, key=lambda f: (SEV_ORDER.get(f.severity, 9), f.key))
    occ_q = select(Occurrence).where(Occurrence.finding_id.in_([f.id for f in findings]))
    if run is not None:
        occ_q = occ_q.where(Occurrence.run_id == run.id)
    occ_by: dict[int, list[Occurrence]] = {}
    for o in db.scalars(occ_q):
        occ_by.setdefault(o.finding_id, []).append(o)
    defects = []
    for f in findings:
        occ = occ_by.get(f.id, [])
        defects.append({
            "key": f.key, "title": f.title, "severity": f.severity, "status": f.status, "category": f.category,
            "subtype": f.subtype, "confidence": round(f.confidence, 2), "source": f.source, "description": f.description,
            "severity_rule": f.severity_rule, "expected": f.expected, "actual": f.actual,
            "reproduction_steps": f.reproduction_steps, "possible_cause": f.possible_cause,
            "possible_cause_source": f.possible_cause_source, "recommendation": f.recommendation, "wcag": f.wcag,
            "occurrences": len(occ), "pages": sorted({o.page_url for o in occ})[:20],
            "browsers": sorted({o.browser for o in occ if o.browser}), "viewports": sorted({o.viewport for o in occ if o.viewport}),
            "evidence_ids": [e for o in occ for e in (o.evidence_ids or [])][:3],
            "first_detected": _iso(f.detected_at),
        })
    execs, pages, a11y, perf, visual = [], [], [], [], []
    if run is not None:
        cases = {c.id: c for c in db.scalars(select(TestCase).where(TestCase.project_id == project.id))}
        for e in db.scalars(select(TestExecution).where(TestExecution.run_id == run.id).order_by(TestExecution.id)):
            c = cases.get(e.case_id)
            execs.append({"case": c.key if c else e.case_id, "title": c.title if c else "", "category": c.category if c else "",
                          "source": c.source if c else "", "status": e.status, "reason": e.reason, "browser": e.browser,
                          "viewport": e.viewport, "duration_ms": e.duration_ms, "expected": c.expected_result if c else "",
                          "actual": e.actual_result, "expectation_basis": c.expectation_basis if c else ""})
        pages = [{"url": p.url, "status": p.status_code, "title": p.title, "state": p.crawl_state, "reason": p.skip_reason,
                  "depth": p.depth, "via": p.discovered_via} for p in db.scalars(select(PageRecord).where(PageRecord.run_id == run.id))]
        a11y = [{"page": r.page_url, "browser": r.browser, "viewport": r.viewport, "violations": r.violations, "passes": r.passes,
                 "incomplete": r.incomplete, "by_impact": r.by_impact, "engine": r.engine}
                for r in db.scalars(select(AccessibilityResult).where(AccessibilityResult.run_id == run.id))]
        perf = [{"page": r.page_url, "browser": r.browser, "viewport": r.viewport, "source": r.source, "metrics": r.metrics,
                 "unavailable": r.unavailable} for r in db.scalars(select(PerformanceResult).where(PerformanceResult.run_id == run.id))]
        visual = [{"page": v.page_url, "browser": v.browser, "viewport": v.viewport, "result": v.result,
                   "pixel_diff_ratio": v.pixel_diff_ratio, "ssim": v.ssim}
                  for v in db.scalars(select(VisualComparison).where(VisualComparison.run_id == run.id))]
    summary = (run.summary or {}) if run else {}
    stats = summary.get("stats", {})
    by_sev: dict[str, int] = {}
    for d in defects:
        by_sev[d["severity"]] = by_sev.get(d["severity"], 0) + 1
    exec_counts: dict[str, int] = {}
    for e in execs:
        exec_counts[e["status"]] = exec_counts.get(e["status"], 0) + 1
    cfg = (run.config if run else {}) or {}
    limitations = list((summary.get("report") or {}).get("limitations") or [])
    if run and (run.counts or {}).get("crawl_capped"):
        limitations.insert(0, f"Crawl capped by {', '.join((run.counts or {}).get('cap_reasons') or ['limits'])}; coverage is partial.")
    outcome = run.status if run else None
    if run:
        from app.services.run_outcome import derive_outcome, reconcile_cases
        outcome, reasons = derive_outcome(run.status, run.counts or {})
        for i, rr in enumerate(reasons):
            limitations.insert(i, f"Incomplete {rr['stage']}: {rr['message']}")
        rec = reconcile_cases(run.counts or {})
        if rec["planned"]:
            limitations.append(f"Test runs: {rec['pass_fail']} pass/fail outcomes of {rec['planned']} planned; "
                               f"{rec['not_executed']} not executed, {rec['blocked']} blocked, {rec['manual']} need manual verification.")
        rc = run.counts or {}
        if rec["pending"]:
            limitations.append(f"{rec['pending']} planned test execution(s) were not run in this attempt; the scan can be resumed.")
        if rc.get("executions_omitted"):
            limitations.append(f"{rc['executions_omitted']} lower-priority execution(s) were not scheduled (execution budget).")
        for trap, n in (rc.get("crawl_traps") or {}).items():
            limitations.append(f"Crawler-trap protection ({trap.replace('_', ' ')}): {n} URL(s) not followed.")
        from sqlalchemy import func as _f
        from app.models import AgentRun as _AR
        fb = db.scalar(select(_f.count()).select_from(_AR).where(_AR.run_id == run.id, _AR.is_fallback.is_(True))) or 0
        if fb:
            limitations.append(f"{fb} AI step(s) used labelled rule-based fallbacks (no provider, paused agent, GPU/timeout or invalid output).")
        auto = (run.counts or {}).get("automation_errors") or rec["failure_kinds"].get("automation")
        if auto:
            limitations.append(f"{auto} failed test(s) were automation problems (element could not be located); "
                               "they are inconclusive and not reported as website defects.")
    for s in (summary.get("skipped_checks") or [])[:15]:
        limitations.append(f"Not tested: {s['check']} ({s['reason']})")
    branding = org.branding or {}
    return redact_obj({
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "template": template, "organization": org.name, "branding": {"primary_color": branding.get("primary_color", "#3b5bdb"),
                                                                       "logo_evidence_id": branding.get("logo_evidence_id"),
                                                                       "report_title": branding.get("report_title")},
        "project": {"id": project.id, "name": project.name, "description": project.description},
        "run": ({"id": run.id, "status": outcome, "trigger": run.trigger, "started_at": _iso(run.started_at),
                 "finished_at": _iso(run.finished_at), "counts": run.counts, "error": run.error} if run else None),
        "scope": {"start_url": cfg.get("start_url"), "allowed_origins": cfg.get("allowed_origins"), "mode": cfg.get("mode"),
                  "max_pages": cfg.get("max_pages"), "max_depth": cfg.get("max_depth"), "excluded_patterns": cfg.get("excluded_patterns")},
        "environment": {"browsers": cfg.get("browsers"), "viewports": [f"{v['name']} {v['width']}x{v['height']}" for v in cfg.get("viewports", [])],
                        "categories": cfg.get("categories"), "testpilot_version": "1.0.0"},
        "methodology": METHODOLOGY,
        "executive_summary": (summary.get("report") or {}).get("executive_summary"),
        "technical_summary": (summary.get("report") or {}).get("technical_summary"),
        "summary_source": summary.get("report_source"),
        "recommendations": (summary.get("report") or {}).get("recommendations") or [],
        "limitations": limitations,
        "defects": defects, "defects_by_severity": by_sev, "executions": execs, "execution_counts": exec_counts,
        "pages": pages, "accessibility": a11y, "performance": perf, "visual": visual,
        "regression": summary.get("regression"),
        "coverage": {"pages_crawled": stats.get("pages_crawled") or (run.counts or {}).get("pages_crawled") if run else None,
                     "pages_discovered": (run.counts or {}).get("pages_discovered") if run else None,
                     "cases_total": (run.counts or {}).get("cases_total") if run else None,
                     "executed": exec_counts.get("Passed", 0) + exec_counts.get("Failed", 0)},
    }, redact_emails=False)


def render_html(data: dict) -> bytes:
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))
    return env.get_template("report.html.j2").render(d=data).encode("utf-8")


def render_json(data: dict) -> bytes:
    return json.dumps(data, indent=2, ensure_ascii=False, default=str).encode("utf-8")


def render_csv(data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["key", "title", "severity", "status", "category", "subtype", "confidence", "source", "occurrences", "pages",
            "browsers", "viewports", "description", "expected", "actual", "recommendation", "severity_rule"]
    w.writerow(cols)
    for d in data["defects"]:
        w.writerow([safe_cell("; ".join(map(str, d[c])) if isinstance(d[c], list) else d[c]) for c in cols])
    return ("﻿" + buf.getvalue()).encode("utf-8")  # BOM so Excel opens UTF-8 correctly


def render_xlsx(data: dict) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    rows = [["TestPilot AI report", data["project"]["name"]], ["Organization", data["organization"]],
            ["Generated", data["generated_at"]], ["Run", data["run"]["id"] if data["run"] else "project-wide"],
            ["Start URL", data["scope"]["start_url"]], ["Mode", data["scope"]["mode"]],
            ["Executive summary", data.get("executive_summary") or ""], ["Summary source", data.get("summary_source") or ""]]
    rows += [[f"Defects - {k}", v] for k, v in data["defects_by_severity"].items()]
    rows += [[f"Executions - {k}", v] for k, v in data["execution_counts"].items()]
    for r in rows:
        ws.append([safe_cell(x) for x in r])
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 100
    ws["A1"].font = Font(bold=True, size=14)

    def sheet(name, cols, items):
        s = wb.create_sheet(name)
        s.append(cols)
        for c in s[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="2F4B7C")
        for it in items:
            s.append([safe_cell("; ".join(map(str, v)) if isinstance(v, list) else (json.dumps(v) if isinstance(v, dict) else v))
                      for v in it])
        for i, _ in enumerate(cols, 1):
            s.column_dimensions[s.cell(1, i).column_letter].width = 22
        s.freeze_panes = "A2"
        return s

    sheet("Defects", ["Key", "Title", "Severity", "Status", "Category", "Confidence", "Source", "Occurrences", "Pages",
                      "Browsers", "Viewports", "Description", "Recommendation", "Severity rule"],
          [[d["key"], d["title"], d["severity"], d["status"], d["category"], d["confidence"], d["source"], d["occurrences"],
            d["pages"], d["browsers"], d["viewports"], d["description"], d["recommendation"], d["severity_rule"]] for d in data["defects"]])
    sheet("Test results", ["Case", "Title", "Status", "Reason", "Browser", "Viewport", "Duration ms", "Source", "Expectation"],
          [[e["case"], e["title"], e["status"], e["reason"], e["browser"], e["viewport"], e["duration_ms"], e["source"],
            e["expectation_basis"]] for e in data["executions"]])
    sheet("Pages", ["URL", "HTTP", "Title", "State", "Reason", "Depth", "Discovered via"],
          [[p["url"], p["status"], p["title"], p["state"], p["reason"], p["depth"], p["via"]] for p in data["pages"]])
    sheet("Accessibility", ["Page", "Browser", "Viewport", "Violation nodes", "Passes", "Needs review", "By impact", "Engine"],
          [[a["page"], a["browser"], a["viewport"], a["violations"], a["passes"], a["incomplete"], a["by_impact"], a["engine"]] for a in data["accessibility"]])
    sheet("Performance", ["Page", "Browser", "Viewport", "Source", "LCP ms", "CLS", "FCP ms", "TBT ms", "Load ms", "Requests", "Transfer bytes", "Unavailable"],
          [[p["page"], p["browser"], p["viewport"], p["source"], p["metrics"].get("lcp_ms"), p["metrics"].get("cls"),
            p["metrics"].get("fcp_ms"), p["metrics"].get("tbt_ms"), p["metrics"].get("load_ms"), p["metrics"].get("request_count"),
            p["metrics"].get("transfer_bytes"), p["unavailable"]] for p in data["performance"]])
    lim = wb.create_sheet("Limitations")
    for l in data["limitations"]:
        lim.append([safe_cell(l)])
    lim.column_dimensions["A"].width = 140
    for s in wb.worksheets:
        for row in s.iter_rows():
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def render_pdf(data: dict, db: Session | None = None) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
                                    TableStyle)

    def P(text, style):
        return Paragraph(xml_escape(str(text or "")).replace("\n", "<br/>"), style)

    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, leading=9.5)
    h1, h2 = ss["Title"], ss["Heading2"]
    color = colors.HexColor(data["branding"].get("primary_color") or "#3b5bdb")
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"TestPilot AI report - {data['project']['name']}", author="TestPilot AI")
    el: list = []
    logo_id = data["branding"].get("logo_evidence_id")
    if logo_id and db is not None:
        ev = db.get(Evidence, logo_id)
        if ev:
            try:
                el.append(Image(io.BytesIO(read_evidence(ev)), width=40 * mm, height=14 * mm, kind="proportional"))
            except Exception:  # noqa: BLE001
                pass
    el += [P(data["branding"].get("report_title") or "Software Quality Assessment", h1),
           P(f"{data['organization']} - {data['project']['name']}", ss["Heading3"]),
           P(f"Generated {data['generated_at']} UTC" + (f" - Run #{data['run']['id']} ({data['run']['status']})" if data["run"] else ""), body),
           Spacer(1, 6)]

    def table(rows, widths=None, font=8):
        t = Table(rows, colWidths=widths, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), color), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("FONTSIZE", (0, 0), (-1, -1), font), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c9d1dc")),
                               ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f4f6fa")])]))
        return t

    el.append(P("Executive summary", h2))
    el.append(P(data.get("executive_summary") or "No summary available for this report.", body))
    if data.get("summary_source"):
        el.append(P(f"Summary source: {data['summary_source']}", small))
    el.append(P("Scope and environment", h2))
    sc, env = data["scope"], data["environment"]
    el.append(table([["Item", "Value"], ["Start URL", P(sc.get("start_url"), small)], ["Authorized origins", P(", ".join(sc.get("allowed_origins") or []), small)],
                     ["Mode", sc.get("mode")], ["Limits", f"max pages {sc.get('max_pages')}, max depth {sc.get('max_depth')}"],
                     ["Browsers", ", ".join(env.get("browsers") or [])], ["Viewports", P(", ".join(env.get("viewports") or []), small)],
                     ["Categories", P(", ".join(env.get("categories") or []), small)]], [45 * mm, 130 * mm]))
    el.append(P("Methodology", h2))
    for m in data["methodology"]:
        el.append(P("- " + m, small))
    el.append(P("Results summary", h2))
    sev_rows = [["Severity", "Unique defects"]] + [[k, str(v)] for k, v in sorted(data["defects_by_severity"].items(), key=lambda x: SEV_ORDER.get(x[0], 9))]
    ex_rows = [["Test status", "Executions"]] + [[k, str(v)] for k, v in data["execution_counts"].items()]
    el.append(Table([[table(sev_rows, [40 * mm, 30 * mm]), table(ex_rows, [50 * mm, 30 * mm])]], colWidths=[85 * mm, 90 * mm]))
    if data.get("regression"):
        rc = data["regression"]["counts"]
        el.append(P("Regression versus previous run", h2))
        el.append(P(data["regression"].get("narrative") or "", body))
        el.append(table([["New", "No longer observed", "Recurring", "Visual changes"],
                         [rc.get("new"), rc.get("resolved"), rc.get("recurring"), rc.get("visual_changed")]]))
    el.append(PageBreak())
    el.append(P("Unique defect register", h2))
    rows = [["Key", "Severity", "Title", "Category", "Occ.", "Status"]]
    for d in data["defects"][:300]:
        rows.append([d["key"], d["severity"], P(d["title"], small), d["category"], str(d["occurrences"]), d["status"]])
    el.append(table(rows, [18 * mm, 20 * mm, 78 * mm, 28 * mm, 12 * mm, 20 * mm], font=7.5))
    el.append(P("Defect details (Critical/High/Medium)", h2))
    for d in [x for x in data["defects"] if x["severity"] in ("Critical", "High", "Medium")][:40]:
        block = [P(f"{d['key']} [{d['severity']}] {d['title']}", ss["Heading4"]), P(d["description"], small),
                 P(f"Affected: {', '.join(d['pages'][:5])} | {', '.join(d['browsers'])} | {', '.join(d['viewports'])} | {d['occurrences']} occurrence(s)", small),
                 P(f"Severity rationale: {d['severity_rule']}", small)]
        if d.get("recommendation"):
            block.append(P(f"Recommendation ({d.get('possible_cause_source') or 'rule'}; suggestion, not confirmed): {d['recommendation']}", small))
        if db is not None and d.get("evidence_ids"):
            ev = db.get(Evidence, d["evidence_ids"][0])
            if ev and ev.mime.startswith("image/"):
                try:
                    from app.visual.compare import thumbnail
                    img = thumbnail(read_evidence(ev), 900, 60)
                    block.append(Image(io.BytesIO(img), width=110 * mm, height=60 * mm, kind="proportional"))
                except Exception:  # noqa: BLE001
                    pass
        el.append(KeepTogether(block))
        el.append(Spacer(1, 4))
    if data["executions"]:
        el.append(PageBreak())
        el.append(P("Functional test results", h2))
        rows = [["Case", "Title", "Status", "Browser/viewport", "Reason"]]
        for e in data["executions"][:400]:
            rows.append([str(e["case"]), P(e["title"], small), e["status"], f"{e['browser']} {e['viewport']}", P(e["reason"][:200], small)])
        el.append(table(rows, [16 * mm, 62 * mm, 22 * mm, 30 * mm, 46 * mm], font=7))
    if data["accessibility"]:
        el.append(P("Accessibility (automated, axe-core)", h2))
        el.append(P("Automated checks cover a subset of WCAG 2.2 success criteria and do not certify compliance.", small))
        rows = [["Page", "Viewport", "Violation nodes", "Needs review", "Passes"]]
        for a in data["accessibility"][:100]:
            rows.append([P(a["page"], small), a["viewport"], str(a["violations"]), str(a["incomplete"]), str(a["passes"])])
        el.append(table(rows, [80 * mm, 30 * mm, 25 * mm, 20 * mm, 20 * mm]))
    if data["performance"]:
        el.append(P("Performance (lab data)", h2))
        rows = [["Page", "Source", "LCP ms", "CLS", "FCP ms", "TBT ms", "Requests"]]
        fmt = lambda v: "n/a" if v is None else str(v)  # noqa: E731
        for p in data["performance"][:100]:
            m = p["metrics"]
            rows.append([P(p["page"], small), p["source"], fmt(m.get("lcp_ms")), fmt(m.get("cls")), fmt(m.get("fcp_ms")),
                         fmt(m.get("tbt_ms")), fmt(m.get("request_count"))])
        el.append(table(rows, [62 * mm, 30 * mm, 16 * mm, 14 * mm, 16 * mm, 16 * mm, 18 * mm]))
        el.append(P("n/a = not measurable in this browser/source; values are never estimated.", small))
    el.append(P("Recommendations", h2))
    for r in data["recommendations"] or ["No recommendations recorded."]:
        el.append(P("- " + r, body))
    el.append(P("Coverage and limitations", h2))
    cov = data["coverage"]
    el.append(P(f"Pages crawled: {cov.get('pages_crawled')} of {cov.get('pages_discovered')} discovered; "
                f"test cases: {cov.get('cases_total')}; executed (pass/fail): {cov.get('executed')}.", body))
    for l in data["limitations"]:
        el.append(P("- " + l, small))
    doc.build(el)
    return buf.getvalue()


def render_junit(data: dict) -> bytes:
    ex = data["executions"]
    failures = sum(1 for e in ex if e["status"] == "Failed")
    skipped = sum(1 for e in ex if e["status"] not in ("Passed", "Failed"))
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuite name="TestPilot AI - {xml_escape(data["project"]["name"])}" tests="{len(ex)}" failures="{failures}" skipped="{skipped}">']
    for e in ex:
        name = xml_escape(f"{e['case']} {e['title']} [{e['browser']} {e['viewport']}]", {'"': "&quot;"})
        out.append(f'  <testcase classname="testpilot.{xml_escape(e["category"] or "functional")}" name="{name}" time="{e["duration_ms"] / 1000:.3f}">')
        if e["status"] == "Failed":
            out.append(f'    <failure message="{xml_escape(e["reason"][:300], {chr(34): "&quot;"})}">{xml_escape(e["actual"] or "")}</failure>')
        elif e["status"] != "Passed":
            out.append(f'    <skipped message="{xml_escape((e["status"] + ": " + e["reason"])[:300], {chr(34): "&quot;"})}"/>')
        out.append("  </testcase>")
    out.append("</testsuite>")
    return "\n".join(out).encode("utf-8")


def build_report(db: Session, project: Project, run: Run | None, fmt: str, template: str, user_id: int | None) -> Report:
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported format {fmt}")
    data = collect(db, project, run, template)
    content = {"html": render_html, "json": render_json, "csv": render_csv, "xlsx": render_xlsx, "junit": render_junit}.get(fmt)
    blob = render_pdf(data, db) if fmt == "pdf" else content(data)  # type: ignore[misc]
    rid = new_uuid()
    rel = Path("reports") / str(project.id) / f"{rid}.{EXT.get(fmt, fmt)}"
    path = get_settings().storage_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    rep = Report(id=rid, project_id=project.id, run_id=run.id if run else None, format=fmt, template=template,
                 rel_path=rel.as_posix(), size_bytes=len(blob), created_by_id=user_id)
    db.add(rep)
    db.flush()
    return rep


def report_path(rep: Report) -> Path:
    root = get_settings().storage_dir.resolve()
    p = (root / rep.rel_path).resolve()
    if root not in p.parents:
        raise PermissionError("Report path escapes storage")
    return p
