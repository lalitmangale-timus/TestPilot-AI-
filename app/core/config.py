"""Environment-based configuration.

All settings can be overridden with environment variables prefixed ``TESTPILOT_``
or via a ``.env`` file in the project root. Secrets are never hardcoded.
"""
from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TESTPILOT_", env_file=str(PROJECT_ROOT / ".env"), extra="ignore")

    env: str = "development"  # development | production | test
    host: str = "127.0.0.1"
    port: int = 8090

    database_url: str = f"sqlite:///{(PROJECT_ROOT / 'storage' / 'testpilot.db').as_posix()}"
    storage_dir: Path = PROJECT_ROOT / "storage"
    auto_migrate: bool = True

    # Secret used for encrypting stored credentials. If unset, a key is generated
    # once into storage/.secret_key (git-ignored). Production must set it explicitly.
    secret_key: str | None = None

    allow_registration: bool = False  # first user can always register (bootstrap)
    session_hours: int = 12
    cookie_secure: bool = False  # set true behind HTTPS

    # Worker
    worker_mode: str = "inprocess"  # inprocess | external (separate `python -m app.workers.runner`)
    max_concurrent_runs: int = 2
    scheduler_enabled: bool = True

    # Network safety. Exact host:port pairs that may be private/loopback (e.g. the
    # local demo fixture). Admin-controlled via environment only, never via UI.
    internal_allowlist: str = ""

    # Hard caps independent of per-run config
    hard_max_pages: int = 5000
    hard_max_depth: int = 10
    hard_max_duration_s: int = 259_200
    hard_max_cases: int = 10_000
    hard_max_executions: int = 100_000
    hard_max_browser_workers: int = 8
    hard_max_redirects: int = 10
    project_storage_quota_mb: int = 2048
    evidence_retention_days: int = 90

    # AI defaults (Ollama is local; base URLs for providers are admin controlled)
    ollama_base_url: str = "http://127.0.0.1:11434"
    ai_external_allowed: bool = True  # allow OpenAI/Anthropic providers to be configured

    # Optional Lighthouse CLI path (node). Discovered automatically under tools/ if present.
    lighthouse_cmd: str | None = None

    legacy_scan_enabled: bool = True

    @property
    def internal_allowlist_set(self) -> set[str]:
        return {x.strip().lower() for x in self.internal_allowlist.split(",") if x.strip()}

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def resolved_secret_key(self) -> str:
        if self.secret_key:
            return self.secret_key
        key_file = self.storage_dir / ".secret_key"
        if key_file.exists():
            return key_file.read_text(encoding="utf-8").strip()
        if self.env == "production":
            raise RuntimeError("TESTPILOT_SECRET_KEY must be set in production")
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        key = secrets.token_urlsafe(48)
        key_file.write_text(key, encoding="utf-8")
        return key


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.storage_dir.mkdir(parents=True, exist_ok=True)
    return s


def reset_settings_cache() -> None:
    get_settings.cache_clear()
