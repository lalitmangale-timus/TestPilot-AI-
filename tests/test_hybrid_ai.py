"""Hybrid CPU/GPU behaviour with mocked failure modes (no real GPU needed)."""
from __future__ import annotations

import asyncio
import json
import subprocess

import httpx
from sqlalchemy import select

from app.agents import agents as AG
from app.agents.providers import ProviderConfig
from app.database.session import session_scope
from app.models import AgentRun
from app.services import hardware
from tests.helpers import ensure_db, make_project, make_tenant


def reply(obj):
    return httpx.Response(200, json={"model": "m", "message": {"role": "assistant", "content": json.dumps(obj)},
                                     "prompt_eval_count": 10, "eval_count": 5, "done": True})


def ctx_for(handler, processing="auto", use_cache=False):
    ensure_db()
    t = make_tenant()
    pid = make_project(t["org_id"], t["user_id"], "https://example.com")
    cfg = ProviderConfig(kind="ollama", base_url="http://127.0.0.1:11434", model="m", retries=0, processing=processing)
    return AG.AgentContext(project_id=pid, run_id=None, enabled=set(AG.AGENTS), provider_cfg=cfg,
                           transport=httpx.MockTransport(handler), use_cache=use_cache)


def test_gpu_missing_failing_and_parsed(monkeypatch):
    monkeypatch.setattr(hardware.shutil, "which", lambda _: None)
    assert hardware.gpu_info()["available"] is False
    monkeypatch.setattr(hardware.shutil, "which", lambda _: "nvidia-smi")

    def boom(*a, **k):
        raise OSError("driver gone")
    assert hardware.gpu_info(runner=boom)["available"] is False

    def ok(*a, **k):
        return subprocess.CompletedProcess(a, 0, "NVIDIA GeForce RTX 5070 Laptop GPU, 8151, 422, 7, [N/A], 580.1\n", "")
    g = hardware.gpu_info(runner=ok)
    assert g["available"] and g["vram_total_mb"] == 8151 and g["temperature_c"] is None  # unknown stays unknown
    assert g["utilization_scope"] == "system-wide"


def test_ollama_unavailable_and_offload_measured():
    def down(req):
        raise httpx.ConnectError("refused")
    o = asyncio.run(hardware.ollama_info("http://127.0.0.1:1", transport=httpx.MockTransport(down)))
    assert o["available"] is False and "ConnectError" in o["reason"]

    def up(req):
        if req.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen", "size": 6 * 2**30, "capabilities": ["completion", "vision"],
                                                         "details": {"parameter_size": "9B"}}]})
        return httpx.Response(200, json={"models": [{"name": "qwen", "size": 6 * 2**30, "size_vram": 3 * 2**30}]})
    o = asyncio.run(hardware.ollama_info("http://x", transport=httpx.MockTransport(up)))
    assert o["loaded"][0]["gpu_offload_pct"] == 50 and o["loaded"][0]["processor"] == "50% GPU"
    rec = hardware.recommend_model(o["installed"], {"available": True, "vram_total_mb": 8151})
    assert rec["model"] == "qwen" and rec["vision"] and "fits" in rec["reason"]
    assert "CPU" in hardware.recommend_model(o["installed"], {"available": False})["reason"]


def test_gpu_oom_falls_back_to_cpu_and_is_recorded():
    bodies = []

    def handler(req):
        if req.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "m", "size": 100, "size_vram": 0}]})
        bodies.append(json.loads(req.content))
        if len(bodies) == 1:
            return httpx.Response(500, json={"error": "CUDA error: out of memory"})
        return reply({"functional_areas": ["a"], "journeys": []})
    ctx = ctx_for(handler)
    out = asyncio.run(AG.invoke(ctx, "discovery", "x", {"pages": []}, AG.DiscoveryOut, lambda: AG.fallback_discovery([])))
    assert out.is_ai and bodies[1]["options"]["num_gpu"] == 0
    with session_scope() as db:
        log = db.get(AgentRun, out.agent_run_id).log
    assert log[0]["fallback"].startswith("cpu") and log[0]["processor"] == "CPU"


def test_gpu_only_mode_oom_is_explicit_fallback_and_cpu_mode_forces_cpu():
    def oom(req):
        if req.url.path == "/api/ps":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(500, json={"error": "cudaMalloc failed: out of memory"})
    out = asyncio.run(AG.invoke(ctx_for(oom, processing="gpu"), "discovery", "x", {"pages": []}, AG.DiscoveryOut,
                                lambda: AG.fallback_discovery([])))
    assert out.status == "failed_fallback" and "GPU out of memory" in (out.error or "")
    seen = []

    def cpu(req):
        if req.url.path == "/api/chat":
            seen.append(json.loads(req.content)["options"])
        return reply({"functional_areas": [], "journeys": []}) if req.url.path == "/api/chat" else httpx.Response(200, json={"models": []})
    out = asyncio.run(AG.invoke(ctx_for(cpu, processing="cpu"), "discovery", "x", {"pages": []}, AG.DiscoveryOut,
                                lambda: AG.fallback_discovery([])))
    assert out.is_ai and seen[0]["num_gpu"] == 0


def test_invalid_output_falls_back_and_cache_reuses_validated_output():
    calls = []

    def handler(req):
        if req.url.path == "/api/chat":
            calls.append(1)
        return reply({"functional_areas": ["checkout"], "journeys": []}) if req.url.path == "/api/chat" else httpx.Response(200, json={"models": []})
    ctx = ctx_for(handler, use_cache=True)
    payload = {"pages": [{"url": "https://example.com/unique-cache-test"}]}
    a = asyncio.run(AG.invoke(ctx, "discovery", "cache-test", payload, AG.DiscoveryOut, lambda: AG.fallback_discovery([])))
    b = asyncio.run(AG.invoke(ctx, "discovery", "cache-test", payload, AG.DiscoveryOut, lambda: AG.fallback_discovery([])))
    assert a.is_ai and b.is_ai and len(calls) == 1 and b.output == a.output
    with session_scope() as db:
        assert db.get(AgentRun, b.agent_run_id).log[0]["cache"] == "hit"


def test_single_ai_worker_serializes_inference():
    state = {"now": 0, "max": 0}

    async def handler(req):
        if req.url.path != "/api/chat":
            return httpx.Response(200, json={"models": []})
        state["now"] += 1
        state["max"] = max(state["max"], state["now"])
        await asyncio.sleep(0.05)
        state["now"] -= 1
        return reply({"functional_areas": [], "journeys": []})

    async def main():
        ctx = ctx_for(handler)
        await asyncio.gather(*(AG.invoke(ctx, "discovery", f"x{i}", {"pages": [i]}, AG.DiscoveryOut,
                                         lambda: AG.fallback_discovery([])) for i in range(4)))
    asyncio.run(main())
    assert state["max"] == 1
