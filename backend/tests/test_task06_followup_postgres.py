from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from psycopg import OperationalError
from sqlalchemy import select
from test_agent_checkpoint_postgres import approve, expire

from app.core.security import create_access_token
from app.main import create_app
from app.models import DiagnosticReview, DiagnosticRun, DiagnosticTurn, KnowledgeDocument
from app.schemas.diagnostic import FollowupDiagnosis, RetryResume, ReviewDiagnosis
from app.services import diagnostics
from app.tasks import diagnostics as tasks

pytestmark = pytest.mark.postgres


def followup_input(db, run_id, key="pool_connection_metrics"):
    with db.sessions() as session:
        run = session.get(DiagnosticRun, run_id)
        return FollowupDiagnosis(
            followup_request_id=uuid4(),
            followup_key=key,
            expected_run_version=run.run_version,
            expected_ticket_version=run.ticket_version,
        )


def submit(db, run_id, data):
    with db.sessions() as session:
        return diagnostics.followup(session, db.users["operator"], run_id, data, db.config)


def test_three_rounds_and_checkpoint_reconciliation(diagnostic_db):
    db = diagnostic_db
    run = db.create()
    assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    with db.sessions() as session:
        thread = session.get(DiagnosticRun, run.id).graph_thread_id
    request = followup_input(db, run.id)
    turn = submit(db, run.id, request)
    assert submit(db, run.id, request).id == turn.id
    with pytest.raises(HTTPException) as conflict:
        submit(db, run.id, request.model_copy(update={"followup_key": "pool_transaction_duration"}))
    assert conflict.value.status_code == 409

    class Crash(BaseException):
        pass

    def crash():
        raise Crash

    with db.sessions.begin() as session:
        session.get(DiagnosticRun, run.id).attempt_count = db.config.diagnostic_max_attempts - 1
    with pytest.raises(Crash):
        tasks.execute(run.id, db.sessions, db.config, after_graph=crash)
    expire(db, run.id)

    class NoFurtherModelCall:
        def generate(self, *args, **kwargs):
            pytest.fail("Checkpoint already holds the second-round draft")

    assert (
        tasks.execute(run.id, db.sessions, db.config, llm=NoFurtherModelCall()) == "WAITING_REVIEW"
    )
    submit(db, run.id, followup_input(db, run.id, "pool_transaction_duration"))

    class ContextCheckingMock(tasks.LLM):
        def generate(self, context, evidence, *, followup_keys, prior_evidence):
            assert followup_keys == ["pool_connection_metrics", "pool_transaction_duration"]
            assert prior_evidence
            return super().generate(context, evidence)

    assert (
        tasks.execute(run.id, db.sessions, db.config, llm=ContextCheckingMock(db.config))
        == "WAITING_REVIEW"
    )
    with pytest.raises(HTTPException, match="Maximum diagnostic rounds"):
        submit(db, run.id, followup_input(db, run.id))
    approve(db, run.id)
    assert tasks.execute(run.id, db.sessions, db.config) == "APPROVED"
    with pytest.raises(HTTPException, match="state or version"):
        submit(db, run.id, followup_input(db, run.id))
    with db.sessions() as session:
        current = session.get(DiagnosticRun, run.id)
        rounds = diagnostics.turn_history(session, db.users["operator"], run.id, 10, 0)["items"]
        assert current.graph_thread_id == thread
        assert [row.round_number for row in rounds] == [1, 2, 3]
        assert all(row.result and row.evidence_snapshot and row.completed_at for row in rounds)
        assert len(session.scalars(select(DiagnosticReview)).all()) == 1


@pytest.mark.parametrize("competitor", ["review", "followup"])
def test_parallel_operator_actions(diagnostic_db, competitor):
    db = diagnostic_db
    run = db.create()
    assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    data = followup_input(db, run.id)
    barrier = Barrier(2)

    def act(index):
        barrier.wait(timeout=10)
        try:
            if index and competitor == "review":
                with db.sessions() as session:
                    diagnostics.review(
                        session,
                        db.users["operator"],
                        run.id,
                        ReviewDiagnosis(
                            decision="APPROVE",
                            note="Synthetic validation",
                            expected_run_version=data.expected_run_version,
                            expected_ticket_version=1,
                        ),
                        db.config,
                    )
            else:
                submit(
                    db,
                    run.id,
                    data if not index else data.model_copy(update={"followup_request_id": uuid4()}),
                )
            return 202
        except HTTPException as error:
            return error.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(act, range(2))) == [202, 409]
    with db.sessions() as session:
        count = len(session.scalars(select(DiagnosticTurn)).all())
        reviews = len(session.scalars(select(DiagnosticReview)).all())
        assert count + reviews == 2


def test_followup_api_and_explicit_recovery(diagnostic_db, monkeypatch):
    db = diagnostic_db
    run = db.create()
    assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    data = followup_input(db, run.id)
    url = f"/api/v1/diagnostics/{run.id}"
    with TestClient(create_app(db.config)) as client:

        def headers(role):
            token = create_access_token(db.users[role].id, db.config)
            return {"Authorization": "Bearer " + token}

        body = data.model_dump(mode="json")
        assert client.post(url + "/followups", json=body).status_code == 401
        assert (
            client.post(url + "/followups", json=body, headers=headers("admin")).status_code == 403
        )
        assert client.get(url + "/turns", headers=headers("other")).status_code == 404
        assert (
            client.post(
                url + "/followups", json={**body, "logs": "free text"}, headers=headers("operator")
            ).status_code
            == 422
        )
        assert (
            client.post(
                url + "/followups",
                json={**body, "followup_key": "unknown"},
                headers=headers("operator"),
            ).status_code
            == 422
        )
        assert (
            client.post(url + "/followups", json=body, headers=headers("operator")).status_code
            == 202
        )
        assert client.get(url + "/turns?limit=101", headers=headers("admin")).status_code == 422
        page = client.get(url + "/turns?limit=1&offset=1", headers=headers("admin")).json()
        assert page["total"] == 2 and page["items"][0]["round_number"] == 2

    def unavailable(_):
        raise RuntimeError("Mock checkpoint outage")

    with monkeypatch.context() as patch:
        patch.setattr(tasks, "saver", unavailable)
        for attempt in range(db.config.diagnostic_max_attempts):
            assert tasks.execute(run.id, db.sessions, db.config) == "DIAGNOSTIC_TEMPORARY"
            if attempt < db.config.diagnostic_max_attempts - 1:
                expire(db, run.id)
    assert (
        tasks.dispatch(db.sessions, lambda _: pytest.fail("Exhausted run was sent"), db.config)[
            "selected"
        ]
        == 0
    )
    with db.sessions() as session:
        current = session.get(DiagnosticRun, run.id)
        assert current.error_code == "FOLLOWUP_ATTEMPTS_EXHAUSTED"
        diagnostics.retry_resume(
            session,
            db.users["operator"],
            run.id,
            RetryResume(
                expected_run_version=current.run_version,
                expected_ticket_version=1,
            ),
            db.config,
        )
    assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    assert submit(db, run.id, data).round_number == 2


@pytest.mark.parametrize("phase", ["RUNNING", "FOLLOWUP_PENDING", "RESUME_PENDING"])
def test_checkpoint_connection_failure_is_bounded(diagnostic_db, monkeypatch, phase):
    db = diagnostic_db
    run = db.create()
    if phase != "RUNNING":
        assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    if phase == "FOLLOWUP_PENDING":
        saved_turn = submit(db, run.id, followup_input(db, run.id))
    if phase == "RESUME_PENDING":
        approve(db, run.id)

    def disconnected(_):
        raise OperationalError("Synthetic failure before a Checkpoint connection is established")

    with monkeypatch.context() as mock:
        mock.setattr(tasks, "checkpoint_connection", disconnected)
        for attempt in range(1, db.config.diagnostic_max_attempts + 1):
            assert tasks.execute(run.id, db.sessions, db.config) == "CHECKPOINT_UNAVAILABLE"
            with db.sessions() as session:
                current = session.get(DiagnosticRun, run.id)
                assert current.attempt_count == attempt
                if attempt < db.config.diagnostic_max_attempts:
                    assert current.status == phase
                    assert current.error_code == "CHECKPOINT_UNAVAILABLE"
            assert (
                tasks.dispatch(
                    db.sessions, lambda _: pytest.fail("Unexpected dispatch"), db.config
                )["selected"]
                == 0
            )
            if attempt < db.config.diagnostic_max_attempts:
                # A duplicate delivery must not count as a second attempt during backoff.
                tasks.execute(run.id, db.sessions, db.config)
                with db.sessions() as session:
                    assert session.get(DiagnosticRun, run.id).attempt_count == attempt
                expire(db, run.id)

    with db.sessions() as session:
        current = session.get(DiagnosticRun, run.id)
        if phase == "RUNNING":
            assert current.status == "FAILED" and current.error_code == "CHECKPOINT_UNAVAILABLE"
            turn = diagnostics.latest_turn(session, run.id)
            assert turn.completed_at == current.completed_at
            return
        assert current.status == phase and current.error_code == tasks.EXHAUSTED[phase]
        diagnostics.retry_resume(
            session,
            db.users["operator"],
            run.id,
            RetryResume(
                expected_run_version=current.run_version,
                expected_ticket_version=current.ticket_version,
            ),
            db.config,
        )
    expected = "WAITING_REVIEW" if phase == "FOLLOWUP_PENDING" else "APPROVED"
    assert tasks.execute(run.id, db.sessions, db.config) == expected
    with db.sessions() as session:
        if phase == "FOLLOWUP_PENDING":
            assert diagnostics.latest_turn(session, run.id).id == saved_turn.id
        else:
            assert [review.decision for review in session.scalars(select(DiagnosticReview))] == [
                "APPROVE"
            ]


def test_replacement_closes_stale_followup_and_preserves_completed_snapshot(diagnostic_db):
    db = diagnostic_db
    run = db.create()
    assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    followup = submit(db, run.id, followup_input(db, run.id))
    detail = f"/api/v1/diagnostics/{run.id}"
    headers = {"Authorization": "Bearer " + create_access_token(db.users["operator"].id, db.config)}
    with TestClient(create_app(db.config)) as client:
        before = client.get(detail + "/turns", headers=headers).json()["items"]
        assert before[1]["completed_at"] is None
        with db.sessions.begin() as session:
            for document in session.scalars(select(KnowledgeDocument)):
                document.active_version_id = None
        replacement = client.post(
            f"/api/v1/tickets/{run.ticket_id}/diagnostics",
            headers=headers,
            json={"expected_ticket_version": run.ticket_version},
        )
        assert replacement.status_code == 202 and replacement.json()["id"] != str(run.id)
        old = client.get(detail, headers=headers).json()
        rounds = client.get(detail + "/turns", headers=headers).json()["items"]
    assert old["status"] == "STALE" and old["error_code"] == "KNOWLEDGE_STALE"
    assert rounds[0] == before[0]
    assert rounds[1]["id"] == str(followup.id) and rounds[1]["result"] is None
    assert rounds[1]["completed_at"] == old["completed_at"]
    assert rounds[1]["error_code"] == "KNOWLEDGE_STALE"


@pytest.mark.parametrize("change", ["ticket", "knowledge", "lease"])
def test_followup_cannot_publish_with_stale_inputs_or_lease(diagnostic_db, change):
    from app.schemas.tickets import EditTicket
    from app.services import tickets

    db = diagnostic_db
    run = db.create()
    assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    turn = submit(db, run.id, followup_input(db, run.id))

    def change_before_publication():
        with db.sessions.begin() as session:
            if change == "ticket":
                tickets.edit_ticket(
                    session,
                    db.users["operator"],
                    run.ticket_id,
                    EditTicket(expected_version=1, description="Changed synthetic evidence"),
                )
            elif change == "knowledge":
                for document in session.scalars(select(KnowledgeDocument)):
                    document.active_version_id = None
            else:
                session.get(DiagnosticRun, run.id).lease_token = uuid4()

    expected = "STALE" if change == "knowledge" else "FENCED"
    assert (
        tasks.execute(run.id, db.sessions, db.config, after_graph=change_before_publication)
        == expected
    )
    with db.sessions() as session:
        assert session.get(DiagnosticTurn, turn.id).result is None
        current = session.get(DiagnosticRun, run.id)
        assert current.status == ("FOLLOWUP_PENDING" if change == "lease" else "STALE")
    if change == "lease":
        expire(db, run.id)
        assert tasks.execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
