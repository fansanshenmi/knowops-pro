"""These tests use PostgreSQL only. Missing configuration is explicitly reported."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app.core.config import Settings
from app.db.session import create_db_engine
from app.main import create_app
from app.models import Base

pytestmark = pytest.mark.postgres
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def test_postgresql_connection_and_version(postgres_settings: Settings) -> None:
    engine = create_db_engine(postgres_settings)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT 1")).scalar_one() == 1
            assert "PostgreSQL" in connection.execute(text("SELECT version()")).scalar_one()
    finally:
        engine.dispose()


def test_ready_against_real_postgresql(postgres_settings: Settings) -> None:
    with TestClient(create_app(postgres_settings)) as client:
        response = client.get("/ready")
        assert response.status_code == 200
        assert response.json() == {"status": "ready", "database": "up"}
        assert client.app.state.engine.pool.checkedout() == 0


def test_alembic_upgrade_and_model_consistency(postgres_settings: Settings) -> None:
    environment = os.environ.copy()
    environment["DATABASE_URL"] = postgres_settings.sqlalchemy_url.render_as_string(
        hide_password=False
    )
    for arguments in (("upgrade", "head"), ("upgrade", "head"), ("check",)):
        # The URL stays in the child environment; never put credentials in CLI arguments.
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "backend/alembic.ini", *arguments],
            cwd=PROJECT_ROOT,
            env=environment,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, (
            f"Alembic {' '.join(arguments)} failed; inspect the test DB configuration. "
            "Driver output omitted to protect credentials."
        )

    engine = create_db_engine(postgres_settings)
    try:
        with engine.connect() as connection:
            scripts = ScriptDirectory.from_config(Config(PROJECT_ROOT / "backend/alembic.ini"))
            assert set(MigrationContext.configure(connection).get_current_heads()) == set(
                scripts.get_heads()
            )
            database_tables = set(inspect(connection).get_table_names()) - {"alembic_version"}
            assert database_tables == set(Base.metadata.tables)
    finally:
        engine.dispose()
