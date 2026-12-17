"""Real PostgreSQL checkpoint, MOCK model. Hard-crash windows are simulated explicitly."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import DiagnosticReview, DiagnosticRun, Ticket
from app.schemas.diagnostic import ReviewDiagnosis
from app.services import diagnostics
from app.tasks.diagnostics import execute

pytestmark = pytest.mark.postgres


def expire(db, run_id):
    with db.sessions.begin() as session:
        session.get(DiagnosticRun, run_id).lease_until = datetime.now(UTC) - timedelta(seconds=1)


def approve(db, run_id, decision="APPROVE"):
    with db.sessions() as session:
        run = session.get(DiagnosticRun, run_id)
        return diagnostics.review(
            session,
            db.users["operator"],
            run_id,
            ReviewDiagnosis(
                decision=decision,
                note="Synthetic human review",
                expected_run_version=run.run_version,
                expected_ticket_version=run.ticket_version,
            ),
            db.config,
        )


@pytest.mark.parametrize("decision,terminal", [("APPROVE", "APPROVED"), ("REJECT", "REJECTED")])
def test_persistent_interrupt_and_resume(diagnostic_db, decision, terminal):
    db = diagnostic_db
    run = db.create()
    assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    assert execute(run.id, db.sessions, db.config) == "NOT_CLAIMED"
    with db.sessions() as session:
        assert session.get(Ticket, run.ticket_id).status == "PENDING"
    approve(db, run.id, decision)
    # Each execute closes its psycopg connection and creates a new graph/saver instance.
    assert execute(run.id, db.sessions, db.config) == terminal
    assert execute(run.id, db.sessions, db.config) == "NOT_CLAIMED"
    with db.sessions() as session:
        assert session.scalar(select(func.count()).select_from(DiagnosticReview)) == 1
        assert session.get(Ticket, run.ticket_id).version == run.ticket_version


def test_reconcile_both_checkpoint_business_crash_windows(diagnostic_db):
    db = diagnostic_db
    run = db.create()

    class HardCrash(BaseException):
        pass

    def crash():
        raise HardCrash()

    with pytest.raises(HardCrash):
        execute(run.id, db.sessions, db.config, after_graph=crash)
    with db.sessions() as session:
        assert session.get(DiagnosticRun, run.id).status == "RUNNING"
        assert session.get(DiagnosticRun, run.id).result is None
    expire(db, run.id)
    assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    approve(db, run.id)
    with pytest.raises(HardCrash):
        execute(run.id, db.sessions, db.config, after_graph=crash)
    with db.sessions() as session:
        assert session.get(DiagnosticRun, run.id).status == "RESUME_PENDING"
    expire(db, run.id)
    assert execute(run.id, db.sessions, db.config) == "APPROVED"


def test_insufficient_evidence_and_changed_ticket(diagnostic_db):
    db = diagnostic_db
    unknown = db.create("unknown")
    assert execute(unknown.id, db.sessions, db.config) == "INSUFFICIENT_EVIDENCE"
    stale = db.create()
    with db.sessions.begin() as session:
        session.get(Ticket, stale.ticket_id).version += 1
    assert execute(stale.id, db.sessions, db.config) == "NOT_CLAIMED"
    with db.sessions() as session:
        assert session.get(DiagnosticRun, stale.id).status == "STALE"


def test_model_network_work_does_not_hold_ticket_lock(diagnostic_db):
    from app.agent.llm import LLM

    db = diagnostic_db
    run = db.create()

    class LockCheckingMock(LLM):
        def generate(self, context, evidence):
            with db.sessions.begin() as session:
                assert (
                    session.scalar(
                        select(Ticket)
                        .where(Ticket.id == run.ticket_id)
                        .with_for_update(nowait=True)
                    )
                    is not None
                )
            return super().generate(context, evidence)

    assert (
        execute(run.id, db.sessions, db.config, llm=LockCheckingMock(db.config)) == "WAITING_REVIEW"
    )


def test_knowledge_change_during_generation_is_stale(diagnostic_db):
    from app.agent.llm import LLM
    from app.models import KnowledgeDocument

    db = diagnostic_db
    run = db.create()

    class KnowledgeChangingMock(LLM):
        def generate(self, context, evidence):
            with db.sessions.begin() as session:
                for document in session.scalars(select(KnowledgeDocument)):
                    document.active_version_id = None
            return super().generate(context, evidence)

    assert execute(run.id, db.sessions, db.config, llm=KnowledgeChangingMock(db.config)) == "STALE"


def test_retry_budget_and_invalid_model_reference(diagnostic_db):
    from uuid import uuid4

    from app.agent.llm import LLM
    from app.agent.synthetic import AgentFailure

    db = diagnostic_db
    run = db.create()

    class TimeoutMock:
        def generate(self, *args):
            raise AgentFailure("LLM_RATE_LIMIT", retryable=True)

    for _ in range(db.config.diagnostic_max_attempts):
        assert execute(run.id, db.sessions, db.config, llm=TimeoutMock()) == "LLM_RATE_LIMIT"
        with db.sessions() as session:
            current = session.get(DiagnosticRun, run.id)
            if current.status == "FAILED":
                assert current.attempt_count == db.config.diagnostic_max_attempts
                break
        expire(db, run.id)
    assert execute(run.id, db.sessions, db.config) == "NOT_CLAIMED"
    forged = db.create()

    class ForgedCitationMock(LLM):
        def generate(self, context, evidence):
            raw = super().generate(context, evidence)
            raw["hypotheses"][0]["evidence_ids"] = [str(uuid4())]
            return raw

    assert (
        execute(forged.id, db.sessions, db.config, llm=ForgedCitationMock(db.config))
        == "MODEL_CITATION_INVALID"
    )
    with db.sessions() as session:
        assert session.get(DiagnosticRun, forged.id).status == "FAILED"
        assert session.get(DiagnosticRun, forged.id).result is None


def test_unrelated_evidence_short_circuits_and_disabled_actor_is_denied(diagnostic_db):
    from app.models import KnowledgeDocument, KnowledgeVersion, User

    db = diagnostic_db
    run = db.create("cache")
    with db.sessions.begin() as session:
        for document in session.scalars(select(KnowledgeDocument)):
            if (
                "S02"
                in session.get(
                    KnowledgeVersion,
                    document.active_version_id,
                ).original_filename
            ):
                document.active_version_id = None
    assert execute(run.id, db.sessions, db.config) == "INSUFFICIENT_EVIDENCE"
    denied = db.create()
    with db.sessions.begin() as session:
        session.get(User, db.users["operator"].id).is_active = False
    assert execute(denied.id, db.sessions, db.config) == "AUTHORIZATION_CHANGED"


def test_checkpoint_lock_and_lost_lease_fence_publication(diagnostic_db):
    from uuid import uuid4

    from app.agent.checkpoint import checkpoint_connection

    db = diagnostic_db
    run = db.create()
    with checkpoint_connection(db.config) as connection:
        connection.execute("SELECT pg_advisory_lock(%s)", (run.id.int % (2**63),))
        assert execute(run.id, db.sessions, db.config) == "BUSY"

    def lose_lease():
        with db.sessions.begin() as session:
            session.get(DiagnosticRun, run.id).lease_token = uuid4()

    assert execute(run.id, db.sessions, db.config, after_graph=lose_lease) == "FENCED"
    with db.sessions() as session:
        assert session.get(DiagnosticRun, run.id).result is None
    expire(db, run.id)
    assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
