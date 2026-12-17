from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.security import (
    REQUIRED_CLAIMS,
    InvalidAccessToken,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.main import create_app

NOW = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(jwt.api_jwt, "datetime", FrozenDateTime)


def test_argon2id_and_random_salt() -> None:
    first = hash_password("unit-test-password")
    second = hash_password("unit-test-password")
    assert first.startswith("$argon2id$")
    assert first != second and first != "unit-test-password"
    assert verify_password("unit-test-password", first)
    assert not verify_password("wrong-password", first)


@pytest.mark.parametrize("stored", ["", "not-a-hash", "$argon2id$invalid", "$2b$invalid"])
def test_invalid_password_hash_fails_safely(stored: str) -> None:
    assert not verify_password("password", stored)


def test_token_round_trip(settings: Settings, frozen_clock: None) -> None:
    subject = uuid4()
    token = create_access_token(subject, settings, now=NOW)
    assert decode_access_token(token, settings) == subject
    payload = jwt.decode(
        token,
        settings.require_jwt_secret(),
        algorithms=["HS256"],
        issuer=settings.jwt_issuer,
        audience=settings.jwt_audience,
    )
    assert all(claim in payload for claim in REQUIRED_CLAIMS)
    assert "role" not in payload
    assert payload["exp"] - payload["iat"] == 1800


@pytest.mark.parametrize("offset", [-31, 1])
def test_expired_and_not_yet_valid_tokens(
    settings: Settings,
    frozen_clock: None,
    offset: int,
) -> None:
    token = create_access_token(uuid4(), settings, now=NOW + timedelta(minutes=offset))
    with pytest.raises(InvalidAccessToken, match="Invalid authentication credentials"):
        decode_access_token(token, settings)


@pytest.mark.parametrize("claim", REQUIRED_CLAIMS)
def test_missing_claim_rejected(settings: Settings, frozen_clock: None, claim: str) -> None:
    token = create_access_token(uuid4(), settings, now=NOW)
    payload = jwt.decode(token, options={"verify_signature": False})
    payload.pop(claim)
    invalid = jwt.encode(payload, settings.require_jwt_secret(), algorithm="HS256")
    with pytest.raises(InvalidAccessToken):
        decode_access_token(invalid, settings)


@pytest.mark.parametrize(
    ("field", "value"),
    [("iss", "other"), ("aud", "other"), ("sub", "bad-uuid"), ("iat", "1767225600")],
)
def test_invalid_claim_rejected(settings: Settings, frozen_clock: None, field, value) -> None:
    payload = jwt.decode(
        create_access_token(uuid4(), settings, now=NOW), options={"verify_signature": False}
    )
    payload[field] = value
    token = jwt.encode(payload, settings.require_jwt_secret(), algorithm="HS256")
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token, settings)


@pytest.mark.parametrize("algorithm", ["HS384", "none"])
def test_wrong_algorithm_rejected(settings: Settings, frozen_clock: None, algorithm: str) -> None:
    payload = jwt.decode(
        create_access_token(uuid4(), settings, now=NOW), options={"verify_signature": False}
    )
    key = "" if algorithm == "none" else "wrong-algorithm-test-only-key-" * 3
    token = jwt.encode(payload, key, algorithm=algorithm)
    with pytest.raises(InvalidAccessToken):
        decode_access_token(token, settings)


def test_forged_signature_rejected(settings: Settings, frozen_clock: None) -> None:
    payload = jwt.decode(
        create_access_token(uuid4(), settings, now=NOW), options={"verify_signature": False}
    )
    token = jwt.encode(payload, "another-test-signing-key-with-32-bytes", algorithm="HS256")
    with pytest.raises(InvalidAccessToken) as error:
        decode_access_token(token, settings)
    assert token not in str(error.value)
    assert settings.require_jwt_secret() not in str(error.value)


@pytest.mark.parametrize("key", [None, "short", "x" * 40, "replace_me_with_a_long_but_known_key"])
def test_auth_startup_rejects_missing_or_weak_key(settings: Settings, key: str | None) -> None:
    config = settings.model_copy(update={"jwt_secret_key": SecretStr(key) if key else None})
    with pytest.raises(ValueError, match="JWT_SECRET_KEY"):
        with TestClient(create_app(config)):
            pass


def test_migration_configuration_does_not_require_jwt(settings: Settings) -> None:
    config = Settings(_env_file=None, database_url=settings.database_url, jwt_secret_key=None)
    assert config.sqlalchemy_url.database


@pytest.mark.parametrize("minutes", [0, 61])
def test_token_ttl_is_bounded(settings: Settings, minutes: int) -> None:
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None, database_url=settings.database_url, access_token_expire_minutes=minutes
        )
