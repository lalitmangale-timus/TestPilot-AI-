"""Defect fingerprinting, classification and deduplication.

A *finding* is one underlying defect. An *occurrence* is one observation of it
on a specific page / browser / viewport. The fingerprint is stable across runs
so regression comparison can tell new, recurring and resolved defects apart.

fingerprint = sha1(category | normalized identity | error signature)
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Categories --------------------------------------------------------------
NAVIGATION_FAILURE = "navigation_failure"      # the page document itself failed / HTTP>=400
BROKEN_LINK = "broken_link"                    # internal link target returns >=400
FAILED_ASSET = "failed_asset"                  # subresource (script/css/img/font/media) HTTP>=400
FAILED_API = "failed_api_request"              # xhr/fetch HTTP>=400
NETWORK_FAILURE = "network_failure"            # request failed without HTTP response (DNS, reset, aborted)
BLOCKED_REQUEST = "blocked_request"            # blocked by TestPilot safety policy (informational)
JS_ERROR = "js_error"                          # uncaught exception (pageerror)
CONSOLE_ERROR = "console_error"                # console.error message
BROKEN_IMAGE = "broken_image"
LAYOUT = "layout"                              # overflow / overlap / clipping / offscreen / touch target
ACCESSIBILITY = "accessibility"
PERFORMANCE = "performance"
FUNCTIONAL = "functional"
VISUAL_REGRESSION = "visual_regression"
AI_SUSPECTED = "ai_suspected_visual"

CACHE_BUST_PARAMS = re.compile(r"^(ver|v|version|_|t|ts|cb|cache|rev|hash|utm_.*|fbclid|gclid)$", re.I)
_NUM = re.compile(r"\d+")
_HEX = re.compile(r"\b[0-9a-f]{8,}\b", re.I)


def normalize_resource_url(url: str) -> str:
    """Normalize a resource URL for identity: lowercase host, drop fragment and
    cache-busting/tracking params, sort remaining params."""
    try:
        p = urlsplit(url)
    except ValueError:
        return url
    q = sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not CACHE_BUST_PARAMS.match(k))
    host = (p.hostname or "").lower()
    if p.port and not ((p.scheme == "http" and p.port == 80) or (p.scheme == "https" and p.port == 443)):
        host += f":{p.port}"
    return urlunsplit((p.scheme.lower(), host, p.path or "/", urlencode(q), ""))


def normalize_message(msg: str) -> str:
    first = (msg or "").strip().splitlines()[0] if msg else ""
    first = _HEX.sub("<hex>", first)
    first = _NUM.sub("<n>", first)
    return first[:300]


def fingerprint(category: str, identity: str, signature: str) -> str:
    raw = f"{category}|{identity}|{signature}".encode("utf-8", "replace")
    return hashlib.sha1(raw).hexdigest()


@dataclass
class Observation:
    """A raw observation from a single page/browser/viewport check."""

    category: str
    identity: str
    signature: str
    title: str
    description: str = ""
    subtype: str = ""
    page_url: str = ""
    browser: str = ""
    viewport: str = ""
    element: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)
    evidence_ids: list[str] = field(default_factory=list)
    confidence: float = 1.0
    source: str = "deterministic"  # deterministic | ai_suspected
    wcag: list[str] = field(default_factory=list)
    impact: str | None = None  # axe impact, perf grade etc.

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.category, self.identity, self.signature)


@dataclass
class DedupedDefect:
    fingerprint: str
    category: str
    subtype: str
    title: str
    description: str
    identity: str
    signature: str
    confidence: float
    source: str
    wcag: list[str]
    impact: str | None
    occurrences: list[Observation] = field(default_factory=list)

    @property
    def pages(self) -> list[str]:
        return sorted({o.page_url for o in self.occurrences if o.page_url})

    @property
    def browsers(self) -> list[str]:
        return sorted({o.browser for o in self.occurrences if o.browser})

    @property
    def viewports(self) -> list[str]:
        return sorted({o.viewport for o in self.occurrences if o.viewport})

    def to_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "category": self.category,
            "subtype": self.subtype,
            "title": self.title,
            "description": self.description,
            "confidence": self.confidence,
            "source": self.source,
            "occurrence_count": len(self.occurrences),
            "affected_pages": self.pages,
            "affected_browsers": self.browsers,
            "affected_viewports": self.viewports,
            "occurrences": [
                {
                    "page_url": o.page_url,
                    "browser": o.browser,
                    "viewport": o.viewport,
                    "element": o.element,
                    "detail": o.detail,
                    "evidence_ids": o.evidence_ids,
                }
                for o in self.occurrences
            ],
        }


def deduplicate(observations: list[Observation]) -> list[DedupedDefect]:
    """Group observations by fingerprint, preserving every occurrence.

    Exact duplicate occurrences (same page/browser/viewport/element/detail) are
    collapsed so a listener firing twice is not double counted.
    """
    groups: dict[str, DedupedDefect] = {}
    seen: set[tuple] = set()
    for o in observations:
        fp = o.fingerprint
        key = (fp, o.page_url, o.browser, o.viewport, o.element, repr(sorted(o.detail.items())) if o.detail else "")
        if key in seen:
            continue
        seen.add(key)
        d = groups.get(fp)
        if d is None:
            d = DedupedDefect(
                fingerprint=fp,
                category=o.category,
                subtype=o.subtype,
                title=o.title,
                description=o.description,
                identity=o.identity,
                signature=o.signature,
                confidence=o.confidence,
                source=o.source,
                wcag=list(o.wcag),
                impact=o.impact,
            )
            groups[fp] = d
        else:
            d.confidence = max(d.confidence, o.confidence)
        d.occurrences.append(o)
    return list(groups.values())


# Resource classification -----------------------------------------------------
ASSET_TYPES = {"script", "stylesheet", "image", "font", "media", "texttrack", "manifest", "other"}
API_TYPES = {"xhr", "fetch", "eventsource", "websocket"}


def classify_http_failure(resource_type: str, is_navigation: bool, is_main_document: bool) -> str:
    if is_navigation or resource_type == "document":
        return NAVIGATION_FAILURE if is_main_document else FAILED_ASSET
    if resource_type in API_TYPES:
        return FAILED_API
    return FAILED_ASSET


def http_failure_observation(*, url: str, status: int, resource_type: str, is_main_document: bool,
                             page_url: str, browser: str, viewport: str) -> Observation:
    category = classify_http_failure(resource_type, resource_type == "document", is_main_document)
    norm = normalize_resource_url(url)
    rtype = resource_type or "resource"
    if category == NAVIGATION_FAILURE:
        title = f"Page returned HTTP {status}"
        desc = f"Navigating to {norm} returned HTTP {status}."
    elif category == FAILED_API:
        title = f"API request failed with HTTP {status}"
        desc = f"A {rtype} request to {norm} returned HTTP {status}."
    else:
        title = f"Missing {rtype} resource (HTTP {status})"
        desc = (f"The {rtype} resource {norm} returned HTTP {status}. "
                "Functional impact is not verified automatically.")
    return Observation(
        category=category, subtype=rtype, identity=norm, signature=f"HTTP {status}", title=title,
        description=desc, page_url=page_url, browser=browser, viewport=viewport,
        detail={"status": status, "resource_type": rtype, "url": url},
    )
