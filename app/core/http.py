"""SSRF-guarded HTTP client for server-side fetches (sitemaps, link checks, integrations).

Redirects are followed manually and each hop is validated. Response bodies are
size-capped. Optional ``extra_allowlist`` lets an admin-configured integration
target (e.g. a self-hosted GitLab) be reached only when explicitly configured.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

from app.security.url_guard import check_destination

USER_AGENT = "TestPilotAI/1.0 (+authorized QA testing)"


class BlockedDestination(Exception):
    pass


@dataclass
class FetchResult:
    url: str
    final_url: str
    status: int
    headers: dict
    body: bytes
    redirects: list[str]
    truncated: bool


async def guarded_request(method: str, url: str, *, max_redirects: int = 5, timeout: float = 15.0,
                          max_bytes: int = 5_000_000, headers: dict | None = None, json=None, content=None,
                          extra_allowlist: set[str] | None = None, client: httpx.AsyncClient | None = None,
                          follow_redirects: bool = True) -> FetchResult:
    hop = url
    chain: list[str] = []
    own = client is None
    c = client or httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers={"User-Agent": USER_AGENT})
    try:
        for _ in range(max_redirects + 1):
            g = await check_destination(hop, extra_allowlist)
            if not g.allowed:
                raise BlockedDestination(g.reason)
            async with c.stream(method, hop, headers=headers, json=json, content=content) as r:
                if follow_redirects and r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    hop = urljoin(hop, r.headers["location"])
                    chain.append(hop)
                    if r.status_code == 303:
                        method, json, content = "GET", None, None
                    continue
                buf = bytearray()
                truncated = False
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > max_bytes:
                        truncated = True
                        break
                return FetchResult(url, hop, r.status_code, dict(r.headers), bytes(buf[:max_bytes]), chain, truncated)
        raise BlockedDestination(f"Too many redirects (>{max_redirects})")
    finally:
        if own:
            await c.aclose()
