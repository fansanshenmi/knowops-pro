"""Real diagnosis, approval and simulation transactions in fixture-owned schemas."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from test_agent_checkpoint_postgres import approve

from app.agent.synthetic import CASES, FIELDS
from app.core.security import create_access_token
from app.main import create_app
from app.models import Operation
from app.schemas.diagnostic import StartDiagnosis
from app.schemas.tickets import ChangeTicketStatus, CreateTicket
from app.services import diagnostics, operations, tickets
from app.tasks.diagnostics import execute as diagnose

pytestmark = pytest.mark.postgres
API = "/api/v1"
APPROVE = {"decision": "APPROVE", "comment": "Checked synthetic resource snapshot"}
REJECT = {"decision": "REJECT", "comment": "Insufficient justification"}


@pytest.fixture
def case(diagnostic_db, request):
    db = diagnostic_db
    fixture = CASES[getattr(request, "param", "pool")]
    operator = db.users["operator"]
    with db.sessions() as session:
        ticket = tickets.create_ticket(
            session, operator, CreateTicket(**{k: fixture[k] for k in FIELDS})
        )
        ticket = tickets.change_status(
            session,
            operator,
            ticket.id,
            ChangeTicketStatus(expected_version=1, status="IN_PROGRESS", note="Investigating"),
        )
        run = diagnostics.create(
            session, operator, ticket.id, StartDiagnosis(expected_ticket_version=ticket.version)
        )
    assert diagnose(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    approve(db, run.id)
    assert diagnose(run.id, db.sessions, db.config) == "APPROVED"
    auth = {
        role: {"Authorization": "Bearer " + create_access_token(user.id, db.config)}
        for role, user in db.users.items()
    }
    op_id = uuid4()
    with TestClient(create_app(db.config)) as client:
        yield SimpleNamespace(
            db=db,
            client=client,
            auth=auth,
            owner=auth["operator"],
            reviewer=auth["reviewer"],
            ticket=f"{API}/tickets/{ticket.id}",
            simulation=f"{API}/tickets/{ticket.id}/simulation",
            creation=f"{API}/diagnostics/{run.id}/operations",
            detail=f"{API}/operations/{op_id}",
            review=f"{API}/operations/{op_id}/review",
            body={
                "operation_id": str(op_id),
                "kind": "RESTART",
                "params": {},
                "reason": "Synthetic verification",
                "resource_version": 1,
            },
            op_id=op_id,
            execute=lambda: operations.execute(db.sessions, op_id, db.config),
        )


def submit(case):
    response = case.client.post(case.creation, json=case.body, headers=case.owner)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["approval"] == data["status"] == "PENDING"
    assert data["evidence"] and data["risk"] and data["expected"]
    return data


@pytest.mark.parametrize(
    ("case", "kind", "params", "healthy"),
    [
        ("pool", "SET_CONFIG", {"pool_size": 20}, True),
        ("cache", "CLEAR_CACHE", {"namespace": "orders"}, True),
        ("stall", "RESTART", {}, True),
        ("pool", "RESTART", {}, False),
    ],
    indirect=["case"],
)
def test_repair_and_manual_verification(case, kind, params, healthy):
    c = case.client
    case.body.update(kind=kind, params=params)
    original = c.get(case.simulation, headers=case.owner).json()
    assert original["version"] == 1 and not original["state"]["healthy"]
    assert submit(case)["before"] == original["state"]
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 200
    case.execute()
    result = c.get(case.detail, headers=case.owner).json()
    assert result["approval"] == "APPROVED" and result["status"] == "SUCCESS"
    assert result["after"]["healthy"] is healthy
    assert result["before"] == original["state"]
    assert c.post(case.creation, json=case.body, headers=case.owner).status_code == 200
    case.execute()
    current = c.get(case.simulation, headers=case.owner).json()
    assert current["state"] == result["after"] and current["version"] == 2
    ticket = c.get(case.ticket, headers=case.owner).json()
    assert ticket["status"] == "IN_PROGRESS"
    verification = c.post(
        case.ticket + "/verifications",
        headers=case.owner,
        json={
            "expected_version": ticket["version"],
            "is_successful": healthy,
            "summary": "Reviewed synthetic measurements",
        },
    )
    assert verification.status_code == 201
    if not healthy:
        assert verification.json()["status"] == "IN_PROGRESS"
        return
    assert verification.json()["status"] == "RESOLVED"
    closed = c.patch(
        case.ticket + "/status",
        headers=case.owner,
        json={
            "expected_version": verification.json()["version"],
            "status": "CLOSED",
            "note": "Verified repair",
        },
    )
    assert closed.json()["status"] == "CLOSED"
    another = {**case.body, "operation_id": str(uuid4()), "resource_version": 2}
    assert c.post(case.creation, headers=case.owner, json=another).status_code == 409


def test_permissions_immutable_request_and_rejection(case):
    c = case.client
    assert c.post(case.creation, json=case.body).status_code == 401
    for role in ("admin", "reviewer", "other"):
        denied = c.post(case.creation, headers=case.auth[role], json=case.body)
        assert denied.status_code == (404 if role == "other" else 403)
    for params in ({"pool_size": 31}, {"pool_size": 20, "extra": 1}):
        invalid = {**case.body, "kind": "SET_CONFIG", "params": params}
        assert c.post(case.creation, headers=case.owner, json=invalid).status_code == 422
    submit(case)
    submit(case)
    changed = {**case.body, "kind": "SET_CONFIG", "params": {"pool_size": 20}}
    assert c.post(case.creation, headers=case.owner, json=changed).status_code == 409
    assert c.get(case.detail, headers=case.auth["other"]).status_code == 404
    assert c.get(f"{API}/operations", headers=case.auth["other"]).json()["total"] == 0
    for role in ("admin", "operator"):
        assert c.post(case.review, headers=case.auth[role], json=APPROVE).status_code == 403
    queue = f"{API}/operations?pending=true&limit=20&offset=0"
    assert c.get(queue, headers=case.reviewer).json()["total"] == 1
    assert c.post(case.review, headers=case.reviewer, json=REJECT).status_code == 200
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 409
    assert c.get(queue, headers=case.reviewer).json()["total"] == 0
    case.execute()
    result = c.get(case.detail, headers=case.owner).json()
    assert result["approval"] == "REJECTED" and result["status"] == "SKIPPED"
    assert c.get(case.simulation, headers=case.owner).json()["version"] == 1


def test_pending_operation_blocks_new_diagnosis_and_reset_cancels_it(case):
    submit(case)
    c = case.client
    response = c.post(
        case.ticket + "/diagnostics", headers=case.owner, json={"expected_ticket_version": 2}
    )
    assert response.status_code == 409
    reset = c.post(case.simulation + "/reset", headers=case.owner, json={"expected_version": 1})
    assert reset.status_code == 200
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 409
    result = c.get(case.detail, headers=case.owner).json()
    assert result["approval"] == "CANCELED" and result["status"] == "SKIPPED"
    assert result["after"] is None


def test_expired_request(case):
    submit(case)
    with case.db.sessions.begin() as session:
        session.get(Operation, case.op_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    c = case.client
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 409
    case.execute()
    result = c.get(case.detail, headers=case.owner).json()
    assert result["approval"] == "EXPIRED" and result["status"] == "SKIPPED"
    assert c.get(case.simulation, headers=case.owner).json()["version"] == 1


def test_reset_preserves_decision_but_invalidates_execution(case):
    submit(case)
    c = case.client
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 200
    reset = case.simulation + "/reset"
    body = {"expected_version": 1}
    assert c.post(reset, headers=case.owner, json=body).status_code == 200
    assert c.post(reset, headers=case.owner, json=body).status_code == 409
    case.execute()
    result = c.get(case.detail, headers=case.owner).json()
    assert result["approval"] == "APPROVED" and result["status"] == "SKIPPED"
    assert result["error_code"]
    current = c.get(case.simulation, headers=case.owner).json()
    assert current["version"] == 2 and current["state"] == result["before"]


def test_concurrent_approval_and_worker_delivery(case):
    submit(case)
    barrier = Barrier(2)

    def review(index):
        barrier.wait(timeout=10)
        body = {**APPROVE, "comment": f"Independent review {index}"}
        return case.client.post(case.review, headers=case.reviewer, json=body).status_code

    def worker(_):
        barrier.wait(timeout=10)
        case.execute()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(review, range(2))) == [200, 409]
        list(pool.map(worker, range(2)))
    current = case.client.get(case.simulation, headers=case.owner).json()
    assert current["version"] == 2 and current["state"]["restart_count"] == 1


def test_crash_rolls_back_effect_and_receipt_together(case, monkeypatch):
    submit(case)
    c = case.client
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 200
    save = operations.save_resource

    def interrupted(session, ticket, version, state):
        save(session, ticket, version, state)
        session.flush()
        raise RuntimeError("Simulated worker interruption")

    with monkeypatch.context() as patch:
        patch.setattr(operations, "save_resource", interrupted)
        with pytest.raises(RuntimeError, match="Simulated worker interruption"):
            case.execute()
    assert c.get(case.simulation, headers=case.owner).json()["version"] == 1
    assert c.get(case.detail, headers=case.owner).json()["status"] == "PENDING"
    case.execute()
    assert c.get(case.detail, headers=case.owner).json()["status"] == "SUCCESS"
    assert c.get(case.simulation, headers=case.owner).json()["state"]["restart_count"] == 1


def test_unknown_result_never_replays_effect(case):
    submit(case)
    c = case.client
    assert c.post(case.review, headers=case.reviewer, json=APPROVE).status_code == 200
    with case.db.sessions.begin() as session:
        session.get(Operation, case.op_id).status = "UNKNOWN"
    case.execute()
    assert c.get(case.detail, headers=case.owner).json()["status"] == "UNKNOWN"
    assert c.get(case.simulation, headers=case.owner).json()["version"] == 1
