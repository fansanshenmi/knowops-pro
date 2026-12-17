"""Ticket lifecycle values and domain failures; no implicit role inheritance."""

from enum import StrEnum


class TicketStatus(StrEnum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class TicketSeverity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class TicketAction(StrEnum):
    CREATED = "CREATED"
    UPDATED = "UPDATED"
    STARTED = "STARTED"
    VERIFIED = "VERIFIED"
    RESOLVED = "RESOLVED"
    CLOSED = "CLOSED"


class TicketError(ValueError):
    status_code = 409


class TicketNotFound(TicketError):
    status_code = 404

    def __init__(self) -> None:
        super().__init__("Ticket not found")


class TicketForbidden(TicketError):
    status_code = 403

    def __init__(self) -> None:
        super().__init__("Insufficient permissions")


def require_forward_transition(current: str, target: TicketStatus) -> None:
    allowed = {
        TicketStatus.PENDING: TicketStatus.IN_PROGRESS,
        TicketStatus.RESOLVED: TicketStatus.CLOSED,
    }
    if allowed.get(current) != target:
        raise TicketError("Invalid state transition; resolving requires a successful verification")
