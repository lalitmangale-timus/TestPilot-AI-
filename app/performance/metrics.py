"""Lab performance metrics.

Two sources, both *lab* data (never real-user field data):

* ``playwright-lab``: PerformanceObserver/Navigation/Resource Timing collected in
  the page under TestPilot's network policy. LCP/CLS/longtask are only
  available in Chromium; unavailable metrics are reported as ``null`` and listed
  in ``unavailable``. Speed Index is not computed here.
* ``lighthouse``: optional Lighthouse CLI run (tools/node_modules) when enabled.
  Note: Lighthouse's own Chrome does not pass through TestPilot's request
  interception, so it is only allowed for URLs that already passed scope and
  SSRF validation and is disabled by default.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page

from app.core.config import PROJECT_ROOT, get_settings
from app.schemas.assessment import PerformanceProfile
from app.testing import defects as D

NETWORK_PROFILES = {
    "fast4g": {"latency": 40, "download": 9_000_000 / 8, "upload": 9_000_000 / 8},
    "slow4g": {"latency": 150, "download": 1_600_000 / 8, "upload": 750_000 / 8},
    "3g": {"latency": 300, "download": 700_000 / 8, "upload": 700_000 / 8},
}
# Thresholds from web.dev Core Web Vitals guidance ("poor" boundaries)
THRESHOLDS = {"lcp_ms": (2500, 4000), "cls": (0.1, 0.25), "tbt_ms": (200, 600), "fcp_ms": (1800, 3000)}
METRIC_KEYS = ["lcp_ms", "cls", "fcp_ms", "tbt_ms", "ttfb_ms", "dom_content_loaded_ms", "load_ms", "speed_index_ms",
               "request_count", "transfer_bytes", "decoded_bytes"]


async def apply_profile(ctx: BrowserContext, page: Page, engine: str, profile: PerformanceProfile) -> dict:
    applied = {"cpu_slowdown": 1.0, "network": "none", "engine": engine}
    if engine != "chromium" or (profile.cpu_slowdown == 1.0 and profile.network == "none"):
        if engine != "chromium" and (profile.cpu_slowdown != 1.0 or profile.network != "none"):
            applied["note"] = "CPU/network throttling is only supported in Chromium; metrics measured unthrottled."
        return applied
    cdp = await ctx.new_cdp_session(page)
    if profile.cpu_slowdown > 1.0:
        await cdp.send("Emulation.setCPUThrottlingRate", {"rate": profile.cpu_slowdown})
        applied["cpu_slowdown"] = profile.cpu_slowdown
    if profile.network in NETWORK_PROFILES:
        n = NETWORK_PROFILES[profile.network]
        await cdp.send("Network.enable")
        await cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": n["latency"],
                                                            "downloadThroughput": n["download"],
                                                            "uploadThroughput": n["upload"]})
        applied["network"] = profile.network
    return applied


def finalize(raw: dict, engine: str) -> tuple[dict, list[str]]:
    metrics = {k: raw.get(k) for k in METRIC_KEYS}
    metrics["speed_index_ms"] = None
    metrics["resources_by_type"] = raw.get("resources_by_type") or {}
    metrics["slow_requests"] = raw.get("slow_requests") or []
    sup = raw.get("supports") or {}
    if not sup.get("lcp"):
        metrics["lcp_ms"] = None
    if not sup.get("cls"):
        metrics["cls"] = None
    if not sup.get("longtask"):
        metrics["tbt_ms"] = None
    unavailable = [k for k in METRIC_KEYS if metrics.get(k) is None]
    return metrics, unavailable


def grade(metric: str, value: float | None) -> str | None:
    if value is None or metric not in THRESHOLDS:
        return None
    good, poor = THRESHOLDS[metric]
    return "good" if value <= good else ("needs_improvement" if value <= poor else "poor")


def perf_observations(metrics: dict, page_url: str, browser: str, viewport: str, source: str) -> list[D.Observation]:
    out = []
    labels = {"lcp_ms": "Largest Contentful Paint", "cls": "Cumulative Layout Shift", "tbt_ms": "Total Blocking Time",
              "fcp_ms": "First Contentful Paint"}
    for k, label in labels.items():
        g = grade(k, metrics.get(k))
        if g == "poor":
            unit = "" if k == "cls" else " ms"
            out.append(D.Observation(
                category=D.PERFORMANCE, subtype=k, identity=f"{k}|{page_url}", signature="poor",
                title=f"Poor {label} (lab)", impact="poor",
                description=f"{label} measured {metrics[k]}{unit} in a {source} lab run, above the 'poor' threshold "
                            f"({THRESHOLDS[k][1]}{unit}). Lab data; field data may differ.",
                page_url=page_url, browser=browser, viewport=viewport, detail={"metric": k, "value": metrics[k],
                                                                               "source": source}))
    return out


def lighthouse_command() -> list[str] | None:
    s = get_settings()
    if s.lighthouse_cmd:
        return s.lighthouse_cmd.split()
    local = PROJECT_ROOT / "tools" / "node_modules" / "lighthouse" / "cli" / "index.js"
    node = shutil.which("node")
    if local.exists() and node:
        return [node, str(local)]
    return None


def chromium_path() -> str | None:
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    for pattern in ("chromium-*/chrome-win64/chrome.exe", "chromium-*/chrome-win/chrome.exe",
                    "chromium-*/chrome-linux*/chrome", "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium"):
        hits = sorted(base.glob(pattern))
        if hits:
            return str(hits[-1])
    home = Path.home() / ".cache" / "ms-playwright"
    hits = sorted(home.glob("chromium-*/chrome-linux*/chrome"))
    return str(hits[-1]) if hits else None


async def run_lighthouse(url: str, profile: PerformanceProfile, mobile: bool, timeout_s: int = 180) -> dict[str, Any]:
    cmd = lighthouse_command()
    chrome = chromium_path()
    if not cmd or not chrome:
        return {"available": False, "reason": "Lighthouse CLI or Chromium binary not found"}
    out_dir = Path(tempfile.mkdtemp(prefix="tp-lh-"))
    out_file = out_dir / "lh.json"
    throttling = "devtools" if profile.network != "none" or profile.cpu_slowdown > 1 else "provided"
    args = cmd + [url, "--quiet", "--output=json", f"--output-path={out_file}", "--only-categories=performance",
                  f"--throttling-method={throttling}", "--chrome-flags=--headless=new --no-sandbox",
                  "--form-factor=" + ("mobile" if mobile else "desktop")]
    if not mobile:
        args.append("--screenEmulation.disabled")
    if throttling == "devtools":
        args.append(f"--throttling.cpuSlowdownMultiplier={profile.cpu_slowdown}")
    env = dict(os.environ, CHROME_PATH=chrome)
    try:
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, env=env)
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError:
            proc.kill()
            return {"available": False, "reason": "Lighthouse timed out"}
        if proc.returncode != 0 or not out_file.exists():
            return {"available": False, "reason": f"Lighthouse failed: {err.decode('utf-8', 'replace')[-300:]}"}
        data = json.loads(out_file.read_text(encoding="utf-8"))
        audits = data.get("audits", {})

        def num(k):
            v = audits.get(k, {}).get("numericValue")
            return round(v, 4 if k == "cumulative-layout-shift" else 0) if isinstance(v, (int, float)) else None

        return {
            "available": True, "version": data.get("lighthouseVersion"),
            "score": (data.get("categories", {}).get("performance", {}).get("score")),
            "metrics": {"lcp_ms": num("largest-contentful-paint"), "cls": num("cumulative-layout-shift"),
                        "fcp_ms": num("first-contentful-paint"), "tbt_ms": num("total-blocking-time"),
                        "speed_index_ms": num("speed-index"), "ttfb_ms": num("server-response-time"),
                        "load_ms": None, "tti_ms": num("interactive"), "request_count": None, "transfer_bytes": num("total-byte-weight")},
        }
    finally:
        shutil.rmtree(out_dir, ignore_errors=True)
