from alembic.config import Config
from sqlalchemy import create_engine, inspect

from alembic import command
from app.core.config import get_settings


def test_upgrade_and_downgrade(tmp_path, monkeypatch):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    url = "sqlite:///" + str(tmp_path / "migration.db")
    monkeypatch.setattr(get_settings(), "database_url", url)
    config = Config(str(root / "alembic.ini"))
    command.upgrade(config, "head")
    engine = create_engine(url)
    assert {"users", "subscriptions", "deliveries", "login_sessions", "oauth_attempts"} <= set(
        inspect(engine).get_table_names()
    )
    command.downgrade(config, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    engine.dispose()
