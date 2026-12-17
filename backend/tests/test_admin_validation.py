import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas.admin import CreateUserRequest, SetActiveRequest


@pytest.mark.parametrize(
    "payload", [{"is_active": "false"}, {"is_active": 0}, {"is_active": False, "role": "admin"}]
)
def test_status_update_requires_boolean_only(payload: dict) -> None:
    with pytest.raises(ValidationError):
        SetActiveRequest(**payload)


def test_username_normalization_and_input_secrecy() -> None:
    data = CreateUserRequest(
        username=" New_User ", password="test-only-strong-password", role="operator"
    )
    assert data.username == "new_user"
    assert "test-only-strong-password" not in repr(data)


@pytest.mark.parametrize("mode", ["production", "missing-passwords"])
def test_seed_cli_refuses_unsafe_or_incomplete_configuration(mode: str) -> None:
    root = Path(__file__).resolve().parents[2]
    environment = {key: value for key, value in os.environ.items() if not key.startswith("DEMO_")}
    result = subprocess.run(
        [
            sys.executable,
            "scripts/seed_demo_users.py",
            "--environment",
            "production" if mode == "production" else "test",
            "--database",
            "knowops_test",
        ],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == (2 if mode == "production" else 1)
