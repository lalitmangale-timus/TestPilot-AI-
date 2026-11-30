"""Shared test configuration.

The fixture website is started on a free localhost port *before* settings are
loaded, and only that exact host:port is placed in the internal allowlist, so
tests exercise the real SSRF guard rather than a global bypass.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from fixtures.demo_site.server import FixtureServer

_TMP = Path(tempfile.mkdtemp(prefix="testpilot-tests-"))
FIXTURE = FixtureServer(0).start()

os.environ["TESTPILOT_ENV"] = "test"
os.environ["TESTPILOT_STORAGE_DIR"] = str(_TMP / "storage")
# Optional: run the suite against PostgreSQL with TESTPILOT_TEST_DATABASE_URL=postgresql+psycopg://...
os.environ["TESTPILOT_DATABASE_URL"] = os.environ.get("TESTPILOT_TEST_DATABASE_URL") or f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["TESTPILOT_INTERNAL_ALLOWLIST"] = f"127.0.0.1:{FIXTURE.port}"
os.environ["TESTPILOT_SCHEDULER_ENABLED"] = "false"
os.environ["TESTPILOT_ALLOW_REGISTRATION"] = "true"
os.environ.setdefault("TESTPILOT_OLLAMA_BASE_URL", "http://127.0.0.1:11434")

import pytest  # noqa: E402

from app.core.config import reset_settings_cache  # noqa: E402

reset_settings_cache()


@pytest.fixture(scope="session")
def fixture_site() -> FixtureServer:
    return FIXTURE


@pytest.fixture(autouse=True)
def _reset_variant():
    FIXTURE.set_variant("a")
    yield
    FIXTURE.set_variant("a")


def pytest_sessionfinish(session, exitstatus):
    try:
        FIXTURE.stop()
    except Exception:
        pass
    shutil.rmtree(_TMP, ignore_errors=True)
