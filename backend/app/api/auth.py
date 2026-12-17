from fastapi import APIRouter, Response

from app.api.deps import AppSettings, CurrentUser, DatabaseSession, unauthorized
from app.core.security import create_access_token
from app.models import User
from app.schemas.auth import LoginRequest, TokenResponse, UserResponse
from app.services.auth import AuthenticationFailed, authenticate_user

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


@router.post("/login", response_model=TokenResponse)
def login(
    data: LoginRequest,
    response: Response,
    session: DatabaseSession,
    settings: AppSettings,
) -> TokenResponse:
    try:
        user = authenticate_user(session, data.username, data.password.get_secret_value())
    except AuthenticationFailed:
        raise unauthorized() from None
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return TokenResponse(
        access_token=create_access_token(user.id, settings),
        expires_in=settings.access_token_expire_minutes * 60,
    )


@router.get("/me", response_model=UserResponse)
def me(user: CurrentUser, response: Response) -> User:
    response.headers["Cache-Control"] = "no-store"
    return user
