from collections.abc import Iterator
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import create_access_token
from app.db.session import get_session


@pytest.mark.parametrize("path", ["/api/v1/auth/login", "/api/v1/auth/me"])
def test_database_errors_are_not_authentication_failures(
    client: TestClient,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
    path: str,
) -> None:
    marker = "driver-sensitive-details-must-not-appear"
    session = MagicMock(spec=Session)
    error = OperationalError("SELECT", {}, Exception(marker))
    session.scalar.side_effect = error
    session.get.side_effect = error

    def override_session() -> Iterator[Session]:
        yield session

    client.app.dependency_overrides[get_session] = override_session
    if path.endswith("login"):
        response = client.post(path, json={"username": "operator", "password": "dummy-input"})
    else:
        token = create_access_token(uuid4(), settings)
        response = client.get(path, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Service temporarily unavailable"}
    assert marker not in response.text + caplog.text
