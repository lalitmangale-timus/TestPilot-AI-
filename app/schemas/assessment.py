"""Typed, bounded assessment configuration."""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.security.url_guard import origin_of, validate_url_syntax

VIEWPORT_PRESETS: dict[str, tuple[int, int, bool]] = {
    "Desktop 1920": (1920, 1080, False),
    "Desktop 1440": (1440, 900, False),
    "Laptop 1366": (1366, 768, False),
    "Tablet 768": (768, 1024, True),
    "Mobile 390": (390, 844, True),
    "Mobile 360": (360, 800, True),
}
BROWSERS = ("chromium", "firefox", "webkit")
CATEGORIES = ("functional", "responsive", "visual", "accessibility", "performance", "ai_analysis")
MODES = ("read_only", "interactive", "staging")


class Viewport(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    width: int = Field(ge=200, le=3840)
    height: int = Field(ge=200, le=2160)
    is_mobile: bool = False
    has_touch: bool = False
    device_scale_factor: float = Field(default=1.0, ge=1.0, le=3.0)
    landscape: bool = False

    @property
    def size(self) -> tuple[int, int]:
        return (self.height, self.width) if self.landscape else (self.width, self.height)

    @property
    def label(self) -> str:
        w, h = self.size
        return f"{self.name} {w}x{h}"


def default_viewports() -> list[Viewport]:
    out = []
    for name in ("Desktop 1440", "Tablet 768", "Mobile 390"):
        w, h, mob = VIEWPORT_PRESETS[name]
        out.append(Viewport(name=name, width=w, height=h, is_mobile=mob, has_touch=mob))
    return out


class StagingAuth(BaseModel):
    """Credentials for an authenticated staging/sandbox test account. Stored encrypted; never sent to AI."""
    login_url: str
    username_selector: str = Field(max_length=300)
    password_selector: str = Field(max_length=300)
    submit_selector: str = Field(max_length=300)
    username: str = Field(max_length=300)
    password: str = Field(max_length=300)
    success_url_contains: str | None = Field(default=None, max_length=300)


class AIConfig(BaseModel):
    provider_id: int | None = None  # None = deterministic fallback only
    agents: list[str] = Field(default_factory=lambda: ["discovery", "planning", "generation", "defect_analysis",
                                                       "reporting", "regression"])
    vision: bool = False
    # AI cases are generated in bounded batches (<= 25 per request); never filler to reach a quota
    max_ai_cases: int = Field(default=10, ge=0, le=2000)
    max_vision_images: int = Field(default=3, ge=0, le=50)
    # auto: let Ollama place layers (GPU when it fits); gpu: same, but report when it is not on GPU;
    # cpu: force CPU inference (num_gpu=0). Never falls back to a paid cloud provider.
    processing: Literal["auto", "gpu", "cpu"] = "auto"
    use_cache: bool = True  # reuse validated AI outputs for identical model + prompt version + inputs
    request_timeout_s: int | None = Field(default=None, ge=10, le=1800)  # per AI request; None = provider setting


class PerformanceProfile(BaseModel):
    cpu_slowdown: float = Field(default=1.0, ge=1.0, le=8.0)
    network: Literal["none", "fast4g", "slow4g", "3g"] = "none"
    use_lighthouse: bool = False


class AssessmentConfig(BaseModel):
    start_url: str
    allowed_origins: list[str] = Field(default_factory=list)
    excluded_patterns: list[str] = Field(default_factory=list, max_length=50)
    # quick: deterministic CPU checks, small scope; smart: hybrid where available; deep: broad coverage
    scan_mode: Literal["quick", "smart", "deep", "custom"] = "custom"
    max_pages: int = Field(default=10, ge=1, le=5000)
    max_depth: int = Field(default=2, ge=0, le=10)
    # Unique test cases (not executions). Deep scans allow up to 10,000; cases are never padded to reach it.
    max_cases: int = Field(default=80, ge=1, le=10_000)
    # Upper bound on browser x viewport executions of those cases (bounded execution budget).
    max_executions: int = Field(default=1000, ge=1, le=100_000)
    # Active-runtime cap for one attempt. A long-running scan may use up to 3 days; the run is
    # checkpointed and can be resumed with more budget when it expires.
    max_duration_s: int = Field(default=600, ge=30, le=259_200)
    long_running: bool = False
    crawl_budget_s: int | None = Field(default=None, ge=30, le=259_200)
    execution_budget_s: int | None = Field(default=None, ge=30, le=259_200)
    audit_budget_s: int | None = Field(default=None, ge=30, le=259_200)
    test_timeout_s: int = Field(default=120, ge=10, le=1800)  # per test case attempt
    browser_workers: int = Field(default=2, ge=1, le=8)  # bounded browser job workers (exec + audit)
    per_page_link_tests: int = Field(default=12, ge=1, le=200)
    pages_per_template: int = Field(default=5, ge=1, le=1000)  # cases generated per URL pattern (e.g. /product/{id})
    cpu_limit_pct: int = Field(default=90, ge=50, le=100)  # backpressure: pause claiming above this CPU load
    min_free_ram_mb: int = Field(default=1024, ge=128, le=65536)
    request_delay_ms: int = Field(default=0, ge=0, le=10000)
    concurrency: int = Field(default=2, ge=1, le=6)
    page_timeout_ms: int = Field(default=20000, ge=3000, le=90000)
    use_sitemap: bool = True
    # Extra pages to check (custom-URL scope). Each must be inside an authorized origin;
    # they are crawled at depth 0 and never widen the allowed origins.
    seed_urls: list[str] = Field(default_factory=list, max_length=50)
    browsers: list[Literal["chromium", "firefox", "webkit"]] = Field(default_factory=lambda: ["chromium"], min_length=1)
    viewports: list[Viewport] = Field(default_factory=default_viewports, min_length=1, max_length=8)
    categories: list[Literal["functional", "responsive", "visual", "accessibility", "performance", "ai_analysis"]] = \
        Field(default_factory=lambda: ["functional", "responsive", "visual", "accessibility", "performance"])
    mode: Literal["read_only", "interactive", "staging"] = "read_only"
    approve_state_changing: bool = False  # staging only; still requires per-case approval
    allow_third_party_assets: bool = True  # load public external subresources (never crawled)
    check_external_links: bool = False
    headless: bool = True
    capture_full_page: bool = True
    record_video: bool = False
    record_trace: bool = False
    retries: int = Field(default=1, ge=0, le=3)
    functional_all_viewports: bool = False
    execute_case_ids: list[int] | None = None  # rerun specific cases only
    generate_cases: bool = True
    visual_threshold: float = Field(default=0.01, ge=0.0, le=0.5)
    performance: PerformanceProfile = Field(default_factory=PerformanceProfile)
    ai: AIConfig = Field(default_factory=AIConfig)
    staging_auth_configured: bool = False  # set server-side when encrypted credentials are attached

    @field_validator("start_url")
    @classmethod
    def _url(cls, v: str) -> str:
        v = v.strip()
        ok, reason = validate_url_syntax(v)
        if not ok:
            raise ValueError(reason)
        return v

    @field_validator("excluded_patterns")
    @classmethod
    def _patterns(cls, v: list[str]) -> list[str]:
        for p in v:
            if len(p) > 200:
                raise ValueError("Excluded pattern too long (max 200).")
            try:
                re.compile(p)
            except re.error as exc:
                raise ValueError(f"Invalid exclusion regex {p!r}: {exc}") from exc
        return v

    @model_validator(mode="after")
    def _origins(self):
        start_origin = origin_of(self.start_url)
        cleaned = []
        for o in [start_origin, *self.allowed_origins]:
            ok, reason = validate_url_syntax(o if "://" in o else "https://" + o)
            if not ok:
                raise ValueError(f"Allowed origin {o!r} invalid: {reason}")
            oo = origin_of(o if "://" in o else "https://" + o)
            if oo not in cleaned:
                cleaned.append(oo)
        self.allowed_origins = cleaned
        seeds = []
        for u in self.seed_urls:
            u = (u or "").strip()
            if not u:
                continue
            ok, reason = validate_url_syntax(u)
            if not ok:
                raise ValueError(f"Custom URL {u!r} invalid: {reason}")
            if origin_of(u) not in cleaned:
                raise ValueError(f"Custom URL {u!r} is outside the selected scope ({', '.join(cleaned)}).")
            if u not in seeds:
                seeds.append(u)
        self.seed_urls = seeds
        if self.max_duration_s > 3600 and not self.long_running:
            raise ValueError("Durations over 1 hour require long-running mode.")
        if self.mode != "staging" and self.approve_state_changing:
            raise ValueError("State-changing actions can only be approved in staging mode.")
        names = [v.name for v in self.viewports]
        if len(set(names)) != len(names):
            raise ValueError("Viewport names must be unique.")
        return self
