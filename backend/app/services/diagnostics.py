"""Permissions and atomic human decision persistence, independent from checkpoints."""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from app.agent.synthetic import (
    AgentFailure,
    approved_followups,
    followup_options,
    registered_context,
)
from app.agent.tools import active_user, valid_evidence
from app.core.diagnostics import ACTIVE_INDEX, ACTIVE_STATUSES, MAX_ROUNDS, require_transition
from app.models import DiagnosticReview, DiagnosticRun, DiagnosticTurn, Ticket
from app.schemas.diagnostic import ReviewResponse, RunResponse, TurnResponse
from app.services import tickets


def transition(run, target):
    require_transition(run.status, target)
    run.status = target
    run.run_version += 1
    if target in {"STALE", "APPROVED", "REJECTED", "FAILED", "INSUFFICIENT_EVIDENCE"}:
        run.completed_at = datetime.now(UTC)
        run.lease_token = run.lease_until = None


def mark_stale(session, run, code):
    transition(run, "STALE")
    run.error_code = code
    session.execute(
        update(DiagnosticTurn)
        .where(DiagnosticTurn.run_id == run.id, DiagnosticTurn.completed_at.is_(None))
        .values(completed_at=run.completed_at, error_code=code)
    )


def lock_run(session, run_id):
    initial = session.get(DiagnosticRun, run_id)
    if initial is None:
        raise HTTPException(404, "Diagnostic run not found")
    ticket = session.scalar(
        select(Ticket)
        .where(Ticket.id == initial.ticket_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    run = session.scalar(
        select(DiagnosticRun)
        .where(DiagnosticRun.id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return ticket, run


def authorized_run(session, user, run_id, *, write=False):
    user = active_user(session, user.id, write=write)
    run = session.get(DiagnosticRun, run_id, populate_existing=True)
    if run is None:
        raise HTTPException(404, "Diagnostic run not found")
    ticket = tickets.get_ticket(session, user, run.ticket_id)
    return user, ticket, run


def valid_run_evidence(session, run, settings, *, lock=False):
    snapshots = session.scalars(
        select(DiagnosticTurn.evidence_snapshot).where(
            DiagnosticTurn.run_id == run.id, DiagnosticTurn.completed_at.is_not(None)
        )
    )
    evidence = [*run.evidence_snapshot]
    for snapshot in snapshots:
        evidence.extend(item for item in snapshot if item not in evidence)
    return valid_evidence(session, evidence, settings, lock=lock)


def response(session, run, ticket, settings=None):
    data = RunResponse.model_validate(run)
    data.is_current = (
        ticket.status != "CLOSED"
        and ticket.version == run.ticket_version
        and run.status != "STALE"
        and (
            settings is None
            or not run.evidence_snapshot
            or valid_run_evidence(session, run, settings)
        )
    )
    review = session.scalar(select(DiagnosticReview).where(DiagnosticReview.run_id == run.id))
    if review:
        data.review = ReviewResponse.model_validate(review)
    return data


def create(session, user, ticket_id, data, settings=None):
    user = active_user(session, user.id, write=True)
    ticket = tickets.get_ticket(session, user, ticket_id, lock=True)
    if ticket.status == "CLOSED":
        raise HTTPException(409, "Closed tickets cannot start a diagnosis")
    if ticket.version != data.expected_ticket_version:
        raise HTTPException(409, "Ticket version conflict")
    if tickets.has_open_operation(session, ticket.id):
        raise HTTPException(409, "Ticket has an unresolved operation")
    try:
        registered_context(ticket)
    except AgentFailure:
        raise HTTPException(422, "Ticket is not in the approved synthetic registry") from None
    current = session.scalar(
        select(DiagnosticRun)
        .where(DiagnosticRun.ticket_id == ticket.id, DiagnosticRun.status.in_(ACTIVE_STATUSES))
        .with_for_update()
    )
    if current is not None:
        if current.ticket_version == ticket.version and (
            settings is None
            or not current.evidence_snapshot
            or valid_run_evidence(session, current, settings, lock=True)
        ):
            raise HTTPException(409, "Ticket already has an active diagnosis")
        code = "TICKET_STALE" if current.ticket_version != ticket.version else "KNOWLEDGE_STALE"
        mark_stale(session, current, code)
        session.flush()
    run = DiagnosticRun(
        id=uuid4(),
        ticket_id=ticket.id,
        ticket_version=ticket.version,
        requested_by=user.id,
        status="PENDING",
        run_version=1,
    )
    session.add(run)
    try:
        session.flush()
        session.add(DiagnosticTurn(run_id=run.id, round_number=1, ticket_version=ticket.version))
        session.commit()
    except IntegrityError as error:
        session.rollback()
        if getattr(getattr(error.orig, "diag", None), "constraint_name", None) == ACTIVE_INDEX:
            raise HTTPException(409, "Ticket already has an active diagnosis") from None
        raise
    return response(session, run, ticket)


def detail(session, user, run_id, settings=None):
    _, ticket, run = authorized_run(session, user, run_id)
    return response(session, run, ticket, settings)


def listing(session, user, ticket_id, limit, offset, settings=None):
    user = active_user(session, user.id)
    ticket = tickets.get_ticket(session, user, ticket_id)
    query = select(DiagnosticRun).where(DiagnosticRun.ticket_id == ticket_id)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(
        query.order_by(DiagnosticRun.created_at.desc(), DiagnosticRun.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return {
        "items": [response(session, run, ticket, settings) for run in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def review(session, user, run_id, data, settings):
    user, _, _ = authorized_run(session, user, run_id, write=True)
    ticket, run = lock_run(session, run_id)
    # Repeat authorization after lock acquisition; never trust client ownership claims.
    tickets.get_ticket(session, user, ticket.id)
    existing = session.scalar(select(DiagnosticReview).where(DiagnosticReview.run_id == run.id))
    if existing is not None:
        if (
            existing.reviewer_id == user.id
            and existing.decision == data.decision
            and existing.note == data.note
            and existing.expected_run_version == data.expected_run_version
            and existing.ticket_version_at_review == data.expected_ticket_version
        ):
            return response(session, run, ticket)
        raise HTTPException(409, "A final review decision is already recorded")
    if run.status != "WAITING_REVIEW" or run.run_version != data.expected_run_version:
        raise HTTPException(409, "Diagnostic state or version conflict")
    if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
        mark_stale(session, run, "TICKET_STALE")
        session.commit()
        raise HTTPException(409, "Ticket changed; start a new diagnosis")
    if data.expected_ticket_version != ticket.version:
        raise HTTPException(409, "Ticket version conflict")
    if not valid_run_evidence(session, run, settings, lock=True):
        mark_stale(session, run, "KNOWLEDGE_STALE")
        session.commit()
        raise HTTPException(409, "Knowledge changed; start a new diagnosis")
    session.add(
        DiagnosticReview(
            run_id=run.id,
            reviewer_id=user.id,
            decision=data.decision,
            note=data.note,
            expected_run_version=data.expected_run_version,
            ticket_version_at_review=ticket.version,
        )
    )
    transition(run, "RESUME_PENDING")
    run.attempt_count = 0
    run.error_code = None
    session.commit()
    return response(session, run, ticket)


def retry_resume(session, user, run_id, data, settings):
    """Explicit bounded retry after exhaustion, without changing the saved human decision."""
    user, _, _ = authorized_run(session, user, run_id, write=True)
    ticket, run = lock_run(session, run_id)
    tickets.get_ticket(session, user, ticket.id)
    expected_errors = {
        "RESUME_PENDING": "RESUME_ATTEMPTS_EXHAUSTED",
        "FOLLOWUP_PENDING": "FOLLOWUP_ATTEMPTS_EXHAUSTED",
    }
    if (
        run.status not in expected_errors
        or run.error_code != expected_errors[run.status]
        or run.run_version != data.expected_run_version
    ):
        raise HTTPException(409, "Resume retry is not available for this version")
    if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
        mark_stale(session, run, "TICKET_STALE")
        session.commit()
        raise HTTPException(409, "Ticket changed; start a new diagnosis")
    if data.expected_ticket_version != ticket.version:
        raise HTTPException(409, "Ticket version conflict")
    if not valid_run_evidence(session, run, settings, lock=True):
        mark_stale(session, run, "KNOWLEDGE_STALE")
        session.commit()
        raise HTTPException(409, "Knowledge changed; start a new diagnosis")
    if run.status == "RESUME_PENDING":
        decision = session.scalar(select(DiagnosticReview).where(DiagnosticReview.run_id == run.id))
        if decision is None:
            raise HTTPException(409, "Saved review is missing")
        active_user(session, decision.reviewer_id, write=True)
    elif latest_turn(session, run.id).followup_request_id is None:
        raise HTTPException(409, "Saved followup is missing")
    run.attempt_count = 0
    run.error_code = None
    run.lease_token = run.lease_until = None
    run.run_version += 1
    session.commit()
    return response(session, run, ticket)


def turn_history(session, user, run_id, limit, offset):
    authorized_run(session, user, run_id)
    query = select(DiagnosticTurn).where(DiagnosticTurn.run_id == run_id)
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(query.order_by(DiagnosticTurn.round_number).limit(limit).offset(offset))
    return {
        "items": [TurnResponse.model_validate(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def latest_turn(session, run_id):
    return session.scalar(
        select(DiagnosticTurn)
        .where(DiagnosticTurn.run_id == run_id)
        .order_by(DiagnosticTurn.round_number.desc())
        .limit(1)
    )


def available_followups(session, user, run_id, settings):
    _, ticket, run = authorized_run(session, user, run_id, write=True)
    if run.status != "WAITING_REVIEW" or not response(session, run, ticket, settings).is_current:
        return []
    turn = latest_turn(session, run_id)
    if turn is None or turn.completed_at is None or turn.round_number >= MAX_ROUNDS:
        return []
    try:
        case, _ = registered_context(ticket)
    except AgentFailure:
        return []
    return followup_options(case)


def followup(session, user, run_id, data, settings):
    authorized_run(session, user, run_id, write=True)
    ticket, run = lock_run(session, run_id)
    existing = session.scalar(
        select(DiagnosticTurn).where(
            DiagnosticTurn.run_id == run_id,
            DiagnosticTurn.followup_request_id == data.followup_request_id,
        )
    )
    if existing is not None:
        if (
            existing.approved_followup_key == data.followup_key
            and existing.expected_run_version == data.expected_run_version
            and existing.ticket_version == data.expected_ticket_version
        ):
            return TurnResponse.model_validate(existing)
        raise HTTPException(409, "Followup request identifier already used")
    if run.status != "WAITING_REVIEW" or run.run_version != data.expected_run_version:
        raise HTTPException(409, "Diagnostic state or version conflict")
    if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
        mark_stale(session, run, "TICKET_STALE")
        session.commit()
        raise HTTPException(409, "Ticket changed; start a new diagnosis")
    if ticket.version != data.expected_ticket_version:
        raise HTTPException(409, "Ticket version conflict")
    previous = latest_turn(session, run_id)
    if previous.round_number >= MAX_ROUNDS:
        raise HTTPException(409, "Maximum diagnostic rounds reached")
    if not valid_run_evidence(session, run, settings, lock=True):
        mark_stale(session, run, "KNOWLEDGE_STALE")
        session.commit()
        raise HTTPException(409, "Knowledge changed; start a new diagnosis")
    try:
        case, _ = registered_context(ticket)
        approved_followups(case, [data.followup_key])
    except AgentFailure:
        raise HTTPException(422, "Followup is not approved for this synthetic ticket") from None
    turn = DiagnosticTurn(
        run_id=run.id,
        round_number=previous.round_number + 1,
        followup_request_id=data.followup_request_id,
        approved_followup_key=data.followup_key,
        expected_run_version=data.expected_run_version,
        ticket_version=ticket.version,
    )
    session.add(turn)
    transition(run, "FOLLOWUP_PENDING")
    run.attempt_count = 0
    run.error_code = None
    session.commit()
    return TurnResponse.model_validate(turn)
