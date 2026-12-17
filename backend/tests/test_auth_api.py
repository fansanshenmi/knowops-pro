from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from auth_support import AuthDatabase

from app.core.security import create_access_token
from app.models import User

pytestmark = pytest.mark.postgres


def test_real_login_and_me(auth_db: AuthDatabase) -> None:
    result = auth_db.client.post(
        "/api/v1/auth/login",
        json={
            "username": f" {auth_db.usernames['operator'].upper()} ",
            "password": auth_db.passwords["operator"],
        },
    )
    assert result.status_code == 200
    data = result.json()
    assert set(data) == {"access_token", "token_type", "expires_in"}
    assert data["token_type"] == "bearer" and data["expires_in"] == 1800
    assert result.headers["cache-control"] == "no-store"
    response = auth_db.client.get(
        "/api/v1/auth/me",
        headers={
            "Authorization": f"Bearer {data['access_token']}",
        },
    )
    assert response.status_code == 200
    assert set(response.json()) == {"id", "username", "role", "is_active"}
    assert response.json()["id"] == str(auth_db.ids["operator"])


def test_login_failures_are_indistinguishable(auth_db: AuthDatabase) -> None:
    responses = []
    for name, password in [
        (auth_db.usernames["operator"], "incorrect-password"),
        (f"missing_{uuid4().hex}", "incorrect-password"),
    ]:
        response = auth_db.client.post(
            "/api/v1/auth/login", json={"username": name, "password": password}
        )
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert "access_token" not in response.json()
        responses.append(response.json())
    with auth_db.sessions() as session:
        session.get(User, auth_db.ids["operator"]).is_active = False
        session.commit()
    response = auth_db.client.post(
        "/api/v1/auth/login",
        json={
            "username": auth_db.usernames["operator"],
            "password": auth_db.passwords["operator"],
        },
    )
    assert response.status_code == 401
    assert response.json() == responses[0] == responses[1]


@pytest.mark.parametrize(
    "authorization", [None, "Basic abc", "Bearer", "Bearer invalid", "Bearer x y"]
)
def test_missing_and_malformed_bearer(auth_db: AuthDatabase, authorization: str | None) -> None:
    headers = {} if authorization is None else {"Authorization": authorization}
    response = auth_db.client.get("/api/v1/auth/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("kind", ["expired", "forged", "missing_user"])
def test_invalid_tokens_are_rejected(auth_db: AuthDatabase, kind: str) -> None:
    subject = uuid4() if kind == "missing_user" else auth_db.ids["operator"]
    now = datetime.now(UTC) - timedelta(hours=1) if kind == "expired" else datetime.now(UTC)
    token = create_access_token(subject, auth_db.settings, now=now)
    if kind == "forged":
        payload = jwt.decode(token, options={"verify_signature": False})
        token = jwt.encode(payload, "forged-test-signature-with-32-characters", algorithm="HS256")
    response = auth_db.client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_disable_revokes_existing_token(auth_db: AuthDatabase) -> None:
    headers = auth_db.header("operator")
    with auth_db.sessions() as session:
        session.get(User, auth_db.ids["operator"]).is_active = False
        session.commit()
    assert auth_db.client.get("/api/v1/auth/me", headers=headers).status_code == 401


def test_validation_does_not_echo_secret_input(auth_db: AuthDatabase) -> None:
    marker = "validation-secret-must-not-be-reflected"
    response = auth_db.client.post(
        "/api/v1/auth/login", json={"username": "", "password": marker, "token": marker}
    )
    assert response.status_code == 422
    assert marker not in response.text
