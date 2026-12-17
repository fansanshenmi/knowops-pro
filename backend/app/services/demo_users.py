from collections.abc import Mapping

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.permissions import Role
from app.core.security import hash_password, verify_password
from app.models import User


class DemoAccountConflict(ValueError):
    pass


def seed_demo_users(session: Session, passwords: Mapping[str, str]) -> dict[str, str]:
    if any(not 12 <= len(passwords.get(role.value, "")) <= 128 for role in Role):
        raise ValueError("All three demo passwords must contain 12 to 128 characters")
    result = {}
    try:
        # Validate all existing accounts before writing anything. No silent account repair.
        missing = []
        for role in Role:
            user = session.scalar(select(User).where(User.username == role.value))
            if user is not None:
                if (
                    user.role != role.value
                    or not user.is_active
                    or not verify_password(passwords[role.value], user.password_hash)
                ):
                    raise DemoAccountConflict(
                        "Existing demo account conflicts; no accounts changed"
                    )
                result[role.value] = "unchanged"
            else:
                missing.append(role)
        for role in missing:
            session.add(
                User(
                    username=role.value,
                    role=role.value,
                    is_active=True,
                    password_hash=hash_password(passwords[role.value]),
                )
            )
            result[role.value] = "created"
        session.commit()
        return result
    except (SQLAlchemyError, DemoAccountConflict):
        session.rollback()
        raise
