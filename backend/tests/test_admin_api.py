from uuid import uuid4

import pytest
from auth_support import AuthDatabase
from sqlalchemy import select

from app.core.security import verify_password
from app.models import User

pytestmark = pytest.mark.postgres
BASE = "/api/v1/admin/users"


def test_admin_pagination_and_safe_response(auth_db: AuthDatabase) -> None:
    headers = auth_db.header("admin")
    response = auth_db.client.get(BASE, params={"limit": 2, "offset": 0}, headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2 and body["total"] >= 3
    assert body["limit"] == 2 and body["offset"] == 0
    assert response.headers["cache-control"] == "no-store"
    assert set(body["items"][0]) == {"id", "username", "role", "is_active", "created_at"}
    for params in ({"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 10001}):
        assert auth_db.client.get(BASE, params=params, headers=headers).status_code == 422


def test_create_login_disable_and_enable_account(auth_db: AuthDatabase) -> None:
    admin = auth_db.header("admin")
    username = f"created_{uuid4().hex}"
    password = "new-account-test-password"
    response = auth_db.client.post(
        BASE,
        headers=admin,
        json={
            "username": username,
            "password": password,
            "role": "reviewer",
        },
    )
    assert response.status_code == 201
    user_id = response.json()["id"]
    assert set(response.json()) == {"id", "username", "role", "is_active", "created_at"}
    with auth_db.sessions() as session:
        saved = session.scalar(select(User).where(User.username == username))
        assert saved.is_active and saved.role == "reviewer"
        assert verify_password(password, saved.password_hash)
    login = auth_db.client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert login.status_code == 200
    reviewer = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert auth_db.client.get("/api/v1/auth/me", headers=reviewer).status_code == 200
    changed = auth_db.client.patch(
        f"{BASE}/{user_id}/active", headers=admin, json={"is_active": False}
    )
    assert changed.status_code == 200 and changed.json()["is_active"] is False
    assert auth_db.client.get("/api/v1/auth/me", headers=reviewer).status_code == 401
    assert (
        auth_db.client.patch(
            f"{BASE}/{user_id}/active", headers=admin, json={"is_active": True}
        ).status_code
        == 200
    )
    assert (
        auth_db.client.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        ).status_code
        == 200
    )


def test_duplicate_conflict_rolls_back(auth_db: AuthDatabase) -> None:
    headers = auth_db.header("admin")
    data = {
        "username": f"duplicate_{uuid4().hex}",
        "password": "test-password-for-create",
        "role": "operator",
    }
    assert auth_db.client.post(BASE, headers=headers, json=data).status_code == 201
    data["username"] = data["username"].upper()
    duplicate = auth_db.client.post(BASE, headers=headers, json=data)
    assert duplicate.status_code == 409
    assert duplicate.json() == {"detail": "Username already exists"}
    data["username"] = f"next_{uuid4().hex}"
    assert auth_db.client.post(BASE, headers=headers, json=data).status_code == 201


@pytest.mark.parametrize("actor", [None, "admin", "operator", "reviewer"])
@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
def test_admin_endpoint_authorization(
    auth_db: AuthDatabase, actor: str | None, method: str
) -> None:
    headers = {} if actor is None else auth_db.header(actor)
    path = BASE
    data = None
    if method == "POST":
        data = {
            "username": f"matrix_{uuid4().hex}",
            "password": "test-password-for-create",
            "role": "operator",
        }
    elif method == "PATCH":
        path = f"{BASE}/{auth_db.ids['operator']}/active"
        data = {"is_active": False}
    response = auth_db.client.request(method, path, headers=headers, json=data)
    expected = (
        (201 if method == "POST" else 200) if actor == "admin" else (401 if actor is None else 403)
    )
    assert response.status_code == expected


def test_admin_cannot_change_admin_status_or_missing_user(auth_db: AuthDatabase) -> None:
    headers = auth_db.header("admin")
    assert (
        auth_db.client.patch(
            f"{BASE}/{auth_db.ids['admin']}/active", headers=headers, json={"is_active": False}
        ).status_code
        == 403
    )
    assert (
        auth_db.client.patch(
            f"{BASE}/{uuid4()}/active", headers=headers, json={"is_active": False}
        ).status_code
        == 404
    )
    assert auth_db.client.get(BASE, headers=headers).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        {"role": "admin"},
        {"role": "superadmin"},
        {"password": "short"},
        {"password": "x" * 129},
        {"username": "bad space"},
        {"password_hash": "must-not-trust-this-hash"},
    ],
)
def test_admin_rejects_untrusted_input(auth_db: AuthDatabase, change: dict) -> None:
    payload = {
        "username": f"invalid_{uuid4().hex}",
        "password": "test-password-for-create",
        "role": "operator",
    }
    payload.update(change)
    response = auth_db.client.post(BASE, headers=auth_db.header("admin"), json=payload)
    assert response.status_code == 422
    assert "must-not-trust-this-hash" not in response.text


def test_disabled_admin_is_401(auth_db: AuthDatabase) -> None:
    headers = auth_db.header("admin")
    with auth_db.sessions() as session:
        session.get(User, auth_db.ids["admin"]).is_active = False
        session.commit()
    assert auth_db.client.get(BASE, headers=headers).status_code == 401
    assert auth_db.client.get(BASE, headers={"Authorization": "Bearer invalid"}).status_code == 401
