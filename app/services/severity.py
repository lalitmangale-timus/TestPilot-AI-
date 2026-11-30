"""Explainable, editable severity rules.

Rules are evaluated top to bottom; the first match wins. Organizations can
override the list via the ``severity_rules`` app setting. Not every 404 is
severe: missing images are Low, missing scripts Medium (impact unverified).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppSetting

SEVERITIES = ["Critical", "High", "Medium", "Low", "Informational"]

DEFAULT_RULES: list[dict] = [
    {"match": {"category": "navigation_failure", "subtype": "start_page"}, "severity": "Critical",
     "why": "The assessment start page itself failed to load."},
    {"match": {"category": "navigation_failure"}, "severity": "High", "why": "An in-scope page failed to load or returned an HTTP error."},
    {"match": {"category": "layout", "subtype": "unusable_menu"}, "severity": "High", "why": "Navigation menu has no visible items or toggle at this viewport."},
    {"match": {"category": "functional"}, "severity": "High", "why": "An executed test case did not meet its expected outcome."},
    {"match": {"category": "broken_link"}, "severity": "Medium", "why": "An internal link leads to an error page (user dead end)."},
    {"match": {"category": "failed_asset", "subtype": "script"}, "severity": "Medium",
     "why": "A JavaScript file failed to load; dependent features may break. Functional impact not verified automatically."},
    {"match": {"category": "failed_asset", "subtype": "stylesheet"}, "severity": "Medium", "why": "A stylesheet failed to load; layout may degrade."},
    {"match": {"category": "failed_asset", "subtype": "image"}, "severity": "Low", "why": "An image failed to load; mostly cosmetic."},
    {"match": {"category": "failed_asset"}, "severity": "Low", "why": "A secondary resource failed to load."},
    {"match": {"category": "failed_api_request"}, "severity": "Medium", "why": "A data request failed; dynamic content may be missing."},
    {"match": {"category": "js_error"}, "severity": "Medium", "why": "Uncaught JavaScript exception; scripted behaviour after the error may not run."},
    {"match": {"category": "layout", "subtype": "horizontal_overflow"}, "severity": "Medium", "why": "Page scrolls horizontally at this viewport."},
    {"match": {"category": "layout", "subtype": "offscreen_control"}, "severity": "Medium", "why": "An interactive control renders outside the viewport."},
    {"match": {"category": "layout", "subtype": "overlap"}, "severity": "Medium", "why": "Text elements overlap (suspected; verify it is not an intended overlay)."},
    {"match": {"category": "layout"}, "severity": "Low", "why": "Layout heuristic finding."},
    {"match": {"category": "accessibility", "impact": "critical"}, "severity": "High", "why": "axe-core impact 'critical'."},
    {"match": {"category": "accessibility", "impact": "serious"}, "severity": "Medium", "why": "axe-core impact 'serious'."},
    {"match": {"category": "accessibility", "impact": "moderate"}, "severity": "Low", "why": "axe-core impact 'moderate'."},
    {"match": {"category": "accessibility"}, "severity": "Informational", "why": "axe-core impact 'minor' or unspecified."},
    {"match": {"category": "performance"}, "severity": "Medium", "why": "Lab metric in the 'poor' range."},
    {"match": {"category": "visual_regression"}, "severity": "Medium", "why": "Rendering differs from the approved baseline; may be intended."},
    {"match": {"category": "broken_image"}, "severity": "Low", "why": "Image failed to render."},
    {"match": {"category": "network_failure"}, "severity": "Low", "why": "Request failed without an HTTP response."},
    {"match": {"category": "ai_suspected_visual"}, "severity": "Low", "why": "AI-suspected visual issue (unconfirmed)."},
    {"match": {"category": "blocked_request"}, "severity": "Informational", "why": "Blocked by TestPilot safety policy; not a site defect by itself."},
    {"match": {}, "severity": "Low", "why": "Default rule."},
]


def load_rules(db: Session | None, org_id: int | None) -> list[dict]:
    if db is not None and org_id is not None:
        s = db.scalar(select(AppSetting).where(AppSetting.org_id == org_id, AppSetting.key == "severity_rules"))
        if s and isinstance(s.value, list) and s.value:
            return s.value
    return DEFAULT_RULES


def validate_rules(rules: list[dict]) -> str | None:
    if not isinstance(rules, list) or not rules or len(rules) > 200:
        return "Rules must be a non-empty list (max 200)."
    for r in rules:
        if not isinstance(r, dict) or r.get("severity") not in SEVERITIES or not isinstance(r.get("match", {}), dict):
            return f"Invalid rule: {r!r}"
        if set(r.get("match", {})) - {"category", "subtype", "impact", "source"}:
            return "Rule match keys must be among category, subtype, impact, source."
    return None


def classify(rules: list[dict], category: str, subtype: str = "", impact: str | None = None,
             source: str = "deterministic") -> tuple[str, str]:
    for r in rules:
        m = r.get("match", {})
        if all({"category": category, "subtype": subtype, "impact": impact, "source": source}.get(k) == v for k, v in m.items()):
            cond = ", ".join(f"{k}={v}" for k, v in m.items()) or "any"
            return r["severity"], f"Rule [{cond}] -> {r['severity']}: {r.get('why', '')}"
    return "Low", "No rule matched; defaulted to Low."
