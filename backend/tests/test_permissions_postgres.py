import jwt
import pytest
from auth_support import AuthDatabase
from fastapi import Depends

from app.api.deps import require_roles
from app.core.permissions import Role
from app.models import User

pytestmark = pytest.mark.postgres


def mount_role_probes(auth_db: AuthDatabase) -> None:
    for role in Role:

        def probe() -> dict[str, bool]:
            return {"authorized": True}

        auth_db.client.app.add_api_route(
            f"/test/{role.value}",
            probe,
            dependencies=[Depends(require_roles(role))],
        )


@pytest.mark.parametrize("actor", list(Role))
@pytest.mark.parametrize("required", list(Role))
def test_actual_database_roles(auth_db: AuthDatabase, actor: Role, required: Role) -> None:
    mount_role_probes(auth_db)
    response = auth_db.client.get(f"/test/{required.value}", headers=auth_db.header(actor.value))
    assert response.status_code == (200 if actor == required else 403)


def test_role_changes_apply_to_existing_token(auth_db: AuthDatabase) -> None:
    mount_role_probes(auth_db)
    header = auth_db.header("operator")
    with auth_db.sessions() as session:
        session.get(User, auth_db.ids["operator"]).role = "reviewer"
        session.commit()
    assert auth_db.client.get("/test/operator", headers=header).status_code == 403
    assert auth_db.client.get("/test/reviewer", headers=header).status_code == 200


def test_token_role_cannot_override_database(auth_db: AuthDatabase) -> None:
    mount_role_probes(auth_db)
    claims = jwt.decode(auth_db.login("operator"), options={"verify_signature": False})
    claims["role"] = "admin"
    token = jwt.encode(claims, auth_db.settings.require_jwt_secret(), algorithm="HS256")
    response = auth_db.client.get("/test/admin", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 403


def test_disabled_admin_and_anonymous_are_unauthorized(auth_db: AuthDatabase) -> None:
    mount_role_probes(auth_db)
    assert auth_db.client.get("/test/admin").status_code == 401
    header = auth_db.header("admin")
    with auth_db.sessions() as session:
        session.get(User, auth_db.ids["admin"]).is_active = False
        session.commit()
    assert auth_db.client.get("/test/admin", headers=header).status_code == 401
