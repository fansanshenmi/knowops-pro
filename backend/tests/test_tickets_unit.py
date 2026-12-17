from itertools import product

import pytest
from pydantic import ValidationError

from app.core.tickets import TicketError, TicketStatus, require_forward_transition
from app.schemas.tickets import CreateTicket, EditTicket, VerifyTicket


@pytest.mark.parametrize(("source", "target"), list(product(TicketStatus, repeat=2)))
def test_only_reviewed_forward_transitions(source: TicketStatus, target: TicketStatus) -> None:
    if (source, target) in {
        (TicketStatus.PENDING, TicketStatus.IN_PROGRESS),
        (TicketStatus.RESOLVED, TicketStatus.CLOSED),
    }:
        require_forward_transition(source, target)
    else:
        with pytest.raises(TicketError):
            require_forward_transition(source, target)


@pytest.mark.parametrize("field", ["created_by", "status", "version", "resolved_by", "id"])
def test_server_managed_fields_cannot_be_assigned(field: str) -> None:
    with pytest.raises(ValidationError):
        CreateTicket.model_validate(
            dict(title="t", service_name="s", description="d", **{field: "x"})
        )


@pytest.mark.parametrize(
    "data",
    [
        {"title": " "},
        {"title": "x" * 201},
        {"service_name": "x" * 101},
        {"description": "x" * 10001},
        {"description": "\n\t"},
        {"logs": "x" * 20001},
        {"occurred_at": "2026-11-03T12:00:00"},
        {"severity": "urgent"},
    ],
)
def test_create_input_boundaries(data: dict) -> None:
    values = dict(title="t", service_name="s", description="d") | data
    with pytest.raises(ValidationError):
        CreateTicket.model_validate(values)


@pytest.mark.parametrize(
    "data",
    [
        {"expected_version": 1},
        {"expected_version": 0, "title": "t"},
        {"expected_version": True, "title": "t"},
        {"expected_version": "1", "title": "t"},
        {"expected_version": 1, "description": None},
        {"expected_version": 1, "severity": None},
    ],
)
def test_edit_requires_strict_version_and_valid_changes(data: dict) -> None:
    with pytest.raises(ValidationError):
        EditTicket.model_validate(data)


def test_whitespace_defaults_and_optional_clear() -> None:
    created = CreateTicket(title=" t ", service_name=" s ", description=" d ")
    assert (created.title, created.service_name, created.description, created.severity) == (
        "t",
        "s",
        "d",
        "MEDIUM",
    )
    edit = EditTicket(expected_version=1, logs=None, occurred_at=None)
    assert edit.model_fields_set == {"expected_version", "logs", "occurred_at"}


@pytest.mark.parametrize("result", ["true", 1, None])
def test_verification_requires_actual_boolean(result: object) -> None:
    with pytest.raises(ValidationError):
        VerifyTicket(expected_version=1, is_successful=result, summary="checked")
