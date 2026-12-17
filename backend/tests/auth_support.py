"""Shared real-PostgreSQL API fixtures; commit() stays inside an outer rollback."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.core.security import hash_password
from app.db.session import create_db_engine
from app.main import create_app
from app.models import User


@dataclass
class AuthDatabase:
    client: TestClient
    sessions: sessionmaker[Session]
    settings: Settings
    passwords: dict[str, str]
    ids: dict[str, UUID]
    usernames: dict[str, str]

    def login(self, role: str) -> str:
        response = self.client.post(
            "/api/v1/auth/login",
            json={"username": self.usernames[role], "password": self.passwords[role]},
        )
        assert response.status_code == 200, "Fixture account must authenticate"
        return response.json()["access_token"]

    def header(self, role: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.login(role)}"}


@pytest.fixture(scope="session")
def fixture_password_hash() -> str:
    return hash_password("transaction-only-test-password")


@pytest.fixture
def auth_db(postgres_settings: Settings, fixture_password_hash: str) -> Iterator[AuthDatabase]:
    if postgres_settings.sqlalchemy_url.database != "knowops_test":
        pytest.fail("Auth integration requires knowops_test")
    engine = create_db_engine(postgres_settings)
    try:
        with engine.connect() as connection:
            outer = connection.begin()
            existing = set(connection.execute(text("SELECT id FROM users")).scalars())
            ticket_tables = (
                "tickets",
                "ticket_history",
                "ticket_verifications",
                "knowledge_documents",
                "knowledge_document_versions",
                "knowledge_chunks",
                "background_jobs",
            )
            existing_tickets = {
                table: set(connection.execute(text(f"SELECT id FROM {table}")).scalars())
                for table in ticket_tables
            }
            try:
                assert (
                    connection.execute(text("SELECT current_database()")).scalar_one()
                    == "knowops_test"
                )
                assert set(MigrationContext.configure(connection).get_current_heads()) == set(
                    ScriptDirectory.from_config(
                        Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
                    ).get_heads()
                )
                sessions = sessionmaker(
                    bind=connection,
                    expire_on_commit=False,
                    join_transaction_mode="create_savepoint",
                )
                ids, usernames, passwords = {}, {}, {}
                with sessions() as session:
                    for role in ("admin", "operator", "reviewer"):
                        ids[role] = uuid4()
                        usernames[role] = f"auth_{role}_{uuid4().hex}"
                        passwords[role] = "transaction-only-test-password"
                        session.add(
                            User(
                                id=ids[role],
                                username=usernames[role],
                                role=role,
                                password_hash=fixture_password_hash,
                                is_active=True,
                            )
                        )
                    session.commit()
                with TestClient(create_app(postgres_settings)) as client:
                    client.app.state.session_factory = sessions
                    yield AuthDatabase(
                        client, sessions, postgres_settings, passwords, ids, usernames
                    )
            finally:
                outer.rollback()
                assert set(connection.execute(text("SELECT id FROM users")).scalars()) == existing
                for table, identifiers in existing_tickets.items():
                    assert (
                        set(connection.execute(text(f"SELECT id FROM {table}")).scalars())
                        == identifiers
                    )
                assert engine.pool.checkedout() == 1  # only this fixture's outer connection remains
    finally:
        engine.dispose()
