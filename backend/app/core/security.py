"""Argon2id passwords and strictly validated, short-lived HS256 access tokens."""

from datetime import UTC, datetime, timedelta
from functools import lru_cache
from uuid import UUID

import jwt
from argon2.exceptions import VerificationError
from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError

from app.core.config import Settings

ALGORITHM = "HS256"
REQUIRED_CLAIMS = ["sub", "iss", "aud", "iat", "nbf", "exp"]
_password_hash = PasswordHash.recommended()


class InvalidAccessToken(ValueError):
    """Public authentication failure without token or driver details."""


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _password_hash.verify(password, password_hash)
    except (UnknownHashError, VerificationError, ValueError, TypeError):
        return False


@lru_cache(maxsize=1)
def dummy_password_hash() -> str:
    # Missing users still pay an Argon2 verification cost; this is not an account password.
    return hash_password("not-an-account-password-for-timing-equalization")


def create_access_token(subject: UUID, settings: Settings, *, now: datetime | None = None) -> str:
    issued_at = datetime.now(UTC) if now is None else now
    if issued_at.tzinfo is None:
        raise ValueError("Token time must be timezone-aware")
    issued_at = issued_at.astimezone(UTC)
    return jwt.encode(
        {
            "sub": str(subject),
            "iss": settings.jwt_issuer,
            "aud": settings.jwt_audience,
            "iat": int(issued_at.timestamp()),
            "nbf": int(issued_at.timestamp()),
            "exp": int(
                (issued_at + timedelta(minutes=settings.access_token_expire_minutes)).timestamp()
            ),
        },
        settings.require_jwt_secret(),
        algorithm=ALGORITHM,
    )


def decode_access_token(token: str, settings: Settings) -> UUID:
    key = settings.require_jwt_secret()
    try:
        payload = jwt.decode(
            token,
            key,
            algorithms=[ALGORITHM],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": REQUIRED_CLAIMS, "strict_aud": True},
        )
        if not all(type(payload[name]) is int for name in ("iat", "nbf", "exp")):
            raise InvalidAccessToken("Invalid authentication credentials")
        if payload["exp"] <= payload["iat"] or payload["nbf"] > payload["exp"]:
            raise InvalidAccessToken("Invalid authentication credentials")
        return UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise InvalidAccessToken("Invalid authentication credentials") from None
