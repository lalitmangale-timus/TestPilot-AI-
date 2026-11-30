"""Original single-page, three-viewport POC scan (``POST /api/scan``).

Preserved for backwards compatibility and repaired:
* UTF-8 safe output (see app.main for HTML charset handling)
* deduplicated ``defects`` list with occurrence counts per viewport
* separate categories for navigation failures, failed assets, failed API
  requests, network failures, blocked requests and JS errors
* bounded retries/timeouts and guaranteed browser/context cleanup
The original response keys ``url``, ``devices`` and ``findings`` are unchanged.
"""
from __future__ import annotations

import asyncio
import base64
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import async_playwright

from app.security.url_guard import check_destination
from app.testing import defects as D

LEGACY_VIEWPORTS = [("Desktop", 1440, 900), ("Tablet", 768, 1024), ("Mobile", 390, 844)]
NAV_TIMEOUT_MS = 20000
NAV_RETRIES = 1

INVENTORY_JS = """() => ({
  title: document.title,
  width: document.documentElement.scrollWidth,
  links: [...document.querySelectorAll('a[href]')].map(a => a.href).filter(x => /^https?:/.test(x)),
  buttons: document.querySelectorAll('button,[role=button],input[type=submit],input[type=button]').length,
  forms: document.forms.length,
  brokenImages: [...document.images].filter(i => i.complete && !i.naturalWidth && i.currentSrc).map(i => i.currentSrc).slice(0, 20)
})"""

SEVERITY = {
    D.NAVIGATION_FAILURE: "High",
    D.FAILED_ASSET: "Medium",
    D.FAILED_API: "Medium",
    D.NETWORK_FAILURE: "Low",
    D.BLOCKED_REQUEST: "Informational",
    D.JS_ERROR: "Medium",
    D.BROKEN_IMAGE: "Low",
    D.LAYOUT: "Medium",
}


async def _scan_viewport(browser, url: str, name: str, w: int, h: int, observations: list[D.Observation]) -> dict[str, Any] | None:
    ctx = await browser.new_context(viewport={"width": w, "height": h}, service_workers="block", accept_downloads=False)
    try:
        async def route_handler(route):
            r = route.request
            if r.method not in ("GET", "HEAD"):
                observations.append(D.Observation(
                    category=D.BLOCKED_REQUEST, subtype="method", identity=D.normalize_resource_url(r.url),
                    signature=f"blocked {r.method}", title=f"Blocked non-GET request ({r.method})",
                    description="Read-only mode blocks state-changing request methods.",
                    page_url=url, browser="chromium", viewport=name, detail={"method": r.method}))
                await route.abort("blockedbyclient")
                return
            g = await check_destination(r.url)
            if not g.allowed:
                observations.append(D.Observation(
                    category=D.BLOCKED_REQUEST, subtype="destination", identity=D.normalize_resource_url(r.url),
                    signature="blocked destination", title="Blocked request to non-public destination",
                    description=g.reason, page_url=url, browser="chromium", viewport=name))
                await route.abort("blockedbyclient")
                return
            await route.continue_()

        await ctx.route("**/*", route_handler)
        page = await ctx.new_page()
        responded: set = set()  # requests that received an HTTP response

        def on_pageerror(e):
            msg = str(e)[:350]
            observations.append(D.Observation(
                category=D.JS_ERROR, subtype="uncaught", identity=D.normalize_message(msg), signature="pageerror",
                title="JavaScript exception", description=msg, page_url=url, browser="chromium", viewport=name,
                detail={"message": msg}))

        def on_response(r):
            req = r.request
            responded.add(req)
            if r.status >= 400:
                is_main = req.is_navigation_request() and req.frame == page.main_frame
                observations.append(D.http_failure_observation(
                    url=r.url, status=r.status, resource_type=req.resource_type, is_main_document=is_main,
                    page_url=url, browser="chromium", viewport=name))

        def on_requestfailed(req):
            failure = req.failure or "unknown"
            if req in responded:
                return  # HTTP error already recorded from the response; avoid double counting
            if "BLOCKED_BY_CLIENT" in failure.upper() or "blockedbyclient" in failure.lower():
                return  # already logged as blocked by policy
            observations.append(D.Observation(
                category=D.NETWORK_FAILURE, subtype=req.resource_type, identity=D.normalize_resource_url(req.url),
                signature=D.normalize_message(failure), title=f"Network request failed ({req.resource_type})",
                description=f"{req.url} failed: {failure}", page_url=url, browser="chromium", viewport=name,
                detail={"failure": failure}))

        page.on("pageerror", on_pageerror)
        page.on("response", on_response)
        page.on("requestfailed", on_requestfailed)

        response = None
        last_exc: Exception | None = None
        for attempt in range(NAV_RETRIES + 1):
            try:
                response = await page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                last_exc = None
                break
            except PlaywrightError as exc:
                last_exc = exc
                if attempt < NAV_RETRIES:
                    await asyncio.sleep(1.0)
        if last_exc is not None:
            observations.append(D.Observation(
                category=D.NAVIGATION_FAILURE, subtype="timeout_or_error", identity=D.normalize_resource_url(url),
                signature=D.normalize_message(str(last_exc)), title="Navigation failed",
                description=str(last_exc)[:350], page_url=url, browser="chromium", viewport=name))
            return None
        await page.wait_for_timeout(800)
        data = await page.evaluate(INVENTORY_JS)
        status = response.status if response else None
        if data["width"] > w + 4:
            observations.append(D.Observation(
                category=D.LAYOUT, subtype="horizontal_overflow", identity=D.normalize_resource_url(url),
                signature="horizontal-overflow", title="Horizontal overflow",
                description=f"Document is {data['width']} px wide on a {w} px viewport (review needed).",
                page_url=url, browser="chromium", viewport=name, detail={"scroll_width": data["width"], "viewport_width": w}))
        for src in data["brokenImages"]:
            observations.append(D.Observation(
                category=D.BROKEN_IMAGE, identity=D.normalize_resource_url(src), signature="naturalWidth=0",
                title="Image failed to render", description=f"Image failed to load: {src}",
                page_url=url, browser="chromium", viewport=name))
        shot = base64.b64encode(await page.screenshot(type="jpeg", quality=65, timeout=10000)).decode()
        return {"device": name, "width": w, "height": h, "status": status, "title": data["title"],
                "links": len(set(data["links"])), "links_capped": False, "buttons": data["buttons"],
                "forms": data["forms"], "screenshot": shot}
    finally:
        try:
            await ctx.close()
        except PlaywrightError:
            pass


async def legacy_scan(url: str) -> dict[str, Any]:
    observations: list[D.Observation] = []
    results: list[dict[str, Any]] = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            for name, w, h in LEGACY_VIEWPORTS:
                try:
                    r = await _scan_viewport(browser, url, name, w, h, observations)
                    if r:
                        results.append(r)
                except PlaywrightError as exc:
                    observations.append(D.Observation(
                        category=D.NAVIGATION_FAILURE, subtype="capture", identity=D.normalize_resource_url(url),
                        signature="capture-error", title="Navigation or capture failed",
                        description=str(exc)[:350], page_url=url, browser="chromium", viewport=name))
        finally:
            await browser.close()

    deduped = D.deduplicate(observations)
    # Backwards compatible flat findings list (one entry per occurrence, as before)
    findings = []
    for o in observations:
        findings.append({"device": o.viewport, "severity": SEVERITY.get(o.category, "Low"),
                         "category": o.category, "message": f"{o.title}: {o.description}" if o.description else o.title,
                         "fingerprint": o.fingerprint})
    defects = []
    for d in deduped:
        item = d.to_dict()
        item["severity"] = SEVERITY.get(d.category, "Low")
        defects.append(item)
    defects.sort(key=lambda x: ["Critical", "High", "Medium", "Low", "Informational"].index(x["severity"]))
    return {
        "url": url,
        "devices": results,
        "findings": findings,
        "defects": defects,
        "summary": {
            "viewports_captured": len(results),
            "occurrences": len(observations),
            "unique_defects": len(deduped),
            "note": "Limited single-page checks; this is not a full QA pass.",
        },
    }
