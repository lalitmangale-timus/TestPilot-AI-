"""URL normalization, exclusion and state-changing URL heuristics."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING = re.compile(r"^(utm_[a-z]+|fbclid|gclid|msclkid|mc_cid|mc_eid|_ga|_gl|ref|ref_src)$", re.I)
NON_HTML_EXT = re.compile(r"\.(pdf|zip|gz|tar|rar|7z|exe|msi|dmg|apk|iso|mp4|mp3|mov|avi|wav|ogg|webm|jpg|jpeg|png|gif|"
                          r"webp|svg|ico|bmp|tiff|css|js|json|xml|txt|csv|xlsx?|docx?|pptx?|woff2?|ttf|eot)$", re.I)

# Path/query fragments that indicate a link may change state on a poorly designed site.
STATE_CHANGING = re.compile(
    r"(^|[/_\-.?&=])(log-?out|sign-?out|logoff|delete|remove|destroy|erase|unsubscribe|deactivate|cancel|"
    r"checkout|purchase|buy|pay(ment)?|order|add-?to-?cart|cart/add|wp-login|wp-admin|reset|password|"
    r"register|sign-?up|subscribe|confirm|approve|reject|vote|like|follow|unfollow|transfer|withdraw|"
    r"empty-?cart|clear|truncate|install|uninstall|revoke|disable|enable|toggle|setlang|nonce)([/_\-.?&=]|$)",
    re.I,
)
STATE_CHANGING_QUERY_KEYS = re.compile(r"^(action|do|cmd|op|delete|remove|logout|_method|nonce|_wpnonce|token)$", re.I)


def normalize_url(url: str, keep_hash_route: bool = True) -> str:
    p = urlsplit(url.strip())
    scheme = p.scheme.lower()
    host = (p.hostname or "").lower().rstrip(".")
    port = p.port
    netloc = host
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)))
    fragment = p.fragment if keep_hash_route and p.fragment.startswith("/") else ""
    path = p.path or "/"
    path = re.sub(r"/{2,}", "/", path)
    return urlunsplit((scheme, netloc, path, query, fragment))


def is_state_changing_url(url: str) -> str | None:
    """Return a reason if the URL looks potentially state-changing, else None."""
    p = urlsplit(url)
    target = p.path + ("?" + p.query if p.query else "")
    m = STATE_CHANGING.search(target)
    if m:
        return f"URL contains potentially state-changing keyword '{m.group(2)}'"
    for k, _ in parse_qsl(p.query, keep_blank_values=True):
        if STATE_CHANGING_QUERY_KEYS.match(k):
            return f"URL has potentially state-changing query parameter '{k}'"
    return None


def is_excluded(url: str, patterns: list[str]) -> str | None:
    for pat in patterns:
        try:
            if re.search(pat, url):
                return f"Matches excluded pattern {pat!r}"
        except re.error:
            continue
    return None


def looks_like_document(url: str) -> bool:
    return not NON_HTML_EXT.search(urlsplit(url).path)
