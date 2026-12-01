"""Deterministic (non-AI) test case generation from the crawl inventory.

Expected outcomes come from universal rules (HTTP success, HTML/ARIA semantics);
where an expectation is inferred from page structure it is marked ``inferred``.
Checks that cannot be performed safely in the selected mode are returned as
``skipped_checks`` with a reason instead of being silently dropped.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from app.crawler.crawler import CrawledPage
from app.crawler.normalize import is_state_changing_url, normalize_url, template_key
from app.schemas.assessment import AssessmentConfig
from app.security.url_guard import in_scope


def _path(url: str) -> str:
    p = urlsplit(url)
    return (p.path or "/") + ("?" + p.query if p.query else "")


def _css(sel: str) -> dict:
    return {"strategy": "css", "value": sel}


def _clean(text: str, n: int = 60) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:n]


def _locator_name(el: dict) -> str:
    """Full accessible name for role locators. Display text is truncated for titles, but
    locators must use the complete name or an exact match can never succeed."""
    return _clean(el.get("name") or el.get("text"), 300)


def scenario_key(case: dict) -> str:
    """Canonical scenario identity: category + target page + steps/assertions. Identical scenarios are generated once."""
    import hashlib
    import json
    raw = json.dumps([case.get("category"), normalize_url(case["url"]) if case.get("url") else "", case.get("steps")],
                     sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


_PRIO = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}


def generate_cases(pages: list[CrawledPage], cfg: AssessmentConfig, max_cases: int | None = None) -> tuple[list[dict], list[dict]]:
    """Generate unique, prioritised cases. ``max_cases`` defaults to ``cfg.max_cases``; the limit is a ceiling,
    never a quota: only cases backed by discovered elements are produced."""
    limit = max_cases if max_cases is not None else cfg.max_cases
    allowed = set(cfg.allowed_origins)
    cases: list[dict] = []
    skipped: list[dict] = []
    seen_links: set[str] = set()
    seen_scenarios: set[str] = set()
    template_pages: dict[str, int] = {}
    template_skipped: dict[str, int] = {}
    start_norm = normalize_url(cfg.start_url)
    link_cap = cfg.per_page_link_tests

    def add(case: dict) -> None:
        case.setdefault("source", "deterministic")
        case.setdefault("expectation_basis", "verified")
        case.setdefault("priority", "Medium")
        case.setdefault("requires_state_change", False)
        case.setdefault("tags", [])
        k = scenario_key(case)
        if k in seen_scenarios:
            return
        seen_scenarios.add(k)
        case["scenario_key"] = k
        cases.append(case)

    ordered = sorted(pages, key=lambda p: (p.normalized != start_norm, p.depth, p.normalized))
    for cp in ordered:
        if cp.state != "crawled":
            continue
        url = cp.final_url or cp.url
        inv = cp.inventory or {}
        title = cp.title or _path(url)
        tk = template_key(url)
        template_pages[tk] = template_pages.get(tk, 0) + 1
        element_cases = normalize_url(url) == start_norm or template_pages[tk] <= cfg.pages_per_template
        if not element_cases:
            template_skipped[tk] = template_skipped.get(tk, 0) + 1
            inv = {}  # same template already covered: smoke test only (still checks every page loads)
        add({"title": f"Page loads without errors: {_path(url)}", "category": "functional", "url": url, "priority": "High",
             "steps": [{"action": "navigate", "url": url, "description": "Open page"},
                       {"action": "assert_status", "value": 400, "op": "lt", "description": "HTTP status below 400"},
                       {"action": "assert_visible", "locator": _css("body"), "description": "Body rendered"},
                       {"action": "assert_no_page_errors", "description": "No uncaught JavaScript exceptions"}],
             "expected_result": "Page responds with a non-error HTTP status, renders, and raises no uncaught JavaScript exceptions.",
             "tags": ["smoke", "navigation"]})

        # navigation links (menu first)
        links = [l for l in inv.get("links", []) if l.get("visible")]
        links.sort(key=lambda l: (not l.get("in_nav"),))
        nav_count = 0
        first_safe_link = None
        for l in links:
            href = l.get("href") or ""
            text = _clean(l.get("text"))
            lname = _locator_name(l)
            if not href.startswith(("http://", "https://")) or not text or not in_scope(href, allowed):
                continue
            n = normalize_url(href)
            if n == normalize_url(url) or n in seen_links:
                continue
            seen_links.add(n)
            reason = is_state_changing_url(href)
            step_click = {"action": "click", "locator": {"strategy": "role", "value": "link", "name": lname[:200], "exact": len(lname) <= 200},
                          "description": f"Click link '{text}'"}
            if reason:
                add({"title": f"Link '{text}' ({_path(href)})", "category": "navigation", "url": url, "priority": "Low",
                     "steps": [step_click, {"action": "assert_status", "value": 400, "op": "lt"}],
                     "expected_result": "Destination loads without HTTP error.", "test_data": {"target_url": href},
                     "tags": ["link", "potentially-state-changing"]})
                continue
            if nav_count >= link_cap:
                skipped.append({"check": f"Link '{text}' -> {_path(href)}", "page": url,
                                "reason": f"Per-page link test cap ({link_cap}) reached; link status still checked by the crawler"})
                continue
            nav_count += 1
            if first_safe_link is None and l.get("in_nav"):
                first_safe_link = (lname, href)
            add({"title": f"{'Menu' if l.get('in_nav') else 'Link'} '{text}' opens {_path(href)}", "category": "navigation",
                 "url": url, "priority": "High" if l.get("in_nav") else "Medium",
                 "steps": [step_click, {"action": "assert_status", "value": 400, "op": "lt",
                                        "description": "Destination responds without HTTP error"},
                           {"action": "assert_visible", "locator": _css("body")}],
                 "expected_result": f"Clicking '{text}' navigates to a page that loads without HTTP error.",
                 "test_data": {"target_url": href},
                 "tags": ["link", "menu" if l.get("in_nav") else "content"]})

        if normalize_url(url) == start_norm and first_safe_link:
            text, href = first_safe_link
            add({"title": "Browser back/forward history works", "category": "navigation", "url": url,
                 "steps": [{"action": "click", "locator": {"strategy": "role", "value": "link", "name": text[:200], "exact": len(text) <= 200}},
                           {"action": "go_back"}, {"action": "assert_url_equals", "value": url},
                           {"action": "go_forward"}, {"action": "assert_url_not_contains", "value": "#__never__"},
                           {"action": "assert_status", "value": 400, "op": "lt"}],
                 "expected_result": "Back returns to the start page; forward returns to the linked page without errors.",
                 "tags": ["history"]})

        for t in [t for t in inv.get("tabs", []) if t.get("visible") and t.get("text")][:4]:
            name = _clean(t["text"], 40)
            tname = _locator_name(t)
            add({"title": f"Tab '{name}' becomes selected", "category": "functional", "url": url,
                 "steps": [{"action": "click", "locator": {"strategy": "role", "value": "tab", "name": tname[:200], "exact": len(tname) <= 200}},
                           {"action": "assert_attribute", "locator": {"strategy": "role", "value": "tab", "name": tname[:200], "exact": len(tname) <= 200},
                            "name": "aria-selected", "value": "true"}],
                 "expected_result": "Activated tab exposes aria-selected=true (WAI-ARIA tabs pattern).", "tags": ["tabs"]})

        for b in [b for b in inv.get("buttons", []) if b.get("visible") and not b.get("in_form")][:20]:
            text = _clean(b.get("text"), 40)
            if b.get("aria_haspopup") == "dialog" and text:
                add({"title": f"Button '{text}' opens a dialog", "category": "functional", "url": url,
                     "expectation_basis": "inferred",
                     "steps": [{"action": "click", "locator": {"strategy": "role", "value": "button", "name": _locator_name(b)[:200], "exact": len(_locator_name(b)) <= 200}},
                               {"action": "assert_visible", "locator": {"strategy": "role", "value": "dialog"}},
                               {"action": "press", "key": "Escape"}],
                     "expected_result": "A dialog becomes visible (inferred from aria-haspopup=dialog).", "tags": ["modal"]})
            elif b.get("aria_expanded") in ("true", "false") and text and b.get("role") != "tab":
                want = "false" if b["aria_expanded"] == "true" else "true"
                add({"title": f"Disclosure '{text}' toggles", "category": "functional", "url": url,
                     "steps": [{"action": "click", "locator": {"strategy": "css", "value": b["selector"]}},
                               {"action": "assert_attribute", "locator": {"strategy": "css", "value": b["selector"]},
                                "name": "aria-expanded", "value": want}],
                     "expected_result": f"aria-expanded changes to {want} (WAI-ARIA disclosure pattern).", "tags": ["dropdown"]})

        for f in inv.get("forms", [])[:5]:
            req = [i for i in f.get("inputs", []) if i.get("required")]
            is_search = f.get("role") == "search" or any(i.get("type") == "search" for i in f.get("inputs", []))
            if req:
                add({"title": f"Required-field validation on form {f['selector'][:60]}", "category": "forms", "url": url,
                     "priority": "High",
                     "steps": [{"action": "assert_form_invalid", "locator": _css(f["selector"]),
                                "description": "Empty form must fail constraint validation"}],
                     "expected_result": f"Form reports invalid while {len(req)} required field(s) are empty (HTML constraint validation). Not submitted.",
                     "tags": ["validation", "required"]})
            if cfg.mode in ("interactive", "staging"):
                for i in f.get("inputs", []):
                    if i.get("type") == "email":
                        add({"title": f"Email field rejects malformed address ({i['selector'][:40]})", "category": "forms",
                             "url": url, "steps": [{"action": "fill", "locator": _css(i["selector"]), "value": "not-an-email"},
                                                   {"action": "assert_form_invalid", "locator": _css(f["selector"])}],
                             "expected_result": "Malformed email keeps the form invalid. Form is not submitted.",
                             "tags": ["validation", "boundary"]})
                    if i.get("maxlength") and i.get("type") in ("text", "", "textarea", "tel"):
                        add({"title": f"Input respects maxlength={i['maxlength']} ({i['selector'][:40]})", "category": "forms",
                             "url": url, "steps": [{"action": "assert_attribute", "locator": _css(i["selector"]),
                                                    "name": "maxlength", "value": str(i["maxlength"])}],
                             "expected_result": "Boundary attribute present.", "tags": ["boundary"]})
            else:
                if any(i.get("type") == "email" or i.get("maxlength") for i in f.get("inputs", [])):
                    skipped.append({"check": f"Input boundary checks on {f['selector'][:60]}", "page": url,
                                    "reason": "Typing into form fields requires interactive mode"})
            if is_search and cfg.mode == "read_only":
                skipped.append({"check": f"Search execution via {f['selector'][:60]}", "page": url,
                                "reason": "Submitting search requires interactive mode"})
            elif is_search:
                inp = next((i for i in f.get("inputs", []) if i.get("type") in ("search", "text")), None)
                if inp:
                    add({"title": "Search returns a results page", "category": "functional", "url": url,
                         "expectation_basis": "inferred",
                         "steps": [{"action": "fill", "locator": _css(inp["selector"]), "value": "test"},
                                   {"action": "press", "key": "Enter", "locator": _css(inp["selector"])},
                                   {"action": "assert_status", "value": 400, "op": "lt"}],
                         "expected_result": "Search navigates to a page without HTTP error (inferred).", "tags": ["search"]})
            if not is_search:
                if cfg.mode == "staging" and cfg.approve_state_changing:
                    add({"title": f"Submit form {f['selector'][:60]} (staging)", "category": "forms", "url": url,
                         "requires_state_change": True, "expectation_basis": "inferred",
                         "steps": [{"action": "submit_form", "locator": _css(f["selector"])},
                                   {"action": "assert_status", "value": 400, "op": "lt"}],
                         "expected_result": "Submission accepted without HTTP error (needs reviewer-defined expectation).",
                         "tags": ["submission"]})
                else:
                    skipped.append({"check": f"Form submission {f['selector'][:60]}", "page": url,
                                    "reason": f"Form submissions are never automated in {cfg.mode} mode"})

        for c in [c for c in inv.get("checkboxes", []) if c.get("visible")][:2]:
            add({"title": f"Checkbox {c['selector'][:40]} can be toggled", "category": "functional", "url": url,
                 "steps": [{"action": "check", "locator": _css(c["selector"])},
                           {"action": "assert_checked", "locator": _css(c["selector"])},
                           {"action": "uncheck", "locator": _css(c["selector"])},
                           {"action": "assert_not_checked", "locator": _css(c["selector"])}],
                 "expected_result": "Checkbox state follows user input (local UI state only).", "tags": ["checkbox"]})
        radios = [r for r in inv.get("radios", []) if r.get("visible") and not r.get("checked")][:1]
        for r in radios:
            add({"title": f"Radio {r['selector'][:40]} can be selected", "category": "functional", "url": url,
                 "steps": [{"action": "check", "locator": _css(r["selector"])},
                           {"action": "assert_checked", "locator": _css(r["selector"])}],
                 "expected_result": "Radio becomes checked.", "tags": ["radio"]})
        for s in [s for s in inv.get("selects", []) if s.get("visible") and len(s.get("options") or []) > 1][:2]:
            add({"title": f"Dropdown {s['selector'][:40]} accepts a selection", "category": "functional", "url": url,
                 "steps": [{"action": "select_option", "locator": _css(s["selector"]), "value": s["options"][1]},
                           {"action": "assert_visible", "locator": _css(s["selector"])}],
                 "expected_result": "Option can be selected (local UI state only).", "tags": ["dropdown"]})
        pag = [p for p in inv.get("pagination", []) if p.get("href")][:1]
        for p in pag:
            href = p["href"]
            if in_scope(href, allowed) and not is_state_changing_url(href):
                q = urlsplit(href).query
                add({"title": f"Pagination link '{_clean(p['text'], 20)}' works", "category": "functional", "url": url,
                     "steps": [{"action": "click", "locator": _css(p["selector"])},
                               {"action": "assert_url_contains", "value": q or urlsplit(href).path},
                               {"action": "assert_status", "value": 400, "op": "lt"}],
                     "expected_result": "Pagination navigates to the linked page.", "tags": ["pagination"]})
        for u in inv.get("uploads", [])[:2]:
            skipped.append({"check": f"Upload interface {u['selector'][:60]}", "page": url,
                            "reason": "File upload validation requires staging mode with approved synthetic files; requires manual verification"})
        cookie = inv.get("cookie") or []
        if cookie and cookie[0].get("visible"):
            sel = cookie[0]["selector"]
            add({"title": "Cookie consent banner can be dismissed", "category": "functional", "url": url,
                 "expectation_basis": "inferred",
                 "steps": [{"action": "click", "locator": {"strategy": "role", "value": "button", "name": "Accept"}},
                           {"action": "assert_hidden", "locator": _css(sel)}],
                 "expected_result": "Banner hides after accepting (inferred).", "tags": ["cookie-consent"]})
    for tk, n in template_skipped.items():
        skipped.append({"check": f"Element-level tests on {n} more page(s) of pattern {tk}", "page": tk,
                        "reason": f"Same page template already covered on {cfg.pages_per_template} page(s); these pages get a load test only"})
    # keep the most important cases when the unique-case limit is reached (stable within a priority)
    ranked = sorted(range(len(cases)), key=lambda i: (_PRIO.get(cases[i]["priority"], 2), i))
    keep = sorted(ranked[:limit])
    if len(cases) > limit:
        skipped.append({"check": f"{len(cases) - limit} lower-priority candidate case(s)", "page": "",
                        "reason": f"Unique test-case limit ({limit}) reached"})
    return [cases[i] for i in keep], skipped
