"""Bounded same-origin crawler.

Discovers pages via navigation links, sitemap.xml (and robots.txt Sitemap lines),
redirects and SPA routes (history.pushState / hash routes). Enforces max pages,
depth, duration, delay, concurrency, timeouts, allowed origins, exclusion
patterns and the read-only state-changing URL filter. A capped crawl is
reported as capped, never as complete coverage.
"""
from __future__ import annotations

import asyncio
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin, urlsplit

from playwright.async_api import Error as PlaywrightError

from app.core.http import BlockedDestination, guarded_request
from app.core.redact import redact_url
from app.crawler.normalize import (is_excluded, is_state_changing_url, looks_like_document, normalize_url, pagination_index,
                                   template_key)

MAX_PAGINATION = 50  # deeper pagination is almost always a crawler trap (infinite listings / calendars)
from app.schemas.assessment import AssessmentConfig, Viewport
from app.security.url_guard import in_scope, origin_of
from app.testing import defects as D
from app.testing.browser import BrowserManager, NetworkPolicy, PageMonitor, attach_monitor, safe_close
from app.testing.page_scripts import INVENTORY_JS

SPA_HOOK_JS = """
(() => { if (window.__tpRoutes) return; window.__tpRoutes = [];
  const wrap = (fn) => function(state, title, url) { try { if (url) window.__tpRoutes.push(new URL(url, location.href).href); } catch (e) {} return fn.apply(this, arguments); };
  history.pushState = wrap(history.pushState); history.replaceState = wrap(history.replaceState); })();
"""

EmitFn = Callable[[str, str, dict], Awaitable[None]]


@dataclass
class CrawledPage:
    url: str
    normalized: str
    depth: int
    parent: str | None
    via: str
    state: str = "pending"  # crawled|failed|skipped|excluded|capped|out_of_scope
    reason: str | None = None
    status: int | None = None
    final_url: str | None = None
    title: str | None = None
    redirect_chain: list[str] = field(default_factory=list)
    inventory: dict[str, Any] = field(default_factory=dict)
    load_ms: int | None = None
    out_links: list[tuple[str, str, bool]] = field(default_factory=list)  # (url, text, in_scope)


@dataclass
class CrawlResult:
    pages: dict[str, CrawledPage]
    observations: list[D.Observation]
    capped: bool
    cap_reasons: list[str]
    sitemap_urls: int
    duration_s: float
    link_checks: dict[str, int]
    unsupported_browser: str | None = None

    @property
    def crawled(self) -> list[CrawledPage]:
        return [p for p in self.pages.values() if p.state == "crawled"]


def inventory_counts(inv: dict) -> dict[str, int]:
    keys = ["links", "buttons", "forms", "tabs", "dialogs", "details", "selects", "checkboxes", "radios", "navs",
            "disclosures", "pagination", "search", "uploads", "cookie"]
    out = {k: len(inv.get(k) or []) for k in keys}
    out["inputs"] = sum(len(f.get("inputs") or []) for f in inv.get("forms") or [])
    return out


async def fetch_sitemap_urls(start_url: str, allowed: set[str], limit: int = 500) -> list[str]:
    base = origin_of(start_url)
    candidates = [base + "/sitemap.xml"]
    try:
        r = await guarded_request("GET", base + "/robots.txt", max_bytes=200_000, timeout=10)
        if r.status == 200:
            for line in r.body.decode("utf-8", "replace").splitlines():
                if line.lower().startswith("sitemap:"):
                    u = urljoin(base + "/", line.split(":", 1)[1].strip())
                    if in_scope(u, allowed) and u not in candidates:
                        candidates.append(u)
    except (BlockedDestination, Exception):  # noqa: BLE001 - robots is optional
        pass
    urls: list[str] = []
    seen_maps: set[str] = set()
    queue = list(candidates)
    while queue and len(urls) < limit and len(seen_maps) < 10:
        sm = queue.pop(0)
        if sm in seen_maps:
            continue
        seen_maps.add(sm)
        try:
            r = await guarded_request("GET", sm, max_bytes=5_000_000, timeout=15)
        except (BlockedDestination, Exception):  # noqa: BLE001
            continue
        if r.status != 200 or not r.body:
            continue
        try:
            root = ET.fromstring(r.body)  # stdlib parser does not resolve external entities
        except ET.ParseError:
            continue
        tag = root.tag.split("}")[-1]
        for loc in root.iter():
            if loc.tag.split("}")[-1] == "loc" and loc.text:
                u = loc.text.strip()
                if not in_scope(u, allowed):
                    continue
                if tag == "sitemapindex":
                    queue.append(u)
                else:
                    urls.append(u)
                    if len(urls) >= limit:
                        break
    return urls


class Crawler:
    def __init__(self, cfg: AssessmentConfig, browsers: BrowserManager, emit: EmitFn,
                 is_cancelled: Callable[[], bool], deadline: float):
        self.cfg = cfg
        self.bm = browsers
        self.emit = emit
        self.is_cancelled = is_cancelled
        self.deadline = deadline
        self.allowed = set(cfg.allowed_origins)
        self.pages: dict[str, CrawledPage] = {}
        self.observations: list[D.Observation] = []
        self.cap_reasons: list[str] = []
        self._templates: dict[str, int] = {}
        self._content: dict[str, str] = {}
        self.trap_counts: dict[str, int] = {}
        self.queue: asyncio.Queue[CrawledPage] = asyncio.Queue()
        self.crawled_count = 0
        self.engine = cfg.browsers[0]
        self.vp: Viewport = cfg.viewports[0]
        self._lock = asyncio.Lock()

    def _filter(self, url: str) -> tuple[str, str | None]:
        """Return (state, reason) for a candidate URL."""
        if not in_scope(url, self.allowed):
            return "out_of_scope", "Origin is not in the authorized scope"
        if not looks_like_document(url):
            return "skipped", "Not an HTML document (file/asset link)"
        r = is_excluded(url, self.cfg.excluded_patterns)
        if r:
            return "excluded", r
        if self.cfg.mode != "staging" or not self.cfg.approve_state_changing:
            r = is_state_changing_url(url)
            if r:
                return "skipped", r + "; skipped in " + self.cfg.mode + " mode"
        return "pending", None

    async def _enqueue(self, url: str, depth: int, parent: str | None, via: str) -> CrawledPage | None:
        """Register a newly discovered in-scope URL. Returns the page if this call discovered it."""
        try:
            norm = normalize_url(url)
        except ValueError:
            return None
        async with self._lock:
            if norm in self.pages:
                return None
            state, reason = self._filter(norm)
            cp = CrawledPage(url=url, normalized=norm, depth=depth, parent=parent, via=via, state=state, reason=reason)
            if state == "out_of_scope":
                return None  # external links are recorded as edges, not pages
            self.pages[norm] = cp
            if state != "pending":
                await self.emit("page", f"Skipped {redact_url(norm)}: {reason}",
                                {"url": redact_url(norm), "state": state, "reason": reason,
                                 "parent": redact_url(parent) if parent else None, "depth": depth})
                return cp
            if depth > self.cfg.max_depth:
                cp.state, cp.reason = "capped", f"Depth {depth} exceeds max depth {self.cfg.max_depth}"
                return cp
            pi = pagination_index(norm)
            if pi is not None and pi > MAX_PAGINATION:
                cp.state, cp.reason = "capped", f"Pagination beyond page {MAX_PAGINATION} (likely crawler trap)"
                self._trap("pagination")
                return cp
            tk = template_key(norm)
            self._templates[tk] = self._templates.get(tk, 0) + 1
            trap_limit = max(50, self.cfg.pages_per_template * 10)
            if self._templates[tk] > trap_limit:
                cp.state, cp.reason = "capped", f"More than {trap_limit} URLs match pattern {tk} (likely crawler trap)"
                self._trap("url_pattern")
                return cp
            queued = sum(1 for p in self.pages.values() if p.state in ("pending", "crawling", "crawled", "failed"))
            if queued > self.cfg.max_pages:
                cp.state, cp.reason = "capped", f"Page limit ({self.cfg.max_pages}) reached"
                if "max_pages" not in self.cap_reasons:
                    self.cap_reasons.append("max_pages")
                return cp
        await self.queue.put(cp)
        return cp

    async def _visit(self, cp: CrawledPage) -> None:
        cp.state = "crawling"
        await self.emit("page", f"Crawling {redact_url(cp.normalized)}",
                        {"url": redact_url(cp.normalized), "state": "crawling", "parent": redact_url(cp.parent) if cp.parent else None,
                         "depth": cp.depth, "browser": self.engine, "viewport": self.vp.name})
        policy = NetworkPolicy(self.allowed, mode=self.cfg.mode, allow_third_party_assets=self.cfg.allow_third_party_assets,
                               timeout_ms=self.cfg.page_timeout_ms)
        res = await self.bm.new_context(self.engine, self.vp, policy)
        if res is None:
            cp.state, cp.reason = "failed", f"Browser {self.engine} unavailable"
            return
        ctx, holder = res
        mon = PageMonitor(cp.normalized, self.engine, self.vp.name)
        holder["monitor"] = mon
        try:
            await ctx.add_init_script(SPA_HOOK_JS)
            page = await ctx.new_page()
            attach_monitor(page, mon)
            t0 = time.perf_counter()
            resp = None
            last_exc = None
            for attempt in range(self.cfg.retries + 1):
                try:
                    resp = await page.goto(cp.url, wait_until="domcontentloaded", timeout=self.cfg.page_timeout_ms)
                    last_exc = None
                    break
                except PlaywrightError as exc:
                    last_exc = exc
                    if attempt < self.cfg.retries:
                        await asyncio.sleep(1.0)
            if last_exc is not None:
                msg = str(last_exc).splitlines()[0][:300]
                cp.state, cp.reason = "failed", msg
                blocked = next((b for b in mon.blocked if b.resource_type == "document"), None)
                if blocked:
                    cp.state, cp.reason = "skipped", blocked.reason
                else:
                    self.observations.append(D.Observation(
                        category=D.NAVIGATION_FAILURE, subtype="navigation_error",
                        identity=D.normalize_resource_url(cp.normalized), signature=D.normalize_message(msg),
                        title="Page failed to load", description=msg, page_url=cp.normalized,
                        browser=self.engine, viewport=self.vp.name))
                self.observations.extend(mon.observations)
                await self.emit("page", f"Failed {redact_url(cp.normalized)}: {cp.reason}",
                                {"url": redact_url(cp.normalized), "state": cp.state,
                                 "parent": redact_url(cp.parent) if cp.parent else None, "depth": cp.depth})
                return
            try:
                await page.wait_for_load_state("load", timeout=min(10000, self.cfg.page_timeout_ms))
            except PlaywrightError:
                pass
            await page.wait_for_timeout(500)
            cp.load_ms = int((time.perf_counter() - t0) * 1000)
            cp.status = resp.status if resp else mon.main_status
            cp.final_url = page.url
            cp.redirect_chain = mon.redirect_chain
            inv = await page.evaluate(INVENTORY_JS)
            routes = await page.evaluate("() => window.__tpRoutes || []")
            cp.inventory = inv
            cp.title = (inv.get("meta") or {}).get("title")
            cp.state = "crawled"
            self.crawled_count += 1
            # repeated content: same title and same outgoing links as a page already crawled (session ids, sort params ...)
            import hashlib
            sig = hashlib.sha1(((cp.title or "") + "|" + "|".join(sorted({l.get("href") or "" for l in inv.get("links", [])})[:200]))
                               .encode("utf-8", "replace")).hexdigest()
            dup_of = self._content.get(sig)
            if dup_of and dup_of != cp.normalized and inv.get("links"):
                cp.reason = f"Duplicate content of {dup_of}; its links were not followed again"
                self._trap("duplicate_content")
                inv = {**inv, "links": []}
            else:
                self._content.setdefault(sig, cp.normalized)
            self.observations.extend(mon.observations)
            final_norm = normalize_url(page.url)
            if final_norm != cp.normalized and final_norm not in self.pages:
                async with self._lock:
                    self.pages[final_norm] = CrawledPage(url=page.url, normalized=final_norm, depth=cp.depth,
                                                         parent=cp.normalized, via="redirect", state="crawled",
                                                         status=cp.status, title=cp.title, final_url=page.url,
                                                         inventory=inv, load_ms=cp.load_ms)
            children: list[CrawledPage] = []
            for link in inv.get("links", []):
                href = link.get("href") or ""
                if not href.startswith(("http://", "https://")):
                    continue
                scoped = in_scope(href, self.allowed)
                cp.out_links.append((href, (link.get("text") or "")[:200], scoped))
                if scoped:
                    child = await self._enqueue(href, cp.depth + 1, cp.normalized, "link")
                    if child is not None:
                        children.append(child)
            for r in list(routes) + list((inv.get("meta") or {}).get("hash_routes") or []):
                if in_scope(r, self.allowed):
                    child = await self._enqueue(r, cp.depth + 1, cp.normalized, "spa")
                    if child is not None:
                        children.append(child)
            counts = inventory_counts(inv)
            # Discovery edges are genuine: each child URL was first found on this page.
            await self.emit("page", f"Crawled {redact_url(cp.normalized)} (HTTP {cp.status}, {counts['links']} links, "
                                    f"{counts['buttons']} buttons, {counts['forms']} forms)",
                            {"url": redact_url(cp.normalized), "state": "crawled", "status": cp.status, "title": cp.title,
                             "counts": counts, "depth": cp.depth, "crawled": self.crawled_count,
                             "parent": redact_url(cp.parent) if cp.parent else None,
                             "children": [{"url": redact_url(c.normalized), "state": "queued" if c.state == "pending" else c.state}
                                          for c in children[:200]],
                             "children_total": len(children), "discovered": len(self.pages)})
        finally:
            await safe_close(ctx)

    async def _worker(self) -> None:
        while True:
            try:
                cp = await asyncio.wait_for(self.queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                if self._idle():
                    return
                continue
            try:
                if self.is_cancelled():
                    cp.state, cp.reason = "capped", "Run cancelled"
                    continue
                if time.monotonic() > self.deadline:
                    cp.state, cp.reason = "capped", "Crawl duration limit reached"
                    if "max_duration" not in self.cap_reasons:
                        self.cap_reasons.append("max_duration")
                    continue
                if self.cfg.request_delay_ms:
                    await asyncio.sleep(self.cfg.request_delay_ms / 1000)
                try:
                    await self._visit(cp)
                except Exception as exc:  # noqa: BLE001 - keep crawling other pages
                    cp.state, cp.reason = "failed", f"Unexpected crawler error: {exc.__class__.__name__}: {str(exc)[:200]}"
            finally:
                self.queue.task_done()

    def _trap(self, kind: str):
        self.trap_counts[kind] = self.trap_counts.get(kind, 0) + 1

    def _idle(self) -> bool:
        return self.queue.empty() and not any(p.state == "crawling" for p in self.pages.values())

    async def run(self) -> CrawlResult:
        t0 = time.monotonic()
        await self.emit("stage", "Discovery: crawling authorized scope", {"stage": "discovery"})
        await self._enqueue(self.cfg.start_url, 0, None, "start")
        for u in self.cfg.seed_urls:
            await self._enqueue(u, 0, None, "custom")
        sitemap_urls: list[str] = []
        if self.cfg.use_sitemap:
            try:
                sitemap_urls = await fetch_sitemap_urls(self.cfg.start_url, self.allowed)
            except Exception:  # noqa: BLE001
                sitemap_urls = []
            if sitemap_urls:
                await self.emit("log", f"sitemap.xml listed {len(sitemap_urls)} in-scope URLs", {"sitemap_urls": len(sitemap_urls)})
            for u in sitemap_urls:
                await self._enqueue(u, 1, None, "sitemap")
        if await self.bm.get(self.engine) is None:
            return CrawlResult(self.pages, self.observations, False, [], len(sitemap_urls), 0.0, {},
                               unsupported_browser=self.bm.unsupported.get(self.engine))
        workers = [asyncio.create_task(self._worker()) for _ in range(self.cfg.concurrency)]
        try:
            await asyncio.gather(*workers)
        finally:
            for w in workers:
                w.cancel()
        link_checks = await self._check_uncrawled_links()
        self._broken_link_observations()
        capped = bool(self.cap_reasons) or any(p.state == "capped" for p in self.pages.values())
        if any(p.state == "capped" and "Depth" in (p.reason or "") for p in self.pages.values()):
            self.cap_reasons.append("max_depth")
        return CrawlResult(self.pages, self.observations, capped, sorted(set(self.cap_reasons)), len(sitemap_urls),
                           time.monotonic() - t0, link_checks)

    async def _check_uncrawled_links(self, limit: int = 40) -> dict[str, int]:
        """Lightweight status check for in-scope links not rendered because of caps (never state-changing URLs)."""
        checked = ok = broken = 0
        for cp in list(self.pages.values()):
            if checked >= limit or time.monotonic() > self.deadline or self.is_cancelled():
                break
            if cp.state != "capped":
                continue
            try:
                r = await guarded_request("GET", cp.url, max_bytes=65536, timeout=10)
                checked += 1
                cp.status = r.status
                if r.status >= 400:
                    broken += 1
                else:
                    ok += 1
            except (BlockedDestination, Exception):  # noqa: BLE001
                continue
        return {"checked": checked, "ok": ok, "broken": broken}

    def _broken_link_observations(self) -> None:
        status_by_norm = {n: p.status for n, p in self.pages.items() if p.status}
        for cp in self.pages.values():
            for href, text, scoped in cp.out_links:
                if not scoped:
                    continue
                try:
                    n = normalize_url(href)
                except ValueError:
                    continue
                st = status_by_norm.get(n)
                if st and st >= 400:
                    self.observations.append(D.Observation(
                        category=D.BROKEN_LINK, subtype="internal", identity=n, signature=f"HTTP {st}",
                        title=f"Broken internal link (HTTP {st})",
                        description=f"Link '{text or n}' points to {redact_url(n)} which returned HTTP {st}.",
                        page_url=cp.normalized, browser=self.engine, viewport=self.vp.name,
                        element=f"a[href] '{text[:60]}'", detail={"target": redact_url(n), "status": st, "link_text": text}))


def path_key(url: str) -> str:
    p = urlsplit(url)
    return re.sub(r"/{2,}", "/", p.path or "/") + ("?" + p.query if p.query else "")
