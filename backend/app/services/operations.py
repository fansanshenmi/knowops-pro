"""Durable approval boundary. Lock tickets before operations, including on worker replay."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app import simulation
from app.agent.synthetic import SCENARIOS, AgentFailure, registered_context
from app.agent.tools import observe
from app.models import DiagnosticRun, Operation, Resource, User
from app.services import diagnostics, tickets


def scenario(ticket):
    try:
        return SCENARIOS[registered_context(ticket)[0]]
    except (AgentFailure, KeyError):
        raise HTTPException(404, "Simulation not available") from None


def resource(session, ticket):
    code = scenario(ticket)
    row = session.get(Resource, ticket.id)
    if row is None:
        return 1, simulation.initial(code)
    if row.state["scenario"] != code:
        raise HTTPException(409, "Scenario changed")
    return row.version, row.state


def save_resource(session, ticket, version, state):
    session.merge(Resource(ticket_id=ticket.id, version=version + 1, state=state))


def reset(session, user, ticket_id, expected_version):
    tickets.require_operator(user)
    ticket = tickets.get_ticket(session, user, ticket_id, lock=True)
    version, state = resource(session, ticket)
    if ticket.status != "IN_PROGRESS" or version != expected_version:
        raise HTTPException(409, "Resource or ticket changed")
    state = simulation.initial(state["scenario"])
    save_resource(session, ticket, version, state)
    tickets.advance_version(session, ticket)
    tickets.add_history(
        session,
        ticket,
        user,
        tickets.TicketAction.UPDATED,
        ticket.status,
        f"Simulation reset to version {version + 1}",
        ["simulation"],
    )
    session.commit()
    return {"version": version + 1, "state": state}


def expire(session, ticket_id=None):
    now = datetime.now(UTC)
    query = update(Operation).where(Operation.approval == "PENDING", Operation.expires_at <= now)
    if ticket_id is not None:
        query = query.where(Operation.ticket_id == ticket_id)
    session.execute(
        query.values(
            approval="EXPIRED", status="SKIPPED", error_code="APPROVAL_EXPIRED", completed_at=now
        )
    )


def current(session, ticket, run, version, state, settings):
    result = run.result or {}
    latest = session.scalar(
        select(DiagnosticRun.id)
        .where(DiagnosticRun.ticket_id == ticket.id)
        .order_by(DiagnosticRun.created_at.desc(), DiagnosticRun.id.desc())
        .limit(1)
    )
    return (
        ticket.status == "IN_PROGRESS"
        and ticket.version == run.ticket_version
        and run.id == latest
        and run.status == "APPROVED"
        and run.requested_by == ticket.created_by
        and result.get("decision_type") == "ACTIONABLE"
        and not state["healthy"]
        and result.get("observation") == observe(version, state)
        and diagnostics.valid_run_evidence(session, run, settings, lock=True)
    )


def request_operation(session, user, run_id, data, settings):
    tickets.require_operator(user)
    ticket, run = diagnostics.lock_run(session, run_id)
    tickets.get_ticket(session, user, ticket.id)
    existing = session.get(Operation, data.operation_id)
    if existing:
        if (
            existing.requested_by == user.id
            and existing.run_id == run_id
            and all(getattr(existing, key) == value for key, value in data.model_dump().items())
        ):
            return existing
        raise HTTPException(409, "Operation ID conflict")
    version, state = resource(session, ticket)
    if version != data.resource_version or not current(
        session, ticket, run, version, state, settings
    ):
        raise HTTPException(409, "A current, approved, actionable diagnosis is required")
    try:
        plan = simulation.plan(state, data.kind, data.params)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    expire(session, ticket.id)
    now = datetime.now(UTC)
    row = Operation(
        **data.model_dump(),
        **plan,
        ticket_id=ticket.id,
        run_id=run.id,
        requested_by=user.id,
        target=f"{ticket.service_name}/{ticket.id}/{state['scenario']}",
        before=state,
        evidence={
            "report": run.result,
            "sources": run.evidence_snapshot,
            "ticket_version": ticket.version,
        },
        created_at=now,
        expires_at=now + timedelta(hours=settings.operation_approval_hours),
    )
    session.add(row)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(409, "Operation already exists or is in progress") from None
    return row


def review(session, user, operation_id, data):
    row = session.get(Operation, operation_id, with_for_update=True)
    if row is None:
        raise HTTPException(404, "Operation not found")
    if user.role != "reviewer" or row.requested_by == user.id:
        raise HTTPException(403, "Independent reviewer required")
    if row.approval != "PENDING":
        raise HTTPException(409, "Decision already recorded")
    now = datetime.now(UTC)
    if row.expires_at <= now:
        expire(session, row.ticket_id)
        session.commit()
        raise HTTPException(409, "Approval expired")
    row.reviewed_by = user.id
    row.reviewed_at = now
    row.comment = data.comment
    if data.decision == "REJECT":
        row.approval = "REJECTED"
        finish(row, "SKIPPED", "REJECTED")
    else:
        row.approval = "APPROVED"
    session.commit()
    return row


def finish(row, status, error=None):
    row.status = status
    row.error_code = error
    row.completed_at = datetime.now(UTC)


def execute(sessions, operation_id, settings):
    # State, its new version and the execution receipt share one PostgreSQL commit.
    # On lost acknowledgement a fresh read sees either the receipt or no effect.
    with sessions.begin() as session:
        run_id = session.scalar(
            select(Operation.run_id).where(Operation.operation_id == operation_id)
        )
        if run_id is None:
            return
        ticket, run = diagnostics.lock_run(session, run_id)
        row = session.get(Operation, operation_id, with_for_update=True)
        if row.approval != "APPROVED" or row.status != "PENDING":
            return
        if row.expires_at <= datetime.now(UTC):
            finish(row, "SKIPPED", "APPROVAL_EXPIRED")
            return
        people = dict(
            session.execute(
                select(User.id, User.role)
                .where(User.id.in_([row.requested_by, row.reviewed_by]), User.is_active.is_(True))
                .order_by(User.id)
                .with_for_update(read=True)
            ).all()
        )
        if (
            people.get(row.requested_by) != "operator"
            or people.get(row.reviewed_by) != "reviewer"
            or row.requested_by != ticket.created_by
        ):
            finish(row, "SKIPPED", "AUTHORIZATION_CHANGED")
            return
        if ticket.version != run.ticket_version or ticket.status != "IN_PROGRESS":
            finish(row, "SKIPPED", "TICKET_STALE")
            return
        version, state = resource(session, ticket)
        if (
            row.resource_version != version
            or row.before != state
            or not current(session, ticket, run, version, state, settings)
        ):
            finish(row, "SKIPPED", "STALE_EVIDENCE")
            return
        try:
            plan = simulation.plan(state, row.kind, row.params)
            if plan != {"risk": row.risk, "expected": row.expected}:
                raise ValueError("POLICY_CHANGED")
        except ValueError:
            finish(row, "SKIPPED", "POLICY_CHANGED")
            return
        row.status = "RUNNING"
        try:
            row.after = simulation.apply(state, row.kind, row.params)
        except ValueError:
            finish(row, "FAILED", "SIMULATION_FAILED")
            return
        save_resource(session, ticket, version, row.after)
        finish(row, "SUCCESS")
