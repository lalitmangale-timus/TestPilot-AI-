"""Per page x browser x viewport audit: responsive/layout, screenshots, accessibility, performance."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from playwright.async_api import Error as PlaywrightError

from app.accessibility.axe import axe_observations, run_axe, summarize
from app.core.redact import redact_url
from app.performance.metrics import apply_profile, finalize, perf_observations
from app.schemas.assessment import AssessmentConfig, Viewport
from app.testing import defects as D
from app.testing.browser import STABILIZE_CSS, BrowserManager, NetworkPolicy, PageMonitor, attach_monitor, safe_close
from app.testing.page_scripts import LAYOUT_AUDIT_JS, PERF_COLLECT_JS, PERF_INIT_JS
from app.visual.compare import annotate, blank_regions

MAX_FULLPAGE_HEIGHT = 16000

LAYOUT_META = {
    "horizontal_overflow": ("Horizontal overflow", 1.0),
    "overlap": ("Overlapping text elements (suspected)", 0.7),
    "clipping": ("Clipped content", 0.6),
    "offscreen_control": ("Interactive control outside the viewport", 0.8),
    "invisible_control": ("Focusable control is invisible", 0.5),
    "small_touch_target": ("Touch target smaller than 24x24 px", 0.9),
    "distorted_image": ("Distorted image aspect ratio", 0.6),
    "unusable_menu": ("Navigation menu unusable at this viewport", 0.6),
}


@dataclass
class AuditOutput:
    page_url: str
    browser: str
    viewport: str
    status: int | None = None
    observations: list[D.Observation] = field(default_factory=list)
    viewport_png: bytes | None = None
    fullpage_png: bytes | None = None
    annotated_png: bytes | None = None
    layout_issues: list[dict] = field(default_factory=list)
    document_size: dict = field(default_factory=dict)
    a11y: dict | None = None
    a11y_engine: str | None = None
    perf_metrics: dict | None = None
    perf_unavailable: list[str] = field(default_factory=list)
    perf_profile: dict = field(default_factory=dict)
    error: str | None = None
    console_errors: list[str] = field(default_factory=list)


def layout_observations(issues: list[dict], page_url: str, browser: str, vp: Viewport) -> list[D.Observation]:
    out = []
    for it in issues:
        t = it["type"]
        if t == "truncation_ellipsis":
            continue  # intentional truncation via text-overflow:ellipsis
        if t == "broken_image":
            src = it["detail"].get("src", "")
            out.append(D.Observation(category=D.BROKEN_IMAGE, subtype="image", identity=D.normalize_resource_url(src),
                                     signature="naturalWidth=0", title="Image failed to render",
                                     description=f"Image {redact_url(src)} did not render (alt='{it['detail'].get('alt', '')}').",
                                     page_url=page_url, browser=browser, viewport=vp.name, element=it.get("selector"),
                                     detail={**it["detail"], "rect": it.get("rect")}))
            continue
        title, conf = LAYOUT_META.get(t, (t.replace("_", " ").capitalize(), 0.5))
        d = it.get("detail") or {}
        if t == "horizontal_overflow":
            culprits = ", ".join(f"{c['selector']} ({c['width']}px)" for c in d.get("culprits", [])[:3])
            desc = f"Document is {d.get('scroll_width')}px wide on a {d.get('viewport_width')}px viewport." + (
                f" Widest elements: {culprits}." if culprits else "")
            identity = f"{page_url}|overflow"
        elif t == "overlap":
            desc = f"'{d.get('text_a')}' ({it['selector']}) overlaps '{d.get('text_b')}' ({d.get('other_selector')}) by {int(d.get('overlap_ratio', 0) * 100)}%."
            identity = f"{page_url}|{it['selector']}|{d.get('other_selector')}"
        elif t == "small_touch_target":
            desc = f"Control {it['selector']} is {d.get('width')}x{d.get('height')}px (WCAG 2.5.8 minimum 24x24)."
            identity = f"{page_url}|{it['selector']}"
        elif t == "offscreen_control":
            desc = f"Control '{d.get('text', '')}' ({it['selector']}) spans {d.get('left')}..{d.get('right')}px on a {d.get('viewport_width')}px viewport."
            identity = f"{page_url}|{it['selector']}"
        else:
            desc = f"{title}: {it['selector']} {d}"[:500]
            identity = f"{page_url}|{it['selector']}"
        out.append(D.Observation(category=D.LAYOUT, subtype=t, identity=identity, signature=t, title=title, description=desc,
                                 page_url=page_url, browser=browser, viewport=vp.name, element=it.get("selector"),
                                 detail={**d, "rect": it.get("rect")}, confidence=conf,
                                 wcag=["2.5.8"] if t == "small_touch_target" else []))
    return out


async def audit_page(bm: BrowserManager, cfg: AssessmentConfig, url: str, engine: str, vp: Viewport, *,
                     do_layout: bool, do_a11y: bool, do_perf: bool, do_screens: bool, storage_state=None) -> AuditOutput:
    out = AuditOutput(url, engine, vp.name)
    policy = NetworkPolicy(set(cfg.allowed_origins), mode=cfg.mode, allow_third_party_assets=cfg.allow_third_party_assets,
                           timeout_ms=cfg.page_timeout_ms)
    res = await bm.new_context(engine, vp, policy, storage_state=storage_state)
    if res is None:
        out.error = f"Browser {engine} unavailable: {bm.unsupported.get(engine, '')}"
        return out
    ctx, holder = res
    mon = PageMonitor(url, engine, vp.name)
    holder["monitor"] = mon
    try:
        if do_perf:
            await ctx.add_init_script(PERF_INIT_JS)
        page = await ctx.new_page()
        attach_monitor(page, mon)
        if do_perf:
            out.perf_profile = await apply_profile(ctx, page, engine, cfg.performance)
        try:
            resp = await page.goto(url, wait_until="load", timeout=cfg.page_timeout_ms)
        except PlaywrightError as exc:
            out.error = str(exc).splitlines()[0][:300]
            out.observations.extend(mon.observations)
            return out
        out.status = resp.status if resp else mon.main_status
        await page.wait_for_timeout(1000 if do_perf else 400)
        if do_perf:
            try:
                raw = await page.evaluate(PERF_COLLECT_JS)
                out.perf_metrics, out.perf_unavailable = finalize(raw, engine)
                out.observations.extend(perf_observations(out.perf_metrics, url, engine, vp.name, "playwright-lab"))
            except PlaywrightError as exc:
                out.perf_metrics, out.perf_unavailable = None, ["all"]
                out.error = f"Performance collection failed: {str(exc)[:200]}"
        if do_screens or do_layout:
            try:
                await page.add_style_tag(content=STABILIZE_CSS)
                await page.evaluate("() => document.fonts ? document.fonts.ready.then(() => true) : true")
                await page.evaluate("() => window.scrollTo(0, 0)")
                await page.wait_for_timeout(200)
            except PlaywrightError:
                pass
        if do_layout:
            lay = await page.evaluate(LAYOUT_AUDIT_JS, {"touch": vp.has_touch or vp.is_mobile})
            out.layout_issues = lay["issues"]
            out.document_size = lay["document"]
            out.observations.extend(layout_observations(lay["issues"], url, engine, vp))
        if do_screens:
            out.viewport_png = await page.screenshot(type="png", timeout=15000)
            if cfg.capture_full_page and (out.document_size.get("height") or 0) <= MAX_FULLPAGE_HEIGHT:
                try:
                    out.fullpage_png = await page.screenshot(type="png", full_page=True, timeout=20000)
                except PlaywrightError:
                    out.fullpage_png = None
            base_img = out.fullpage_png or out.viewport_png
            if out.fullpage_png:
                for br in blank_regions(out.fullpage_png, vp.size[1]):
                    out.layout_issues.append({"type": "blank_region", "selector": "page", "rect": br, "detail": br})
                    out.observations.append(D.Observation(
                        category=D.LAYOUT, subtype="blank_region", identity=f"{url}|blank|{br['y'] // 100}",
                        signature="blank_region", title="Unexpected blank region (suspected)",
                        description=f"Uniform band {br['h']}px tall at y={br['y']} between content (image heuristic).",
                        page_url=url, browser=engine, viewport=vp.name, detail=br, confidence=0.4))
            boxes = [{**(i.get("rect") or {}), "label": i["type"]} for i in out.layout_issues
                     if i.get("rect") and i["type"] != "truncation_ellipsis"]
            if boxes and base_img:
                if not out.fullpage_png:
                    boxes = [b for b in boxes if b.get("y", 0) < vp.size[1]]
                if boxes:
                    out.annotated_png = await asyncio.to_thread(annotate, base_img, boxes)
        if do_a11y:
            try:
                r = await run_axe(page)
                out.a11y = summarize(r)
                out.a11y_engine = f"axe-core {r.get('version')}"
                out.observations.extend(axe_observations(r, url, engine, vp.name))
            except PlaywrightError as exc:
                out.error = f"axe-core failed: {str(exc).splitlines()[0][:200]}"
        out.observations.extend(mon.observations)
        out.console_errors = mon.console_errors[:20]
        return out
    finally:
        await safe_close(ctx)
