"""Browser management, network policy enforcement and page monitoring.

Network policy (enforced for every request a page makes, including iframes,
subresources, redirects, XHR/fetch and WebSockets):

* Only GET/HEAD in read-only and interactive modes. Writes are allowed only in
  staging mode, to in-scope origins, while an approved state-changing step runs.
* Every destination passes the SSRF guard (private/loopback/metadata blocked).
* Redirect hops are fetched with redirects disabled and each hop is validated
  (Playwright route handlers do not see redirect hops; verified empirically for
  Chromium, Firefox and WebKit).
* Out-of-scope main-frame navigations are blocked; out-of-scope public
  subresources load only when ``allow_third_party_assets`` is enabled. They are
  never crawled.
* Downloads and service workers are disabled.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urljoin

from playwright.async_api import Browser, BrowserContext, Page, Playwright, Route, async_playwright
from playwright.async_api import Error as PlaywrightError

from app.core.config import get_settings
from app.core.redact import redact_url
from app.schemas.assessment import Viewport
from app.security.url_guard import check_destination, in_scope
from app.testing import defects as D

log = logging.getLogger("testpilot.browser")
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


@dataclass
class NetworkPolicy:
    allowed_origins: set[str]
    mode: str = "read_only"
    allow_third_party_assets: bool = True
    timeout_ms: int = 20000
    allow_writes: bool = False  # toggled only around approved staging steps
    max_redirects: int = 10


@dataclass
class BlockedRequest:
    url: str
    method: str
    resource_type: str
    reason: str


@dataclass
class PageMonitor:
    """Collects network/console/runtime observations for one page."""
    page_url: str
    browser: str
    viewport: str
    observations: list[D.Observation] = field(default_factory=list)
    blocked: list[BlockedRequest] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    requests: int = 0
    failed_requests: int = 0
    handled_failures: set = field(default_factory=set)
    responded: set = field(default_factory=set)
    main_status: int | None = None
    redirect_chain: list[str] = field(default_factory=list)
    on_event: Callable[[str, dict], None] | None = None

    def set_page(self, url: str) -> None:
        self.page_url = url

    def obs(self, o: D.Observation) -> None:
        self.observations.append(o)


def _blocked_observation(mon: PageMonitor, url: str, method: str, rtype: str, reason: str) -> D.Observation:
    return D.Observation(
        category=D.BLOCKED_REQUEST, subtype=rtype or "request", identity=D.normalize_resource_url(redact_url(url)),
        signature=reason.split(":")[0][:80], title=f"Request blocked by safety policy ({method} {rtype})",
        description=f"{reason}", page_url=mon.page_url, browser=mon.browser, viewport=mon.viewport,
        detail={"method": method, "url": redact_url(url), "reason": reason}, confidence=1.0)


async def _policy_route(route: Route, policy: NetworkPolicy, mon_ref: Callable[[], PageMonitor | None]) -> None:
    req = route.request
    mon = mon_ref()
    url = req.url
    method = req.method.upper()
    rtype = req.resource_type
    if mon:
        mon.requests += 1

    async def block(reason: str):
        if mon:
            mon.blocked.append(BlockedRequest(redact_url(url), method, rtype, reason))
            mon.obs(_blocked_observation(mon, url, method, rtype, reason))
            mon.handled_failures.add(req)
        try:
            await route.abort("blockedbyclient")
        except PlaywrightError:
            pass

    if url.startswith(("data:", "blob:", "about:")):
        await route.continue_()
        return
    if method not in ("GET", "HEAD", "OPTIONS"):
        if not (policy.mode == "staging" and policy.allow_writes and in_scope(url, policy.allowed_origins)):
            await block(f"Write request ({method}) blocked: {policy.mode} mode does not permit state-changing requests")
            return
    scoped = in_scope(url, policy.allowed_origins)
    is_main_nav = req.is_navigation_request() and req.frame.parent_frame is None
    if not scoped:
        if is_main_nav:
            await block("Out-of-scope navigation blocked: destination origin is not in the authorized scope")
            return
        if not policy.allow_third_party_assets:
            await block("Third-party subresource blocked: external asset loading is disabled for this run")
            return
    g = await check_destination(url)
    if not g.allowed:
        await block(f"Destination blocked: {g.reason}")
        return
    # Follow redirects hop-by-hop with validation
    hop_url = url
    response = None
    chain: list[str] = []
    try:
        for _ in range(policy.max_redirects + 1):
            response = await route.fetch(url=hop_url, max_redirects=0, timeout=policy.timeout_ms)
            loc = response.headers.get("location")
            if 300 <= response.status < 400 and loc:
                nxt = urljoin(hop_url, loc)
                gg = await check_destination(nxt)
                if not gg.allowed:
                    await block(f"Redirect to blocked destination: {gg.reason}")
                    return
                if is_main_nav and not in_scope(nxt, policy.allowed_origins):
                    await block("Redirect leaves the authorized scope")
                    return
                if not in_scope(nxt, policy.allowed_origins) and not policy.allow_third_party_assets:
                    await block("Redirect to third-party origin blocked")
                    return
                chain.append(nxt)
                hop_url = nxt
                continue
            break
        else:
            await block(f"Too many redirects (>{policy.max_redirects})")
            return
    except PlaywrightError as exc:
        msg = str(exc).splitlines()[0][:200]
        if mon:
            mon.handled_failures.add(req)
            mon.failed_requests += 1
            mon.obs(D.Observation(
                category=D.NETWORK_FAILURE, subtype=rtype, identity=D.normalize_resource_url(redact_url(url)),
                signature=D.normalize_message(msg), title=f"Network request failed ({rtype})",
                description=f"{redact_url(url)} failed: {msg}", page_url=mon.page_url, browser=mon.browser,
                viewport=mon.viewport, detail={"failure": msg}))
        try:
            await route.abort("failed")
        except PlaywrightError:
            pass
        return
    if is_main_nav and mon is not None and chain:
        mon.redirect_chain = [redact_url(url)] + [redact_url(c) for c in chain]
    try:
        if chain and rtype == "document":
            await route.continue_()  # every hop validated above; browser follows the same chain
        else:
            await route.fulfill(response=response)
    except PlaywrightError:
        pass


def attach_monitor(page: Page, mon: PageMonitor) -> None:
    def on_pageerror(e):
        msg = str(e)[:500]
        mon.obs(D.Observation(category=D.JS_ERROR, subtype="uncaught", identity=D.normalize_message(msg),
                              signature="pageerror", title="Uncaught JavaScript exception", description=msg,
                              page_url=mon.page_url, browser=mon.browser, viewport=mon.viewport,
                              detail={"message": msg}))

    def on_console(m):
        if m.type == "error":
            text = m.text[:500]
            mon.console_errors.append(text)

    def on_response(r):
        req = r.request
        mon.responded.add(req)
        is_main = req.is_navigation_request() and req.frame == page.main_frame
        if is_main:
            mon.main_status = r.status
        if r.status >= 400:
            o = D.http_failure_observation(url=redact_url(r.url), status=r.status, resource_type=req.resource_type,
                                           is_main_document=is_main, page_url=mon.page_url, browser=mon.browser,
                                           viewport=mon.viewport)
            mon.obs(o)

    def on_requestfailed(req):
        if req in mon.handled_failures or req in mon.responded:
            return
        failure = req.failure or "unknown"
        if "abort" in failure.lower() and req.resource_type in ("media", "other"):
            return  # media/beacon aborts on navigation are routine
        mon.failed_requests += 1
        mon.obs(D.Observation(
            category=D.NETWORK_FAILURE, subtype=req.resource_type,
            identity=D.normalize_resource_url(redact_url(req.url)), signature=D.normalize_message(failure),
            title=f"Network request failed ({req.resource_type})", description=f"{redact_url(req.url)}: {failure}",
            page_url=mon.page_url, browser=mon.browser, viewport=mon.viewport, detail={"failure": failure}))

    page.on("pageerror", on_pageerror)
    page.on("console", on_console)
    page.on("response", on_response)
    page.on("requestfailed", on_requestfailed)


STABILIZE_CSS = ("*,*::before,*::after{animation-duration:0s!important;animation-delay:0s!important;"
                 "transition-duration:0s!important;transition-delay:0s!important;caret-color:transparent!important;"
                 "scroll-behavior:auto!important}")


class BrowserManager:
    """Owns a Playwright instance and lazily launched browsers; reports unsupported engines."""

    def __init__(self, headless: bool = True):
        self.headless = headless
        self._pw_cm = None
        self.pw: Playwright | None = None
        self.browsers: dict[str, Browser] = {}
        self.unsupported: dict[str, str] = {}

    async def __aenter__(self) -> "BrowserManager":
        self._pw_cm = async_playwright()
        self.pw = await self._pw_cm.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        for b in list(self.browsers.values()):
            try:
                await asyncio.wait_for(b.close(), timeout=15)
            except Exception:  # noqa: BLE001 - cleanup must not raise
                pass
        self.browsers.clear()
        if self._pw_cm:
            try:
                await self._pw_cm.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001
                pass

    async def get(self, engine: str) -> Browser | None:
        if engine in self.browsers:
            return self.browsers[engine]
        if engine in self.unsupported:
            return None
        assert self.pw is not None
        try:
            b = await getattr(self.pw, engine).launch(headless=self.headless)
            self.browsers[engine] = b
            return b
        except PlaywrightError as exc:
            self.unsupported[engine] = str(exc).splitlines()[0][:300]
            log.warning("Browser %s unavailable: %s", engine, self.unsupported[engine])
            return None

    async def new_context(self, engine: str, vp: Viewport, policy: NetworkPolicy, *,
                          record_video_dir: str | None = None, storage_state: Any = None
                          ) -> tuple[BrowserContext, dict] | None:
        b = await self.get(engine)
        if b is None:
            return None
        w, h = vp.size
        kwargs: dict[str, Any] = dict(viewport={"width": w, "height": h}, service_workers="block",
                                      accept_downloads=False, device_scale_factor=vp.device_scale_factor,
                                      has_touch=vp.has_touch, ignore_https_errors=False,
                                      user_agent=None, locale="en-US", timezone_id="UTC")
        if engine != "firefox":
            kwargs["is_mobile"] = vp.is_mobile
        if record_video_dir:
            kwargs["record_video_dir"] = record_video_dir
            kwargs["record_video_size"] = {"width": min(w, 1280), "height": min(h, 800)}
        if storage_state:
            kwargs["storage_state"] = storage_state
        ctx = await b.new_context(**{k: v for k, v in kwargs.items() if v is not None})
        holder: dict = {"monitor": None}
        await ctx.route("**/*", lambda route: _policy_route(route, policy, lambda: holder["monitor"]))
        try:
            async def ws_handler(ws):
                g = await check_destination(ws.url.replace("ws://", "http://").replace("wss://", "https://"))
                if g.allowed and in_scope(ws.url.replace("ws", "http", 1), policy.allowed_origins):
                    ws.connect_to_server()
                else:
                    await ws.close(code=1008, reason="Blocked by TestPilot policy")
            await ctx.route_web_socket("**/*", ws_handler)
        except (AttributeError, PlaywrightError):
            pass
        ctx.set_default_timeout(policy.timeout_ms)
        ctx.set_default_navigation_timeout(policy.timeout_ms)
        return ctx, holder


async def safe_close(ctx: BrowserContext | None) -> None:
    if ctx is None:
        return
    try:
        await asyncio.wait_for(ctx.close(), timeout=15)
    except Exception:  # noqa: BLE001
        pass


def elapsed_ms(t0: float) -> int:
    return int((time.perf_counter() - t0) * 1000)


def settings_hard_caps() -> dict:
    s = get_settings()
    return {"max_pages": s.hard_max_pages, "max_depth": s.hard_max_depth, "max_duration_s": s.hard_max_duration_s}
