from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from app.api.deps import DatabaseSession, require_roles
from app.core.permissions import Role
from app.models import User
from app.schemas.admin import AdminUserResponse, CreateUserRequest, SetActiveRequest, UserPage
from app.services.users import (
    AdministratorProtected,
    UsernameConflict,
    UserNotFound,
    create_user,
    list_users,
    set_user_active,
)

router = APIRouter(
    prefix="/api/v1/admin/users",
    tags=["admin"],
    dependencies=[Depends(require_roles(Role.ADMIN))],
)


@router.get("", response_model=UserPage)
def users(
    session: DatabaseSession,
    response: Response,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> UserPage:
    rows, total = list_users(session, limit, offset)
    response.headers["Cache-Control"] = "no-store"
    return UserPage(
        items=[AdminUserResponse.model_validate(user) for user in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=AdminUserResponse, status_code=201)
def add_user(data: CreateUserRequest, session: DatabaseSession) -> User:
    try:
        return create_user(session, data)
    except UsernameConflict:
        raise HTTPException(status_code=409, detail="Username already exists") from None


@router.patch("/{user_id}/active", response_model=AdminUserResponse)
def change_active(user_id: UUID, data: SetActiveRequest, session: DatabaseSession) -> User:
    try:
        return set_user_active(session, user_id, data.is_active)
    except UserNotFound:
        raise HTTPException(status_code=404, detail="User not found") from None
    except AdministratorProtected:
        raise HTTPException(
            status_code=403, detail="Administrator status cannot be changed here"
        ) from None
