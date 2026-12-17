"""Run the full suite against an explicitly selected PostgreSQL test database."""

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import pytest  # noqa: E402
from dotenv import dotenv_values  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.core.config import Settings  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--env-file", type=Path)
    source.add_argument("--from-environment", action="store_true")
    arguments = parser.parse_args()
    values = {}
    if arguments.env_file:
        path = arguments.env_file.resolve()
        if not path.is_file():
            parser.error("Test environment file does not exist")
        # Explicit file values must not accidentally inherit a developer's DATABASE_URL.
        values = {
            key.lower(): value for key, value in dotenv_values(path, interpolate=False).items()
        }
        values.setdefault("database_url", None)
    try:
        settings = Settings(_env_file=None, **values)
    except ValidationError:
        parser.error("Invalid test database configuration; inspect the specified environment file")
    database = settings.sqlalchemy_url.database
    if not database or not database.endswith("_test"):
        parser.error("The test database name must end in _test")

    os.environ["TEST_DATABASE_URL"] = settings.sqlalchemy_url.render_as_string(hide_password=False)
    # pytest configuration and paths must resolve relative to the project.
    os.chdir(PROJECT_ROOT)
    return pytest.main(
        ["-q", "--require-postgres"]
        + (["--require-broker"] if os.environ.get("TEST_BROKER_URL") else [])
    )


if __name__ == "__main__":
    raise SystemExit(main())
