from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi import HTTPException

from app import simulation
from app.core.tickets import TicketError
from app.models import DiagnosticRun, Resource
from app.schemas.diagnostic import StartDiagnosis
from app.schemas.tickets import ChangeTicketStatus, VerifyTicket
from app.services import diagnostics, tickets
from app.tasks.diagnostics import execute

pytestmark = pytest.mark.postgres


def test_single_active_and_closed_ticket(diagnostic_db):
    db = diagnostic_db
    first = db.create()
    user = db.users["operator"]
    assert execute(first.id, db.sessions, db.config) == "WAITING_REVIEW"
    with db.sessions() as session, pytest.raises(HTTPException) as conflict:
        diagnostics.create(
            session, user, first.ticket_id, StartDiagnosis(expected_ticket_version=1)
        )
    assert conflict.value.status_code == 409
    with db.sessions() as session:
        tickets.change_status(
            session,
            user,
            first.ticket_id,
            ChangeTicketStatus(
                expected_version=1, status="IN_PROGRESS", note="Start investigation"
            ),
        )
        assert session.get(DiagnosticRun, first.id).status == "STALE"
    barrier = Barrier(2)

    def create():
        with db.sessions() as session:
            barrier.wait(timeout=10)
            try:
                diagnostics.create(
                    session, user, first.ticket_id, StartDiagnosis(expected_ticket_version=2)
                )
                return 202
            except HTTPException as error:
                return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _: create(), range(2))) == [202, 409]
    with db.sessions() as session, pytest.raises(TicketError, match="unhealthy"):
        tickets.verify_ticket(
            session,
            user,
            first.ticket_id,
            VerifyTicket(expected_version=2, is_successful=True, summary="Unverified repair"),
        )
    # Supply a healthy fixture for the lifecycle test. Full approvals are tested separately.
    with db.sessions.begin() as session:
        state = simulation.apply(simulation.initial("S01"), "SET_CONFIG", {"pool_size": 20})
        session.add(Resource(ticket_id=first.ticket_id, version=2, state=state))
    with db.sessions() as session:
        tickets.verify_ticket(
            session,
            user,
            first.ticket_id,
            VerifyTicket(expected_version=2, is_successful=True, summary="Synthetic verification"),
        )
        tickets.change_status(
            session,
            user,
            first.ticket_id,
            ChangeTicketStatus(expected_version=3, status="CLOSED", note="Verified closure"),
        )
        with pytest.raises(HTTPException, match="Closed tickets"):
            diagnostics.create(
                session, user, first.ticket_id, StartDiagnosis(expected_ticket_version=4)
            )
