import logging
from collections.abc import Iterator
from unittest.mock import MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, TimeoutError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import get_session
from app.main import app, create_app


def test_application_loads() -> None:
    assert isinstance(app, FastAPI)
    assert {"/health", "/ready"}.issubset(app.openapi()["paths"])


def test_health_does_not_require_database(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_returns_503_for_real_unreachable_database(client: TestClient) -> None:
    response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "database": "down"}
    # A failed DB probe must not make the API process liveness fail.
    assert client.get("/health").status_code == 200


def test_ready_returns_success_when_query_succeeds(client: TestClient) -> None:
    session = MagicMock(spec=Session)
    session.execute.return_value.scalar_one.return_value = 1

    def override_session() -> Iterator[Session]:
        yield session

    client.app.dependency_overrides[get_session] = override_session
    response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "up"}
    assert str(session.execute.call_args.args[0]) == "SELECT 1"


def test_ready_redacts_driver_details(client: TestClient, caplog) -> None:
    session = MagicMock(spec=Session)
    session.execute.side_effect = OperationalError(
        "SELECT 1", {}, Exception("sensitive-password-must-never-appear")
    )

    def override_session() -> Iterator[Session]:
        yield session

    client.app.dependency_overrides[get_session] = override_session
    with caplog.at_level(logging.WARNING, logger="app.api.health"):
        response = client.get("/ready")
    assert response.status_code == 503
    assert "sensitive-password" not in response.text + caplog.text
    assert "OperationalError" in caplog.text


def test_ready_returns_503_when_connection_pool_is_exhausted(client: TestClient) -> None:
    session = MagicMock(spec=Session)
    session.execute.side_effect = TimeoutError("pool exhausted")

    def override_session() -> Iterator[Session]:
        yield session

    client.app.dependency_overrides[get_session] = override_session
    assert client.get("/ready").status_code == 503


def test_lifespan_disposes_engine(settings: Settings, monkeypatch) -> None:
    engine = MagicMock()
    monkeypatch.setattr("app.main.create_db_engine", lambda _: engine)
    with TestClient(create_app(settings)):
        engine.dispose.assert_not_called()
    engine.dispose.assert_called_once()
