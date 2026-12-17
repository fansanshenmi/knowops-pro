"""Ticket writes serialize on the ticket row and commit their evidence atomically."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Select, func, select, update
from sqlalchemy.orm import Session

from app.agent.synthetic import FIELDS, SCENARIOS, AgentFailure, registered_context
from app.core.diagnostics import ACTIVE_STATUSES
from app.core.permissions import Role
from app.core.tickets import (
    TicketAction,
    TicketError,
    TicketForbidden,
    TicketNotFound,
    TicketSeverity,
    TicketStatus,
    require_forward_transition,
)
from app.models import (
    DiagnosticRun,
    DiagnosticTurn,
    Operation,
    Resource,
    Ticket,
    TicketHistory,
    TicketVerification,
    User,
)
from app.schemas.tickets import ChangeTicketStatus, CreateTicket, EditTicket, VerifyTicket


def require_operator(user: User) -> None:
    if user.role != Role.OPERATOR:
        raise TicketForbidden()


def visible_tickets(user: User) -> Select[tuple[Ticket]]:
    if user.role == Role.ADMIN:
        return select(Ticket)
    require_operator(user)
    return select(Ticket).where(Ticket.created_by == user.id)


def get_ticket(session: Session, user: User, ticket_id: UUID, *, lock: bool = False) -> Ticket:
    statement = visible_tickets(user).where(Ticket.id == ticket_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    ticket = session.scalar(statement)
    if ticket is None:
        raise TicketNotFound()
    return ticket


def list_tickets(
    session: Session,
    user: User,
    limit: int,
    offset: int,
    status: TicketStatus | None,
    severity: TicketSeverity | None,
    service_name: str | None,
    q: str | None,
) -> tuple[list[Ticket], int]:
    statement = visible_tickets(user)
    if status is not None:
        statement = statement.where(Ticket.status == status)
    if severity is not None:
        statement = statement.where(Ticket.severity == severity)
    if service_name is not None:
        statement = statement.where(Ticket.service_name == service_name)
    if q is not None:
        statement = statement.where(Ticket.title.icontains(q, autoescape=True))
    total = session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = session.scalars(
        statement.order_by(Ticket.created_at.desc(), Ticket.id.desc()).limit(limit).offset(offset)
    ).all()
    return list(rows), total or 0


def add_history(
    session: Session,
    ticket: Ticket,
    user: User,
    action: TicketAction,
    previous: str | None,
    note: str,
    changed_fields: list[str] | None = None,
) -> None:
    session.add(
        TicketHistory(
            ticket_id=ticket.id,
            actor_id=user.id,
            ticket_version=ticket.version,
            action=action,
            from_status=previous,
            to_status=ticket.status,
            note=note,
            changed_fields=changed_fields or [],
        )
    )


def create_ticket(session: Session, user: User, data: CreateTicket) -> Ticket:
    require_operator(user)
    try:
        ticket = Ticket(
            **data.model_dump(), created_by=user.id, status=TicketStatus.PENDING, version=1
        )
        session.add(ticket)
        session.flush()
        add_history(session, ticket, user, TicketAction.CREATED, None, "Ticket created")
        session.commit()
        return ticket
    except Exception:
        session.rollback()
        raise


def writable_ticket(session: Session, user: User, ticket_id: UUID, version: int) -> Ticket:
    require_operator(user)
    ticket = get_ticket(session, user, ticket_id, lock=True)
    if ticket.version != version:
        raise TicketError("Ticket changed; reload and retry with the current version")
    return ticket


def advance_version(session: Session, ticket: Ticket) -> None:
    """Called under the ticket lock, in the same transaction as its history write."""
    ticket.version += 1
    session.execute(
        update(Operation)
        .where(Operation.ticket_id == ticket.id, Operation.approval == "PENDING")
        .values(
            approval="CANCELED",
            status="SKIPPED",
            error_code="TICKET_STALE",
            completed_at=func.now(),
        )
    )
    invalidated = session.scalars(
        update(DiagnosticRun)
        .where(DiagnosticRun.ticket_id == ticket.id, DiagnosticRun.status.in_(ACTIVE_STATUSES))
        .values(
            status="STALE",
            run_version=DiagnosticRun.run_version + 1,
            completed_at=func.now(),
            error_code="TICKET_STALE",
            lease_token=None,
            lease_until=None,
        )
        .returning(DiagnosticRun.id)
    ).all()
    if invalidated:
        session.execute(
            update(DiagnosticTurn)
            .where(DiagnosticTurn.run_id.in_(invalidated), DiagnosticTurn.completed_at.is_(None))
            .values(completed_at=func.now(), error_code="TICKET_STALE")
        )


def has_open_operation(session: Session, ticket_id: UUID) -> bool:
    return (
        session.scalar(
            select(Operation.operation_id).where(
                Operation.ticket_id == ticket_id,
                Operation.status.in_(("PENDING", "RUNNING", "UNKNOWN")),
                (Operation.approval != "PENDING") | (Operation.expires_at > func.now()),
            )
        )
        is not None
    )


def edit_ticket(session: Session, user: User, ticket_id: UUID, data: EditTicket) -> Ticket:
    try:
        ticket = writable_ticket(session, user, ticket_id, data.expected_version)
        if ticket.status not in {TicketStatus.PENDING, TicketStatus.IN_PROGRESS}:
            raise TicketError("Only pending or in-progress tickets may be edited")
        values = data.model_dump(exclude_unset=True, exclude={"expected_version"})
        changed = sorted(key for key, value in values.items() if getattr(ticket, key) != value)
        if not changed:
            raise TicketError("No fields changed")
        if set(changed).intersection(FIELDS) and session.get(Resource, ticket.id):
            raise TicketError("Cannot replace the scenario of an existing simulation")
        for key in changed:
            setattr(ticket, key, values[key])
        advance_version(session, ticket)
        add_history(
            session, ticket, user, TicketAction.UPDATED, ticket.status, "Ticket updated", changed
        )
        session.commit()
        return ticket
    except Exception:
        session.rollback()
        raise


def change_status(
    session: Session,
    user: User,
    ticket_id: UUID,
    data: ChangeTicketStatus,
) -> Ticket:
    try:
        ticket = writable_ticket(session, user, ticket_id, data.expected_version)
        previous = ticket.status
        require_forward_transition(previous, data.status)
        if data.status == TicketStatus.CLOSED:
            evidence = session.scalar(
                select(TicketVerification.id).where(
                    TicketVerification.ticket_id == ticket.id,
                    TicketVerification.ticket_version == ticket.version,
                    TicketVerification.is_successful.is_(True),
                    TicketVerification.recorded_by == ticket.resolved_by,
                )
            )
            if evidence is None:
                raise TicketError("Closing requires the successful resolution verification")
            ticket.closed_at = datetime.now(UTC)
        ticket.status = data.status
        advance_version(session, ticket)
        action = TicketAction.CLOSED if data.status == TicketStatus.CLOSED else TicketAction.STARTED
        add_history(session, ticket, user, action, previous, data.note)
        session.commit()
        return ticket
    except Exception:
        session.rollback()
        raise


def verify_ticket(session: Session, user: User, ticket_id: UUID, data: VerifyTicket) -> Ticket:
    try:
        ticket = writable_ticket(session, user, ticket_id, data.expected_version)
        if ticket.status != TicketStatus.IN_PROGRESS:
            raise TicketError("Only an in-progress ticket may be verified")
        if data.is_successful:
            resource = session.get(Resource, ticket.id)
            pending = has_open_operation(session, ticket.id)
            try:
                scenario = SCENARIOS.get(registered_context(ticket)[0])
            except AgentFailure:
                scenario = None
            if (
                pending
                or (scenario and not resource)
                or (
                    resource
                    and (not resource.state["healthy"] or resource.state["scenario"] != scenario)
                )
            ):
                raise TicketError("Simulation still unhealthy or awaiting execution")
        advance_version(session, ticket)
        if data.is_successful:
            ticket.status = TicketStatus.RESOLVED
            ticket.resolved_by = user.id
            ticket.resolved_at = datetime.now(UTC)
        session.add(
            TicketVerification(
                ticket_id=ticket.id,
                recorded_by=user.id,
                ticket_version=ticket.version,
                is_successful=data.is_successful,
                summary=data.summary,
                details=data.details,
            )
        )
        add_history(
            session,
            ticket,
            user,
            TicketAction.RESOLVED if data.is_successful else TicketAction.VERIFIED,
            TicketStatus.IN_PROGRESS,
            data.summary,
        )
        session.commit()
        return ticket
    except Exception:
        session.rollback()
        raise


def list_evidence[Evidence: (TicketHistory, TicketVerification)](
    session: Session,
    user: User,
    ticket_id: UUID,
    model: type[Evidence],
    limit: int,
    offset: int,
) -> tuple[list[Evidence], int]:
    get_ticket(session, user, ticket_id)
    statement = select(model).where(model.ticket_id == ticket_id)
    total = session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = session.scalars(
        statement.order_by(model.ticket_version, model.id).limit(limit).offset(offset)
    )
    return list(rows), total or 0
