from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.permissions import Role
from app.core.security import InvalidAccessToken, decode_access_token
from app.db.session import get_session
from app.models import User

bearer = HTTPBearer(auto_error=False)
DatabaseSession = Annotated[Session, Depends(get_session)]


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


AppSettings = Annotated[Settings, Depends(get_settings)]


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Invalid authentication credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: DatabaseSession,
    settings: AppSettings,
) -> User:
    if credentials is None or len(credentials.credentials) > 8192:
        raise unauthorized()
    try:
        subject = decode_access_token(credentials.credentials, settings)
    except InvalidAccessToken:
        raise unauthorized() from None
    user = session.get(User, subject)
    if user is None or not user.is_active:
        raise unauthorized()
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed_roles: Role) -> Callable[..., User]:
    if not allowed_roles:
        raise ValueError("At least one allowed role is required")
    allowed = frozenset(Role(role) for role in allowed_roles)

    def authorized_user(user: CurrentUser) -> User:
        # No administrator bypass: every role must be explicitly allowed by the endpoint.
        if user.role not in allowed:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return authorized_user
