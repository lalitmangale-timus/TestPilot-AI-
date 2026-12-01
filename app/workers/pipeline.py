"""Assessment pipeline.

scope validation -> discovery/crawl -> AI discovery & planning -> structured case
generation (deterministic + AI, validated) -> policy-gated execution ->
responsive/visual/accessibility/performance audits -> vision analysis ->
deduplication & finding persistence -> defect analysis -> regression ->
reporting. Progress is published as persisted run events; counts are real.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import time
import traceback
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.agents import agents as AG
from app.agents.providers import ProviderConfig
from app.core.crypto import decrypt_secret
from app.core.redact import redact_url
from app.crawler.crawler import Crawler, CrawlResult, inventory_counts, path_key
from app.crawler.normalize import normalize_url
from app.database.session import session_scope
from app.models import (AccessibilityResult, AIProvider, ElementRecord, Evidence, Finding, Occurrence, PageLink,
                        PageRecord, PerformanceResult, Project, Run, RunJob, TestCase, TestCaseVersion, TestExecution, TestPlan,
                        VisualBaseline, VisualComparison, Website)
from app.performance.metrics import run_lighthouse
from app.schemas.assessment import AssessmentConfig, StagingAuth
from app.security.url_guard import check_destination, in_scope
from app.services.events import forget_run, record_event
from app.services import jobs
from app.services.evidence import QuotaExceeded, read_evidence, save_evidence
from app.services.findings import next_key, persist_findings
from app.services.run_outcome import TIME_LIMIT, derive_outcome
from app.testing import defects as D
from app.testing import actions as A
from app.testing.audit import AuditOutput, audit_page
from app.testing.browser import BrowserManager
from app.testing.executor import BLOCKED, FAILED, MANUAL, NOT_EXECUTED, PASSED, SKIPPED, execute_case, staging_login
from app.testing.generator import generate_cases
from app.visual.compare import compare_images, thumbnail
from app.workers.queue import WORKER_ID

log = logging.getLogger("testpilot.pipeline")


class RunAborted(Exception):
    pass


# Friendly pipeline stages shown in the UI; each carries an explicit status so a
# finished run never implies that a stage ran when it was skipped or cut short.
STAGE_ORDER = ["scope", "discovery", "planning", "execution", "audit", "vision", "report"]


def _not_executed_kind(reason: str) -> str:
    r = (reason or "").lower()
    if "time limit" in r or "duration limit" in r or "time budget" in r:
        return TIME_LIMIT
    if "cancel" in r:
        return "cancelled"
    if "no executable steps" in r:
        return "no_steps"
    return "other"


class Pipeline:
    def __init__(self, run_id: int, transport: Any = None):
        self.run_id = run_id
        self.transport = transport  # optional httpx transport for AI provider tests
        self.observations: list[D.Observation] = []
        self.counts: dict[str, Any] = {}
        self.skipped_checks: list[dict] = []
        self._cancel_checked = 0.0
        self._cancelled = False
        self.case_results: dict[str, int] = {PASSED: 0, FAILED: 0, BLOCKED: 0, SKIPPED: 0, NOT_EXECUTED: 0, MANUAL: 0}
        self.stages: dict[str, dict] = {s: {"status": "pending"} for s in STAGE_ORDER}
        self.incomplete: list[dict] = []
        self.not_executed_reasons: dict[str, int] = {}
        self.failure_kinds: dict[str, int] = {}
        self._pause_req = False
        self._paused = False
        self._budget_hit: set[str] = set()
        self._bp_logged = False
        self._origin_locks: dict[str, asyncio.Lock] = {}
        self._origin_last: dict[str, float] = {}
        self._case_cache: dict[int, dict | None] = {}
        self.screens: list[tuple] = []  # (url, engine, viewport, evidence_id, layout issue count)
        self.quiet_events = False
        self.storage_state = self.healer = self.video_dir = None
        self.skipped_checks = []

    # ---- helpers -----------------------------------------------------------------
    async def emit(self, type_: str, message: str, data: dict | None = None, level: str = "info", stage: str | None = None):
        await asyncio.to_thread(record_event, self.run_id, type_, message, data or {}, level, stage, self.counts or None)

    def is_cancelled(self) -> bool:
        if self._cancelled:
            return True
        return self._flags()[0]

    def check_cancel(self):
        if self.is_cancelled():
            raise RunAborted("cancelled")

    def bump(self, key: str, n: int = 1):
        self.counts[key] = self.counts.get(key, 0) + n

    def set_stage(self, name: str, status: str, reason: str | None = None, **extra):
        """Record a stage's real status (pending|running|completed|partial|skipped|failed|cancelled)."""
        st: dict[str, Any] = {"status": status, **extra}
        if reason:
            st["reason"] = reason
        self.stages[name] = st
        self.counts["stages"] = {k: dict(v) for k, v in self.stages.items()}

    def add_incomplete(self, stage: str, kind: str, message: str):
        item = {"stage": stage, "kind": kind, "message": message}
        if item not in self.incomplete:
            self.incomplete.append(item)
        self.counts["incomplete_reasons"] = list(self.incomplete)

    # ---- main --------------------------------------------------------------------
    async def run(self) -> None:
        with session_scope() as db:
            run = db.get(Run, self.run_id)
            if run is None:
                return
            project = db.get(Project, run.project_id)
            self.project_id = project.id
            self.org_id = project.org_id
            self.cfg = AssessmentConfig.model_validate(run.config)
            self.secret_blob = run.secret_blob
            self.attempt = run.attempt or 1
            prev = dict(run.counts or {})
            self.checkpoint = dict(prev.get("checkpoint") or {})
            if self.checkpoint:  # resume: keep earlier counters and completed stage states
                self.counts = {k: v for k, v in prev.items() if k not in ("incomplete_reasons",)}
                for k, v in (prev.get("stages") or {}).items():
                    if v.get("status") == "completed":
                        self.stages[k] = dict(v)
                self.counts["stages"] = {k: dict(v) for k, v in self.stages.items()}
            websites = [(w.origin, w.environment, w.authorized_at is not None) for w in project.websites]
            run.status, run.stage = "running", "scope"
            run.started_at = run.started_at or datetime.now(timezone.utc)
            run.finished_at, run.pause_requested = None, False
            provider_row = db.get(AIProvider, self.cfg.ai.provider_id) if self.cfg.ai.provider_id else None
            self.provider_cfg = None
            # agents paused on the Agents page fall back to their labelled rule-based behaviour
            self.paused_agents = {a for a, on in ((provider_row.agents_enabled or {}) if provider_row else {}).items() if on is False}
            if provider_row and provider_row.org_id == project.org_id and provider_row.enabled \
                    and "ai_analysis" in self.cfg.categories:
                self.provider_cfg = ProviderConfig.from_model(provider_row)
                self.provider_cfg.processing = self.cfg.ai.processing
                if self.cfg.ai.request_timeout_s:
                    self.provider_cfg.timeout_s = self.cfg.ai.request_timeout_s
        self.t0 = time.monotonic()
        # separate budgets: overall active runtime for this attempt, plus optional per-stage budgets
        self.deadline = self.t0 + self.cfg.max_duration_s
        self.crawl_deadline = min(self.deadline, self.t0 + (self.cfg.crawl_budget_s or self.cfg.max_duration_s))
        self.owner = f"{WORKER_ID}:{self.run_id}:{self.attempt}"
        try:
            if self.checkpoint:
                n = await asyncio.to_thread(jobs.expire_leases, self.run_id)
                await self.emit("log", f"Resuming from checkpoint (attempt {self.attempt}); finished work is kept"
                                       + (f", {n} interrupted job(s) will be re-checked" if n else ""), {"resume": True})
            self.set_stage("scope", "running")
            await self.emit("stage", "Validating authorization and scope", {"stage": "scope"}, stage="scope")
            await self._validate_scope(websites)
            self.set_stage("scope", "completed")
            async with BrowserManager(headless=self.cfg.headless) as bm:
                self.bm = bm
                if self.checkpoint.get("discovery"):
                    crawl = await asyncio.to_thread(self._load_crawl)
                else:
                    crawl = await self._discover()
                    await asyncio.to_thread(self._save_checkpoint, discovery=True)
                self.crawl = crawl
                if not self.checkpoint.get("generation"):
                    cases, plan_id = await self._plan_and_generate(crawl)
                    await asyncio.to_thread(self._enqueue_executions, cases)
                    await asyncio.to_thread(self._enqueue_audits, crawl)
                    await asyncio.to_thread(self._save_checkpoint, generation=True, plan_id=plan_id)
                else:
                    self.agent_ctx = self._agent_ctx()
                self.check_cancel()
                await self._drain_all()
                self.check_cancel()
                if not self._paused and not self.checkpoint.get("vision"):
                    await self._vision()
                    await asyncio.to_thread(self._save_checkpoint, vision=True)
            await self._finalize("paused" if self._paused else "completed")
        except RunAborted:
            for name, st in self.stages.items():
                if st["status"] == "running":
                    self.set_stage(name, "cancelled", "Run cancelled")
            await self._finalize("cancelled")
        except ScopeError as exc:
            for name, st in self.stages.items():
                if st["status"] == "running":
                    self.set_stage(name, "failed", str(exc)[:200])
            await self.emit("error", f"Run rejected: {exc}", {"reason": str(exc)}, level="error")
            await self._finalize("failed", error=str(exc), analyse=False)
        except Exception as exc:  # noqa: BLE001 - keep worker alive, persist error
            log.exception("Run %s failed", self.run_id)
            for name, st in self.stages.items():
                if st["status"] == "running":
                    self.set_stage(name, "failed", f"{exc.__class__.__name__}")
            await self.emit("error", f"Run failed: {exc.__class__.__name__}: {str(exc)[:300]}",
                            {"trace": traceback.format_exc()[-1500:]}, level="error")
            await self._finalize("failed", error=f"{exc.__class__.__name__}: {str(exc)[:500]}")
        finally:
            forget_run(self.run_id)

    # ---- checkpoints -----------------------------------------------------------------
    def _save_checkpoint(self, **marks):
        self.checkpoint.update(marks)
        self.counts["checkpoint"] = dict(self.checkpoint)
        self._write_counts()

    def _write_counts(self):
        with session_scope() as db:
            r = db.get(Run, self.run_id)
            if r is not None:
                r.counts = {**(r.counts or {}), **self.counts}
                r.heartbeat_at = datetime.now(timezone.utc)

    def _load_crawl(self) -> CrawlResult:
        """Rebuild the crawl from persisted page records (resume after discovery finished)."""
        pages: dict[str, Any] = {}
        from app.crawler.crawler import CrawledPage
        with session_scope() as db:
            for p in db.scalars(select(PageRecord).where(PageRecord.run_id == self.run_id).order_by(PageRecord.id)):
                pages[p.normalized_url] = CrawledPage(url=p.url, normalized=p.normalized_url, depth=p.depth, parent=p.parent_url,
                                                      via=p.discovered_via or "link", state=p.crawl_state, reason=p.skip_reason,
                                                      status=p.status_code, final_url=p.final_url, title=p.title)
        c = self.counts
        return CrawlResult(pages, [], bool(c.get("crawl_capped")), list(c.get("cap_reasons") or []),
                           int(c.get("sitemap_urls") or 0), 0.0, dict(c.get("link_checks") or {}))

    async def _validate_scope(self, websites):
        authorized = {o for o, env, ok in websites if ok}
        envs = {o: env for o, env, ok in websites if ok}
        for origin in self.cfg.allowed_origins:
            if origin not in authorized:
                raise ScopeError(f"Origin {origin} is not an authorized website of this project. Add and authorize it first.")
        g = await check_destination(self.cfg.start_url)
        if not g.allowed:
            raise ScopeError(f"Start URL blocked by network safety policy: {g.reason}")
        if self.cfg.mode == "staging":
            prod = [o for o in self.cfg.allowed_origins if envs.get(o) == "production"]
            if prod:
                raise ScopeError(f"Staging mode requires staging/sandbox/local environments; {', '.join(prod)} is marked production.")
        await self.emit("log", f"Scope OK: {', '.join(self.cfg.allowed_origins)} ({self.cfg.mode} mode)",
                        {"allowed_origins": self.cfg.allowed_origins, "mode": self.cfg.mode})

    # ---- discovery ---------------------------------------------------------------
    async def _discover(self) -> CrawlResult:
        self.check_cancel()
        self.set_stage("discovery", "running")
        await self.emit("stage", "Discovering pages", {"stage": "discovery"}, stage="discovery")
        crawl_cfg = self.cfg
        # crawl with the first browser that launches
        for engine in self.cfg.browsers:
            if await self.bm.get(engine) is not None:
                if engine != self.cfg.browsers[0]:
                    crawl_cfg = self.cfg.model_copy(update={"browsers": [engine] + [b for b in self.cfg.browsers if b != engine]})
                break
        for engine, why in self.bm.unsupported.items():
            await self.emit("log", f"Browser {engine} is unavailable: {why}", {"browser": engine}, level="warning")

        async def emit(t, m, d):
            if t == "page" and d.get("crawled"):
                self.counts["pages_crawled"] = d["crawled"]
            if t == "page" and d.get("discovered"):
                self.counts["pages_discovered"] = d["discovered"]
            await self.emit(t, m, d)

        crawler = Crawler(crawl_cfg, self.bm, emit, self.is_cancelled, self.crawl_deadline)
        crawl = await crawler.run()
        self.counts["crawl_traps"] = dict(crawler.trap_counts)
        self.check_cancel()
        crawled = crawl.crawled
        self.counts.update({"pages_discovered": len(crawl.pages), "pages_crawled": len(crawled),
                            "pages_skipped": sum(1 for p in crawl.pages.values() if p.state in ("skipped", "excluded")),
                            "pages_capped": sum(1 for p in crawl.pages.values() if p.state == "capped"),
                            "pages_failed": sum(1 for p in crawl.pages.values() if p.state == "failed"),
                            "crawl_capped": crawl.capped, "cap_reasons": crawl.cap_reasons,
                            "sitemap_urls": crawl.sitemap_urls, "link_checks": crawl.link_checks})
        start_norm = normalize_url(self.cfg.start_url)
        for o in crawl.observations:
            if o.category == D.NAVIGATION_FAILURE and normalize_url(o.page_url) == start_norm:
                o.subtype = "start_page"
        # drop navigation failures for link-discovered pages already reported as broken links
        broken_targets = {o.identity for o in crawl.observations if o.category == D.BROKEN_LINK}
        for o in crawl.observations:
            if o.category == D.NAVIGATION_FAILURE and o.subtype != "start_page" and D.normalize_resource_url(o.page_url) in \
                    {D.normalize_resource_url(t) for t in broken_targets}:
                continue
            self.observations.append(o)
        with session_scope() as db:
            ids = {}
            for cp in crawl.pages.values():
                pr = PageRecord(run_id=self.run_id, url=redact_url(cp.url), normalized_url=cp.normalized[:1024],
                                final_url=redact_url(cp.final_url) if cp.final_url else None, status_code=cp.status,
                                title=cp.title, depth=cp.depth, parent_url=cp.parent, discovered_via=cp.via,
                                crawl_state=cp.state, skip_reason=cp.reason, redirect_chain=cp.redirect_chain,
                                meta=(cp.inventory or {}).get("meta", {}), inventory_counts=inventory_counts(cp.inventory or {}),
                                load_ms=cp.load_ms)
                db.add(pr)
                db.flush()
                ids[cp.normalized] = pr.id
                for href, text, scoped in cp.out_links[:400]:
                    db.add(PageLink(run_id=self.run_id, from_page_id=pr.id, to_url=redact_url(href)[:2000], in_scope=scoped, text=text[:300]))
                inv = cp.inventory or {}
                n = 0
                for kind in ("buttons", "forms", "tabs", "dialogs", "selects", "checkboxes", "radios", "navs",
                             "disclosures", "pagination", "search", "uploads", "cookie", "details"):
                    for el in (inv.get(kind) or [])[:40]:
                        if n >= 250:
                            break
                        n += 1
                        attrs = {k: v for k, v in el.items() if k not in ("selector", "text")}
                        db.add(ElementRecord(page_id=pr.id, kind=kind.rstrip("s") if kind != "search" else "search",
                                             selector=str(el.get("selector", ""))[:1000], text=(el.get("text") or el.get("label") or "")[:500],
                                             attrs=attrs))
        self._record_observations("discovery", "discovery", self.observations)  # checkpoint: crawl findings persisted
        self.observations = []
        await self.emit("log", f"Discovery finished: {len(crawled)} page(s) crawled, {len(crawl.pages)} discovered"
                               + (f"; capped by {', '.join(crawl.cap_reasons)}" if crawl.capped else ""),
                        {"crawled": len(crawled), "discovered": len(crawl.pages), "capped": crawl.capped})
        if not crawled:
            raise ScopeError("No pages could be crawled (start page failed or was blocked). See events for details.")
        if "max_duration" in crawl.cap_reasons:
            self.add_incomplete("discovery", TIME_LIMIT, "Discovery stopped when the run time limit was reached.")
            self.set_stage("discovery", "partial", "Time limit reached", crawled=len(crawled), discovered=len(crawl.pages))
        else:
            self.set_stage("discovery", "completed", crawled=len(crawled), discovered=len(crawl.pages))
        self.crawl = crawl
        return crawl

    # ---- planning & generation -------------------------------------------------------
    def _agent_ctx(self) -> AG.AgentContext:
        enabled = set(self.cfg.ai.agents) | ({"vision"} if self.cfg.ai.vision else set()) | {"self_healing"}
        paused = getattr(self, "paused_agents", set())
        return AG.AgentContext(project_id=self.project_id, run_id=self.run_id, provider_cfg=self.provider_cfg,
                               enabled=enabled - paused, transport=self.transport, paused=paused,
                               use_cache=self.cfg.ai.use_cache)

    def _page_summaries(self, crawl: CrawlResult) -> list[dict]:
        out = []
        nav_texts = set()
        for cp in crawl.crawled[:1]:
            nav_texts = {l.get("href") for l in (cp.inventory or {}).get("links", []) if l.get("in_nav")}
        for cp in crawl.crawled[:30]:
            inv = cp.inventory or {}
            out.append({"url": cp.final_url or cp.url, "path": path_key(cp.final_url or cp.url), "title": cp.title,
                        "status": cp.status, "in_nav": (cp.final_url or cp.url) in nav_texts,
                        "counts": inventory_counts(inv),
                        "nav_links": [l.get("text") for l in inv.get("links", []) if l.get("in_nav")][:20],
                        "forms": [{"selector": f["selector"], "method": f["method"],
                                   "inputs": [{"type": i["type"], "name": i["name"], "required": i["required"],
                                               "label": i["has_label"]} for i in f.get("inputs", [])][:12]}
                                  for f in inv.get("forms", [])[:5]],
                        "headings": (inv.get("meta") or {}).get("h1", [])})
        return out

    def _elements_for_generation(self, crawl: CrawlResult) -> list[dict]:
        out = []
        for cp in crawl.crawled[:12]:
            inv = cp.inventory or {}
            els = []
            for l in inv.get("links", [])[:25]:
                if l.get("visible") and l.get("text"):
                    els.append({"role": "link", "name": l["text"][:60], "href": l["href"]})
            for b in inv.get("buttons", [])[:20]:
                if b.get("visible"):
                    els.append({"role": "button", "name": (b.get("text") or "")[:60], "css": b["selector"], "in_form": b["in_form"]})
            for t in inv.get("tabs", [])[:10]:
                els.append({"role": "tab", "name": (t.get("text") or "")[:60]})
            for f in inv.get("forms", [])[:4]:
                els.append({"form_css": f["selector"], "inputs": [{"css": i["selector"], "type": i["type"], "required": i["required"]}
                                                                  for i in f.get("inputs", [])[:10]]})
            out.append({"url": cp.final_url or cp.url, "title": cp.title, "elements": els})
        return out

    async def _plan_and_generate(self, crawl: CrawlResult) -> tuple[list[dict], int | None]:
        self.check_cancel()
        self.set_stage("planning", "running")
        await self.emit("stage", "Planning tests", {"stage": "planning"}, stage="planning")
        ctx = self._agent_ctx()
        self.agent_ctx = ctx
        pages = self._page_summaries(crawl)
        det_cases, skipped = generate_cases(crawl.crawled, self.cfg) if self.cfg.generate_cases else ([], [])
        self.skipped_checks = skipped
        disc = await AG.invoke(ctx, "discovery", "Interpret the page inventory: list functional areas and the most important user journeys "
                               "(prioritised). Use only URLs present in the data.", {"pages": pages}, AG.DiscoveryOut,
                               lambda: AG.fallback_discovery(pages), input_summary={"pages": len(pages)})
        await self.emit("agent", f"Discovery agent: {len(disc.output.journeys)} journeys "
                                 f"({'AI ' + disc.model if disc.is_ai else 'deterministic fallback'})",
                        {"agent": "discovery", "status": disc.status, "agent_run_id": disc.agent_run_id})
        self.check_cancel()

        def plan_fallback():
            sc = [AG.Scenario(title=c["title"][:200], type="positive", page_url=c["url"],
                              rationale="Deterministic rule-based case", requirement_basis=c.get("expectation_basis", "verified"))
                  for c in det_cases[:40]]
            gaps = [f"{s['check']}: {s['reason']}" for s in skipped[:20]]
            if crawl.capped:
                gaps.insert(0, "Crawl was capped; some pages were not tested.")
            return AG.PlanningOut(scenarios=sc, coverage_gaps=gaps[:20])

        plan = await AG.invoke(ctx, "planning", f"Plan positive, negative and edge-case scenarios for these journeys in {self.cfg.mode} "
                               "mode. Mark each scenario's requirement_basis as 'inferred' unless the page data explicitly states "
                               "the requirement. List coverage gaps.",
                               {"journeys": [j.model_dump() for j in disc.output.journeys], "pages": pages[:15],
                                "mode": self.cfg.mode, "skipped_checks": skipped[:15]},
                               AG.PlanningOut, plan_fallback, input_summary={"journeys": len(disc.output.journeys)})
        await self.emit("agent", f"Planning agent: {len(plan.output.scenarios)} scenarios, {len(plan.output.coverage_gaps)} gaps "
                                 f"({'AI ' + plan.model if plan.is_ai else 'deterministic fallback'})",
                        {"agent": "planning", "status": plan.status, "agent_run_id": plan.agent_run_id})
        self.check_cancel()
        ai_cases: list[dict] = []
        rejected: list[dict] = []
        if self.cfg.ai.max_ai_cases > 0 and "generation" in ctx.enabled and self.provider_cfg:
            await self.emit("stage", "Generating structured test cases with AI", {"stage": "generation"}, stage="generation")
            allowed = set(self.cfg.allowed_origins)
            action_doc = ("Allowed step actions (JSON objects with an 'action' field): navigate{url}, click{locator}, fill{locator,value}, "
                          "select_option{locator,value}, check{locator}, uncheck{locator}, press{key,locator?}, hover{locator}, "
                          "wait{ms<=10000}, wait_for{locator,state}, go_back, go_forward, reload, scroll{to}, screenshot{name}, "
                          "assert_url_contains{value}, assert_url_equals{value}, assert_title_contains{value}, assert_visible{locator}, "
                          "assert_hidden{locator}, assert_text_contains{value,locator?}, assert_count{locator,op,value}, "
                          "assert_attribute{locator,name,value}, assert_status{value,op:'lt'|'eq'}, assert_no_page_errors, "
                          "assert_form_invalid{locator(css form)}. locator = {strategy: 'role'|'text'|'label'|'css'|'testid'|"
                          "'placeholder', value, name?}. For role locators value is an ARIA role and name the accessible name. "
                          f"Mode is {self.cfg.mode}: never submit forms, never click purchase/delete/logout/send/register controls. "
                          "Every case must include at least one assertion derived from the page data.")

            def post_validate(out: AG.GenerationOut) -> list[str]:
                errs = []
                for i, c in enumerate(out.cases[: max(0, self.cfg.ai.max_ai_cases - len(ai_cases))]):
                    steps, issues = A.validate_steps(c.steps)
                    bad = [x for x in issues if x.decision == "reject"]
                    if not in_scope(c.url, allowed):
                        bad.append(A.StepIssue(index=-1, action=None, decision="reject", reason="Case URL outside authorized scope"))
                    pol = A.static_policy(steps, mode=self.cfg.mode, allowed_origins=allowed,
                                          approve_state_changing=self.cfg.approve_state_changing, case_approved=False) if not bad else []
                    blocks = [x for x in pol if x.decision == "block"]
                    if bad or blocks:
                        reasons = [x.reason for x in bad + blocks]
                        rejected.append({"title": c.title, "reasons": reasons})
                        errs.append(f"Case {i + 1} '{c.title[:60]}' rejected: {'; '.join(reasons)[:300]}")
                        continue
                    ai_cases.append({"title": c.title, "category": c.category, "url": c.url, "priority": c.priority,
                                     "steps": [s.model_dump(exclude_none=True) for s in steps],
                                     "expected_result": c.expected_result, "source": "ai",
                                     "expectation_basis": "inferred",  # AI expectations are never treated as verified requirements
                                     "review_status": "requires_review",
                                     "tags": ["ai-generated"] + (["has-review-issues"] if pol else [])})
                return errs

            # bounded batches: <= 25 cases and <= 15 scenarios per request; stop when scenarios run out (no filler)
            scen = [s.model_dump() for s in plan.output.scenarios]
            elements = self._elements_for_generation(crawl)
            n_batches = max(1, min(80, -(-self.cfg.ai.max_ai_cases // 25)))
            for bi in range(n_batches):
                remaining = self.cfg.ai.max_ai_cases - len(ai_cases)
                chunk = scen[bi * 15:(bi + 1) * 15]
                if remaining <= 0 or (bi > 0 and not chunk) or self._stopping():
                    break
                gen = await AG.invoke(ctx, "generation", "Generate up to "
                                      f"{min(25, remaining)} executable test cases for the scenarios below.\n" + action_doc,
                                      {"scenarios": chunk or scen[:15], "pages": elements},
                                      AG.GenerationOut, lambda: AG.GenerationOut(cases=[]),
                                      input_summary={"scenarios": len(chunk), "batch": bi + 1}, post_validate=post_validate)
                if not gen.is_ai:
                    break
            await self.emit("agent", f"Generation agent: {len(ai_cases)} valid case(s), {len(rejected)} rejected by validation/policy "
                                     f"({'AI ' + gen.model if gen.is_ai else 'fallback: ' + (gen.error or '')[:120]})",
                            {"agent": "generation", "status": gen.status, "valid": len(ai_cases), "rejected": rejected[:10],
                             "agent_run_id": gen.agent_run_id}, level="warning" if rejected else "info")
        # persist plan + cases
        with session_scope() as db:
            tp = TestPlan(project_id=self.project_id, run_id=self.run_id, title=f"Run #{self.run_id} plan",
                          source="ai" if plan.is_ai else "deterministic",
                          content={"functional_areas": disc.output.functional_areas,
                                   "journeys": [j.model_dump() for j in disc.output.journeys],
                                   "scenarios": [s.model_dump() for s in plan.output.scenarios],
                                   "coverage_gaps": plan.output.coverage_gaps, "skipped_checks": skipped,
                                   "rejected_ai_cases": rejected,
                                   "agents": {"discovery": disc.status, "planning": plan.status}})
            db.add(tp)
            db.flush()
            plan_id = tp.id
            if self.cfg.execute_case_ids:
                rows = db.scalars(select(TestCase).where(TestCase.project_id == self.project_id,
                                                         TestCase.id.in_(self.cfg.execute_case_ids),
                                                         TestCase.archived.is_(False))).all()
            else:
                rows = []
            cases = [{"id": r.id, "key": r.key, "title": r.title, "url": r.url, "steps": r.steps, "category": r.category,
                      "review_status": r.review_status, "expectation_basis": r.expectation_basis, "version": r.version,
                      "test_data": r.test_data, "tags": r.tags, "source": r.source} for r in rows]
        if not self.cfg.execute_case_ids:
            cases = await asyncio.to_thread(self._persist_cases, det_cases + ai_cases, plan_id)
        self.counts["cases_total"] = len(cases)
        self.counts["cases_ai"] = len(ai_cases)
        self.counts["cases_rejected"] = len(rejected)
        self.counts["checks_skipped"] = len(skipped)
        for s in skipped[:30]:
            await self.emit("test", f"Skipped check: {s['check']} - {s['reason']}", {"status": "Skipped", **s})
        self.set_stage("planning", "completed", cases=len(cases))
        await self.emit("log", f"{len(cases)} test case(s) ready ({len(det_cases)} deterministic, {len(ai_cases)} AI)",
                        {"cases": len(cases)})
        return cases, plan_id

    def _persist_cases(self, items: list[dict], plan_id: int) -> list[dict]:
        """Persist generated cases in chunks of 500 (committed as they go), matching existing cases by
        (title, url, source) from one preloaded index instead of per-case table scans."""
        with session_scope() as db:
            index = {(t, u, s): cid for cid, t, u, s in db.execute(select(TestCase.id, TestCase.title, TestCase.url, TestCase.source)
                                                                   .where(TestCase.project_id == self.project_id))}
            nums = [int(m.group(1)) for k in db.scalars(select(TestCase.key).where(TestCase.project_id == self.project_id))
                    if (m := re.match(r"TC-(\d+)$", k or ""))]
        self._next_tc = max(nums, default=0)
        out: list[dict] = []
        seen: set[tuple] = set()
        for i in range(0, len(items), 500):
            with session_scope() as db:
                rows = []
                for c in items[i:i + 500]:
                    k = (c["title"][:400], c["url"], c.get("source", "deterministic"))
                    if k in seen:
                        continue
                    seen.add(k)
                    rows.append(self._upsert_case(db, c, plan_id, index.get(k)))
                db.flush()
                out.extend({"id": r.id, "key": r.key, "title": r.title, "url": r.url, "steps": r.steps, "category": r.category,
                            "review_status": r.review_status, "expectation_basis": r.expectation_basis, "version": r.version,
                            "test_data": r.test_data, "tags": r.tags, "source": r.source, "priority": r.priority} for r in rows)
            self.counts["cases_persisted"] = len(out)
        return out

    def _new_case_key(self, db) -> str:
        if not hasattr(self, "_next_tc"):
            self._next_tc = 0
        while True:
            self._next_tc += 1
            key = f"TC-{self._next_tc:04d}"
            if not db.scalar(select(TestCase.id).where(TestCase.project_id == self.project_id, TestCase.key == key)):
                return key

    def _upsert_case(self, db, c: dict, plan_id: int, existing_id: int | None = None) -> TestCase:
        existing = db.get(TestCase, existing_id) if existing_id else None
        if existing:
            if existing.steps != c["steps"] and existing.source != "manual":
                existing.version += 1
                existing.steps = c["steps"]
                existing.expected_result = c["expected_result"]
                db.add(TestCaseVersion(case_id=existing.id, version=existing.version, snapshot=c, change_note=f"Regenerated in run #{self.run_id}"))
            existing.plan_id = plan_id
            return existing
        tc = TestCase(project_id=self.project_id, plan_id=plan_id,
                      key=self._new_case_key(db), title=c["title"][:400],
                      category=c.get("category", "functional"), url=c["url"], steps=c["steps"],
                      expected_result=c.get("expected_result", ""), priority=c.get("priority", "Medium"),
                      review_status=c.get("review_status", "approved"), source=c.get("source", "deterministic"),
                      expectation_basis=c.get("expectation_basis", "verified"),
                      requires_state_change=c.get("requires_state_change", False), tags=c.get("tags", []),
                      test_data=c.get("test_data", {}))
        if tc.requires_state_change:
            tc.review_status = "requires_review"
        db.add(tc)
        db.flush()
        db.add(TestCaseVersion(case_id=tc.id, version=1, snapshot=c, change_note=f"Created in run #{self.run_id}"))
        return tc

    # ---- execution ---------------------------------------------------------------
    # ---- durable work queue: enqueue ------------------------------------------------------
    def _enqueue_executions(self, cases: list[dict]):
        if "functional" not in self.cfg.categories:
            self.set_stage("execution", "skipped", "Functional checks not selected")
            return
        if not cases:
            self.set_stage("execution", "skipped", "No test cases were generated")
            return
        vps = self.cfg.viewports if self.cfg.functional_all_viewports else self.cfg.viewports[:1]
        items = []
        for c in cases:
            pr = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}.get(c.get("priority") or "Medium", 2)
            for e in self.cfg.browsers:
                for v in vps:
                    items.append((f"exec:{c['id']}:{e}:{v.name}", {"case_id": c["id"], "engine": e, "viewport": v.model_dump()},
                                  1 + self.cfg.retries, pr))
        planned = len(items)
        if planned > self.cfg.max_executions:  # deliberate execution budget (scope limit, reported)
            items.sort(key=lambda x: x[3])
            omitted = planned - self.cfg.max_executions
            items = items[: self.cfg.max_executions]
            self.counts["executions_omitted"] = omitted
            self.skipped_checks.append({"check": f"{omitted} browser/viewport execution(s)", "page": "",
                                        "reason": f"Execution budget ({self.cfg.max_executions}) reached; lower-priority executions not scheduled"})
        jobs.enqueue(self.run_id, "exec", items)
        self.counts["executions_planned"] = len(items)
        self.counts["unique_cases"] = len(cases)

    def _enqueue_audits(self, crawl: CrawlResult):
        cats = set(self.cfg.categories)
        if not cats & {"responsive", "visual", "accessibility", "performance"}:
            self.set_stage("audit", "skipped", "No audit categories selected")
            return
        pages, seen_final = [], set()
        for p in crawl.crawled:
            key = normalize_url(p.final_url or p.url)
            if (p.status or 0) >= 400 or key in seen_final:
                continue  # error pages are covered by link checks; redirects audited once at their target
            seen_final.add(key)
            pages.append(p)
        pages = pages[: self.cfg.max_pages]
        items = [(f"audit:{normalize_url(p.final_url or p.url)}:{e}:{v.name}",
                  {"url": p.final_url or p.url, "engine": e, "idx": i, "viewport": v.model_dump()}, 2, p.depth)
                 for p in pages for e in self.cfg.browsers for i, v in enumerate(self.cfg.viewports)]
        jobs.enqueue(self.run_id, "audit", items)
        self.counts["audits_total"] = len(items)
        self.audit_pages = pages

    # ---- durable work queue: drain ---------------------------------------------------------
    def _flags(self) -> tuple[bool, bool]:
        now = time.monotonic()
        if now - self._cancel_checked > 0.5:
            self._cancel_checked = now
            with session_scope() as db:
                r = db.get(Run, self.run_id)
                self._cancelled = bool(r and r.cancel_requested)
                self._pause_req = bool(r and r.pause_requested)
        return self._cancelled, self._pause_req

    def _stopping(self) -> bool:
        c, p = self._flags()
        return c or p

    async def _backpressure(self):
        """Do not claim new browser work while the machine is saturated (CPU/RAM-aware concurrency)."""
        try:
            import psutil
        except ImportError:
            return
        for _ in range(15):
            cpu = psutil.cpu_percent(interval=None)
            free_mb = psutil.virtual_memory().available / 2**20
            if cpu < self.cfg.cpu_limit_pct and free_mb > self.cfg.min_free_ram_mb:
                return
            if not self._bp_logged:
                self._bp_logged = True
                await self.emit("log", f"Throttling: CPU {cpu:.0f}% / free RAM {free_mb:.0f} MB; waiting before starting more tests",
                                {"cpu": cpu, "free_ram_mb": round(free_mb)}, level="warning")
            await asyncio.sleep(2)

    async def _throttle(self, url: str):
        """Per-origin minimum spacing between test starts (request_delay_ms)."""
        if not self.cfg.request_delay_ms:
            return
        from app.security.url_guard import origin_of
        o = origin_of(url)
        lock = self._origin_locks.setdefault(o, asyncio.Lock())
        async with lock:
            wait = self._origin_last.get(o, 0) + self.cfg.request_delay_ms / 1000 - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._origin_last[o] = time.monotonic()

    async def _drain_all(self):
        jc = await asyncio.to_thread(jobs.counts, self.run_id)
        live = lambda k: sum(n for s, n in jc.get(k, {}).items() if s in ("pending", "leased")) > 0  # noqa: E731
        has_exec, has_audit = live("exec"), live("audit")
        if not (has_exec or has_audit):
            await asyncio.to_thread(self._refresh_counts)
            return
        now = time.monotonic()
        exec_deadline = min(self.deadline, now + self.cfg.execution_budget_s) if self.cfg.execution_budget_s else self.deadline
        audit_deadline = min(self.deadline, now + self.cfg.audit_budget_s) if self.cfg.audit_budget_s else self.deadline
        bw = self.cfg.browser_workers
        if has_exec:
            await self._prepare_execution()
            self.set_stage("execution", "running")
            await self.emit("stage", f"Executing {jc['exec'].get('pending', 0)} queued test execution(s) with {bw} browser worker(s)",
                            {"stage": "execution", "queue": jc.get("exec")}, stage="execution")
        if has_audit:
            self.set_stage("audit", "running")
            await self.emit("stage", f"Auditing {jc['audit'].get('pending', 0)} page x browser x viewport combination(s)",
                            {"stage": "audit", "queue": jc.get("audit")}, stage="audit")
        hb = asyncio.create_task(self._heartbeat_loop())
        try:
            if has_exec and has_audit and bw >= 2:
                # audits run alongside testing on their own workers so they are never starved by execution
                n_audit = max(1, bw // 3)
                await asyncio.gather(self._drain("exec", bw - n_audit, exec_deadline, self._run_exec_job),
                                     self._drain("audit", n_audit, audit_deadline, self._run_audit_job))
            else:
                if has_exec:
                    await self._drain("exec", bw, exec_deadline, self._run_exec_job)
                if has_audit:
                    await self._drain("audit", bw, audit_deadline, self._run_audit_job)
        finally:
            hb.cancel()
            await asyncio.to_thread(self._refresh_counts)
        cancelled, paused = self._flags()
        self._paused = paused and not cancelled
        c = self.counts
        for kind, stage, label in (("exec", "execution", "test execution(s)"), ("audit", "audit", "page audit(s)")):
            if not (has_exec if kind == "exec" else has_audit):
                continue
            left = c.get("executions_pending" if kind == "exec" else "audits_pending", 0)
            if cancelled:
                continue
            if self._paused:
                self.set_stage(stage, "partial", "Paused", remaining=left)
            elif left:
                why = "budget" if kind in self._budget_hit else "time limit"
                self.add_incomplete(stage, TIME_LIMIT, f"{left} {label} not run yet ({why} reached). Resume to continue.")
                self.set_stage(stage, "partial", f"{why.capitalize()} reached", remaining=left)
            else:
                self.set_stage(stage, "completed")
        if has_audit and not self._stopping() and "performance" in self.cfg.categories and self.cfg.performance.use_lighthouse:
            await self._lighthouse(getattr(self, "audit_pages", []) or self.crawl.crawled)
        self.check_cancel()

    async def _drain(self, kind: str, n: int, deadline: float, handler):
        lease_s = self.cfg.test_timeout_s + 120

        async def worker():
            while True:
                if self._stopping():
                    return
                if time.monotonic() > deadline:
                    if deadline < self.deadline:
                        self._budget_hit.add(kind)
                    return
                await self._backpressure()
                job = await asyncio.to_thread(jobs.claim, self.run_id, kind, self.owner, lease_s)
                if job is None:
                    live, wait = await asyncio.to_thread(jobs.has_work, self.run_id, kind)
                    if not live:
                        return
                    await asyncio.sleep(min(5.0, wait or 1.0))  # leased by another worker or in retry backoff
                    continue
                try:
                    await handler(job)
                except Exception as exc:  # noqa: BLE001 - one job must not stop the queue
                    log.exception("Job %s failed", job["key"])
                    msg = f"Infrastructure: {exc.__class__.__name__}: {str(exc)[:200]}"
                    if not await asyncio.to_thread(jobs.retry_later, job["id"], self.owner, msg):
                        with session_scope() as db:
                            jobs.complete(db, job["id"], self.owner, {"status": "failed", "error": msg}, status="failed")

        await asyncio.gather(*(worker() for _ in range(max(1, n))))

    async def _heartbeat_loop(self):
        lease_s = self.cfg.test_timeout_s + 120
        while True:
            await asyncio.sleep(10)
            try:
                await asyncio.to_thread(jobs.heartbeat, self.owner, lease_s)
                await asyncio.to_thread(self._refresh_counts)
            except Exception:  # noqa: BLE001
                log.exception("heartbeat failed")

    def _refresh_counts(self):
        """Authoritative counters from persisted records (correct across resumes and workers)."""
        from sqlalchemy import func
        rid = self.run_id
        jc = jobs.counts(rid)
        ex, au = jc.get("exec", {}), jc.get("audit", {})
        with session_scope() as db:
            cr = dict(db.execute(select(TestExecution.status, func.count()).where(TestExecution.run_id == rid)
                                 .group_by(TestExecution.status)).all())
            fk = {(k or "unclassified"): n for k, n in db.execute(
                select(TestExecution.failure_kind, func.count()).where(TestExecution.run_id == rid, TestExecution.status == FAILED)
                .group_by(TestExecution.failure_kind)).all()}
            ne: dict[str, int] = {}
            for reason, n in db.execute(select(TestExecution.reason, func.count()).where(
                    TestExecution.run_id == rid, TestExecution.status == NOT_EXECUTED).group_by(TestExecution.reason)).all():
                k = _not_executed_kind(reason)
                ne[k] = ne.get(k, 0) + n
            started = db.scalar(select(func.count()).select_from(RunJob).where(
                RunJob.run_id == rid, RunJob.kind == "exec", RunJob.attempts > 0)) or 0
            fids = select(Occurrence.finding_id).where(Occurrence.run_id == rid).distinct().subquery()
            unique = db.scalar(select(func.count()).select_from(fids)) or 0
            new = db.scalar(select(func.count()).select_from(Finding).where(Finding.project_id == self.project_id,
                                                                            Finding.first_run_id == rid)) or 0
            by_src = dict(db.execute(select(Finding.source, func.count()).where(Finding.id.in_(select(fids.c.finding_id)))
                                     .group_by(Finding.source)).all())
        pending_exec = ex.get("pending", 0) + ex.get("leased", 0)
        base = {k: 0 for k in (PASSED, FAILED, BLOCKED, SKIPPED, NOT_EXECUTED, MANUAL)}
        self.counts.update({
            "case_results": {**base, **cr}, "failure_kinds": fk, "not_executed_reasons": ne,
            "executions_planned": sum(ex.values()), "executions_started": started, "executions_pending": pending_exec,
            "executions_cancelled": ex.get("cancelled", 0), "executions_failed_jobs": ex.get("failed", 0),
            "audits_total": sum(au.values()), "audits_done": au.get("done", 0), "audits_pending": au.get("pending", 0) + au.get("leased", 0),
            "audits_skipped": au.get("cancelled", 0) + au.get("failed", 0) + au.get("pending", 0),
            "jobs": jc, "automation_errors": fk.get("automation", 0),
            "unique_defects": unique, "new_defects": new, "recurring_defects": max(0, unique - new),
            "defects_by_source": by_src,
        })
        if au.get("pending") and not self._stopping():
            self.counts["audits_skip_reason"] = TIME_LIMIT
        self.counts["stages"] = {k: dict(v) for k, v in self.stages.items()}
        self._write_counts()

    async def _prepare_execution(self):
        self.storage_state = None
        if self.cfg.mode == "staging" and self.secret_blob:
            raw = decrypt_secret(self.secret_blob)
            if raw:
                auth = StagingAuth.model_validate_json(raw)
                self.storage_state, msg = await staging_login(self.bm, self.cfg, auth, self.cfg.browsers[0], self.cfg.viewports[0])
                await self.emit("log", f"Staging authentication: {msg}", {"ok": self.storage_state is not None},
                                level="info" if self.storage_state else "warning")
        ctx = self.agent_ctx
        self.healer = self._ai_healer(ctx) if self.provider_cfg and "self_healing" in ctx.enabled else None
        self.video_dir = str(Path(__import__("tempfile").mkdtemp(prefix="tp-video-"))) if self.cfg.record_video else None
        self.exec_cfg = self.cfg.model_copy(update={"retries": 0})  # infrastructure retries are job-level (with backoff)
        self.quiet_events = (self.counts.get("executions_planned") or 0) > 1000

    def _load_case(self, case_id: int) -> dict | None:
        if case_id in self._case_cache:
            return self._case_cache[case_id]
        with session_scope() as db:
            r = db.get(TestCase, case_id)
            c = None if r is None else {
                "id": r.id, "key": r.key, "title": r.title, "url": r.url, "steps": r.steps, "category": r.category,
                "review_status": r.review_status, "expectation_basis": r.expectation_basis, "version": r.version,
                "test_data": r.test_data, "tags": r.tags, "source": r.source, "requires_state_change": r.requires_state_change}
        if len(self._case_cache) > 2000:
            self._case_cache.clear()
        self._case_cache[case_id] = c
        return c

    async def _run_exec_job(self, job: dict):
        from app.schemas.assessment import Viewport
        from app.testing.executor import ExecResult
        p = job["payload"]
        case = await asyncio.to_thread(self._load_case, p["case_id"])
        engine, vp = p["engine"], Viewport.model_validate(p["viewport"])
        if case is None:
            with session_scope() as db:
                jobs.complete(db, job["id"], self.owner, {"status": "cancelled", "reason": "Test case was deleted"}, status="cancelled")
            return
        if job["reclaimed"] and case.get("requires_state_change"):
            res = ExecResult(MANUAL, "Interrupted while running a state-changing test; not repeated automatically. Verify manually.")
        else:
            await self._throttle(case["url"])
            if not self.quiet_events:
                await self.emit("test", f"Running {case['key']}: {case['title'][:80]} [{engine} {vp.name}]",
                                {"case": case["key"], "status": "running", "browser": engine, "viewport": vp.name,
                                 "url": redact_url(case.get("url") or ""), "attempt": job["attempts"]})
            try:
                res = await asyncio.wait_for(execute_case(self.bm, case, self.exec_cfg, engine, vp, ai_healer=self.healer,
                                                          storage_state=self.storage_state, video_dir=self.video_dir),
                                             timeout=self.cfg.test_timeout_s)
            except asyncio.TimeoutError:
                res = ExecResult(FAILED, f"Infrastructure: test exceeded its {self.cfg.test_timeout_s} s budget")
                res.failure_kind = "infrastructure"
        if res.status == FAILED and getattr(res, "failure_kind", None) == "infrastructure" \
                and await asyncio.to_thread(jobs.retry_later, job["id"], self.owner, res.reason):
            await self.emit("log", f"{case['key']} [{engine} {vp.name}]: infrastructure problem, retry {job['attempts']}/"
                                   f"{job['max_attempts'] - 1} scheduled with backoff: {res.reason[:160]}", {"case": case["key"]}, level="warning")
            return
        await self._store_execution(case, engine, vp, res, job)

    def _ai_healer(self, ctx: AG.AgentContext):
        async def heal(page, loc: A.Locator, description: str):
            try:
                snapshot = await page.evaluate("""() => [...document.querySelectorAll('a,button,input,select,textarea,[role]')]
                    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; }).slice(0, 80)
                    .map(e => ({ tag: e.tagName.toLowerCase(), role: e.getAttribute('role') || '', id: e.id || '',
                                 name: (e.getAttribute('aria-label') || e.innerText || e.value || e.placeholder || '').trim().slice(0, 60),
                                 testid: e.getAttribute('data-testid') || '' }))""")
            except Exception:  # noqa: BLE001
                return None, {}
            out = await AG.invoke(ctx, "self_healing", "A test locator no longer matches. Propose ONE alternative locator for the "
                                  "same element and intent. Do not change what is being tested.",
                                  {"original_locator": loc.model_dump(), "step_description": description, "elements": snapshot},
                                  AG.HealOut, lambda: AG.HealOut(strategy="css", value="__no_heal__", rationale="fallback"),
                                  input_summary={"original": loc.describe()})
            if not out.is_ai or out.output.value == "__no_heal__":
                return None, {"agent_run_id": out.agent_run_id}
            try:
                cand = A.Locator(strategy=out.output.strategy, value=out.output.value, name=out.output.name)
            except Exception as exc:  # noqa: BLE001 - invalid AI locator rejected
                return None, {"agent_run_id": out.agent_run_id, "rejected": str(exc)[:200]}
            return cand, {"agent_run_id": out.agent_run_id, "rationale": out.output.rationale, "model": out.model}
        return heal

    def _exec_observations(self, case: dict, engine: str, vp, res, evidence_ids: list[str], kind: str | None) -> list[D.Observation]:
        if res.status != FAILED or kind in ("automation", "infrastructure") or res.reason.startswith("Infrastructure:"):
            return []  # automation/infrastructure failures are inconclusive, not website defects
        target = (case.get("test_data") or {}).get("target_url")
        m = re.search(r"HTTP status (\d{3})", res.reason)
        if "link" in (case.get("tags") or []) and m:
            # merge with the crawler's broken-link finding (same fingerprint)
            return [D.Observation(
                category=D.BROKEN_LINK, subtype="internal", identity=normalize_url(target) if target else case["url"],
                signature=f"HTTP {m.group(1)}", title=f"Broken internal link (HTTP {m.group(1)})",
                description=f"Test {case['key']} '{case['title']}' failed: {res.reason}", page_url=case["url"],
                browser=engine, viewport=vp.name, detail={"case_id": case["id"], "case_key": case["key"]},
                evidence_ids=evidence_ids)]
        return [D.Observation(
            category=D.FUNCTIONAL, subtype=case.get("category", "functional"), identity=f"case:{case['key']}",
            signature=D.normalize_message(re.sub(r"Step \d+ ", "", res.reason))[:200],
            title=f"Test failed: {case['title'][:150]}", description=res.reason,
            page_url=case["url"], browser=engine, viewport=vp.name,
            detail={"case_id": case["id"], "case_key": case["key"], "source": case.get("source")},
            evidence_ids=evidence_ids, confidence=0.9 if case.get("expectation_basis") == "verified" else 0.6)]

    async def _store_execution(self, case: dict, engine: str, vp, res, job: dict):
        """Persist the execution, its evidence, its observations and the job's terminal state in ONE transaction."""
        kind = getattr(res, "failure_kind", None) if res.status == FAILED else None
        evidence_ids: list[str] = []
        thumbs = [(name, await asyncio.to_thread(thumbnail, png, 1280, 75)) for name, png in res.screenshots[:4]]
        with session_scope() as db:
            if not jobs.complete(db, job["id"], self.owner, {"status": res.status, "failure_kind": kind, "reason": res.reason[:300]}):
                return  # lease lost (another worker owns it now): never record a duplicate outcome
            for name, jpg in thumbs:
                try:
                    ev = save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="screenshot", data=jpg, ext="jpg",
                                       page_url=case["url"], browser=engine, viewport=vp.name, meta={"case": case["key"], "name": name})
                    evidence_ids.append(ev.id)
                except QuotaExceeded:
                    break
            if res.status == FAILED and not res.screenshots:
                res.reason += " (no screenshot could be captured)"
            if res.trace_zip:
                try:
                    evidence_ids.append(save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="trace",
                                                      data=res.trace_zip, ext="zip", meta={"case": case["key"]}).id)
                except QuotaExceeded:
                    pass
            if res.video_path and Path(res.video_path).exists():
                try:
                    evidence_ids.append(save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="video",
                                                      data=Path(res.video_path).read_bytes(), ext="webm", meta={"case": case["key"]}).id)
                except QuotaExceeded:
                    pass
            obs = self._exec_observations(case, engine, vp, res, evidence_ids, kind)
            if obs:
                from sqlalchemy import update as _upd
                db.execute(_upd(RunJob).where(RunJob.id == job["id"]).values(observations=[asdict(o) for o in obs]))
            db.add(TestExecution(case_id=case["id"], case_version=case.get("version", 1), run_id=self.run_id, status=res.status,
                                 reason=res.reason[:2000], actual_result=res.actual[:2000], browser=engine, viewport=vp.name,
                                 duration_ms=res.duration_ms, attempts=job["attempts"], step_results=res.step_results,
                                 evidence_ids=evidence_ids, healing=res.healing, failure_kind=kind))
            tc = db.get(TestCase, case["id"])
            if tc:
                tc.last_status = res.status
        level = "error" if res.status == FAILED else ("warning" if res.status in (BLOCKED, MANUAL) else "info")
        if not self.quiet_events or res.status != PASSED:
            await self.emit("test", f"{case['key']} {res.status}" + (f": {res.reason[:200]}" if res.reason else ""),
                            {"case": case["key"], "status": res.status, "browser": engine, "viewport": vp.name,
                             "duration_ms": res.duration_ms, "evidence": evidence_ids[:2], "failure_kind": kind,
                             "url": redact_url(case.get("url") or ""), "title": case.get("title", "")[:120]}, level=level)

    async def _run_audit_job(self, job: dict):
        from app.schemas.assessment import Viewport
        p = job["payload"]
        cats = set(self.cfg.categories)
        vp, idx, url, engine = Viewport.model_validate(p["viewport"]), p["idx"], p["url"], p["engine"]
        await self._throttle(url)
        try:
            out = await asyncio.wait_for(audit_page(self.bm, self.cfg, url, engine, vp,
                                                    do_layout="responsive" in cats, do_a11y="accessibility" in cats and idx == 0,
                                                    do_perf="performance" in cats and idx == 0,
                                                    do_screens=bool(cats & {"responsive", "visual"}) or idx == 0),
                                         timeout=self.cfg.test_timeout_s + 60)
        except asyncio.TimeoutError:
            msg = f"Infrastructure: audit exceeded {self.cfg.test_timeout_s + 60} s"
            if not await asyncio.to_thread(jobs.retry_later, job["id"], self.owner, msg):
                with session_scope() as db:
                    jobs.complete(db, job["id"], self.owner, {"status": "failed", "error": msg}, status="failed")
            return
        await self._store_audit(url, out, vp, idx, job)

    async def _store_audit(self, url: str, out: AuditOutput, vp, idx: int, job: dict):
        if out.error and out.viewport_png is None:
            await self.emit("log", f"Audit issue on {redact_url(url)} [{out.browser} {vp.name}]: {out.error}",
                            {"url": redact_url(url)}, level="warning")
        ev_ids: list[str] = []
        visual_obs: list[D.Observation] = []
        with session_scope() as db:
            if not jobs.complete(db, job["id"], self.owner, {"status": out.status, "error": out.error}):
                return
            shot_id = full_id = ann_id = None
            try:
                if out.viewport_png:
                    shot_id = save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="screenshot",
                                            data=out.viewport_png, ext="png", page_url=url, browser=out.browser,
                                            viewport=vp.name, meta={"size": list(vp.size)}).id
                    ev_ids.append(shot_id)
                if out.fullpage_png:
                    full_id = save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="fullpage",
                                            data=out.fullpage_png, ext="png", page_url=url, browser=out.browser,
                                            viewport=vp.name, meta={"size": list(vp.size)}).id
                if out.annotated_png:
                    ann_id = save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="annotated",
                                           data=out.annotated_png, ext="png", page_url=url, browser=out.browser,
                                           viewport=vp.name, meta={"issues": len(out.layout_issues)}).id
                    ev_ids.append(ann_id)
            except QuotaExceeded as exc:
                await self.emit("log", str(exc), {}, level="warning")
            if out.a11y is not None:
                db.add(AccessibilityResult(run_id=self.run_id, page_url=url, browser=out.browser, viewport=vp.name,
                                           engine=out.a11y_engine or "axe-core", violations=out.a11y["violations"],
                                           passes=out.a11y["passes"], incomplete=out.a11y["incomplete"],
                                           inapplicable=out.a11y["inapplicable"], by_impact=out.a11y["by_impact"],
                                           rules=out.a11y["rules"]))
            if out.perf_metrics is not None:
                db.add(PerformanceResult(run_id=self.run_id, page_url=url, browser=out.browser, viewport=vp.name,
                                         source="playwright-lab", profile=out.perf_profile, metrics=out.perf_metrics,
                                         unavailable=out.perf_unavailable))
            if "visual" in self.cfg.categories and (full_id or shot_id):
                visual_obs = self._visual_compare(db, url, out.browser, vp, full_id or shot_id,
                                                  out.fullpage_png or out.viewport_png)
            obs = out.observations + visual_obs
            for o in obs:
                if not o.evidence_ids:
                    o.evidence_ids = ev_ids[:]
            if obs:
                from sqlalchemy import update as _upd
                db.execute(_upd(RunJob).where(RunJob.id == job["id"]).values(observations=[asdict(o) for o in obs]))
        if shot_id:
            # keep only a small set of candidate screenshots (by evidence id) for vision; never hold all images in memory
            self.screens.append((url, out.browser, vp.name, shot_id, len(out.layout_issues)))
            self.screens = sorted(self.screens, key=lambda s: (-s[4], s[2]))[: max(12, self.cfg.ai.max_vision_images * 3)]
        await self.emit("screenshot", f"Audited {redact_url(url)} [{out.browser} {vp.name}]: {len(out.layout_issues)} layout "
                                      f"issue(s), {out.a11y['violations'] if out.a11y else 'n/a'} a11y violation node(s)",
                        {"url": redact_url(url), "browser": out.browser, "viewport": vp.name, "evidence_id": shot_id,
                         "annotated_id": ann_id, "status": out.status})

    def _visual_compare(self, db, url: str, engine: str, vp, evidence_id: str, png: bytes) -> list[D.Observation]:
        key = path_key(url)
        base = db.scalar(select(VisualBaseline).where(VisualBaseline.project_id == self.project_id, VisualBaseline.page_key == key,
                                                      VisualBaseline.browser == engine, VisualBaseline.viewport == vp.name,
                                                      VisualBaseline.status == "approved").order_by(VisualBaseline.id.desc()))
        if base is None:
            for old in db.scalars(select(VisualBaseline).where(VisualBaseline.project_id == self.project_id, VisualBaseline.page_key == key,
                                                               VisualBaseline.browser == engine, VisualBaseline.viewport == vp.name,
                                                               VisualBaseline.status == "pending")):
                old.status = "superseded"
            db.add(VisualBaseline(project_id=self.project_id, page_key=key, browser=engine, viewport=vp.name,
                                  evidence_id=evidence_id, status="pending", source_run_id=self.run_id,
                                  threshold=self.cfg.visual_threshold))
            self.bump("baselines_proposed")
            return []
        bev = db.get(Evidence, base.evidence_id)
        try:
            diff = compare_images(read_evidence(bev), png, base.ignore_regions)
        except (OSError, ValueError) as exc:
            log.warning("Visual compare failed: %s", exc)
            return []
        diff_id = None
        changed = diff.changed(base.threshold)
        if changed:
            try:
                diff_id = save_evidence(db, project_id=self.project_id, run_id=self.run_id, kind="diff", data=diff.heatmap_png,
                                        ext="png", page_url=url, browser=engine, viewport=vp.name,
                                        meta={"ratio": diff.pixel_diff_ratio, "ssim": diff.ssim, "regions": diff.changed_regions[:10]}).id
            except QuotaExceeded:
                pass
        db.add(VisualComparison(project_id=self.project_id, run_id=self.run_id, baseline_id=base.id, page_url=url, browser=engine,
                                viewport=vp.name, current_evidence_id=evidence_id, diff_evidence_id=diff_id,
                                pixel_diff_ratio=diff.pixel_diff_ratio, ssim=diff.ssim, threshold=base.threshold,
                                size_changed=diff.size_changed, result="changed" if changed else "match"))
        self.bump("visual_compared")
        if not changed:
            return []
        self.bump("visual_changed")
        return [D.Observation(category=D.VISUAL_REGRESSION, subtype="baseline_diff", identity=f"{key}|{engine}|{vp.name}",
                              signature="baseline-diff", title="Visual change versus approved baseline",
                              description=f"{diff.pixel_diff_ratio * 100:.2f}% of pixels differ (threshold {base.threshold * 100:.2f}%), "
                                          f"SSIM {diff.ssim:.3f}{', page size changed' if diff.size_changed else ''}. "
                                          "Review: approve a new baseline if the change is intended.",
                              page_url=url, browser=engine, viewport=vp.name,
                              detail={"pixel_diff_ratio": diff.pixel_diff_ratio, "ssim": diff.ssim, "baseline_id": base.id,
                                      "regions": diff.changed_regions[:10]},
                              evidence_ids=[x for x in (diff_id, evidence_id, base.evidence_id) if x], confidence=0.8)]

    async def _lighthouse(self, pages):
        if "chromium" not in self.cfg.browsers:
            return
        await self.emit("log", "Running Lighthouse (lab) on audited pages", {})
        for cp in pages[:5]:
            if self.is_cancelled() or time.monotonic() > self.deadline:
                break
            url = cp.final_url or cp.url
            vp = self.cfg.viewports[0]
            r = await run_lighthouse(url, self.cfg.performance, vp.is_mobile)
            if not r.get("available"):
                await self.emit("log", f"Lighthouse unavailable for {redact_url(url)}: {r.get('reason')}", {}, level="warning")
                break
            with session_scope() as db:
                m = r["metrics"]
                db.add(PerformanceResult(run_id=self.run_id, page_url=url, browser="chromium", viewport=vp.name,
                                         source=f"lighthouse {r.get('version')}", profile=self.cfg.performance.model_dump(),
                                         metrics={**m, "score": r.get("score")}, unavailable=[k for k, v in m.items() if v is None]))

    async def _vision(self):
        if not self.screens and self.cfg.ai.vision and self.provider_cfg:  # resumed run: candidates from saved evidence
            with session_scope() as db:
                self.screens = [(e.page_url or "", e.browser or "", e.viewport or "", e.id, 0) for e in db.scalars(
                    select(Evidence).where(Evidence.run_id == self.run_id, Evidence.kind == "screenshot")
                    .order_by(Evidence.created_at.desc()).limit(self.cfg.ai.max_vision_images * 3))]
        if not (self.cfg.ai.vision and self.provider_cfg and self.screens):
            why = ("AI vision review not selected" if not self.cfg.ai.vision else
                   "No AI provider configured" if not self.provider_cfg else "No screenshots were captured")
            self.set_stage("vision", "skipped", why)
            return
        self.check_cancel()
        self.set_stage("vision", "running")
        await self.emit("stage", "Vision analysis of screenshots", {"stage": "vision"}, stage="vision")
        # prioritise screenshots with deterministic layout findings (uncertain/high-impact first)
        picks = sorted(self.screens, key=lambda s: (-s[4], s[2]))[: self.cfg.ai.max_vision_images]
        ctx = self.agent_ctx
        found: list[D.Observation] = []
        for url, engine, vpn, ev_id, _ in picks:
            if self._stopping():
                break
            with session_scope() as db:
                ev = db.get(Evidence, ev_id)
                png = read_evidence(ev) if ev else None
            if png is None:
                continue
            small = await asyncio.to_thread(thumbnail, png, 1024, 80)
            out = await AG.invoke(ctx, "vision", "Inspect this screenshot of a web page for visual defects: overlapping or clipped text, "
                                  "misalignment, blank regions, broken images, unreadable text, off-screen controls. Do not report "
                                  "intended design (e.g. sticky headers, cookie banners). Return an empty list if none. Regions in pixels.",
                                  {"page": path_key(url), "browser": engine, "viewport": vpn},
                                  AG.VisionOut, lambda: AG.VisionOut(issues=[]), images=[small], use_vision_model=True,
                                  input_summary={"url": redact_url(url), "viewport": vpn, "evidence_id": ev_id})
            if not out.is_ai:
                await self.emit("agent", f"Vision agent skipped: {out.error or 'fallback'}", {"agent": "vision", "status": out.status})
                break
            for iss in out.output.issues:
                found.append(D.Observation(
                    category=D.AI_SUSPECTED, subtype=iss.type, identity=f"{url}|{iss.type}|{iss.description[:40]}",
                    signature=iss.type, title=f"AI-suspected visual issue: {iss.type.replace('_', ' ')}",
                    description=f"{iss.description} (suggested by {out.model}; not confirmed by deterministic checks)",
                    page_url=url, browser=engine, viewport=vpn, detail={"region": iss.region, "model": out.model,
                                                                         "agent_run_id": out.agent_run_id},
                    evidence_ids=[ev_id], confidence=min(iss.confidence, 0.6), source="ai_suspected"))
            await self.emit("agent", f"Vision agent ({out.model}) reported {len(out.output.issues)} suspected issue(s) on "
                                     f"{redact_url(url)} [{vpn}]", {"agent": "vision", "status": out.status})
        self._record_observations("vision", f"vision:{self.attempt}", found)
        if self.stages["vision"]["status"] == "running":
            self.set_stage("vision", "completed")

    def _record_observations(self, kind: str, key: str, obs: list[D.Observation]):
        """Store observations not tied to a queued job (discovery, vision) as a finished job record."""
        with session_scope() as db:
            if db.scalar(select(RunJob.id).where(RunJob.run_id == self.run_id, RunJob.key == key)):
                return
            db.add(RunJob(run_id=self.run_id, kind=kind, key=key, payload={}, status="done", attempts=1,
                          observations=[asdict(o) for o in obs] or None, result={"observations": len(obs)},
                          updated_at=jobs.utcnow()))

    # ---- finalize ----------------------------------------------------------------
    @staticmethod
    def _consolidate(observations: list[D.Observation]) -> list[D.Observation]:
        img_fail = {(o.identity, o.page_url) for o in observations if o.category == D.FAILED_ASSET and o.subtype == "image"}
        return [o for o in observations if not (o.category == D.BROKEN_IMAGE and (o.identity, o.page_url) in img_fail)]

    def _persist_observations(self) -> list[int]:
        """Turn not-yet-persisted job observations into findings, exactly once (same transaction marks them persisted)."""
        with session_scope() as db:
            raw = jobs.take_unpersisted(db, self.run_id)
            obs = self._consolidate([D.Observation(**o) for o in raw])
            deduped = D.deduplicate(obs)
            ids: list[int] = []
            if deduped:
                project = db.get(Project, self.project_id)
                ids = persist_findings(db, project, self.run_id, deduped)["finding_ids"]
        self.counts["observations"] = int(self.counts.get("observations") or 0) + len(obs)
        return ids

    async def _finalize(self, status: str, error: str | None = None, analyse: bool = True):
        stats: dict[str, Any] = {}
        self.set_stage("report", "running")
        try:
            if status == "cancelled" and hasattr(self, "project_id"):
                await asyncio.to_thread(jobs.cancel_pending, self.run_id)
            finding_ids = await asyncio.to_thread(self._persist_observations) if hasattr(self, "project_id") else []
            if hasattr(self, "project_id"):
                await asyncio.to_thread(self._refresh_counts)
            if status == "completed":
                # never call a run "completed" when scheduled work was not delivered
                status, reasons = derive_outcome(status, {**self.counts, "incomplete_reasons": self.incomplete})
                self.counts["incomplete_reasons"] = reasons
            if analyse and hasattr(self, "agent_ctx") and status in ("completed", "partial", "cancelled"):
                await self._defect_analysis(finding_ids)
                stats = await self._summaries(status)
        except Exception as exc:  # noqa: BLE001
            log.exception("Finalize failed")
            error = (error or "") + f" | finalize: {exc.__class__.__name__}: {str(exc)[:300]}"
            status = "failed"
        self.set_stage("report", "completed" if status not in ("failed", "paused") else ("pending" if status == "paused" else "failed"))
        with session_scope() as db:
            run = db.get(Run, self.run_id)
            if run:
                run.status = status
                run.stage = status
                run.finished_at = datetime.now(timezone.utc)
                run.counts = {**(run.counts or {}), **self.counts}
                run.error = error
                run.pause_requested = False
                if stats:
                    run.summary = {**(run.summary or {}), **stats}
        label = {"partial": "Run partial (not all scheduled work finished; partial results kept, resumable)",
                 "paused": "Run paused (resume to continue from the checkpoint)"}.get(status, f"Run {status}")
        await self.emit("done", label + (f": {error}" if error else ""), {"status": status, "counts": self.counts},
                        level="error" if status == "failed" else "info", stage=status)
        if status == "paused":
            return
        try:
            from app.integrations.notify import notify_run_finished
            await notify_run_finished(self.run_id)
        except Exception:  # noqa: BLE001 - notifications must not break runs
            log.exception("Notification failed")

    async def _defect_analysis(self, finding_ids: list[int]):
        if not finding_ids:
            return
        order = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3, "Informational": 4}
        with session_scope() as db:
            rows = db.scalars(select(Finding).where(Finding.id.in_(finding_ids), Finding.possible_cause == "")).all()
            items = sorted(({"fingerprint": f.fingerprint, "title": f.title, "category": f.category, "severity": f.severity,
                             "description": f.description[:400], "occurrences": f.occurrence_count} for f in rows),
                           key=lambda x: order.get(x["severity"], 5))[:12]
        if not items:
            return
        fps = {i["fingerprint"] for i in items}
        out = await AG.invoke(self.agent_ctx, "defect_analysis", "For each defect, suggest a possible root cause and a developer "
                              "recommendation. These are suggestions, not confirmed facts. Echo each fingerprint exactly.",
                              {"defects": items}, AG.DefectAnalysisOut, lambda: AG.fallback_defect(items),
                              input_summary={"defects": len(items)})
        src = f"ai:{out.model}" if out.is_ai else "rule-based"
        with session_scope() as db:
            for a in out.output.analyses:
                if a.fingerprint not in fps:
                    continue  # ignore hallucinated fingerprints
                f = db.scalar(select(Finding).where(Finding.project_id == self.project_id, Finding.fingerprint == a.fingerprint))
                if f:
                    f.possible_cause = a.possible_cause
                    f.recommendation = a.recommendation
                    f.possible_cause_source = src
        await self.emit("agent", f"Defect analysis: {len(out.output.analyses)} suggestion(s) ({src})",
                        {"agent": "defect_analysis", "status": out.status})

    async def _summaries(self, status: str) -> dict:
        from app.services.regression import compare_runs
        sev: dict[str, int] = {}
        cat: dict[str, int] = {}
        with session_scope() as db:
            fids = db.scalars(select(Occurrence.finding_id).where(Occurrence.run_id == self.run_id).distinct()).all()
            for f in db.scalars(select(Finding).where(Finding.id.in_(fids))):
                sev[f.severity] = sev.get(f.severity, 0) + 1
                cat[f.category] = cat.get(f.category, 0) + 1
            prev = db.scalar(select(Run).where(Run.project_id == self.project_id, Run.id < self.run_id,
                                               Run.status.in_(["completed", "partial"])).order_by(Run.id.desc()))
            prev_id = prev.id if prev else None
        reg = compare_runs(prev_id, self.run_id) if prev_id else None
        cr = self.counts.get("case_results") or {}
        stats = {"start_url": redact_url(self.cfg.start_url), "mode": self.cfg.mode, "pages_crawled": self.counts.get("pages_crawled", 0),
                 "capped": self.counts.get("crawl_capped"), "cases": self.counts.get("cases_total", 0),
                 "executed": cr.get(PASSED, 0) + cr.get(FAILED, 0), "passed": cr.get(PASSED, 0), "failed": cr.get(FAILED, 0),
                 "blocked": cr.get(BLOCKED, 0), "skipped": cr.get(SKIPPED, 0), "manual": cr.get(MANUAL, 0),
                 "not_executed": cr.get(NOT_EXECUTED, 0),
                 "unique_defects": self.counts.get("unique_defects", 0), "occurrences": self.counts.get("observations", 0),
                 "pending": self.counts.get("executions_pending", 0), "unique_cases": self.counts.get("unique_cases"),
                 "by_severity": sev, "by_category": cat, "browsers": self.cfg.browsers,
                 "viewports": [v.label for v in self.cfg.viewports], "status": status}
        rep = await AG.invoke(self.agent_ctx, "reporting", "Write an executive summary and a technical summary of this QA run, "
                              "developer recommendations and limitations. Use only the numbers provided; do not invent metrics.",
                              {"stats": stats, "skipped_checks": self.skipped_checks[:10],
                               "regression": reg["counts"] if reg else None}, AG.ReportOut, lambda: AG.fallback_report(stats),
                              input_summary={"unique_defects": self.counts.get("unique_defects", 0)})
        out = {"stats": stats, "report": rep.output.model_dump(), "report_source": f"ai:{rep.model}" if rep.is_ai else "template",
               "skipped_checks": self.skipped_checks}
        if reg:
            def fb():
                c = reg["counts"]
                return AG.RegressionOut(narrative=f"Compared with run #{prev_id}: {c['new']} new, {c['resolved']} no longer observed, "
                                                  f"{c['recurring']} recurring defect(s); {c['visual_changed']} visual change(s).")
            nar = await AG.invoke(self.agent_ctx, "regression", "Summarise the regression comparison for a QA lead in 3-5 sentences. "
                                  "Use only the provided numbers and titles.", reg, AG.RegressionOut, fb,
                                  input_summary=reg["counts"])
            out["regression"] = {**reg, "narrative": nar.output.narrative, "narrative_source": f"ai:{nar.model}" if nar.is_ai else "template"}
        return out


def _by_source(deduped) -> dict[str, int]:
    out: dict[str, int] = {}
    for d in deduped:
        src = getattr(d, "source", None) or "deterministic"
        out[src] = out.get(src, 0) + 1
    return out


class ScopeError(Exception):
    pass


async def run_pipeline(run_id: int, transport: Any = None) -> None:
    await Pipeline(run_id, transport).run()
