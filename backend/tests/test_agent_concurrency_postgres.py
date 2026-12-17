from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select
from test_agent_checkpoint_postgres import expire

from app.models import DiagnosticReview, DiagnosticRun, Ticket
from app.schemas.diagnostic import ReviewDiagnosis
from app.services import diagnostics
from app.tasks.diagnostics import claim, execute, owns

pytestmark = pytest.mark.postgres


def test_two_connections_cannot_record_conflicting_reviews(diagnostic_db):
    db = diagnostic_db
    run = db.create()
    assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    with db.sessions() as session:
        version = session.get(DiagnosticRun, run.id).run_version
    barrier = Barrier(2)

    def submit(decision):
        with db.sessions() as session:
            barrier.wait(timeout=10)
            try:
                diagnostics.review(
                    session,
                    db.users["operator"],
                    run.id,
                    ReviewDiagnosis(
                        decision=decision,
                        note="Concurrent synthetic review",
                        expected_run_version=version,
                        expected_ticket_version=1,
                    ),
                    db.config,
                )
                return 202
            except HTTPException as error:
                return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, ["APPROVE", "REJECT"]))
    assert sorted(results) == [202, 409]
    with db.sessions() as session:
        assert session.scalar(select(func.count()).select_from(DiagnosticReview)) == 1
        decision = session.scalar(select(DiagnosticReview.decision))
    assert execute(run.id, db.sessions, db.config) == (
        "APPROVED" if decision == "APPROVE" else "REJECTED"
    )


def test_expired_claim_cannot_commit_and_ticket_change_rejects_review(diagnostic_db):
    db = diagnostic_db
    run = db.create()
    first = claim(db.sessions, run.id, db.config)
    assert claim(db.sessions, run.id, db.config) is None
    expire(db, run.id)
    second = claim(db.sessions, run.id, db.config)
    with db.sessions() as session:
        assert not owns(session.get(DiagnosticRun, run.id), first[0])
        assert owns(session.get(DiagnosticRun, run.id), second[0])
    expire(db, run.id)
    assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    with db.sessions.begin() as session:
        session.get(Ticket, run.ticket_id).version += 1
    with db.sessions() as session:
        current = session.get(DiagnosticRun, run.id)
        with pytest.raises(HTTPException) as error:
            diagnostics.review(
                session,
                db.users["operator"],
                run.id,
                ReviewDiagnosis(
                    decision="APPROVE",
                    note="Old version",
                    expected_run_version=current.run_version,
                    expected_ticket_version=1,
                ),
                db.config,
            )
        assert error.value.status_code == 409
    with db.sessions() as session:
        assert session.get(DiagnosticRun, run.id).status == "STALE"
        assert session.scalar(select(func.count()).select_from(DiagnosticReview)) == 0
