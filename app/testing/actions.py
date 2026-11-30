"""Allowlisted test-step DSL, static validation and runtime policy.

There is no arbitrary code execution: every step is one of the Pydantic models
below, locators are restricted to safe Playwright strategies, and every action
is checked against the run's mode and scope before (static) and during
(runtime, element-aware) execution.
"""
from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator, model_validator

from app.crawler.normalize import is_state_changing_url
from app.security.url_guard import in_scope, validate_url_syntax

ENGINE_PREFIX = re.compile(r"^\s*(xpath|text|id|css|data-testid|_react|_vue|internal|nth|visible|role|js|eval)\s*[=:]", re.I)
DANGEROUS = re.compile(r"(javascript:|data:text/html|<script|\beval\(|\bFunction\(|document\.cookie|localStorage|"
                       r"sessionStorage|fetch\(|XMLHttpRequest|import\()", re.I)
RISKY_TEXT = re.compile(r"\b(delete|remove|destroy|buy|purchase|pay|order|checkout|send|submit|subscribe|register|"
                        r"sign ?up|log ?out|sign ?out|unsubscribe|reset|transfer|confirm|approve|book|donate|apply|"
                        r"upload|save|publish|post|cancel (my )?(account|subscription|order))\b", re.I)
FORBIDDEN_FORM_PURPOSE = re.compile(r"(contact|message|enquiry|inquiry|feedback|checkout|payment|card|purchase|order|"
                                    r"register|sign ?up|password|reset|delete|newsletter|subscribe|donat)", re.I)
SAFE_KEYS = {"Tab", "Shift+Tab", "Escape", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "Home", "End", "PageDown", "PageUp"}
INTERACTIVE_KEYS = SAFE_KEYS | {"Enter", "Space"}
ROLES = {"button", "link", "tab", "checkbox", "radio", "textbox", "searchbox", "combobox", "menuitem", "heading",
         "navigation", "dialog", "img", "listbox", "option", "switch", "tabpanel", "banner", "main", "contentinfo",
         "form", "region", "alert", "status", "menu", "menubar", "row", "cell", "list", "listitem", "article"}


class Locator(BaseModel):
    strategy: Literal["css", "role", "text", "label", "testid", "placeholder", "alt", "title"]
    value: str = Field(min_length=1, max_length=300)
    name: str | None = Field(default=None, max_length=200)  # accessible name for role
    exact: bool = False
    nth: int | None = Field(default=None, ge=0, le=50)

    @field_validator("value")
    @classmethod
    def _safe(cls, v: str) -> str:
        if DANGEROUS.search(v):
            raise ValueError("Locator contains a forbidden script-like pattern")
        if ">>" in v:
            raise ValueError("Chained selector engines are not allowed")
        return v

    @model_validator(mode="after")
    def _strategy_rules(self):
        if self.strategy == "css" and ENGINE_PREFIX.match(self.value):
            raise ValueError("Selector engine prefixes are not allowed; use a plain CSS selector")
        if self.strategy == "role" and self.value not in ROLES:
            raise ValueError(f"Unsupported ARIA role {self.value!r}")
        return self

    def describe(self) -> str:
        if self.strategy == "role":
            return f"role={self.value}" + (f" name={self.name!r}" if self.name else "")
        return f"{self.strategy}={self.value!r}"


class _Step(BaseModel):
    description: str = Field(default="", max_length=300)


class Navigate(_Step):
    action: Literal["navigate"]
    url: str = Field(max_length=2048)


class Click(_Step):
    action: Literal["click"]
    locator: Locator


class Fill(_Step):
    action: Literal["fill"]
    locator: Locator
    value: str = Field(max_length=1000)


class SelectOption(_Step):
    action: Literal["select_option"]
    locator: Locator
    value: str = Field(max_length=200)


class Check(_Step):
    action: Literal["check", "uncheck"]
    locator: Locator


class Press(_Step):
    action: Literal["press"]
    key: str = Field(max_length=20)
    locator: Locator | None = None


class Hover(_Step):
    action: Literal["hover"]
    locator: Locator


class Wait(_Step):
    action: Literal["wait"]
    ms: int = Field(ge=0, le=10000)


class WaitFor(_Step):
    action: Literal["wait_for"]
    locator: Locator
    state: Literal["visible", "hidden", "attached", "detached"] = "visible"
    timeout_ms: int = Field(default=5000, ge=100, le=15000)


class HistoryNav(_Step):
    action: Literal["go_back", "go_forward", "reload"]


class Scroll(_Step):
    action: Literal["scroll"]
    to: Literal["top", "bottom", "element"] = "bottom"
    locator: Locator | None = None


class Screenshot(_Step):
    action: Literal["screenshot"]
    name: str = Field(default="step", max_length=60, pattern=r"^[A-Za-z0-9 _-]+$")


class SubmitForm(_Step):
    action: Literal["submit_form"]
    locator: Locator


class AssertUrl(_Step):
    action: Literal["assert_url_contains", "assert_url_equals", "assert_url_not_contains"]
    value: str = Field(max_length=2048)


class AssertTitle(_Step):
    action: Literal["assert_title_contains"]
    value: str = Field(max_length=300)


class AssertElement(_Step):
    action: Literal["assert_visible", "assert_hidden", "assert_enabled", "assert_focused", "assert_checked",
                    "assert_not_checked"]
    locator: Locator
    timeout_ms: int = Field(default=5000, ge=100, le=15000)


class AssertText(_Step):
    action: Literal["assert_text_contains"]
    locator: Locator | None = None
    value: str = Field(min_length=1, max_length=500)


class AssertCount(_Step):
    action: Literal["assert_count"]
    locator: Locator
    op: Literal["eq", "gte", "lte", "gt"] = "gte"
    value: int = Field(ge=0, le=10000)


class AssertAttribute(_Step):
    action: Literal["assert_attribute"]
    locator: Locator
    name: str = Field(max_length=60, pattern=r"^[A-Za-z_:][-A-Za-z0-9_:.]*$")
    value: str = Field(max_length=500)


class AssertStatus(_Step):
    action: Literal["assert_status"]
    value: int = Field(ge=100, le=599)
    op: Literal["eq", "lt"] = "lt"


class AssertNoConsoleErrors(_Step):
    action: Literal["assert_no_console_errors", "assert_no_page_errors"]


class AssertForm(_Step):
    action: Literal["assert_form_invalid", "assert_form_valid"]
    locator: Locator  # css locator of the form


Step = Annotated[Union[Navigate, Click, Fill, SelectOption, Check, Press, Hover, Wait, WaitFor, HistoryNav, Scroll,
                       Screenshot, SubmitForm, AssertUrl, AssertTitle, AssertElement, AssertText, AssertCount,
                       AssertAttribute, AssertStatus, AssertNoConsoleErrors, AssertForm],
                 Field(discriminator="action")]
STEP_ADAPTER = TypeAdapter(Step)
STEPS_ADAPTER = TypeAdapter(list[Step])
ASSERTIONS = {"assert_url_contains", "assert_url_equals", "assert_url_not_contains", "assert_title_contains",
              "assert_visible", "assert_hidden", "assert_enabled", "assert_focused", "assert_checked",
              "assert_not_checked", "assert_text_contains", "assert_count", "assert_attribute", "assert_status",
              "assert_no_console_errors", "assert_no_page_errors", "assert_form_invalid", "assert_form_valid"}
STATE_CHANGING_ACTIONS = {"submit_form"}
MAX_STEPS = 40


class StepIssue(BaseModel):
    index: int
    action: str | None
    decision: Literal["reject", "review", "block"]
    reason: str


def validate_steps(raw_steps: Any) -> tuple[list[BaseModel], list[StepIssue]]:
    """Schema-validate steps. Returns (valid steps, issues). Invalid steps are rejected individually."""
    issues: list[StepIssue] = []
    valid: list[BaseModel] = []
    if not isinstance(raw_steps, list):
        return [], [StepIssue(index=-1, action=None, decision="reject", reason="Steps must be a list")]
    if len(raw_steps) > MAX_STEPS:
        issues.append(StepIssue(index=-1, action=None, decision="reject", reason=f"More than {MAX_STEPS} steps"))
        raw_steps = raw_steps[:MAX_STEPS]
    for i, raw in enumerate(raw_steps):
        try:
            valid.append(STEP_ADAPTER.validate_python(raw))
        except ValidationError as exc:
            act = raw.get("action") if isinstance(raw, dict) else None
            msg = "; ".join(f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}" for e in exc.errors()[:3])
            issues.append(StepIssue(index=i, action=str(act)[:40] if act else None, decision="reject",
                                    reason=f"Invalid step: {msg}"[:400]))
    return valid, issues


def static_policy(steps: list[BaseModel], *, mode: str, allowed_origins: set[str], approve_state_changing: bool,
                  case_approved: bool) -> list[StepIssue]:
    """Check steps against scope/mode without a browser. 'block' issues prevent execution of the case."""
    issues: list[StepIssue] = []
    has_assertion = False
    for i, s in enumerate(steps):
        a = s.action  # type: ignore[attr-defined]
        if a in ASSERTIONS:
            has_assertion = True
        if a == "navigate":
            ok, reason = validate_url_syntax(s.url)  # type: ignore[attr-defined]
            if not ok:
                issues.append(StepIssue(index=i, action=a, decision="block", reason=f"Navigation URL invalid: {reason}"))
            elif not in_scope(s.url, allowed_origins):  # type: ignore[attr-defined]
                issues.append(StepIssue(index=i, action=a, decision="block", reason="Navigation target is outside the authorized scope"))
            else:
                r = is_state_changing_url(s.url)  # type: ignore[attr-defined]
                if r and not (mode == "staging" and approve_state_changing and case_approved):
                    issues.append(StepIssue(index=i, action=a, decision="block", reason=r))
        elif a == "fill":
            if mode == "read_only" and not _searchish(s.locator):  # type: ignore[attr-defined]
                issues.append(StepIssue(index=i, action=a, decision="block",
                                        reason="Typing into fields other than search inputs is not permitted in read-only mode"))
        elif a in ("select_option", "check", "uncheck") and mode == "read_only":
            pass  # local UI state only; network writes remain blocked
        elif a == "press":
            allowed = SAFE_KEYS if mode == "read_only" else INTERACTIVE_KEYS
            if s.key not in allowed:  # type: ignore[attr-defined]
                issues.append(StepIssue(index=i, action=a, decision="block", reason=f"Key {s.key!r} not allowed in {mode} mode"))  # type: ignore[attr-defined]
        elif a in STATE_CHANGING_ACTIONS:
            if mode != "staging":
                issues.append(StepIssue(index=i, action=a, decision="block",
                                        reason=f"Form submission is never automated in {mode} mode"))
            elif not approve_state_changing:
                issues.append(StepIssue(index=i, action=a, decision="block",
                                        reason="State-changing steps were not approved for this staging run"))
            elif not case_approved:
                issues.append(StepIssue(index=i, action=a, decision="review",
                                        reason="State-changing case requires human review/approval before execution"))
        elif a == "click" and RISKY_TEXT.search(s.locator.name or s.locator.value or ""):  # type: ignore[attr-defined]
            if mode != "staging" or not approve_state_changing or not case_approved:
                issues.append(StepIssue(index=i, action=a, decision="block",
                                        reason=f"Click target '{(s.locator.name or s.locator.value)[:60]}' looks state-changing"))  # type: ignore[attr-defined]
    if steps and not has_assertion:
        issues.append(StepIssue(index=-1, action=None, decision="review",
                                reason="Case has no assertion; element existence or actions alone do not prove function"))
    return issues


def _searchish(loc: Locator) -> bool:
    v = (loc.value + " " + (loc.name or "")).lower()
    return "search" in v or loc.value in ("searchbox",)


def runtime_click_decision(info: dict, *, mode: str, allowed_origins: set[str], approve_state_changing: bool,
                           case_approved: bool) -> tuple[bool, str]:
    """Element-aware decision made immediately before a click.

    A click is never assumed harmless: in read-only mode only in-scope safe links,
    tabs, disclosure/accordion toggles, summaries and dialog openers outside forms
    are allowed. Network writes are blocked independently by the network policy.
    """
    text = info.get("text") or ""
    if RISKY_TEXT.search(text) and not (mode == "staging" and approve_state_changing and case_approved):
        return False, f"Element text '{text[:60]}' suggests a state-changing action"
    href = info.get("href")
    if href:
        if not href.startswith(("http://", "https://")):
            if href.startswith("javascript:"):
                return False, "javascript: links are not followed"
            return True, "same-document link"
        if not in_scope(href, allowed_origins):
            return False, "Link target is outside the authorized scope"
        r = is_state_changing_url(href)
        if r and not (mode == "staging" and approve_state_changing and case_approved):
            return False, r
        if info.get("target") == "_blank":
            return True, "in-scope link (new tab)"
        return True, "in-scope safe link"
    if info.get("in_form") and info.get("type") in ("submit", "") and info.get("tag") in ("button", "input"):
        if mode == "staging" and approve_state_changing and case_approved:
            return True, "approved staging submission"
        return False, "Element would submit a form"
    if info.get("type") == "reset":
        return mode != "read_only", "form reset"
    disclosure = (info.get("role") == "tab" or info.get("is_summary") or info.get("aria_expanded") is not None
                  or info.get("aria_controls") or info.get("aria_haspopup"))
    if disclosure:
        return True, "UI disclosure control (tab/accordion/menu/dialog)"
    if mode == "read_only":
        if info.get("tag") == "button" and info.get("type") == "button" and not info.get("in_form"):
            return True, "non-submitting button outside forms (network writes remain blocked)"
        return False, "Read-only mode only allows clicks on safe links and disclosure controls"
    return True, f"{mode} mode interaction"


def form_purpose_forbidden(form_desc: str) -> str | None:
    m = FORBIDDEN_FORM_PURPOSE.search(form_desc or "")
    if m:
        return f"Forms that look like '{m.group(1)}' are never submitted automatically"
    return None
