from uuid import uuid4

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, require_roles
from app.core.permissions import Role
from app.models import User


@pytest.mark.parametrize("actor", list(Role))
@pytest.mark.parametrize("required", list(Role))
def test_role_dependency_has_no_admin_bypass(
    client: TestClient, actor: Role, required: Role
) -> None:
    def current_user() -> User:
        return User(id=uuid4(), username="unit_user", role=actor, is_active=True)

    client.app.dependency_overrides[get_current_user] = current_user

    @client.app.get("/test-role", dependencies=[Depends(require_roles(required))])
    def probe() -> dict[str, bool]:
        return {"authorized": True}

    assert client.get("/test-role").status_code == (200 if actor == required else 403)


def test_role_configuration_must_be_explicit() -> None:
    with pytest.raises(ValueError):
        require_roles()
    with pytest.raises(ValueError):
        require_roles("superadmin")
