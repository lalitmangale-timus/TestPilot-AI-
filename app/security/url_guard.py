"""URL scope validation and SSRF protection.

Every network destination used by the crawler, the browser (including
subresources and redirects), sitemap fetches and integrations passes through
``check_destination``. Private, loopback, link-local, metadata, multicast,
reserved and other non-global destinations are blocked unless the exact
``host:port`` is listed in TESTPILOT_INTERNAL_ALLOWLIST (admin-controlled).

Known limitation: browser engines resolve DNS themselves, so a hostname that
re-resolves to a private address between our check and the browser's own
lookup (DNS rebinding) cannot be fully prevented in-process. Production
deployments must also enforce egress rules at the network layer (see
docs/ARCHITECTURE.md).
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from app.core.config import get_settings

ALLOWED_SCHEMES = {"http", "https"}
_METADATA_HOSTS = {"metadata.google.internal", "metadata", "instance-data", "metadata.azure.com"}
_DNS_CACHE: dict[tuple[str, int], tuple[float, list[str]]] = {}
_DNS_TTL = 30.0


@dataclass
class GuardResult:
    allowed: bool
    reason: str = ""
    addresses: list[str] = field(default_factory=list)


def default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


def host_port_key(url: str) -> str:
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    port = p.port or default_port(p.scheme)
    return f"{host}:{port}"


def parse_ip_literal(host: str):
    """Parse IP literals including alternate encodings that browsers accept
    (decimal ``2130706433``, hex ``0x7f000001``, octal ``0177.0.0.1``, short ``127.1``)."""
    h = host.strip("[]")
    try:
        return ipaddress.ip_address(h)
    except ValueError:
        pass
    if h and all(c in "0123456789abcdefxABCDEFX." for c in h) and any(c.isdigit() for c in h):
        try:
            return ipaddress.ip_address(socket.inet_aton(h))
        except OSError:
            return None
    return None


def ip_is_public(ip) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return ip_is_public(ip.ipv4_mapped)
        if ip.sixtofour:
            return ip_is_public(ip.sixtofour)
        if ip.teredo:
            return False
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            return ip_is_public(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return bool(ip.is_global) and not ip.is_multicast and not ip.is_reserved and not ip.is_link_local


def validate_url_syntax(url: str) -> tuple[bool, str]:
    if not isinstance(url, str) or not url.strip():
        return False, "URL is empty."
    if len(url) > 2048:
        return False, "URL is too long (max 2048 characters)."
    if any(ord(c) < 32 for c in url):
        return False, "URL contains control characters."
    try:
        p = urlsplit(url.strip())
        _ = p.port  # raises on an invalid port
    except ValueError as exc:
        return False, f"URL is malformed: {exc}"
    if p.scheme.lower() not in ALLOWED_SCHEMES:
        return False, "Only http:// and https:// URLs are supported."
    if not p.hostname:
        return False, "URL has no host name."
    if p.username or p.password:
        return False, "URLs containing credentials are not allowed."
    return True, ""


async def _resolve(host: str, port: int) -> list[str]:
    key = (host, port)
    now = time.monotonic()
    cached = _DNS_CACHE.get(key)
    if cached and now - cached[0] < _DNS_TTL:
        return cached[1]
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(loop.getaddrinfo(host, port, type=socket.SOCK_STREAM), timeout=5)
    addrs = sorted({i[4][0] for i in infos})
    _DNS_CACHE[key] = (now, addrs)
    return addrs


def is_internal_allowlisted(url: str, extra: set[str] | None = None) -> bool:
    try:
        key = host_port_key(url)
    except ValueError:
        return False
    return key in (get_settings().internal_allowlist_set | (extra or set()))


async def check_destination(url: str, extra_allowlist: set[str] | None = None) -> GuardResult:
    """Validate that ``url`` may be contacted. Never raises."""
    ok, reason = validate_url_syntax(url)
    if not ok:
        return GuardResult(False, reason)
    p = urlsplit(url.strip())
    host = (p.hostname or "").lower().rstrip(".")
    port = p.port or default_port(p.scheme.lower())
    allow = get_settings().internal_allowlist_set | (extra_allowlist or set())
    if f"{host}:{port}" in allow:
        return GuardResult(True, "internal allowlist", [host])
    if host in _METADATA_HOSTS or host.endswith(".internal") or host == "localhost" or host.endswith(".localhost"):
        return GuardResult(False, f"Host '{host}' is a local or metadata address and is blocked.")
    lit = parse_ip_literal(host)
    if lit is not None:
        if ip_is_public(lit):
            return GuardResult(True, "", [str(lit)])
        return GuardResult(False, f"Address {lit} is private, loopback, link-local or reserved and is blocked.")
    try:
        addrs = await _resolve(host, port)
    except (OSError, asyncio.TimeoutError) as exc:
        return GuardResult(False, f"Host '{host}' could not be resolved ({exc.__class__.__name__}).")
    if not addrs:
        return GuardResult(False, f"Host '{host}' did not resolve.")
    for a in addrs:
        try:
            ip = ipaddress.ip_address(a.split("%")[0])
        except ValueError:
            return GuardResult(False, f"Host '{host}' resolved to an unparseable address.")
        if not ip_is_public(ip):
            return GuardResult(False, f"Host '{host}' resolves to non-public address {ip}; blocked.")
    return GuardResult(True, "", addrs)


def origin_of(url: str) -> str:
    p = urlsplit(url)
    scheme = p.scheme.lower()
    host = (p.hostname or "").lower()
    port = p.port
    if port and port != default_port(scheme):
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def in_scope(url: str, allowed_origins: set[str]) -> bool:
    try:
        return origin_of(url) in allowed_origins
    except ValueError:
        return False
