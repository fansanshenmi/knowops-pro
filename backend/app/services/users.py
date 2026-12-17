from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.models import User
from app.schemas.admin import CreateUserRequest


class UsernameConflict(ValueError):
    pass


class UserNotFound(ValueError):
    pass


class AdministratorProtected(ValueError):
    pass


def list_users(session: Session, limit: int, offset: int) -> tuple[list[User], int]:
    total = session.scalar(select(func.count()).select_from(User)) or 0
    rows = session.scalars(
        select(User).order_by(User.created_at, User.id).limit(limit).offset(offset)
    )
    return list(rows), total


def create_user(session: Session, data: CreateUserRequest) -> User:
    user = User(
        username=data.username,
        password_hash=hash_password(data.password.get_secret_value()),
        role=data.role,
        is_active=True,
    )
    try:
        session.add(user)
        session.commit()
        return user
    except IntegrityError as exc:
        session.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise UsernameConflict("Username already exists") from None
        raise
    except SQLAlchemyError:
        session.rollback()
        raise


def set_user_active(session: Session, user_id: UUID, active: bool) -> User:
    try:
        user = session.scalar(select(User).where(User.id == user_id).with_for_update())
        if user is None:
            raise UserNotFound("User not found")
        if user.role == "admin":
            raise AdministratorProtected("Administrator status cannot be changed by this endpoint")
        user.is_active = active
        session.commit()
        return user
    except (SQLAlchemyError, UserNotFound, AdministratorProtected):
        session.rollback()
        raise
