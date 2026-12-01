"""Unified AI provider interface (Ollama default; optional OpenAI and Anthropic).

All providers return schema-constrained JSON. Base URLs are admin-controlled;
API keys stay server-side (encrypted at rest) and are never logged. Website
content passed to providers is redacted and wrapped as untrusted data.
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.crypto import decrypt_secret
from app.security.url_guard import check_destination, host_port_key

DEFAULT_BASE = {"ollama": "http://127.0.0.1:11434", "openai": "https://api.openai.com", "anthropic": "https://api.anthropic.com"}
ANTHROPIC_VERSION = "2023-06-01"


class ProviderError(Exception):
    pass


@dataclass
class LLMResult:
    data: Any
    raw_text: str
    model: str
    latency_ms: int
    tokens_in: int | None = None
    tokens_out: int | None = None
    meta: dict = field(default_factory=dict)  # e.g. measured GPU offload, CPU fallback reason


@dataclass
class ProviderConfig:
    kind: str
    base_url: str
    model: str
    vision_model: str = ""
    api_key: str | None = None
    temperature: float = 0.1
    max_tokens: int = 2048
    timeout_s: int = 120
    context_limit: int = 8192
    retries: int = 1
    cost_in: float | None = None
    cost_out: float | None = None
    extra: dict = field(default_factory=dict)
    processing: str = "auto"  # auto|gpu|cpu (Ollama only: cpu forces num_gpu=0)

    @classmethod
    def from_model(cls, p) -> "ProviderConfig":
        return cls(kind=p.kind, base_url=p.base_url.rstrip("/"), model=p.model, vision_model=p.vision_model or "",
                   api_key=decrypt_secret(p.api_key_encrypted), temperature=p.temperature, max_tokens=p.max_tokens,
                   timeout_s=p.timeout_s, context_limit=p.context_limit, retries=p.retries,
                   cost_in=p.cost_per_1k_input, cost_out=p.cost_per_1k_output)


async def validate_base_url(kind: str, base_url: str) -> str | None:
    """Return an error string if the base URL is not acceptable. Private addresses are allowed
    only when they exactly match the admin-configured TESTPILOT_OLLAMA_BASE_URL host:port."""
    if kind not in DEFAULT_BASE:
        return f"Unknown provider kind {kind!r}"
    if kind in ("openai", "anthropic") and not get_settings().ai_external_allowed:
        return "External AI providers are disabled by the administrator (TESTPILOT_AI_EXTERNAL_ALLOWED=false)"
    try:
        if host_port_key(base_url) == host_port_key(get_settings().ollama_base_url):
            return None
    except ValueError:
        return "Invalid base URL"
    g = await check_destination(base_url)
    if not g.allowed:
        return f"Base URL rejected: {g.reason} (only the configured TESTPILOT_OLLAMA_BASE_URL may be private)"
    if kind in ("openai", "anthropic") and not base_url.startswith("https://"):
        return "External providers require https"
    return None


def _extra_allow(base_url: str) -> set[str]:
    try:
        return {host_port_key(base_url)}
    except ValueError:
        return set()


class Provider:
    def __init__(self, cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None):
        self.cfg = cfg
        self.transport = transport

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.cfg.timeout_s, transport=self.transport, follow_redirects=False)

    async def list_models(self) -> list[dict]:
        raise NotImplementedError

    async def generate_json(self, system: str, user: str, schema: dict, images: list[bytes] | None = None,
                            model: str | None = None) -> LLMResult:
        raise NotImplementedError

    async def test_connection(self) -> tuple[bool, str, int]:
        t0 = time.perf_counter()
        try:
            models = await self.list_models()
        except Exception as exc:  # noqa: BLE001
            return False, f"Connection failed: {exc.__class__.__name__}: {str(exc)[:200]}", int((time.perf_counter() - t0) * 1000)
        names = [m["name"] for m in models]
        if self.cfg.model and self.cfg.model not in names:
            return False, f"Connected, but model {self.cfg.model!r} is not available. Found: {', '.join(names[:10]) or 'none'}", int((time.perf_counter() - t0) * 1000)
        if not self.cfg.model:
            return True, f"Connected; {len(names)} model(s) available. Select a model.", int((time.perf_counter() - t0) * 1000)
        try:
            r = await self.generate_json("Reply with JSON only.", 'Return {"ok": true}.',
                                         {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]})
            ok = isinstance(r.data, dict) and r.data.get("ok") is True
            return ok, (f"Model {r.model} responded in {r.latency_ms} ms" if ok else f"Unexpected response: {r.raw_text[:120]}"), r.latency_ms
        except Exception as exc:  # noqa: BLE001
            return False, f"Model call failed: {exc.__class__.__name__}: {str(exc)[:200]}", int((time.perf_counter() - t0) * 1000)


def _parse_json(text: str) -> Any:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.lower().startswith("json"):
            t = t[4:]
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        start, end = t.find("{"), t.rfind("}")
        if start >= 0 and end > start:
            return json.loads(t[start:end + 1])
        raise


class OllamaProvider(Provider):
    async def list_models(self) -> list[dict]:
        async with self.client() as c:
            r = await c.get(f"{self.cfg.base_url}/api/tags")
            r.raise_for_status()
            out = []
            for m in r.json().get("models", []):
                caps = m.get("capabilities")
                if caps is None:
                    try:
                        s = await c.post(f"{self.cfg.base_url}/api/show", json={"model": m["name"]})
                        caps = s.json().get("capabilities", [])
                    except Exception:  # noqa: BLE001
                        caps = []
                det = m.get("details") or {}
                out.append({"name": m["name"], "capabilities": caps, "vision": "vision" in caps,
                            "completion": "completion" in caps or not caps, "parameter_size": det.get("parameter_size"),
                            "family": det.get("family"), "context_length": det.get("context_length")})
            return out

    async def generate_json(self, system, user, schema, images=None, model=None) -> LLMResult:
        model = model or self.cfg.model
        if not model:
            raise ProviderError("No model configured")
        msg: dict[str, Any] = {"role": "user", "content": user}
        if images:
            msg["images"] = [base64.b64encode(i).decode() for i in images]
        opts: dict[str, Any] = {"temperature": self.cfg.temperature, "num_predict": self.cfg.max_tokens, "num_ctx": self.cfg.context_limit}
        if self.cfg.processing == "cpu":
            opts["num_gpu"] = 0  # explicit CPU inference
        body = {"model": model, "messages": [{"role": "system", "content": system}, msg], "format": schema,
                "stream": False, "think": False, "options": opts}
        meta: dict[str, Any] = {"requested_processing": self.cfg.processing}
        t0 = time.perf_counter()
        async with self.client() as c:
            r = await c.post(f"{self.cfg.base_url}/api/chat", json=body)
            if r.status_code == 400 and "think" in r.text.lower():
                body.pop("think", None)
                r = await c.post(f"{self.cfg.base_url}/api/chat", json=body)
            if r.status_code >= 400 and _is_oom(r.text) and self.cfg.processing == "auto":
                # GPU out of memory: configured CPU fallback (never a paid cloud fallback)
                meta["fallback"] = "cpu (GPU out of memory)"
                body["options"] = {**opts, "num_gpu": 0}
                r = await c.post(f"{self.cfg.base_url}/api/chat", json=body)
            if r.status_code >= 400:
                kind = "GPU out of memory" if _is_oom(r.text) else f"HTTP {r.status_code}"
                raise ProviderError(f"Ollama {kind}: {r.text[:300]}")
            d = r.json()
            meta.update(await ollama_offload(c, self.cfg.base_url, model))
        text = (d.get("message") or {}).get("content", "")
        return LLMResult(_parse_json(text), text, model, int((time.perf_counter() - t0) * 1000),
                         d.get("prompt_eval_count"), d.get("eval_count"), meta)


def _is_oom(text: str) -> bool:
    t = (text or "").lower()
    return "out of memory" in t or "cudamalloc" in t or "insufficient memory" in t or "oom" in t.split()


async def ollama_offload(client, base_url: str, model: str) -> dict:
    """Measured placement of a loaded model from Ollama's /api/ps (size vs size_vram). Unknown if not reported."""
    try:
        r = await client.get(f"{base_url}/api/ps", timeout=5)
        for m in (r.json().get("models") or []):
            if m.get("name") == model or m.get("model") == model:
                size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
                if size:
                    pct = round(100 * vram / size)
                    return {"gpu_offload_pct": pct, "processor": "GPU" if pct >= 99 else "CPU" if pct == 0 else f"{pct}% GPU / {100 - pct}% CPU",
                            "model_vram_mb": round(vram / 2**20)}
    except Exception:  # noqa: BLE001 - telemetry is optional
        pass
    return {"processor": "unknown"}


class OpenAIProvider(Provider):
    def _headers(self):
        if not self.cfg.api_key:
            raise ProviderError("OpenAI API key not configured")
        return {"Authorization": f"Bearer {self.cfg.api_key}"}

    async def list_models(self) -> list[dict]:
        async with self.client() as c:
            r = await c.get(f"{self.cfg.base_url}/v1/models", headers=self._headers())
            if r.status_code >= 400:
                raise ProviderError(f"OpenAI HTTP {r.status_code}: {r.text[:200]}")
            return [{"name": m["id"], "capabilities": [], "vision": None, "completion": True} for m in r.json().get("data", [])]

    async def generate_json(self, system, user, schema, images=None, model=None) -> LLMResult:
        model = model or self.cfg.model
        content: Any = user
        if images:
            content = [{"type": "text", "text": user}] + [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(i).decode()}} for i in images]
        body = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "max_completion_tokens": self.cfg.max_tokens, "temperature": self.cfg.temperature,
                "response_format": {"type": "json_schema", "json_schema": {"name": "output", "schema": schema, "strict": False}}}
        t0 = time.perf_counter()
        async with self.client() as c:
            r = await c.post(f"{self.cfg.base_url}/v1/chat/completions", json=body, headers=self._headers())
            if r.status_code == 400 and "temperature" in r.text:
                body.pop("temperature")
                r = await c.post(f"{self.cfg.base_url}/v1/chat/completions", json=body, headers=self._headers())
            if r.status_code >= 400:
                raise ProviderError(f"OpenAI HTTP {r.status_code}: {r.text[:300]}")
            d = r.json()
        text = d["choices"][0]["message"].get("content") or ""
        u = d.get("usage") or {}
        return LLMResult(_parse_json(text), text, d.get("model", model), int((time.perf_counter() - t0) * 1000),
                         u.get("prompt_tokens"), u.get("completion_tokens"))


class AnthropicProvider(Provider):
    def _headers(self):
        if not self.cfg.api_key:
            raise ProviderError("Anthropic API key not configured")
        return {"x-api-key": self.cfg.api_key, "anthropic-version": ANTHROPIC_VERSION}

    async def list_models(self) -> list[dict]:
        async with self.client() as c:
            r = await c.get(f"{self.cfg.base_url}/v1/models", headers=self._headers())
            if r.status_code >= 400:
                raise ProviderError(f"Anthropic HTTP {r.status_code}: {r.text[:200]}")
            return [{"name": m["id"], "capabilities": [], "vision": True, "completion": True} for m in r.json().get("data", [])]

    async def generate_json(self, system, user, schema, images=None, model=None) -> LLMResult:
        model = model or self.cfg.model
        content: list[dict] = [{"type": "text", "text": user}]
        for i in images or []:
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                        "data": base64.b64encode(i).decode()}})
        body = {"model": model, "max_tokens": self.cfg.max_tokens, "system": system,
                "messages": [{"role": "user", "content": content}], "temperature": self.cfg.temperature,
                "tools": [{"name": "submit_result", "description": "Submit the structured result.", "input_schema": schema}],
                "tool_choice": {"type": "tool", "name": "submit_result"}}
        t0 = time.perf_counter()
        async with self.client() as c:
            r = await c.post(f"{self.cfg.base_url}/v1/messages", json=body, headers=self._headers())
            if r.status_code == 400 and "temperature" in r.text:
                body.pop("temperature")
                r = await c.post(f"{self.cfg.base_url}/v1/messages", json=body, headers=self._headers())
            if r.status_code >= 400:
                raise ProviderError(f"Anthropic HTTP {r.status_code}: {r.text[:300]}")
            d = r.json()
        block = next((b for b in d.get("content", []) if b.get("type") == "tool_use"), None)
        if block is None:
            raise ProviderError("Anthropic response contained no structured tool output")
        u = d.get("usage") or {}
        return LLMResult(block.get("input"), json.dumps(block.get("input"))[:4000], d.get("model", model),
                         int((time.perf_counter() - t0) * 1000), u.get("input_tokens"), u.get("output_tokens"))


def make_provider(cfg: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None) -> Provider:
    return {"ollama": OllamaProvider, "openai": OpenAIProvider, "anthropic": AnthropicProvider}[cfg.kind](cfg, transport)


async def discover_ollama(base_url: str | None = None) -> dict:
    """Discover the local Ollama instance and its models (no model names are assumed)."""
    base = (base_url or get_settings().ollama_base_url).rstrip("/")
    p = OllamaProvider(ProviderConfig(kind="ollama", base_url=base, model="", timeout_s=5))
    try:
        models = await p.list_models()
        return {"available": True, "base_url": base, "models": models}
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "base_url": base, "models": [], "error": f"{exc.__class__.__name__}: {str(exc)[:200]}"}
