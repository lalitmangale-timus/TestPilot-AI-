"""Hybrid (GPU) vs CPU benchmark on the local fixture site with a real local Ollama model.

Both runs use the same model, inputs, scope and assertions; only the AI processing mode differs
(Ollama num_gpu=0 for CPU). Uses an isolated temporary database; never touches external sites.

    .venv\\Scripts\\python.exe scripts\\benchmark_hybrid.py --model qwen3.5:9b

Writes test-results/benchmark/hybrid_benchmark.json. All numbers are measured; anything not
measurable is reported as null.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fixtures.demo_site.server import FixtureServer  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="tp-bench-"))
FX = FixtureServer(0).start()
os.environ.update({"TESTPILOT_ENV": "test", "TESTPILOT_STORAGE_DIR": str(TMP / "storage"),
                   "TESTPILOT_DATABASE_URL": f"sqlite:///{(TMP / 'bench.db').as_posix()}",
                   "TESTPILOT_INTERNAL_ALLOWLIST": f"127.0.0.1:{FX.port}", "TESTPILOT_SCHEDULER_ENABLED": "false"})

import httpx  # noqa: E402
import psutil  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from app.database.session import session_scope  # noqa: E402
from app.models import AgentRun, AIProvider, Finding, Occurrence, Project, Run  # noqa: E402
from app.schemas.assessment import AssessmentConfig  # noqa: E402
from app.services import hardware  # noqa: E402
from app.services.runs import create_run  # noqa: E402
from app.workers.pipeline import run_pipeline  # noqa: E402
from tests.helpers import make_project, make_tenant  # noqa: E402

# ground truth: intentional defects of the fixture site (same as tests/test_pipeline_fixture.py)
KNOWN = {
    "broken nav link": lambda f: f.category == "broken_link" and "broken-page" in f.identity,
    "broken image": lambda f: f.category == "failed_asset" and "missing-photo" in f.identity,
    "overflow": lambda f: f.category == "layout" and f.subtype == "horizontal_overflow" and "products" in f.identity,
    "overlap": lambda f: f.category == "layout" and f.subtype == "overlap" and "features" in f.identity,
    "missing label": lambda f: f.category == "accessibility" and f.subtype == "label" and "phone" in f.identity,
    "js error": lambda f: f.category == "js_error" and "undefinedAnalyticsInit" in f.description,
    "api 500": lambda f: f.category == "failed_api_request" and "/api/data" in f.identity,
    "missing.js": lambda f: f.category == "failed_asset" and "missing.js" in f.identity,
    "small touch target": lambda f: f.category == "layout" and f.subtype == "small_touch_target" and "tiny-btn" in f.identity,
}


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop = threading.Event()
        self.peak_ram_mb = 0.0
        self.peak_vram_mb = None
        self.peak_gpu_util = None

    def run(self):
        while not self.stop.is_set():
            vm = psutil.virtual_memory()
            self.peak_ram_mb = max(self.peak_ram_mb, (vm.total - vm.available) / 2**20)
            g = hardware.gpu_info()
            if g.get("available"):
                if g.get("vram_used_mb") is not None:
                    self.peak_vram_mb = max(self.peak_vram_mb or 0, g["vram_used_mb"])
                if g.get("utilization_pct") is not None:
                    self.peak_gpu_util = max(self.peak_gpu_util or 0, g["utilization_pct"])
            self.stop.wait(1.0)


def unload(model: str):
    try:
        httpx.post("http://127.0.0.1:11434/api/generate", json={"model": model, "keep_alive": 0}, timeout=60)
    except Exception:  # noqa: BLE001
        pass


def one(mode: str, model: str, org_id: int, user_id: int, provider_id: int, max_ai_cases: int, vision_images: int) -> dict:
    pid = make_project(org_id, user_id, FX.base_url)
    cfg = AssessmentConfig(start_url=FX.base_url + "/", max_pages=8, max_depth=2, max_duration_s=3600, browser_workers=2,
                           categories=["functional", "responsive", "accessibility", "ai_analysis"], scan_mode="smart",
                           ai={"provider_id": provider_id, "agents": ["discovery", "planning", "generation", "reporting"],
                               "vision": vision_images > 0, "max_ai_cases": max_ai_cases, "max_vision_images": vision_images,
                               "processing": mode, "use_cache": False})  # no cache: both modes really infer
    with session_scope() as db:
        rid = create_run(db, db.get(Project, pid), cfg, user_id=user_id).id
    unload(model)  # cold start for both modes
    s = Sampler()
    s.start()
    t0 = time.perf_counter()
    asyncio.run(run_pipeline(rid))
    dur = time.perf_counter() - t0
    s.stop.set()
    s.join()
    with session_scope() as db:
        run = db.get(Run, rid)
        ars = db.scalars(select(AgentRun).where(AgentRun.run_id == rid)).all()
        fids = select(Occurrence.finding_id).where(Occurrence.run_id == rid).distinct()
        fs = db.scalars(select(Finding).where(Finding.id.in_(fids))).all()
        ai_calls = [a for a in ars if not a.is_fallback]
        lat = [a.latency_ms for a in ai_calls if a.latency_ms]
        procs = sorted({str((a.log or [{}])[-1].get("processor")) for a in ai_calls})
        found = {k: any(p(f) for f in fs) for k, p in KNOWN.items()}
        c = run.counts or {}
        return {"mode": mode, "status": run.status, "duration_s": round(dur, 1),
                "ai_calls": len(ai_calls), "ai_fallbacks": len([a for a in ars if a.is_fallback]),
                "ai_latency_total_s": round(sum(lat) / 1000, 1), "ai_latency_mean_s": round(sum(lat) / len(lat) / 1000, 1) if lat else None,
                "ai_latency_max_s": round(max(lat) / 1000, 1) if lat else None, "measured_processor": procs,
                "tokens_out": sum(a.tokens_out or 0 for a in ai_calls),
                "tokens_per_s": round(sum(a.tokens_out or 0 for a in ai_calls) / (sum(lat) / 1000), 1) if lat else None,
                "peak_system_ram_mb": round(s.peak_ram_mb), "peak_vram_mb": s.peak_vram_mb, "peak_gpu_util_pct_system": s.peak_gpu_util,
                "unique_cases": c.get("unique_cases"), "ai_cases": c.get("cases_ai"),
                "executions": c.get("executions_planned"), "case_results": c.get("case_results"),
                "throughput_exec_per_min": round((c.get("executions_planned") or 0) / (dur / 60), 1),
                "deterministic_findings": len([f for f in fs if f.source != "ai_suspected"]),
                "ai_suspected_findings": len([f for f in fs if f.source == "ai_suspected"]),
                "cases_rejected": c.get("cases_rejected"),
                "ai_fallback_reasons": [f"{a.agent}: {(a.error or str((a.log or [{}])[-1].get('reason') or (a.log or [{}])[-1].get('error') or ''))[:160]}"
                                        for a in ars if a.is_fallback],
                "known_defects_found": sum(found.values()), "known_defects_total": len(found),
                "missed_known_defects": [k for k, v in found.items() if not v]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3.5:9b")
    ap.add_argument("--modes", default="gpu,cpu")
    ap.add_argument("--ai-cases", type=int, default=10)
    ap.add_argument("--vision-images", type=int, default=2)
    a = ap.parse_args()
    t = make_tenant()
    with session_scope() as db:
        p = AIProvider(org_id=t["org_id"], name="bench", kind="ollama", base_url="http://127.0.0.1:11434", model=a.model,
                       vision_model=a.model, timeout_s=900, max_tokens=1500, context_limit=8192, retries=1, agents_enabled={})
        db.add(p)
        db.flush()
        prov_id = p.id
    hw = asyncio.run(hardware.snapshot())
    results = []
    for mode in a.modes.split(","):
        print(f"running {mode} ...", flush=True)
        results.append(one(mode, a.model, t["org_id"], t["user_id"], prov_id, a.ai_cases, a.vision_images))
        print(json.dumps(results[-1], indent=1), flush=True)
    unload(a.model)
    out = {"model": a.model, "fixture": "local demo site (8 pages)", "gpu": hw.get("gpu"), "cpu": hw.get("cpu"),
           "ram": hw.get("ram"), "results": results,
           "notes": ["Same model, inputs, scope and assertions; only Ollama placement differs (num_gpu=0 for CPU).",
                     "AI output is non-deterministic: generated-case counts can differ between runs.",
                     "GPU utilization is system-wide (nvidia-smi); VRAM includes other processes.",
                     "AI-suspected findings are unverified hypotheses; they are not counted as confirmed defects."]}
    dest = ROOT / "test-results" / "benchmark"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "hybrid_benchmark.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print("written", dest / "hybrid_benchmark.json")
    FX.stop() if hasattr(FX, "stop") else None


if __name__ == "__main__":
    main()
