"""Phase 1 regression tests: URL guard, redaction, dedup, encoding, legacy scan."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.core.redact import redact_obj, redact_text, redact_url
from app.security.url_guard import check_destination, origin_of, validate_url_syntax
from app.testing import defects as D


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://10.0.0.1/", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://[::ffff:127.0.0.1]/",
    "http://2130706433/", "http://0x7f000001/", "http://0177.0.0.1/", "http://127.1/",
    "http://0.0.0.0/", "http://metadata.google.internal/", "http://[fe80::1]/", "http://[fc00::1]/",
    "http://100.64.0.1/", "http://224.0.0.1/", "http://foo.localhost/",
])
async def test_guard_blocks_non_public(url):
    r = await check_destination(url)
    assert not r.allowed, url


@pytest.mark.parametrize("url,msg", [
    ("ftp://example.com/", "Only http"), ("javascript:alert(1)", "Only http"), ("file:///etc/passwd", "Only http"),
    ("http://user:pw@example.com/", "credentials"), ("", "empty"), ("http:///nohost", "no host"),
])
def test_url_syntax_rejections(url, msg):
    ok, reason = validate_url_syntax(url)
    assert not ok and msg.lower() in reason.lower()


async def test_guard_allows_exact_allowlisted_fixture_only(fixture_site):
    assert (await check_destination(fixture_site.base_url + "/")).allowed
    # a different port on loopback stays blocked
    other = fixture_site.port + 1 if fixture_site.port < 65535 else fixture_site.port - 1
    assert not (await check_destination(f"http://127.0.0.1:{other}/")).allowed


def test_origin_normalization():
    assert origin_of("HTTPS://Example.COM:443/a") == "https://example.com"
    assert origin_of("http://example.com:8080/x") == "http://example.com:8080"


def test_redaction():
    assert "[REDACTED]" in redact_url("https://a.com/x?token=abc&page=2")
    assert "page=2" in redact_url("https://a.com/x?token=abc&page=2")
    t = redact_text("password=hunter2 Authorization: Bearer abcdefghijklmnop mail me@corp.com")
    assert "hunter2" not in t and "abcdefghijklmnop" not in t and "me@corp.com" not in t
    o = redact_obj({"password": "x", "nested": [{"cookie": "c"}], "url": "https://a.com/?api_key=1"})
    assert o["password"] == "[REDACTED]" and o["nested"][0]["cookie"] == "[REDACTED]" and "api_key=[REDACTED]" in o["url"]


def test_dedup_same_resource_across_viewports():
    obs = [D.http_failure_observation(url="https://s.com/wp-content/x.js?ver=6.1", status=404, resource_type="script",
                                      is_main_document=False, page_url="https://s.com/", browser="chromium", viewport=v)
           for v in ("Desktop", "Tablet", "Mobile")]
    obs.append(D.http_failure_observation(url="https://s.com/wp-content/x.js?ver=6.2", status=404, resource_type="script",
                                          is_main_document=False, page_url="https://s.com/about", browser="chromium", viewport="Desktop"))
    out = D.deduplicate(obs)
    assert len(out) == 1
    d = out[0]
    assert d.category == D.FAILED_ASSET and len(d.occurrences) == 4
    assert d.viewports == ["Desktop", "Mobile", "Tablet"] and len(d.pages) == 2


def test_dedup_distinguishes_categories_and_collapses_exact_duplicates():
    a = D.http_failure_observation(url="https://s.com/", status=500, resource_type="document", is_main_document=True,
                                   page_url="https://s.com/", browser="chromium", viewport="Desktop")
    b = D.http_failure_observation(url="https://s.com/api", status=500, resource_type="fetch", is_main_document=False,
                                   page_url="https://s.com/", browser="chromium", viewport="Desktop")
    out = D.deduplicate([a, a, b])
    cats = sorted(d.category for d in out)
    assert cats == [D.FAILED_API, D.NAVIGATION_FAILURE]
    assert all(len(d.occurrences) == 1 for d in out)


def test_fingerprint_stable_with_numbers_in_js_errors():
    m1 = D.normalize_message("TypeError: x is undefined at line 12")
    m2 = D.normalize_message("TypeError: x is undefined at line 99")
    assert m1 == m2


def test_legacy_page_utf8_no_mojibake():
    from app.main import app
    c = TestClient(app)
    r = c.get("/legacy")
    assert r.status_code == 200
    assert r.headers["content-type"].lower().startswith("text/html") and "charset=utf-8" in r.headers["content-type"].lower()
    body = r.content.decode("utf-8")
    for bad in ("â—ˆ", "Â·", "Ã—"):
        assert bad not in body
    assert "&#9672;" in body and "&middot;" in body


def test_legacy_scan_rejects_private_and_unauthorized():
    from app.main import app
    c = TestClient(app)
    assert c.post("/api/scan", json={"url": "http://10.0.0.5/", "authorized": True}).status_code == 400
    assert c.post("/api/scan", json={"url": "https://example.com/", "authorized": False}).status_code == 400


@pytest.mark.browser
def test_legacy_scan_against_fixture_dedups_missing_js(fixture_site):
    from app.main import app
    c = TestClient(app)
    r = c.post("/api/scan", json={"url": fixture_site.base_url + "/", "authorized": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert [x["device"] for x in d["devices"]] == ["Desktop", "Tablet", "Mobile"]
    for dev in d["devices"]:
        assert dev["status"] == 200
        assert dev["screenshot"] and len(dev["screenshot"]) > 1000  # base64 JPEG present
    missing = [x for x in d["defects"] if "missing.js" in x["description"]]
    assert len(missing) == 1, d["defects"]
    assert missing[0]["occurrence_count"] == 3
    assert missing[0]["affected_viewports"] == ["Desktop", "Mobile", "Tablet"]
    # JSON round trip of the export payload
    assert json.loads(json.dumps(d, ensure_ascii=False))["url"].startswith("http://127.0.0.1")
