import pytest
from auth_support import AuthDatabase
from sqlalchemy import select

from app.core.security import hash_password
from app.models import User
from app.services.demo_users import DemoAccountConflict, seed_demo_users

pytestmark = pytest.mark.postgres
PASSWORDS = {role: "test-demo-only-password" for role in ("admin", "operator", "reviewer")}


def test_seed_is_idempotent_and_preserves_hashes(auth_db: AuthDatabase) -> None:
    with auth_db.sessions() as session:
        assert set(seed_demo_users(session, PASSWORDS).values()) == {"created"}
    with auth_db.sessions() as session:
        before = {
            user.username: (user.id, user.password_hash)
            for user in session.scalars(select(User).where(User.username.in_(PASSWORDS)))
        }
        assert set(seed_demo_users(session, PASSWORDS).values()) == {"unchanged"}
    with auth_db.sessions() as session:
        after = {
            user.username: (user.id, user.password_hash)
            for user in session.scalars(select(User).where(User.username.in_(PASSWORDS)))
        }
        unchanged = before == after
        assert unchanged, "Idempotent initialization must not replace hashes or identifiers"
        for user in session.scalars(select(User).where(User.username.in_(PASSWORDS))):
            assert user.role == user.username and user.is_active


@pytest.mark.parametrize("change", ["password", "role", "inactive"])
def test_seed_conflicts_do_not_repair_or_partially_write(
    auth_db: AuthDatabase, change: str
) -> None:
    with auth_db.sessions() as session:
        user = User(
            username="operator",
            role="reviewer" if change == "role" else "operator",
            is_active=change != "inactive",
            password_hash=hash_password(
                "different-test-password" if change == "password" else PASSWORDS["operator"]
            ),
        )
        session.add(user)
        session.commit()
        original = (user.password_hash, user.role, user.is_active)
    with auth_db.sessions() as session:
        with pytest.raises(DemoAccountConflict):
            seed_demo_users(session, PASSWORDS)
        assert session.scalar(select(User).where(User.username == "admin")) is None
        existing = session.scalar(select(User).where(User.username == "operator"))
        unchanged = (existing.password_hash, existing.role, existing.is_active) == original
        assert unchanged, "Existing account state must be preserved"
