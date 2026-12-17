"""Durable diagnostic intent, fenced leases and checkpoint/business reconciliation."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from langgraph.types import Command
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError

from app.agent.checkpoint import checkpoint_connection, saver
from app.agent.graph import build_graph
from app.agent.llm import LLM, PROMPT_VERSION
from app.agent.synthetic import AgentFailure
from app.agent.tools import Tools, active_user, valid_evidence
from app.core.config import Settings
from app.db.session import create_db_engine, create_session_factory
from app.knowledge.embedding import EmbeddingFailure
from app.models import DiagnosticReview, DiagnosticRun
from app.services.diagnostics import latest_turn, lock_run, mark_stale, transition
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)
EXECUTABLE = {"PENDING", "RUNNING", "RESUME_PENDING", "FOLLOWUP_PENDING"}
EXHAUSTED = {
    "RESUME_PENDING": "RESUME_ATTEMPTS_EXHAUSTED",
    "FOLLOWUP_PENDING": "FOLLOWUP_ATTEMPTS_EXHAUSTED",
}


def owns(run, token):
    return (
        run.status in EXECUTABLE
        and run.lease_token == token
        and run.lease_until is not None
        and run.lease_until > datetime.now(UTC)
    )


def claim(sessions, run_id, config, *, checkpoint_unavailable=False):
    with sessions.begin() as session:
        ticket, run = lock_run(session, run_id)
        if run.status not in EXECUTABLE:
            return None
        if run.error_code in EXHAUSTED.values():
            return None
        if run.lease_until is not None and run.lease_until > datetime.now(UTC):
            return None
        if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
            mark_stale(session, run, "TICKET_STALE")
            return None
        reconcile_only = run.attempt_count >= config.diagnostic_max_attempts
        if run.status == "PENDING":
            transition(run, "RUNNING")
            run.started_at = datetime.now(UTC)
        run.lease_token = uuid4()
        run.lease_until = datetime.now(UTC) + timedelta(seconds=config.diagnostic_lease_seconds)
        if not reconcile_only:
            run.attempt_count += 1
        if checkpoint_unavailable:
            apply_error(session, run, config, "CHECKPOINT_UNAVAILABLE", retryable=True)
            return None
        return run.lease_token, str(run.graph_thread_id), run.status, reconcile_only


def record_error(sessions, run_id, token, config, code, retryable):
    with sessions.begin() as session:
        _, run = lock_run(session, run_id)
        if not owns(run, token):
            return
        apply_error(session, run, config, code, retryable)


def apply_error(session, run, config, code, retryable):
    run.error_code = code
    run.run_version += 1
    if code in {"KNOWLEDGE_STALE", "TICKET_STALE"}:
        mark_stale(session, run, code)
        return
    if run.status in EXHAUSTED:
        if run.attempt_count >= config.diagnostic_max_attempts or (
            run.status == "FOLLOWUP_PENDING" and not retryable
        ):
            run.error_code = EXHAUSTED[run.status]
            run.lease_token = run.lease_until = None
        else:
            run.lease_until = datetime.now(UTC) + timedelta(seconds=10 * run.attempt_count)
    elif retryable and run.attempt_count < config.diagnostic_max_attempts:
        run.lease_until = datetime.now(UTC) + timedelta(seconds=10 * run.attempt_count)
    else:
        transition(run, "FAILED")
    turn = latest_turn(session, run.id)
    if turn is not None and turn.completed_at is None:
        turn.error_code = code
        if run.completed_at is not None:
            turn.completed_at = run.completed_at


def advance_followup(graph, graph_config, snapshot, sessions, run_id, reconcile_only):
    with sessions() as session:
        turn = latest_turn(session, run_id)
        if turn is None or turn.followup_request_id is None:
            raise AgentFailure("FOLLOWUP_RECORD_MISSING")
        target = turn.round_number
        request_id = str(turn.followup_request_id)
        key = turn.approved_followup_key
    current = snapshot.values.get("round_number", 1)
    interrupted = any(task.interrupts for task in snapshot.tasks)
    if current == target - 1 and interrupted:
        if reconcile_only:
            raise AgentFailure("ATTEMPTS_EXHAUSTED")
        graph.invoke(
            Command(
                resume={
                    "action": "FOLLOWUP",
                    "round_number": target,
                    "key": key,
                    "request_id": request_id,
                }
            ),
            graph_config,
        )
    elif current == target and snapshot.values.get("followup_request_id") == request_id:
        if snapshot.next and not interrupted:
            if reconcile_only:
                raise AgentFailure("ATTEMPTS_EXHAUSTED")
            graph.invoke(None, graph_config)
    else:
        raise AgentFailure("FOLLOWUP_CHECKPOINT_MISMATCH")


def execute(identifier, sessions, config, embedding=None, llm=None, after_graph=None):
    run_id = UUID(str(identifier))
    token = None
    checking_checkpoint = True
    try:
        with checkpoint_connection(config) as conn:
            key = run_id.int % (2**63)
            if not conn.execute("SELECT pg_try_advisory_lock(%s) AS acquired", (key,)).fetchone()[
                "acquired"
            ]:
                return "BUSY"
            # Session lock also fences checkpoint writes across expired business leases.
            checking_checkpoint = False
            acquired = claim(sessions, run_id, config)
            if acquired is None:
                return "NOT_CLAIMED"
            token, thread_id, phase, reconcile_only = acquired
            tools = Tools(sessions, config, run_id, embedding)
            graph = build_graph(tools, llm or LLM(config), saver(conn))
            graph_config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 15}
            snapshot = graph.get_state(graph_config)
            if phase == "RESUME_PENDING":
                with sessions() as session:
                    run = session.get(DiagnosticRun, run_id)
                    active_user(session, run.requested_by, write=True)
                    review = session.scalar(
                        select(DiagnosticReview).where(DiagnosticReview.run_id == run_id)
                    )
                    if review is None:
                        raise AgentFailure("REVIEW_RECORD_MISSING")
                    active_user(session, review.reviewer_id, write=True)
                    decision = review.decision
                if not snapshot.values or not snapshot.values.get("diagnostic_draft"):
                    raise AgentFailure("REVIEW_CHECKPOINT_MISSING")
                if snapshot.next:
                    if reconcile_only:
                        raise AgentFailure("ATTEMPTS_EXHAUSTED")
                    graph.invoke(Command(resume=decision), graph_config)
                elif snapshot.values.get("review_decision") != decision:
                    raise AgentFailure("REVIEW_CHECKPOINT_MISMATCH")
            elif phase == "FOLLOWUP_PENDING":
                advance_followup(graph, graph_config, snapshot, sessions, run_id, reconcile_only)
            elif not snapshot.values:
                if reconcile_only:
                    raise AgentFailure("ATTEMPTS_EXHAUSTED")
                graph.invoke({"run_id": str(run_id), "tool_calls": 0}, graph_config)
            elif snapshot.next and not any(task.interrupts for task in snapshot.tasks):
                if reconcile_only:
                    raise AgentFailure("ATTEMPTS_EXHAUSTED")
                graph.invoke(None, graph_config)
            snapshot = graph.get_state(graph_config)
            if after_graph:
                # Inject a test crash after checkpoint persistence, before the business write.
                after_graph()
            with sessions.begin() as session:
                ticket, run = lock_run(session, run_id)
                if not owns(run, token):
                    return "FENCED"
                active_user(session, run.requested_by, write=True)
                if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
                    mark_stale(session, run, "TICKET_STALE")
                    return "STALE"
                state = snapshot.values
                turn = latest_turn(session, run_id)
                if turn is None or (
                    phase != "RESUME_PENDING"
                    and (
                        turn.round_number != state.get("round_number", 1)
                        or (
                            turn.followup_request_id is not None
                            and str(turn.followup_request_id) != state.get("followup_request_id")
                        )
                    )
                ):
                    raise AgentFailure("TURN_CHECKPOINT_MISMATCH")
                if state.get("error_code") == "INSUFFICIENT_EVIDENCE":
                    prior = state.get("prior_evidence", [])
                    if prior and not valid_evidence(session, prior, config, lock=True):
                        mark_stale(session, run, "KNOWLEDGE_STALE")
                    else:
                        transition(run, "INSUFFICIENT_EVIDENCE")
                        run.error_code = "INSUFFICIENT_EVIDENCE"
                    turn.error_code = run.error_code
                    turn.completed_at = run.completed_at
                    run.result = None
                    run.evidence_snapshot = []
                elif not valid_evidence(
                    session,
                    state.get("evidence", []) + state.get("prior_evidence", []),
                    config,
                    lock=True,
                ):
                    mark_stale(session, run, "KNOWLEDGE_STALE")
                elif phase == "RESUME_PENDING":
                    review = session.scalar(
                        select(DiagnosticReview).where(DiagnosticReview.run_id == run_id)
                    )
                    if state.get("review_decision") != review.decision or snapshot.next:
                        raise AgentFailure("REVIEW_CHECKPOINT_MISMATCH")
                    active_user(session, review.reviewer_id, write=True)
                    transition(run, "APPROVED" if review.decision == "APPROVE" else "REJECTED")
                    run.error_code = None
                elif any(task.interrupts for task in snapshot.tasks):
                    run.result = state["diagnostic_draft"]
                    run.evidence_snapshot = state["evidence"]
                    turn.result = run.result
                    turn.evidence_snapshot = run.evidence_snapshot
                    turn.error_code = None
                    turn.completed_at = datetime.now(UTC)
                    run.model_name = (
                        "MOCK-NOT-A-REAL-MODEL"
                        if config.diagnostic_llm_backend == "mock"
                        else config.diagnostic_model
                    )
                    run.model_config_version = PROMPT_VERSION
                    transition(run, "WAITING_REVIEW")
                    run.lease_token = run.lease_until = None
                    run.error_code = None
                else:
                    raise AgentFailure("CHECKPOINT_STATE_INVALID")
                return run.status
    except AgentFailure as error:
        code, retryable = error.code, error.retryable
    except EmbeddingFailure as error:
        code, retryable = str(error), error.retryable
    except HTTPException:
        code, retryable = "AUTHORIZATION_CHANGED", False
    except Exception as error:
        # Do not log exception text: HTTP or database errors can contain private data.
        logger.warning("Diagnostic execution deferred: %s", type(error).__name__)
        code, retryable = "DIAGNOSTIC_TEMPORARY", True
    if checking_checkpoint:
        code = "CHECKPOINT_UNAVAILABLE"
        try:
            # With no graph lock, record only the outage under the business row locks.
            claim(sessions, run_id, config, checkpoint_unavailable=True)
        except SQLAlchemyError as error:
            logger.warning("Checkpoint outage could not be recorded: %s", type(error).__name__)
    elif token is not None:
        record_error(sessions, run_id, token, config, code, retryable)
    return code


def dispatch(sessions, send, config):
    if not config.diagnostic_dispatch_enabled:
        return {"selected": 0, "sent": 0}
    with sessions() as session:
        identifiers = list(
            session.scalars(
                select(DiagnosticRun.id)
                .where(
                    DiagnosticRun.status.in_(EXECUTABLE),
                    or_(
                        DiagnosticRun.lease_until.is_(None),
                        DiagnosticRun.lease_until <= datetime.now(UTC),
                    ),
                    or_(
                        DiagnosticRun.error_code.is_(None),
                        DiagnosticRun.error_code.not_in(tuple(EXHAUSTED.values())),
                    ),
                )
                .order_by(DiagnosticRun.created_at)
                .limit(50)
            )
        )
    sent = 0
    for identifier in identifiers:
        try:
            send(str(identifier))
            sent += 1
        except Exception:
            # The business intent remains durable for the next beat cycle.
            continue
    return {"selected": len(identifiers), "sent": sent}


@celery_app.task(name="diagnostics.process")
def process(identifier):
    config = Settings()
    engine = create_db_engine(config)
    try:
        return execute(identifier, create_session_factory(engine), config)
    finally:
        engine.dispose()


@celery_app.task(name="diagnostics.dispatch")
def dispatch_due():
    config = Settings()
    if not config.diagnostic_dispatch_enabled:
        return {"selected": 0, "sent": 0}
    engine = create_db_engine(config)
    try:
        with celery_app.connection_for_write(
            url=config.celery_broker_url.get_secret_value()
        ) as connection:
            return dispatch(
                create_session_factory(engine),
                lambda identifier: celery_app.send_task(
                    "diagnostics.process",
                    args=[identifier],
                    queue=config.diagnostic_queue,
                    connection=connection,
                    retry=False,
                ),
                config,
            )
    finally:
        engine.dispose()
