"""Programmatic Alembic upgrade (used on startup when TESTPILOT_AUTO_MIGRATE=true and by scripts)."""
from __future__ import annotations

from alembic import command
from alembic.config import Config

from app.core.config import PROJECT_ROOT, get_settings


def alembic_config() -> Config:
    cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    cfg.attributes["configure_logger"] = False
    cfg.attributes["database_url"] = get_settings().database_url
    return cfg


def upgrade_to_head() -> None:
    command.upgrade(alembic_config(), "head")


if __name__ == "__main__":
    upgrade_to_head()
    print("Database migrated to head:", get_settings().database_url.split("@")[-1])
