"""Hardware and local-AI telemetry from real sources only.

* CPU / RAM / disk: psutil.
* GPU: ``nvidia-smi`` (NVIDIA driver tool). Utilization is *system-wide*, not attributable to TestPilot.
* AI placement: Ollama ``/api/ps`` (size vs size_vram of each loaded model) -- this is the
  attributable signal for "is our model on the GPU".
Anything that cannot be measured is returned as ``None`` with a reason; nothing is estimated.
Sampling is bounded (fixed interval, fixed-size history).
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
from collections import deque
from typing import Any

import httpx

from app.core.config import get_settings

HISTORY: deque[dict] = deque(maxlen=120)  # ~10 minutes at 5 s
_last: dict[str, Any] = {}


def _cpu_ram() -> dict:
    try:
        import psutil
    except ImportError:
        return {"cpu": None, "ram": None, "reason": "psutil not installed"}
    vm = psutil.virtual_memory()
    sd = get_settings().storage_dir
    du = shutil.disk_usage(str(sd if sd.exists() else "."))
    return {"cpu": {"percent": psutil.cpu_percent(interval=None), "cores_logical": psutil.cpu_count(),
                    "cores_physical": psutil.cpu_count(logical=False)},
            "ram": {"total_mb": round(vm.total / 2**20), "used_mb": round((vm.total - vm.available) / 2**20), "percent": vm.percent},
            "disk": {"free_mb": round(du.free / 2**20), "total_mb": round(du.total / 2**20)}}


def gpu_info(runner=subprocess.run) -> dict:
    """NVIDIA GPU via nvidia-smi. Returns {"available": False, "reason": ...} when absent."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {"available": False, "reason": "nvidia-smi not found (no NVIDIA driver or no NVIDIA GPU)"}
    try:
        p = runner([exe, "--query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu,driver_version",
                    "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "reason": f"nvidia-smi failed: {exc.__class__.__name__}"}
    if p.returncode != 0 or not p.stdout.strip():
        return {"available": False, "reason": (p.stderr or "nvidia-smi returned no data").strip()[:200]}
    f = [x.strip() for x in p.stdout.strip().splitlines()[0].split(",")]

    def num(v):
        try:
            return float(v)
        except ValueError:
            return None  # "[N/A]" etc.
    return {"available": True, "name": f[0], "vram_total_mb": num(f[1]), "vram_used_mb": num(f[2]),
            "utilization_pct": num(f[3]), "utilization_scope": "system-wide", "temperature_c": num(f[4]),
            "driver": f[5] if len(f) > 5 else None}


async def ollama_info(base_url: str | None = None, transport: httpx.AsyncBaseTransport | None = None) -> dict:
    base = (base_url or get_settings().ollama_base_url).rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=4, transport=transport) as c:
            tags = (await c.get(f"{base}/api/tags")).json().get("models") or []
            ps = (await c.get(f"{base}/api/ps")).json().get("models") or []
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "base_url": base, "reason": f"{exc.__class__.__name__}: {str(exc)[:120]}"}
    loaded = []
    for m in ps:
        size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
        pct = round(100 * vram / size) if size else None
        loaded.append({"name": m.get("name"), "size_mb": round(size / 2**20), "vram_mb": round(vram / 2**20), "gpu_offload_pct": pct,
                       "processor": None if pct is None else "GPU" if pct >= 99 else "CPU" if pct == 0 else f"{pct}% GPU",
                       "context_length": m.get("context_length"), "expires_at": m.get("expires_at")})
    installed = [{"name": m.get("name"), "size_mb": round(int(m.get("size") or 0) / 2**20),
                  "parameter_size": (m.get("details") or {}).get("parameter_size"),
                  "capabilities": m.get("capabilities") or [], "vision": "vision" in (m.get("capabilities") or [])}
                 for m in tags]
    return {"available": True, "base_url": base, "installed": installed, "loaded": loaded}


def recommend_model(installed: list[dict], gpu: dict) -> dict:
    """Pick an installed completion model that fits real VRAM (prefer multimodal). Never suggests a download."""
    vram = gpu.get("vram_total_mb") if gpu.get("available") else None
    cands = [m for m in installed if "embedding" not in m["capabilities"] or "completion" in m["capabilities"]]
    if not cands:
        return {"model": None, "reason": "No completion model installed in Ollama."}
    budget = (vram * 0.9) if vram else None  # leave headroom for context / image tokens
    fits = [m for m in cands if budget and m["size_mb"] <= budget]
    pool = fits or cands
    pool.sort(key=lambda m: (not m["vision"], -m["size_mb"]))
    pick = pool[0]
    why = ("fits in GPU memory" if fits else "does not fully fit in GPU memory; Ollama will split it between GPU and CPU"
           if vram else "no GPU detected; runs on CPU")
    return {"model": pick["name"], "vision": pick["vision"], "size_mb": pick["size_mb"], "vram_total_mb": vram, "reason": why}


async def snapshot() -> dict:
    t = time.time()
    base = await asyncio.to_thread(_cpu_ram)
    gpu = await asyncio.to_thread(gpu_info)
    ol = await ollama_info()
    snap = {"ts": t, **base, "gpu": gpu, "ollama": ol}
    loaded = ol.get("loaded") or []
    snap["ai_mode"] = ("unavailable" if not ol.get("available") else "idle (no model loaded)" if not loaded
                       else loaded[0]["processor"] or "unknown")
    _last.clear()
    _last.update(snap)
    HISTORY.append({"ts": t, "cpu": (base.get("cpu") or {}).get("percent"), "ram": (base.get("ram") or {}).get("percent"),
                    "gpu": gpu.get("utilization_pct"), "vram_mb": gpu.get("vram_used_mb"), "temp": gpu.get("temperature_c")})
    return snap


async def sampler(stop: asyncio.Event, interval_s: float = 5.0):
    """Bounded background sampling for the history chart (no per-request heavy probing)."""
    while not stop.is_set():
        try:
            await snapshot()
        except Exception:  # noqa: BLE001
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_s)
        except asyncio.TimeoutError:
            pass


def latest() -> dict:
    return dict(_last)
