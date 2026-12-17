from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import CurrentUser, DatabaseSession
from app.core.tickets import TicketSeverity, TicketStatus
from app.models import Ticket, TicketHistory, TicketVerification
from app.schemas.tickets import (
    ChangeTicketStatus,
    CreateTicket,
    EditTicket,
    HistoryPage,
    HistoryResponse,
    TicketPage,
    TicketResponse,
    TicketSummary,
    VerificationPage,
    VerificationResponse,
    VerifyTicket,
)
from app.services import tickets


def no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/v1/tickets", tags=["tickets"], dependencies=[Depends(no_store)])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=10000)]


@router.post("", response_model=TicketResponse, status_code=201)
def create(data: CreateTicket, session: DatabaseSession, user: CurrentUser) -> Ticket:
    return tickets.create_ticket(session, user, data)


@router.get("", response_model=TicketPage)
def listing(
    session: DatabaseSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
    status: TicketStatus | None = None,
    severity: TicketSeverity | None = None,
    service_name: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    q: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
) -> TicketPage:
    rows, total = tickets.list_tickets(
        session, user, limit, offset, status, severity, service_name, q
    )
    return TicketPage(
        items=[TicketSummary.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{ticket_id}", response_model=TicketResponse)
def detail(ticket_id: UUID, session: DatabaseSession, user: CurrentUser) -> Ticket:
    return tickets.get_ticket(session, user, ticket_id)


@router.patch("/{ticket_id}", response_model=TicketResponse)
def edit(ticket_id: UUID, data: EditTicket, session: DatabaseSession, user: CurrentUser) -> Ticket:
    return tickets.edit_ticket(session, user, ticket_id, data)


@router.patch("/{ticket_id}/status", response_model=TicketResponse)
def status_change(
    ticket_id: UUID,
    data: ChangeTicketStatus,
    session: DatabaseSession,
    user: CurrentUser,
) -> Ticket:
    return tickets.change_status(session, user, ticket_id, data)


@router.post("/{ticket_id}/verifications", response_model=TicketResponse, status_code=201)
def verify(
    ticket_id: UUID, data: VerifyTicket, session: DatabaseSession, user: CurrentUser
) -> Ticket:
    return tickets.verify_ticket(session, user, ticket_id, data)


@router.get("/{ticket_id}/verifications", response_model=VerificationPage)
def verifications(
    ticket_id: UUID,
    session: DatabaseSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> VerificationPage:
    rows, total = tickets.list_evidence(session, user, ticket_id, TicketVerification, limit, offset)
    return VerificationPage(
        items=[VerificationResponse.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{ticket_id}/history", response_model=HistoryPage)
def history(
    ticket_id: UUID,
    session: DatabaseSession,
    user: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> HistoryPage:
    rows, total = tickets.list_evidence(session, user, ticket_id, TicketHistory, limit, offset)
    return HistoryPage(
        items=[HistoryResponse.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )
