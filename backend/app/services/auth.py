from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import dummy_password_hash, verify_password
from app.models import User


class AuthenticationFailed(ValueError):
    pass


def authenticate_user(session: Session, username: str, password: str) -> User:
    user = session.scalar(select(User).where(User.username == username))
    stored_hash = user.password_hash if user is not None else dummy_password_hash()
    valid = verify_password(password, stored_hash)
    if user is None or not valid or not user.is_active:
        raise AuthenticationFailed("Invalid authentication credentials")
    return user
