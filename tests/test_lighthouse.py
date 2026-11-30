"""Optional Lighthouse lab run (skipped when the CLI or Chromium binary is unavailable)."""
import asyncio

import pytest

from app.performance.metrics import chromium_path, lighthouse_command, run_lighthouse
from app.schemas.assessment import PerformanceProfile


@pytest.mark.browser
def test_lighthouse_metrics_on_fixture(fixture_site):
    if not (lighthouse_command() and chromium_path()):
        pytest.skip("Lighthouse not installed (tools/) or Chromium not found")
    r = asyncio.run(run_lighthouse(fixture_site.base_url + "/healthy", PerformanceProfile(), mobile=False, timeout_s=240))
    assert r["available"], r
    m = r["metrics"]
    assert m["fcp_ms"] is not None and m["lcp_ms"] is not None and m["speed_index_ms"] is not None
    assert 0 <= (r["score"] or 0) <= 1
    print("LIGHTHOUSE:", r["version"], r["score"], m)
