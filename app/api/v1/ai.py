"""AI provider administration, model discovery, connection tests and agent activity."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.agents import AGENTS
from app.agents.providers import DEFAULT_BASE, ProviderConfig, discover_ollama, make_provider, validate_base_url
from app.api.common import Page, iso
from app.core.crypto import encrypt_secret, mask, decrypt_secret
from app.database.session import get_db
from app.models import AgentRun, AIProvider
from app.security.auth import CurrentUser, accessible_project_ids, audit, get_current_user, require_perm

router = APIRouter(tags=["ai"])


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(pattern="^(ollama|openai|anthropic)$")
    base_url: str | None = Field(default=None, max_length=300)
    model: str = Field(default="", max_length=200)
    vision_model: str = Field(default="", max_length=200)
    api_key: str | None = Field(default=None, max_length=500)
    temperature: float = Field(default=0.1, ge=0, le=2)
    max_tokens: int = Field(default=2048, ge=64, le=32000)
    timeout_s: int = Field(default=120, ge=5, le=900)
    context_limit: int = Field(default=8192, ge=1024, le=1_000_000)
    retries: int = Field(default=1, ge=0, le=5)
    enabled: bool = True
    is_default: bool = False
    agents_enabled: dict = Field(default_factory=dict)
    cost_per_1k_input: float | None = Field(default=None, ge=0)
    cost_per_1k_output: float | None = Field(default=None, ge=0)


def ser_provider(p: AIProvider) -> dict:
    return {"id": p.id, "name": p.name, "kind": p.kind, "base_url": p.base_url, "model": p.model, "vision_model": p.vision_model,
            "api_key_set": bool(p.api_key_encrypted), "api_key_hint": mask(decrypt_secret(p.api_key_encrypted)) if p.api_key_encrypted else None,
            "temperature": p.temperature, "max_tokens": p.max_tokens, "timeout_s": p.timeout_s, "context_limit": p.context_limit,
            "retries": p.retries, "enabled": p.enabled, "is_default": p.is_default, "agents_enabled": p.agents_enabled,
            "cost_per_1k_input": p.cost_per_1k_input, "cost_per_1k_output": p.cost_per_1k_output,
            "last_test_status": p.last_test_status, "last_test_detail": p.last_test_detail, "last_test_at": iso(p.last_test_at)}


def ser_agent_run(a: AgentRun) -> dict:
    return {"id": a.id, "run_id": a.run_id, "project_id": a.project_id, "agent": a.agent, "provider_kind": a.provider_kind,
            "model": a.model, "prompt_version": a.prompt_version, "status": a.status, "is_fallback": a.is_fallback,
            "input_summary": a.input_summary, "output": a.output, "validation_errors": a.validation_errors, "log": a.log,
            "error": a.error, "latency_ms": a.latency_ms, "tokens_in": a.tokens_in, "tokens_out": a.tokens_out,
            "cost_usd": a.cost_usd, "created_at": iso(a.created_at)}


@router.get("/ai/discover")
async def discover(cu: CurrentUser = Depends(get_current_user)):
    """Discover the local Ollama instance configured by the administrator (TESTPILOT_OLLAMA_BASE_URL)."""
    return await discover_ollama()


@router.get("/ai/providers")
def list_providers(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    rows = db.scalars(select(AIProvider).where(AIProvider.org_id == cu.org.id).order_by(AIProvider.id)).all()
    return {"items": [ser_provider(p) for p in rows], "agents": AGENTS}


async def _apply(db: Session, cu: CurrentUser, p: AIProvider, body: ProviderIn):
    base = (body.base_url or DEFAULT_BASE[body.kind]).rstrip("/")
    err = await validate_base_url(body.kind, base)
    if err:
        raise HTTPException(422, err)
    unknown = set(body.agents_enabled) - set(AGENTS)
    if unknown:
        raise HTTPException(422, f"Unknown agents: {', '.join(sorted(unknown))}")
    p.name, p.kind, p.base_url, p.model, p.vision_model = body.name, body.kind, base, body.model, body.vision_model
    p.temperature, p.max_tokens, p.timeout_s = body.temperature, body.max_tokens, body.timeout_s
    p.context_limit, p.retries, p.enabled = body.context_limit, body.retries, body.enabled
    p.agents_enabled = body.agents_enabled or {a: True for a in AGENTS}
    p.cost_per_1k_input, p.cost_per_1k_output = body.cost_per_1k_input, body.cost_per_1k_output
    if body.api_key:
        p.api_key_encrypted = encrypt_secret(body.api_key)
    if body.kind in ("openai", "anthropic") and not p.api_key_encrypted:
        raise HTTPException(422, f"{body.kind} requires an API key (stored encrypted, server-side only).")
    if body.is_default:
        for other in db.scalars(select(AIProvider).where(AIProvider.org_id == cu.org.id)):
            other.is_default = False
    p.is_default = body.is_default


@router.post("/ai/providers", status_code=201)
async def create_provider(body: ProviderIn, request: Request, db: Session = Depends(get_db),
                          cu: CurrentUser = Depends(require_perm("ai.manage"))):
    p = AIProvider(org_id=cu.org.id)
    await _apply(db, cu, p, body)
    db.add(p)
    db.flush()
    audit(db, cu, "ai.provider_create", "ai_provider", p.id, {**body.model_dump(exclude={"api_key"}), "api_key_set": bool(body.api_key)}, request)
    db.commit()
    return ser_provider(p)


@router.put("/ai/providers/{provider_id}")
async def update_provider(provider_id: int, body: ProviderIn, request: Request, db: Session = Depends(get_db),
                          cu: CurrentUser = Depends(require_perm("ai.manage"))):
    p = db.get(AIProvider, provider_id)
    if not p or p.org_id != cu.org.id:
        raise HTTPException(404, "Provider not found.")
    await _apply(db, cu, p, body)
    audit(db, cu, "ai.provider_update", "ai_provider", p.id, {**body.model_dump(exclude={"api_key"}), "api_key_changed": bool(body.api_key)}, request)
    db.commit()
    return ser_provider(p)


@router.delete("/ai/providers/{provider_id}")
def delete_provider(provider_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("ai.manage"))):
    p = db.get(AIProvider, provider_id)
    if not p or p.org_id != cu.org.id:
        raise HTTPException(404, "Provider not found.")
    db.delete(p)
    audit(db, cu, "ai.provider_delete", "ai_provider", provider_id, {}, request)
    db.commit()
    return {"ok": True}


@router.post("/ai/providers/{provider_id}/test")
async def test_provider(provider_id: int, request: Request, db: Session = Depends(get_db), cu: CurrentUser = Depends(require_perm("ai.manage"))):
    p = db.get(AIProvider, provider_id)
    if not p or p.org_id != cu.org.id:
        raise HTTPException(404, "Provider not found.")
    ok, detail, latency = await make_provider(ProviderConfig.from_model(p)).test_connection()
    p.last_test_status, p.last_test_detail, p.last_test_at = ("ok" if ok else "failed"), detail[:1000], datetime.now(timezone.utc)
    audit(db, cu, "ai.provider_test", "ai_provider", p.id, {"ok": ok}, request)
    db.commit()
    return {"ok": ok, "detail": detail, "latency_ms": latency}


@router.get("/ai/providers/{provider_id}/models")
async def provider_models(provider_id: int, db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    p = db.get(AIProvider, provider_id)
    if not p or p.org_id != cu.org.id:
        raise HTTPException(404, "Provider not found.")
    try:
        return {"items": await make_provider(ProviderConfig.from_model(p)).list_models()}
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Model discovery failed: {exc.__class__.__name__}: {str(exc)[:200]}") from exc


@router.get("/ai/agent-runs")
def agent_runs(pg: Page = Depends(), agent: str | None = None, project_id: int | None = None, db: Session = Depends(get_db),
               cu: CurrentUser = Depends(get_current_user)):
    ids = accessible_project_ids(db, cu)
    if project_id is not None:
        ids = [i for i in ids if i == project_id]
    q = select(AgentRun).where(AgentRun.project_id.in_(ids))
    if agent:
        q = q.where(AgentRun.agent == agent)
    res = pg.apply(db, q.order_by(AgentRun.id.desc()))
    res["items"] = [ser_agent_run(a) for a in res["items"]]
    return res


# The execution agent is the deterministic test runner; pausing it would silently drop tests,
# so it is controlled by the scan's "Function checks" selection instead.
NOT_PAUSABLE = {"execution": "Core test runner (no AI). Turn off Function checks in Start Scan instead."}


class AgentStateIn(BaseModel):
    enabled: bool


def _paused(providers: list[AIProvider], agent: str) -> bool:
    return bool(providers) and all((p.agents_enabled or {}).get(agent, True) is False for p in providers)


@router.get("/ai/agents")
def agent_status(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    """Per-agent state from real records: paused flag, provider availability and latest recorded call."""
    providers = db.scalars(select(AIProvider).where(AIProvider.org_id == cu.org.id)).all()
    live = [p for p in providers if p.enabled and p.model]
    vision_live = [p for p in live if p.vision_model or p.kind in ("openai", "anthropic")]
    ids = accessible_project_ids(db, cu)
    stats = {(a, s): n for a, s, n in db.execute(select(AgentRun.agent, AgentRun.status, func.count())
                                                   .where(AgentRun.project_id.in_(ids)).group_by(AgentRun.agent, AgentRun.status)).all()}
    items = []
    for i, a in enumerate(AGENTS):
        last = db.scalar(select(AgentRun).where(AgentRun.project_id.in_(ids), AgentRun.agent == a).order_by(AgentRun.id.desc()).limit(1))
        calls = {s: n for (ag, s), n in stats.items() if ag == a}
        items.append({
            "agent": a, "agent_id": f"AGT-{101 + i}", "paused": _paused(providers, a),
            "pausable": a not in NOT_PAUSABLE and bool(providers), "not_pausable_reason": NOT_PAUSABLE.get(a)
            or (None if providers else "Add an AI provider first; without one this agent uses its rule-based fallback."),
            "uses_ai": a != "execution", "provider_ready": bool(vision_live if a == "vision" else live),
            "needs_vision_model": a == "vision" and bool(live) and not vision_live,
            "calls": sum(calls.values()), "succeeded": calls.get("succeeded", 0),
            "fallback": calls.get("fallback", 0) + calls.get("failed_fallback", 0), "failed": calls.get("failed_fallback", 0),
            "last": ({"status": last.status, "at": iso(last.created_at), "latency_ms": last.latency_ms, "model": last.model,
                      "provider_kind": last.provider_kind, "run_id": last.run_id, "error": (last.error or "")[:200]} if last else None),
        })
    return {"items": items, "providers": len(providers), "providers_ready": len(live)}


@router.put("/ai/agents/{agent}")
def set_agent_state(agent: str, body: AgentStateIn, request: Request, db: Session = Depends(get_db),
                    cu: CurrentUser = Depends(require_perm("ai.manage"))):
    if agent not in AGENTS:
        raise HTTPException(404, "Unknown agent.")
    if agent in NOT_PAUSABLE:
        raise HTTPException(409, NOT_PAUSABLE[agent])
    providers = db.scalars(select(AIProvider).where(AIProvider.org_id == cu.org.id)).all()
    if not providers:
        raise HTTPException(409, "Add an AI provider first.")
    for p in providers:
        p.agents_enabled = {**{a: True for a in AGENTS}, **(p.agents_enabled or {}), agent: body.enabled}  # reassign so JSON change is saved
    audit(db, cu, "ai.agent.resume" if body.enabled else "ai.agent.pause", "agent", None, {"agent": agent}, request)
    db.commit()
    return {"agent": agent, "paused": not body.enabled, "applies_to": "scans started from now on"}


@router.get("/ai/metrics")
def ai_metrics(db: Session = Depends(get_db), cu: CurrentUser = Depends(get_current_user)):
    ids = accessible_project_ids(db, cu)
    rows = db.execute(select(AgentRun.agent, AgentRun.status, AgentRun.provider_kind, func.count(), func.avg(AgentRun.latency_ms),
                             func.sum(AgentRun.tokens_in), func.sum(AgentRun.tokens_out), func.sum(AgentRun.cost_usd))
                      .where(AgentRun.project_id.in_(ids)).group_by(AgentRun.agent, AgentRun.status, AgentRun.provider_kind)).all()
    return {"items": [{"agent": a, "status": s, "provider_kind": k, "count": n, "avg_latency_ms": round(lat or 0),
                       "tokens_in": ti, "tokens_out": to, "cost_usd": c} for a, s, k, n, lat, ti, to, c in rows],
            "note": "Cost is shown only when a per-1k-token price is configured on the provider; local models report no cost."}
