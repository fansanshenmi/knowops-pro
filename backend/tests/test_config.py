from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import make_url

from app.core.config import PROJECT_ROOT, Settings


def test_env_path_points_at_project_root() -> None:
    assert (PROJECT_ROOT / "pyproject.toml").is_file()
    assert PROJECT_ROOT == Path(__file__).resolve().parents[2]


def test_environment_configuration_and_special_password(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_PASSWORD", "secret@:/%#with spaces")
    monkeypatch.setenv("POSTGRES_HOST", "db.internal")
    monkeypatch.setenv("POSTGRES_DB", "knowops_test")
    settings = Settings(_env_file=None)
    url = settings.sqlalchemy_url
    assert url.host == "db.internal"
    assert url.database == "knowops_test"
    assert url.password == "secret@:/%#with spaces"
    assert make_url(url.render_as_string(hide_password=False)) == url
    assert "secret@" not in repr(settings)
    assert "secret@" not in str(url)


def test_plain_postgres_url_uses_psycopg3() -> None:
    settings = Settings(
        _env_file=None,
        database_url=SecretStr("postgresql://user:pass@localhost/knowops_test"),
    )
    assert settings.sqlalchemy_url.drivername == "postgresql+psycopg"


@pytest.mark.parametrize(
    "url",
    ["sqlite:///test.db", "mysql://u:p@localhost/db", "broken-password-value"],
)
def test_rejects_non_postgresql_urls_without_exposing_input(url: str) -> None:
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, database_url=SecretStr(url))
    assert url not in str(error.value)


def test_requires_explicit_database_password(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(ValidationError, match="Set POSTGRES_PASSWORD"):
        Settings(_env_file=None)
