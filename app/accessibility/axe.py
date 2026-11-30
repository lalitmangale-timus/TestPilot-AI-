"""Automated accessibility checks with axe-core.

Automated checks cover only a subset of WCAG; results never certify compliance.
Criteria are mapped from axe tags (e.g. ``wcag111`` -> 1.1.1) where axe supplies them.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from playwright.async_api import Page

from app.testing import defects as D

AXE_PATH = Path(__file__).parent / "vendor" / "axe.min.js"
WCAG_TAG = re.compile(r"^wcag(\d)(\d)(\d{1,2})$")
LEVEL_TAGS = {"wcag2a": "A", "wcag2aa": "AA", "wcag2aaa": "AAA", "wcag21a": "A", "wcag21aa": "AA",
              "wcag22a": "A", "wcag22aa": "AA"}
RUN_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"]

MANUAL_CHECKS = [
    "Keyboard-only navigation through all interactive flows (2.1.1, 2.1.2)",
    "Visible focus order and focus appearance (2.4.3, 2.4.7, 2.4.11)",
    "Meaningful alternative text quality, not just presence (1.1.1)",
    "Captions and audio description for media (1.2.x)",
    "Content reflow and zoom to 400% (1.4.10, 1.4.4)",
    "Error identification and suggestions in forms (3.3.1, 3.3.3)",
    "Screen reader announcement of dynamic content (4.1.3)",
    "Dragging movements and target size exceptions (2.5.7, 2.5.8)",
]


@lru_cache
def axe_source() -> str:
    return AXE_PATH.read_text(encoding="utf-8")


def axe_version() -> str:
    m = re.search(r"axe v([\d.]+)", axe_source()[:400])
    return m.group(1) if m else "unknown"


def wcag_criteria(tags: list[str]) -> list[str]:
    out = []
    for t in tags:
        m = WCAG_TAG.match(t)
        if m:
            out.append(f"{m.group(1)}.{m.group(2)}.{m.group(3)}")
    return sorted(set(out))


async def run_axe(page: Page) -> dict[str, Any]:
    await page.add_script_tag(content=axe_source())
    result = await page.evaluate(
        """async (tags) => {
            const r = await axe.run(document, { runOnly: { type: 'tag', values: tags }, resultTypes: ['violations', 'incomplete'] });
            const slim = (arr) => arr.map(v => ({ id: v.id, impact: v.impact, help: v.help, description: v.description,
                helpUrl: v.helpUrl, tags: v.tags,
                nodes: v.nodes.slice(0, 15).map(n => ({ target: n.target.join(' '), html: (n.html || '').slice(0, 300),
                    summary: (n.failureSummary || '').slice(0, 400) })), node_count: v.nodes.length }));
            return { violations: slim(r.violations), incomplete: slim(r.incomplete), passes: r.passes.length,
                     inapplicable: r.inapplicable.length, version: r.testEngine.version };
        }""",
        RUN_TAGS,
    )
    return result


IMPACT_ORDER = ["critical", "serious", "moderate", "minor"]


def axe_observations(result: dict, page_url: str, browser: str, viewport: str) -> list[D.Observation]:
    out: list[D.Observation] = []
    for v in result.get("violations", []):
        crit = wcag_criteria(v.get("tags", []))
        for n in v.get("nodes", []):
            out.append(D.Observation(
                category=D.ACCESSIBILITY, subtype=v["id"], identity=f"{v['id']}|{n['target']}|{page_url}",
                signature=v["id"], title=f"Accessibility: {v['help']}",
                description=f"{v['description']} Element: {n['target']}. {n['summary']}".strip(),
                page_url=page_url, browser=browser, viewport=viewport, element=n["target"],
                detail={"rule": v["id"], "impact": v.get("impact"), "help_url": v.get("helpUrl"), "html": n["html"],
                        "wcag": crit}, wcag=crit, impact=v.get("impact")))
    return out


def summarize(result: dict) -> dict:
    by_impact: dict[str, int] = {}
    for v in result.get("violations", []):
        by_impact[v.get("impact") or "unknown"] = by_impact.get(v.get("impact") or "unknown", 0) + v.get("node_count", 0)
    rules = [{"id": v["id"], "impact": v.get("impact"), "nodes": v.get("node_count", 0), "help": v.get("help"),
              "wcag": wcag_criteria(v.get("tags", [])), "kind": "violation"} for v in result.get("violations", [])]
    rules += [{"id": v["id"], "impact": v.get("impact"), "nodes": v.get("node_count", 0), "help": v.get("help"),
               "wcag": wcag_criteria(v.get("tags", [])), "kind": "needs_review"} for v in result.get("incomplete", [])]
    return {"violations": sum(v.get("node_count", 0) for v in result.get("violations", [])),
            "incomplete": len(result.get("incomplete", [])), "passes": result.get("passes", 0),
            "inapplicable": result.get("inapplicable", 0), "by_impact": by_impact, "rules": rules}
