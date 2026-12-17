from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from app.core.tickets import TicketAction, TicketSeverity, TicketStatus
from app.schemas.auth import RequestModel

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Service = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10000)
]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Version = Annotated[int, Field(strict=True, ge=1)]


class CreateTicket(RequestModel):
    title: Title
    service_name: Service
    description: Description
    severity: TicketSeverity = TicketSeverity.MEDIUM
    logs: str | None = Field(default=None, max_length=20000)
    occurred_at: AwareDatetime | None = None


class EditTicket(RequestModel):
    expected_version: Version
    title: Title | None = None
    service_name: Service | None = None
    description: Description | None = None
    severity: TicketSeverity | None = None
    logs: str | None = Field(default=None, max_length=20000)
    occurred_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def require_changes(self) -> "EditTicket":
        fields = self.model_fields_set - {"expected_version"}
        if not fields:
            raise ValueError("At least one editable field is required")
        if any(getattr(self, key) is None for key in fields - {"logs", "occurred_at"}):
            raise ValueError("Only logs and occurred_at may be cleared")
        return self


class ChangeTicketStatus(RequestModel):
    expected_version: Version
    status: TicketStatus
    note: Note


class VerifyTicket(RequestModel):
    expected_version: Version
    is_successful: StrictBool
    summary: Note
    details: str | None = Field(default=None, max_length=10000)


class TicketSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    service_name: str
    severity: TicketSeverity
    status: TicketStatus
    version: int
    created_by: UUID
    created_at: datetime
    updated_at: datetime


class TicketResponse(TicketSummary):
    description: str
    logs: str | None
    occurred_at: datetime | None
    resolved_by: UUID | None
    resolved_at: datetime | None
    closed_at: datetime | None


class VerificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ticket_id: UUID
    recorded_by: UUID
    ticket_version: int
    is_successful: bool
    summary: str
    details: str | None
    created_at: datetime


class HistoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ticket_id: UUID
    actor_id: UUID
    ticket_version: int
    action: TicketAction
    from_status: TicketStatus | None
    to_status: TicketStatus
    note: str
    changed_fields: list[str]
    created_at: datetime


class TicketPage(BaseModel):
    items: list[TicketSummary]
    total: int
    limit: int
    offset: int


class VerificationPage(BaseModel):
    items: list[VerificationResponse]
    total: int
    limit: int
    offset: int


class HistoryPage(BaseModel):
    items: list[HistoryResponse]
    total: int
    limit: int
    offset: int
