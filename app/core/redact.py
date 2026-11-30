"""Redaction helpers for logs, evidence metadata and AI prompts."""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_PARAM = re.compile(
    r"(pass(word)?|pwd|secret|token|api[_-]?key|^key$|auth|session|^sid$|jwt|bearer|signature|^sig$|^code$|otp|credential|cookie)",
    re.I,
)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}")
LONG_SECRET = re.compile(r"\b(?:sk|pk|ghp|gho|glpat|xox[abpr])[-_][A-Za-z0-9_-]{10,}\b")
JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
KV_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token|authorization|cookie|set-cookie)\b(\s*[:=]\s*)[^\s,;\"']+"
)
SENSITIVE_KEY = re.compile(
    r"(?i)^(password|passwd|secret|api_key|apikey|token|access_token|cookie|cookies|authorization|set-cookie|credentials?)$"
)
REDACTED = "[REDACTED]"


def redact_url(url: str) -> str:
    try:
        p = urlsplit(url)
        netloc = p.hostname or ""
        if p.port:
            netloc += f":{p.port}"
    except ValueError:
        return redact_text(url)
    if not p.query:
        return urlunsplit((p.scheme, netloc, p.path, "", p.fragment))
    q = [(k, REDACTED if SENSITIVE_PARAM.search(k) else v) for k, v in parse_qsl(p.query, keep_blank_values=True)]
    return urlunsplit((p.scheme, netloc, p.path, urlencode(q, safe="[]"), p.fragment))


def redact_text(text: str, redact_emails: bool = True) -> str:
    if not text:
        return text
    t = BEARER.sub(lambda m: m.group(1) + " " + REDACTED, text)
    t = JWT.sub(REDACTED, t)
    t = LONG_SECRET.sub(REDACTED, t)
    t = KV_SECRET.sub(lambda m: m.group(1) + m.group(2) + REDACTED, t)
    if redact_emails:
        t = EMAIL.sub("[EMAIL]", t)
    return t


def redact_obj(obj, redact_emails: bool = True):
    """Recursively redact strings in dict/list structures and mask sensitive keys."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and SENSITIVE_KEY.match(k):
                out[k] = REDACTED
            else:
                out[k] = redact_obj(v, redact_emails)
        return out
    if isinstance(obj, (list, tuple)):
        return [redact_obj(v, redact_emails) for v in obj]
    if isinstance(obj, str):
        if obj.startswith(("http://", "https://")) and " " not in obj:
            return redact_url(obj)
        return redact_text(obj, redact_emails)
    return obj
