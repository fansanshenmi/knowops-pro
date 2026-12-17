from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, StrictInt, StrictStr
from sqlalchemy import func, select

from app.agent.synthetic import CASES, FIELDS, SCENARIOS
from app.api.deps import AppSettings, CurrentUser, DatabaseSession, require_roles
from app.api.diagnostics import no_store
from app.core.permissions import Role
from app.models import Operation
from app.schemas.diagnostic import BoundedText, StrictModel
from app.services import operations, tickets

router = APIRouter(prefix="/api/v1", tags=["operations"], dependencies=[Depends(no_store)])


class RequestOperation(StrictModel):
    operation_id: UUID
    kind: Literal["RESTART", "SET_CONFIG", "CLEAR_CACHE"]
    params: dict[str, StrictStr | StrictInt] = Field(max_length=1)
    reason: BoundedText
    resource_version: StrictInt = Field(ge=1)


class Review(StrictModel):
    decision: Literal["APPROVE", "REJECT"]
    comment: BoundedText


class Reset(StrictModel):
    expected_version: StrictInt = Field(ge=1)


@router.get("/scenarios")
def scenarios(user: CurrentUser):
    tickets.require_operator(user)
    return [
        {"scenario": code, **{key: CASES[name][key] for key in FIELDS}}
        for name, code in SCENARIOS.items()
    ]


@router.get("/tickets/{ticket_id}/simulation")
def simulation(ticket_id: UUID, session: DatabaseSession, user: CurrentUser):
    ticket = tickets.get_ticket(session, user, ticket_id)
    version, state = operations.resource(session, ticket)
    return {"version": version, "state": state}


@router.post("/tickets/{ticket_id}/simulation/reset")
def reset(ticket_id: UUID, data: Reset, session: DatabaseSession, user: CurrentUser):
    return operations.reset(session, user, ticket_id, data.expected_version)


@router.post("/diagnostics/{run_id}/operations")
def request_operation(
    run_id: UUID,
    data: RequestOperation,
    session: DatabaseSession,
    user: CurrentUser,
    settings: AppSettings,
):
    return operations.request_operation(session, user, run_id, data, settings)


def visible(user):
    query = select(Operation)
    if user.role == Role.OPERATOR:
        return query.where(Operation.requested_by == user.id)
    if user.role not in (Role.ADMIN, Role.REVIEWER):
        raise HTTPException(403, "Insufficient permissions")
    return query


@router.get("/operations")
def listing(
    session: DatabaseSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    ticket_id: UUID | None = None,
    pending: bool = False,
):
    operations.expire(session, ticket_id)
    session.commit()
    query = visible(user)
    if ticket_id:
        query = query.where(Operation.ticket_id == ticket_id)
    if pending:
        query = query.where(Operation.approval == "PENDING")
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(
        query.order_by(Operation.created_at.desc(), Operation.operation_id)
        .limit(limit)
        .offset(offset)
    ).all()
    return {"items": rows, "total": total}


@router.get("/operations/{operation_id}")
def detail(operation_id: UUID, session: DatabaseSession, user: CurrentUser):
    row = session.scalar(visible(user).where(Operation.operation_id == operation_id))
    if row is None:
        raise HTTPException(404, "Operation not found")
    if row.approval == "PENDING":
        operations.expire(session, row.ticket_id)
        session.commit()
        session.refresh(row)
    return row


@router.post(
    "/operations/{operation_id}/review", dependencies=[Depends(require_roles(Role.REVIEWER))]
)
def review(operation_id: UUID, data: Review, session: DatabaseSession, user: CurrentUser):
    return operations.review(session, user, operation_id, data)
