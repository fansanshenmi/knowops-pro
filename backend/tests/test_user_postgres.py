from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.db.session import create_db_engine

pytestmark = pytest.mark.postgres

INSERT_USER = text("""
    INSERT INTO public.users (id, username, password_hash, role)
    VALUES (:id, :username, :password_hash, :role)
    RETURNING is_active, created_at, updated_at
""")


def user_values(
    username: str,
    role: str = "operator",
    password_hash: str | None = "test-only-hash",
) -> dict:
    return {
        "id": uuid4(),
        "username": username,
        "password_hash": password_hash,
        "role": role,
    }


@pytest.fixture
def user_connection(
    postgres_settings: Settings,
) -> Iterator[Connection]:
    if postgres_settings.sqlalchemy_url.database != "knowops_test":
        pytest.fail("User integration tests require knowops_test")

    engine = create_db_engine(postgres_settings)

    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            existing_ids = set(connection.execute(text("SELECT id FROM public.users")).scalars())

            try:
                actual_db = connection.execute(text("SELECT current_database()")).scalar_one()

                assert actual_db == "knowops_test"

                heads = set(MigrationContext.configure(connection).get_current_heads())
                assert heads == set(
                    ScriptDirectory.from_config(
                        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
                    ).get_heads()
                ), "Run the reviewed test DB migration first"

                yield connection

            finally:
                transaction.rollback()
                assert set(connection.execute(text("SELECT id FROM public.users")).scalars()) == (
                    existing_ids
                ), "Test data must be rolled back without deleting existing users"

    finally:
        engine.dispose()


def test_user_database_defaults(
    user_connection: Connection,
) -> None:
    username = f"verify_{uuid4().hex}"

    row = (
        user_connection.execute(
            INSERT_USER,
            user_values(username),
        )
        .mappings()
        .one()
    )

    assert row["is_active"] is False
    assert row["created_at"] is not None
    assert row["updated_at"] is not None


@pytest.mark.parametrize(
    ("case", "expected_sqlstate"),
    [
        ("duplicate_username", "23505"),
        ("invalid_role", "23514"),
        ("uppercase_username", "23514"),
        ("null_password", "23502"),
    ],
)
def test_user_database_rejects_invalid_data(
    user_connection: Connection,
    case: str,
    expected_sqlstate: str,
) -> None:
    username = f"verify_{uuid4().hex}"
    values = user_values(username)

    if case == "duplicate_username":
        user_connection.execute(
            INSERT_USER,
            user_values(username),
        ).mappings().one()

    elif case == "invalid_role":
        values["role"] = "superadmin"

    elif case == "uppercase_username":
        values["username"] = username.upper()

    elif case == "null_password":
        values["password_hash"] = None

    with pytest.raises(IntegrityError) as error:
        with user_connection.begin_nested():
            user_connection.execute(INSERT_USER, values)

    assert error.value.orig.sqlstate == expected_sqlstate
    assert user_connection.execute(text("SELECT 1")).scalar_one() == 1


@pytest.mark.parametrize("role", ["admin", "operator", "reviewer"])
def test_each_role_can_be_saved(user_connection: Connection, role: str) -> None:
    values = user_values(f"verify_{uuid4().hex}", role=role)
    user_connection.execute(INSERT_USER, values)
    saved = user_connection.execute(
        text("SELECT role FROM public.users WHERE id = :id"), {"id": values["id"]}
    ).scalar_one()
    assert saved == role
