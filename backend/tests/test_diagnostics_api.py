from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.agent.synthetic import CASES, FIELDS
from app.core.security import create_access_token
from app.main import create_app
from app.tasks.diagnostics import execute

pytestmark = pytest.mark.postgres


def test_followup_options_and_http_version_contract(diagnostic_db):
    db = diagnostic_db
    run = db.create()
    url = f"/api/v1/diagnostics/{run.id}"

    def auth(role, *, now=None):
        token = create_access_token(db.users[role].id, db.config, now=now)
        return {"Authorization": f"Bearer {token}"}

    operator = auth("operator")
    with TestClient(create_app(db.config)) as client:
        path = url + "/followup-options"
        expired = datetime.now(UTC) - timedelta(hours=2)
        assert client.get(path, headers=auth("operator", now=expired)).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert client.get(path, headers=auth("admin")).status_code == 403
        assert client.get(path, headers=auth("reviewer")).status_code == 403
        assert client.get(path, headers=auth("other")).status_code == 404
        assert client.get(path, headers=operator).json() == []
        assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
        options = client.get(path, headers=operator)
        assert options.status_code == 200 and options.headers["cache-control"] == "no-store"
        assert options.json() == [
            {"key": "pool_connection_metrics", "label": "连接池占用指标"},
            {"key": "pool_transaction_duration", "label": "事务耗时"},
        ]
        third_request = None
        for option in options.json():
            current = client.get(url, headers=operator).json()
            body = {
                "followup_request_id": str(uuid4()),
                "followup_key": option["key"],
                "expected_run_version": current["run_version"],
                "expected_ticket_version": current["ticket_version"],
            }
            for version in ("expected_run_version", "expected_ticket_version"):
                assert (
                    client.post(
                        url + "/followups",
                        headers=operator,
                        json={**body, version: body[version] + 1},
                    ).status_code
                    == 409
                )
            assert client.post(url + "/followups", headers=operator, json=body).status_code == 202
            assert client.get(path, headers=operator).json() == []
            assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
            third_request = body
        assert client.get(path, headers=operator).json() == []
        assert (
            client.post(url + "/followups", headers=operator, json=third_request).status_code == 202
        )
        assert (
            client.post(
                url + "/followups",
                headers=operator,
                json={**third_request, "followup_key": "pool_connection_metrics"},
            ).status_code
            == 409
        )
        current = client.get(url, headers=operator).json()
        fourth = {
            **third_request,
            "followup_request_id": str(uuid4()),
            "expected_run_version": current["run_version"],
        }
        rejected = client.post(url + "/followups", headers=operator, json=fourth)
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == "Maximum diagnostic rounds reached"
        assert client.get(url + "/turns", headers=operator).json()["total"] == 3


def test_diagnostic_api_permissions_history_and_idempotent_review(diagnostic_db):
    db = diagnostic_db
    app = create_app(db.config)
    app.state.session_factory = db.sessions
    with TestClient(app) as client:

        def headers(role):
            return {"Authorization": "Bearer " + create_access_token(db.users[role].id, db.config)}

        ticket = client.post(
            "/api/v1/tickets",
            headers=headers("operator"),
            json={k: CASES["pool"][k] for k in FIELDS},
        )
        assert ticket.status_code == 201
        ticket_id = ticket.json()["id"]
        url = f"/api/v1/tickets/{ticket_id}/diagnostics"
        assert client.post(url, json={"expected_ticket_version": 1}).status_code == 401
        for role in ("admin", "reviewer"):
            assert (
                client.post(
                    url, headers=headers(role), json={"expected_ticket_version": 1}
                ).status_code
                == 403
            )
        assert (
            client.post(
                url, headers=headers("other"), json={"expected_ticket_version": 1}
            ).status_code
            == 404
        )
        result = client.post(url, headers=headers("operator"), json={"expected_ticket_version": 1})
        assert result.status_code == 202
        run_id = result.json()["id"]
        detail = f"/api/v1/diagnostics/{run_id}"
        assert client.get(detail, headers=headers("other")).status_code == 404
        assert client.get(detail, headers=headers("admin")).status_code == 200
        assert execute(run_id, db.sessions, db.config) == "WAITING_REVIEW"
        waiting = client.get(detail, headers=headers("operator")).json()
        body = {
            "decision": "APPROVE",
            "note": "Synthetic approved",
            "expected_run_version": waiting["run_version"],
            "expected_ticket_version": 1,
        }
        for role in ("admin", "reviewer"):
            assert (
                client.post(detail + "/review", headers=headers(role), json=body).status_code == 403
            )
        assert (
            client.post(detail + "/review", headers=headers("operator"), json=body).status_code
            == 202
        )
        assert (
            client.post(detail + "/review", headers=headers("operator"), json=body).status_code
            == 202
        )
        assert (
            client.post(
                detail + "/review", headers=headers("operator"), json={**body, "decision": "REJECT"}
            ).status_code
            == 409
        )
        assert execute(run_id, db.sessions, db.config) == "APPROVED"
        assert client.get(url, headers=headers("operator")).json()["total"] == 1
        assert (
            client.get(detail, headers=headers("operator")).json()["review"]["decision"]
            == "APPROVE"
        )


def test_explicit_resume_retry_preserves_original_decision(diagnostic_db, monkeypatch):
    from sqlalchemy import func, select
    from test_agent_checkpoint_postgres import approve, expire

    from app.models import DiagnosticReview, DiagnosticRun
    from app.tasks import diagnostics as tasks

    db = diagnostic_db
    run = db.create()
    assert execute(run.id, db.sessions, db.config) == "WAITING_REVIEW"
    approve(db, run.id)
    original_saver = tasks.saver

    def unavailable(_):
        raise RuntimeError("Mock checkpoint outage")

    monkeypatch.setattr(tasks, "saver", unavailable)
    for attempt in range(db.config.diagnostic_max_attempts):
        assert execute(run.id, db.sessions, db.config) == "DIAGNOSTIC_TEMPORARY"
        if attempt < db.config.diagnostic_max_attempts - 1:
            expire(db, run.id)
    with db.sessions() as session:
        current = session.get(DiagnosticRun, run.id)
        assert current.status == "RESUME_PENDING"
        assert current.error_code == "RESUME_ATTEMPTS_EXHAUSTED"
        version = current.run_version
    monkeypatch.setattr(tasks, "saver", original_saver)
    with TestClient(create_app(db.config)) as client:
        url = f"/api/v1/diagnostics/{run.id}/resume"
        body = {"expected_run_version": version, "expected_ticket_version": 1}
        admin = {"Authorization": "Bearer " + create_access_token(db.users["admin"].id, db.config)}
        operator = {
            "Authorization": "Bearer " + create_access_token(db.users["operator"].id, db.config)
        }
        assert client.post(url, headers=admin, json=body).status_code == 403
        assert client.post(url, headers=operator, json=body).status_code == 202
        assert client.post(url, headers=operator, json=body).status_code == 409
    assert execute(run.id, db.sessions, db.config) == "APPROVED"
    with db.sessions() as session:
        assert session.scalar(select(func.count()).select_from(DiagnosticReview)) == 1
        assert session.scalar(select(DiagnosticReview.decision)) == "APPROVE"
