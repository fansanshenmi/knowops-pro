import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import Settings
from app.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[2]

pytest_plugins = ["auth_support", "diagnostic_support"]


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--require-broker", action="store_true", help="Require real Redis/Celery tests"
    )
    parser.addoption(
        "--require-postgres",
        action="store_true",
        help="Fail instead of skipping when TEST_DATABASE_URL is not configured.",
    )


@pytest.fixture
def settings() -> Settings:
    # Deliberately unreachable port; unit tests never depend on a developer's .env.
    return Settings(
        _env_file=None,
        database_url=SecretStr("postgresql+psycopg://unit:unit@127.0.0.1:1/knowops_unit_test"),
        db_connect_timeout=1,
        jwt_secret_key=SecretStr(secrets.token_urlsafe(32)),
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def postgres_settings(request: pytest.FixtureRequest) -> Settings:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        message = "TEST_DATABASE_URL is unset; real PostgreSQL integration tests were not run"
        if request.config.getoption("--require-postgres"):
            pytest.fail(message)
        pytest.skip(message)
    config = Settings(
        _env_file=None,
        database_url=SecretStr(url),
        jwt_secret_key=SecretStr(os.environ.get("JWT_SECRET_KEY") or secrets.token_urlsafe(32)),
    )
    name = config.sqlalchemy_url.database
    if not name or not name.endswith("_test"):
        pytest.fail("TEST_DATABASE_URL must target a dedicated database ending in _test")
    return config
