from datetime import datetime
from typing import Literal

from pydantic import Field, SecretStr, StrictBool

from app.schemas.auth import LoginRequest, RequestModel, UserResponse


class CreateUserRequest(LoginRequest):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")
    password: SecretStr = Field(min_length=12, max_length=128)
    role: Literal["operator", "reviewer"]


class SetActiveRequest(RequestModel):
    is_active: StrictBool


class AdminUserResponse(UserResponse):
    created_at: datetime


class UserPage(RequestModel):
    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int
