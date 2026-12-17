"""Explicit development/test-only bootstrap; credentials never appear in CLI arguments."""

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from alembic.config import Config
from alembic.migration import MigrationContext  # noqa: E402
from alembic.script import ScriptDirectory
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.db.session import create_db_engine, create_session_factory  # noqa: E402
from app.services.demo_users import seed_demo_users  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", required=True, choices=["development", "test"])
    parser.add_argument("--database", required=True, choices=["knowops", "knowops_test"])
    args = parser.parse_args()
    expected = "knowops_test" if args.environment == "test" else "knowops"
    passwords = {
        role: os.environ.get(f"DEMO_{role.upper()}_PASSWORD", "")
        for role in (
            "admin",
            "operator",
            "reviewer",
        )
    }
    if any(not 12 <= len(password) <= 128 for password in passwords.values()):
        print(
            "Missing or invalid demo password configuration; no accounts changed.", file=sys.stderr
        )
        return 1
    engine = None
    try:
        settings = Settings()
        if (
            args.database != expected
            or settings.sqlalchemy_url.database != expected
            or settings.sqlalchemy_url.host not in {"postgres", "127.0.0.1", "localhost"}
        ):
            raise ValueError("Unexpected database target")
        engine = create_db_engine(settings)
        with engine.connect() as connection:
            if connection.execute(text("SELECT current_database()")).scalar_one() != expected:
                raise ValueError("Unexpected database identity")
            if set(MigrationContext.configure(connection).get_current_heads()) != set(
                ScriptDirectory.from_config(
                    Config(str(Path(__file__).resolve().parents[1] / "backend" / "alembic.ini"))
                ).get_heads()
            ):
                raise ValueError("Reviewed users migration must be applied first")
            if "users" not in inspect(connection).get_table_names(schema="public"):
                raise ValueError("Users table is missing")
        with create_session_factory(engine)() as session:
            result = seed_demo_users(session, passwords)
        for role, status in result.items():
            print(f"{role}: {status}")
        return 0
    except (ValidationError, ValueError, SQLAlchemyError):
        print(
            "Initialization refused or failed; inspect target, migration "
            "and existing account state. "
            "No credentials displayed.",
            file=sys.stderr,
        )
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
