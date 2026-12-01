"""Safe Playwright execution of validated test cases.

Statuses: Passed, Failed, Skipped, Blocked, Not executed, Requires manual verification.
Every non-pass status carries a reason.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PWTimeout

from app.core.redact import redact_text, redact_url
from app.schemas.assessment import AssessmentConfig, StagingAuth, Viewport
from app.security.url_guard import in_scope
from app.testing import actions as A
from app.testing.browser import BrowserManager, NetworkPolicy, PageMonitor, attach_monitor, safe_close
from app.testing.page_scripts import ELEMENT_SAFETY_JS, FORM_VALIDITY_JS

PASSED, FAILED, SKIPPED, BLOCKED, NOT_EXECUTED, MANUAL = (
    "Passed", "Failed", "Skipped", "Blocked", "Not executed", "Requires manual verification")
TRANSIENT = re.compile(r"(Target closed|Navigation failed because page crashed|net::ERR_(CONNECTION|NETWORK|TIMED_OUT)|"
                       r"NS_ERROR_NET|Timeout \d+ms exceeded while waiting for (navigation|load))", re.I)

HealerFn = Callable[[Page, A.Locator, str], Awaitable[tuple[A.Locator | None, dict]]]


@dataclass
class ExecResult:
    status: str
    reason: str = ""
    actual: str = ""
    duration_ms: int = 0
    attempts: int = 1
    step_results: list[dict] = field(default_factory=list)
    screenshots: list[tuple[str, bytes]] = field(default_factory=list)  # (name, png)
    trace_zip: bytes | None = None
    video_path: str | None = None
    healing: list[dict] = field(default_factory=list)
    console_errors: list[str] = field(default_factory=list)
    # For Failed results: "defect" (an assertion about the website failed), "automation"
    # (the test could not locate or drive an element: inconclusive, not a confirmed defect)
    # or "infrastructure" (browser/network problem).
    failure_kind: str | None = None


AUTOMATION_PATTERNS = re.compile(r"(Element not found|^(?!Text ).{0,300} not found$|Form .* not found|strict mode violation|"
                                 r"element is not (visible|enabled|attached|stable)|Element is outside of the viewport|"
                                 r"intercepts pointer events)", re.I)


def classify_failure(reason: str, step_detail: str = "") -> str:
    """Classify a failed execution without inflating defect counts."""
    if (reason or "").startswith("Infrastructure:"):
        return "infrastructure"
    text = step_detail or reason or ""
    if AUTOMATION_PATTERNS.search(text) or re.search(r"\) timed out$", reason or ""):
        return "automation"
    return "defect"


class StepBlocked(Exception):
    pass


class StepFailed(Exception):
    pass


def resolve(page: Page, loc: A.Locator):
    s, v = loc.strategy, loc.value
    if s == "css":
        out = page.locator(v)
    elif s == "role":
        out = page.get_by_role(v, name=loc.name, exact=loc.exact) if loc.name else page.get_by_role(v)
    elif s == "text":
        out = page.get_by_text(v, exact=loc.exact)
    elif s == "label":
        out = page.get_by_label(v, exact=loc.exact)
    elif s == "testid":
        out = page.get_by_test_id(v)
    elif s == "placeholder":
        out = page.get_by_placeholder(v, exact=loc.exact)
    elif s == "alt":
        out = page.get_by_alt_text(v, exact=loc.exact)
    else:
        out = page.get_by_title(v, exact=loc.exact)
    return out.nth(loc.nth) if loc.nth is not None else out


async def _single(page: Page, loc: A.Locator, timeout_ms: int = 5000):
    target = resolve(page, loc)
    try:
        await target.first.wait_for(state="attached", timeout=timeout_ms)
    except PWTimeout:
        return None, 0
    n = await target.count()
    return (target if loc.nth is not None else target.first), n


def deterministic_heal_candidates(loc: A.Locator, description: str) -> list[A.Locator]:
    names = [x for x in [loc.name, loc.value if loc.strategy in ("text", "label", "placeholder", "title") else None] if x]
    m = re.search(r"['\"]([^'\"]{2,80})['\"]", description or "")
    if m:
        names.append(m.group(1))
    out: list[A.Locator] = []
    desc = (description or "").lower()
    roles = ["button", "link", "tab", "menuitem", "checkbox", "radio"]
    hinted = [r for r in roles if re.search(rf"{r}", desc)]
    order = hinted + [r for r in roles[:4] if r not in hinted]
    for n in names:
        # exact names only: a fuzzy match could silently target a different element
        for role in order:
            out.append(A.Locator(strategy="role", value=role, name=n, exact=True))
        out.append(A.Locator(strategy="text", value=n, exact=True))
        out.append(A.Locator(strategy="label", value=n, exact=True))
    if loc.strategy == "css":
        idm = re.match(r"^#([A-Za-z][\w-]*)$", loc.value)
        if idm:
            out.append(A.Locator(strategy="testid", value=idm.group(1)))
            out.append(A.Locator(strategy="css", value=f"[name='{idm.group(1)}']"))
    seen, uniq = set(), []
    for c in out:
        k = c.describe()
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    return uniq[:12]


async def try_heal(page: Page, loc: A.Locator, description: str, ai_healer: HealerFn | None) -> tuple[Any, A.Locator | None, dict]:
    """Return (playwright_locator, new_locator, audit). Accept a candidate only if it resolves to exactly one visible element."""
    tried = []
    for cand in deterministic_heal_candidates(loc, description):
        try:
            t = resolve(page, cand)
            n = await t.count()
            tried.append({"candidate": cand.describe(), "matches": n})
            if n == 1 and await t.first.is_visible():
                return t.first, cand, {"method": "deterministic", "original": loc.describe(), "healed": cand.describe(),
                                       "tried": tried, "validated": "exactly one visible match"}
        except PlaywrightError:
            continue
    if ai_healer is not None:
        cand, meta = await ai_healer(page, loc, description)
        if cand is not None:
            try:
                t = resolve(page, cand)
                n = await t.count()
                if n == 1 and await t.first.is_visible():
                    return t.first, cand, {"method": "ai", "original": loc.describe(), "healed": cand.describe(),
                                           "tried": tried, "validated": "exactly one visible match", **meta}
                tried.append({"candidate": cand.describe(), "matches": n, "source": "ai", "rejected": "not exactly one visible match"})
            except PlaywrightError as exc:
                tried.append({"candidate": cand.describe(), "error": str(exc)[:120], "source": "ai"})
    return None, None, {"method": "none", "original": loc.describe(), "tried": tried}


def _cmp(op: str, a: int, b: int) -> bool:
    return {"eq": a == b, "gte": a >= b, "lte": a <= b, "gt": a > b, "lt": a < b}[op]


async def run_step(page: Page, step, ctx: dict) -> str:
    """Execute one validated step. Returns a short detail string. Raises StepFailed/StepBlocked."""
    a = step.action
    cfg: AssessmentConfig = ctx["cfg"]
    allowed = set(cfg.allowed_origins)
    mon: PageMonitor = ctx["monitor"]

    async def locate(loc: A.Locator, heal: bool = True):
        target, n = await _single(page, loc)
        if target is not None:
            return target, ("" if n <= 1 or loc.nth is not None else f" (ambiguous: {n} matches, used first)")
        if heal:
            t, new_loc, audit = await try_heal(page, loc, step.description, ctx.get("ai_healer"))
            audit["step"] = ctx["index"]
            ctx["healing"].append(audit)
            if t is not None:
                return t, f" (self-healed locator: {audit['healed']}; requires review)"
        raise StepFailed(f"Element not found: {loc.describe()}")

    if a == "navigate":
        if not in_scope(step.url, allowed):
            raise StepBlocked("Navigation outside authorized scope")
        resp = await page.goto(step.url, wait_until="domcontentloaded")
        ctx["last_status"] = resp.status if resp else mon.main_status
        return f"navigated, HTTP {ctx['last_status']}"
    if a in ("click", "hover", "fill", "select_option", "check", "uncheck", "submit_form"):
        target, note = await locate(step.locator, heal=True)
        if a == "click":
            info = await target.evaluate(ELEMENT_SAFETY_JS)
            ok, why = A.runtime_click_decision(info, mode=cfg.mode, allowed_origins=allowed,
                                               approve_state_changing=cfg.approve_state_changing,
                                               case_approved=ctx["case_approved"])
            if not ok:
                raise StepBlocked(why)
            await target.click(timeout=8000)
            await page.wait_for_timeout(300)
            return f"clicked ({why}){note}"
        if a == "hover":
            await target.hover(timeout=8000)
            return "hovered" + note
        if a == "fill":
            info = await target.evaluate(ELEMENT_SAFETY_JS)
            if info.get("input_type") in ("password", "file") or "cc-" in (info.get("autocomplete") or ""):
                if cfg.mode != "staging":
                    raise StepBlocked("Sensitive fields (password/file/payment) are only filled in staging mode")
            await target.fill(step.value, timeout=8000)
            return f"filled {len(step.value)} chars{note}"
        if a == "select_option":
            await target.select_option(step.value, timeout=8000)
            return f"selected {step.value!r}{note}"
        if a in ("check", "uncheck"):
            await (target.check if a == "check" else target.uncheck)(timeout=8000)
            return a + "ed" + note
        if a == "submit_form":
            desc = await target.evaluate("(f) => (f.id + ' ' + (f.getAttribute('action')||'') + ' ' + f.innerText).slice(0, 500)")
            forbidden = A.form_purpose_forbidden(desc)
            if forbidden:
                raise StepBlocked(forbidden)
            if not (cfg.mode == "staging" and cfg.approve_state_changing and ctx["case_approved"]):
                raise StepBlocked("Form submission not approved")
            ctx["policy"].allow_writes = True
            try:
                await target.evaluate("(f) => f.requestSubmit ? f.requestSubmit() : f.submit()")
                await page.wait_for_load_state("domcontentloaded")
            finally:
                ctx["policy"].allow_writes = False
            return "submitted (approved staging)"
    if a == "press":
        allowed_keys = A.SAFE_KEYS if cfg.mode == "read_only" else A.INTERACTIVE_KEYS
        if step.key not in allowed_keys:
            raise StepBlocked(f"Key {step.key} not allowed")
        if step.locator:
            target, note = await locate(step.locator)
            await target.press(step.key.replace("Space", " ") if step.key == "Space" else step.key)
        else:
            await page.keyboard.press(step.key)
        await page.wait_for_timeout(150)
        return f"pressed {step.key}"
    if a == "wait":
        await page.wait_for_timeout(step.ms)
        return f"waited {step.ms} ms"
    if a == "wait_for":
        target = resolve(page, step.locator)
        try:
            await target.first.wait_for(state=step.state, timeout=step.timeout_ms)
        except PWTimeout as exc:
            raise StepFailed(f"{step.locator.describe()} did not become {step.state} within {step.timeout_ms} ms") from exc
        return f"{step.locator.describe()} is {step.state}"
    if a in ("go_back", "go_forward", "reload"):
        resp = await getattr(page, a)(wait_until="domcontentloaded")
        if resp is not None:
            ctx["last_status"] = resp.status
        return f"{a.replace('_', ' ')} -> {redact_url(page.url)}"
    if a == "scroll":
        if step.to == "element" and step.locator:
            target, _ = await locate(step.locator, heal=False)
            await target.scroll_into_view_if_needed()
        else:
            await page.evaluate("(to) => window.scrollTo(0, to === 'top' ? 0 : document.body.scrollHeight)", step.to)
        return f"scrolled to {step.to}"
    if a == "screenshot":
        png = await page.screenshot(type="png")
        ctx["screenshots"].append((step.name, png))
        return "screenshot captured"
    # ---- assertions ----
    if a == "assert_url_contains":
        if step.value not in page.url:
            raise StepFailed(f"URL {redact_url(page.url)} does not contain {step.value!r}")
        return "URL matches"
    if a == "assert_url_not_contains":
        if step.value in page.url:
            raise StepFailed(f"URL {redact_url(page.url)} unexpectedly contains {step.value!r}")
        return "URL does not contain value"
    if a == "assert_url_equals":
        if page.url.rstrip("/") != step.value.rstrip("/"):
            raise StepFailed(f"URL is {redact_url(page.url)}, expected {redact_url(step.value)}")
        return "URL equals expected"
    if a == "assert_title_contains":
        t = await page.title()
        if step.value.lower() not in t.lower():
            raise StepFailed(f"Title {t!r} does not contain {step.value!r}")
        return f"title {t!r}"
    if a in ("assert_visible", "assert_hidden", "assert_enabled", "assert_focused", "assert_checked", "assert_not_checked"):
        target = resolve(page, step.locator)
        target = target if step.locator.nth is not None else target.first
        try:
            if a == "assert_visible":
                await target.wait_for(state="visible", timeout=step.timeout_ms)
            elif a == "assert_hidden":
                await target.wait_for(state="hidden", timeout=step.timeout_ms)
            elif a == "assert_enabled":
                if not await target.is_enabled(timeout=step.timeout_ms):
                    raise StepFailed(f"{step.locator.describe()} is disabled")
            elif a == "assert_focused":
                ok = await target.evaluate("(e) => e === document.activeElement", timeout=step.timeout_ms)
                if not ok:
                    raise StepFailed(f"{step.locator.describe()} is not focused")
            elif a in ("assert_checked", "assert_not_checked"):
                c = await target.is_checked(timeout=step.timeout_ms)
                if c != (a == "assert_checked"):
                    raise StepFailed(f"{step.locator.describe()} checked={c}")
        except PWTimeout as exc:
            raise StepFailed(f"{step.locator.describe()} was not {a.replace('assert_', '')} within {step.timeout_ms} ms") from exc
        return a.replace("assert_", "") + " confirmed"
    if a == "assert_text_contains":
        if step.locator:
            target = resolve(page, step.locator).first
            try:
                txt = await target.inner_text(timeout=5000)
            except PWTimeout as exc:
                raise StepFailed(f"{step.locator.describe()} not found") from exc
        else:
            txt = await page.inner_text("body")
        if step.value.lower() not in txt.lower():
            raise StepFailed(f"Text {step.value!r} not found")
        return "text present"
    if a == "assert_count":
        n = await resolve(page, step.locator).count()
        if not _cmp(step.op, n, step.value):
            raise StepFailed(f"{step.locator.describe()} count {n} not {step.op} {step.value}")
        return f"count {n}"
    if a == "assert_attribute":
        target = resolve(page, step.locator).first
        try:
            v = await target.get_attribute(step.name, timeout=5000)
        except PWTimeout as exc:
            raise StepFailed(f"{step.locator.describe()} not found") from exc
        if (v or "") != step.value:
            raise StepFailed(f"Attribute {step.name}={v!r}, expected {step.value!r}")
        return f"{step.name}={v!r}"
    if a == "assert_status":
        st = mon.main_status if mon.main_status is not None else ctx.get("last_status")
        if st is None:
            raise StepFailed("No HTTP status recorded for the last navigation")
        if not _cmp(step.op, st, step.value):
            raise StepFailed(f"HTTP status {st} not {step.op} {step.value}")
        return f"HTTP {st}"
    if a == "assert_no_console_errors":
        if mon.console_errors:
            raise StepFailed(f"{len(mon.console_errors)} console error(s): {redact_text(mon.console_errors[0])[:200]}")
        return "no console errors"
    if a == "assert_no_page_errors":
        errs = [o for o in mon.observations if o.category == "js_error"]
        if errs:
            raise StepFailed(f"{len(errs)} uncaught exception(s): {errs[0].description[:200]}")
        return "no uncaught exceptions"
    if a in ("assert_form_invalid", "assert_form_valid"):
        if step.locator.strategy != "css":
            raise StepFailed("Form validity assertions require a CSS locator")
        r = await page.evaluate(FORM_VALIDITY_JS, step.locator.value)
        if not r.get("found"):
            raise StepFailed(f"Form {step.locator.value!r} not found")
        want_valid = a == "assert_form_valid"
        if bool(r.get("valid")) != want_valid:
            raise StepFailed(f"Form validity is {r.get('valid')}, expected {want_valid}; invalid fields: {r.get('invalid')}")
        return f"form valid={r.get('valid')} invalid fields={[x['name'] for x in r.get('invalid', [])]}"
    raise StepBlocked(f"Unsupported action {a}")


async def staging_login(bm: BrowserManager, cfg: AssessmentConfig, auth: StagingAuth, engine: str, vp: Viewport) -> tuple[Any, str]:
    """Log in once with the staging test account and return storage state. Credentials are never logged."""
    if cfg.mode != "staging":
        return None, "Authentication is only used in staging mode"
    if not in_scope(auth.login_url, set(cfg.allowed_origins)):
        return None, "Login URL is outside the authorized scope"
    policy = NetworkPolicy(set(cfg.allowed_origins), mode="staging", allow_third_party_assets=cfg.allow_third_party_assets,
                           timeout_ms=cfg.page_timeout_ms, allow_writes=True)
    res = await bm.new_context(engine, vp, policy)
    if res is None:
        return None, f"Browser {engine} unavailable"
    ctx, holder = res
    try:
        page = await ctx.new_page()
        await page.goto(auth.login_url, wait_until="domcontentloaded")
        await page.fill(auth.username_selector, auth.username)
        await page.fill(auth.password_selector, auth.password)
        await page.click(auth.submit_selector)
        await page.wait_for_load_state("domcontentloaded")
        await page.wait_for_timeout(800)
        if auth.success_url_contains and auth.success_url_contains not in page.url:
            return None, "Login did not reach the expected URL"
        return await ctx.storage_state(), "logged in"
    except PlaywrightError as exc:
        return None, f"Login failed: {redact_text(str(exc).splitlines()[0])[:200]}"
    finally:
        policy.allow_writes = False
        await safe_close(ctx)


async def execute_case(bm: BrowserManager, case: dict, cfg: AssessmentConfig, engine: str, vp: Viewport, *,
                       ai_healer: HealerFn | None = None, storage_state: Any = None, video_dir: str | None = None,
                       deadline: float | None = None) -> ExecResult:
    t0 = time.perf_counter()
    steps, issues = A.validate_steps(case.get("steps"))
    if any(i.decision == "reject" for i in issues):
        return ExecResult(BLOCKED, "Malformed steps rejected by schema validation: " +
                          "; ".join(i.reason for i in issues if i.decision == "reject")[:600])
    if not steps:
        return ExecResult(NOT_EXECUTED, "Case has no executable steps")
    approved = case.get("review_status") == "approved"
    pol = A.static_policy(steps, mode=cfg.mode, allowed_origins=set(cfg.allowed_origins),
                          approve_state_changing=cfg.approve_state_changing, case_approved=approved)
    blocks = [i for i in pol if i.decision == "block"]
    if blocks:
        return ExecResult(BLOCKED, "Blocked by safety policy: " + "; ".join(f"step {i.index + 1}: {i.reason}" for i in blocks)[:600])
    reviews = [i for i in pol if i.decision == "review"]
    if reviews:
        return ExecResult(MANUAL, "Requires review before execution: " + "; ".join(i.reason for i in reviews)[:600])
    if not in_scope(case.get("url", ""), set(cfg.allowed_origins)):
        return ExecResult(BLOCKED, "Case URL is outside the authorized scope")
    if deadline is not None and time.monotonic() > deadline:
        return ExecResult(NOT_EXECUTED, "Run duration limit reached before this case")

    attempts = 0
    last: ExecResult | None = None
    while attempts <= cfg.retries:
        attempts += 1
        last = await _attempt(bm, case, steps, cfg, engine, vp, approved, ai_healer, storage_state, video_dir)
        last.attempts = attempts
        if last.status == FAILED and last.reason.startswith("Infrastructure:") and attempts <= cfg.retries:
            await asyncio.sleep(1.0)
            continue
        break
    assert last is not None
    last.duration_ms = int((time.perf_counter() - t0) * 1000)
    return last


async def _attempt(bm, case, steps, cfg, engine, vp, approved, ai_healer, storage_state, video_dir) -> ExecResult:
    policy = NetworkPolicy(set(cfg.allowed_origins), mode=cfg.mode, allow_third_party_assets=cfg.allow_third_party_assets,
                           timeout_ms=cfg.page_timeout_ms)
    res = await bm.new_context(engine, vp, policy, record_video_dir=video_dir if cfg.record_video else None,
                               storage_state=storage_state)
    if res is None:
        return ExecResult(SKIPPED, f"Browser '{engine}' is not supported/installed: {bm.unsupported.get(engine, '')}")
    bctx, holder = res
    mon = PageMonitor(case.get("url", ""), engine, vp.name)
    holder["monitor"] = mon
    result = ExecResult(PASSED)
    ctx: dict[str, Any] = {"cfg": cfg, "monitor": mon, "policy": policy, "case_approved": approved, "healing": [],
                           "screenshots": result.screenshots, "ai_healer": ai_healer, "last_status": None, "index": 0}
    page = None
    try:
        if cfg.record_trace:
            await bctx.tracing.start(screenshots=True, snapshots=True)
        page = await bctx.new_page()
        attach_monitor(page, mon)
        if steps[0].action != "navigate":  # type: ignore[attr-defined]
            resp = await page.goto(case["url"], wait_until="domcontentloaded")
            ctx["last_status"] = resp.status if resp else None
        for i, step in enumerate(steps):
            ctx["index"] = i
            st0 = time.perf_counter()
            try:
                detail = await asyncio.wait_for(run_step(page, step, ctx), timeout=30)
                result.step_results.append({"index": i, "action": step.action, "description": step.description,
                                            "status": "passed", "detail": redact_text(detail)[:400],
                                            "duration_ms": int((time.perf_counter() - st0) * 1000)})
            except StepBlocked as exc:
                result.step_results.append({"index": i, "action": step.action, "description": step.description,
                                            "status": "blocked", "detail": str(exc)[:400]})
                result.status, result.reason = BLOCKED, f"Step {i + 1} ({step.action}) blocked: {exc}"
                break
            except StepFailed as exc:
                result.step_results.append({"index": i, "action": step.action, "description": step.description,
                                            "status": "failed", "detail": redact_text(str(exc))[:400]})
                result.status = FAILED
                result.reason = f"Step {i + 1} ({step.action}) failed: {redact_text(str(exc))[:300]}"
                break
            except (PWTimeout, asyncio.TimeoutError) as exc:
                result.step_results.append({"index": i, "action": step.action, "description": step.description,
                                            "status": "failed", "detail": "timeout"})
                result.status = FAILED
                result.reason = f"Step {i + 1} ({step.action}) timed out"
                if step.action == "navigate":  # type: ignore[attr-defined]
                    result.reason = "Infrastructure: navigation timeout"
                break
            except PlaywrightError as exc:
                msg = str(exc).splitlines()[0][:300]
                result.step_results.append({"index": i, "action": step.action, "description": step.description,
                                            "status": "failed", "detail": redact_text(msg)})
                result.status = FAILED
                result.reason = ("Infrastructure: " if TRANSIENT.search(msg) else "") + f"Step {i + 1} ({step.action}) error: {redact_text(msg)}"
                break
        for j in range(len(result.step_results), len(steps)):
            result.step_results.append({"index": j, "action": steps[j].action, "description": steps[j].description,  # type: ignore[attr-defined]
                                        "status": "not_executed", "detail": "previous step did not pass"})
        result.healing = ctx["healing"]
        result.console_errors = mon.console_errors[:10]
        if result.status == PASSED:
            healed = [h for h in result.healing if h.get("healed")]
            result.actual = "All steps and assertions passed" + (
                f"; {len(healed)} locator(s) self-healed (review proposed locator updates)" if healed else "")
            if case.get("expectation_basis") == "inferred":
                result.actual += "; expected outcome was inferred, not taken from requirements"
        else:
            result.actual = result.reason
        try:
            png = await page.screenshot(type="png", timeout=10000)
            result.screenshots.append(("final" if result.status == PASSED else "failure", png))
        except PlaywrightError:
            pass
    except PlaywrightError as exc:
        result.status = FAILED
        result.reason = "Infrastructure: " + redact_text(str(exc).splitlines()[0][:300])
        result.actual = result.reason
    finally:
        if result.status == FAILED and not result.failure_kind:
            failed = next((s for s in result.step_results if s.get("status") == "failed"), {})
            detail = failed.get("detail", "") if failed.get("detail") != "timeout" else ""
            result.failure_kind = classify_failure(result.reason, detail)
        if cfg.record_trace:
            import tempfile
            from pathlib import Path
            tmp = Path(tempfile.mkdtemp(prefix="tp-trace-")) / "trace.zip"
            try:
                await bctx.tracing.stop(path=str(tmp))
                result.trace_zip = tmp.read_bytes()
            except PlaywrightError:
                pass
        if page is not None and cfg.record_video and page.video:
            try:
                result.video_path = await page.video.path()
            except PlaywrightError:
                pass
        await safe_close(bctx)
    return result
