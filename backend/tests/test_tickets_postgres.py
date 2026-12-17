from uuid import UUID, uuid4

import pytest
from auth_support import AuthDatabase
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError

from app.models import Ticket, TicketHistory, TicketVerification, User

pytestmark = pytest.mark.postgres
ROOT = "/api/v1/tickets"


@pytest.fixture
def owner(auth_db: AuthDatabase) -> dict[str, str]:
    return auth_db.header("operator")


def create(db: AuthDatabase, headers: dict, **values) -> dict:
    response = db.client.post(
        ROOT,
        headers=headers,
        json={
            "title": "Payment 50%_ failure",
            "service_name": "payments",
            "description": "Timeout during payment",
            "logs": "private-log",
            "occurred_at": "2026-11-03T08:00:00+08:00",
            **values,
        },
    )
    assert response.status_code == 201, response.status_code
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def move(db: AuthDatabase, headers: dict, ticket: dict, status: str):
    return db.client.patch(
        f"{ROOT}/{ticket['id']}/status",
        headers=headers,
        json={
            "expected_version": ticket["version"],
            "status": status,
            "note": "human action",
        },
    )


def verify(db: AuthDatabase, headers: dict, ticket: dict, success: bool):
    return db.client.post(
        f"{ROOT}/{ticket['id']}/verifications",
        headers=headers,
        json={
            "expected_version": ticket["version"],
            "is_successful": success,
            "summary": "Human verified outcome",
            "details": "Replayed request and checked service",
        },
    )


def test_complete_lifecycle_and_preserved_evidence(auth_db: AuthDatabase, owner: dict) -> None:
    ticket = create(auth_db, owner)
    assert (ticket["status"], ticket["version"], ticket["severity"]) == ("PENDING", 1, "MEDIUM")
    assert ticket["created_by"] == str(auth_db.ids["operator"])
    assert ticket["resolved_at"] is None
    path = f"{ROOT}/{ticket['id']}"
    edited = auth_db.client.patch(
        path,
        headers=owner,
        json={
            "expected_version": 1,
            "title": "Reproduced failure",
            "logs": None,
            "occurred_at": None,
        },
    )
    assert edited.status_code == 200
    ticket = edited.json()
    assert ticket["version"] == 2 and ticket["logs"] is None and ticket["occurred_at"] is None
    ticket = move(auth_db, owner, ticket, "IN_PROGRESS").json()
    failed = verify(auth_db, owner, ticket, False)
    assert failed.status_code == 201
    ticket = failed.json()
    assert ticket["status"] == "IN_PROGRESS" and ticket["resolved_by"] is None
    assert move(auth_db, owner, ticket, "CLOSED").status_code == 409
    resolved = verify(auth_db, owner, ticket, True)
    assert resolved.status_code == 201
    ticket = resolved.json()
    assert ticket["status"] == "RESOLVED" and ticket["resolved_at"] is not None
    assert ticket["resolved_by"] == str(auth_db.ids["operator"])
    assert (
        auth_db.client.patch(
            path,
            headers=owner,
            json={
                "expected_version": ticket["version"],
                "title": "new",
            },
        ).status_code
        == 409
    )
    closed = move(auth_db, owner, ticket, "CLOSED")
    assert closed.status_code == 200
    ticket = closed.json()
    assert ticket["closed_at"] and ticket["version"] == 6
    for target in ("PENDING", "IN_PROGRESS", "RESOLVED", "CLOSED"):
        assert move(auth_db, owner, ticket, target).status_code == 409
    assert verify(auth_db, owner, ticket, True).status_code == 409
    history = auth_db.client.get(path + "/history", headers=owner).json()
    assert history["total"] == 6
    assert [r["ticket_version"] for r in history["items"]] == list(range(1, 7))
    assert [r["action"] for r in history["items"]] == [
        "CREATED",
        "UPDATED",
        "STARTED",
        "VERIFIED",
        "RESOLVED",
        "CLOSED",
    ]
    assert history["items"][1]["changed_fields"] == ["logs", "occurred_at", "title"]
    evidence = auth_db.client.get(path + "/verifications", headers=owner).json()
    assert [r["is_successful"] for r in evidence["items"]] == [False, True]
    assert [r["ticket_version"] for r in evidence["items"]] == [4, 5]
    assert (
        auth_db.client.get(path + "/history?limit=2&offset=2", headers=owner).json()["items"]
        == history["items"][2:4]
    )
    assert (
        auth_db.client.get(path + "/verifications?limit=1&offset=1", headers=owner).json()["items"]
        == evidence["items"][1:]
    )


@pytest.mark.parametrize("stage", ["edit", "start", "verify", "close"])
def test_stale_retry_cannot_duplicate_history_or_evidence(
    auth_db: AuthDatabase,
    owner: dict,
    stage: str,
) -> None:
    ticket = create(auth_db, owner)
    if stage in {"verify", "close"}:
        ticket = move(auth_db, owner, ticket, "IN_PROGRESS").json()
    if stage == "close":
        ticket = verify(auth_db, owner, ticket, True).json()
    if stage == "edit":

        def call():
            return auth_db.client.patch(
                f"{ROOT}/{ticket['id']}",
                headers=owner,
                json={
                    "expected_version": ticket["version"],
                    "title": "changed",
                },
            )
    elif stage == "verify":

        def call():
            return verify(auth_db, owner, ticket, False)
    else:

        def call():
            return move(auth_db, owner, ticket, "CLOSED" if stage == "close" else "IN_PROGRESS")

    assert call().status_code in {200, 201}
    assert call().status_code == 409
    history = auth_db.client.get(f"{ROOT}/{ticket['id']}/history", headers=owner).json()
    assert history["total"] == ticket["version"] + 1


def test_owner_scope_and_administrator_read_only(auth_db: AuthDatabase, owner: dict) -> None:
    ticket = create(auth_db, owner)
    with auth_db.sessions() as session:
        other = User(
            username=f"other_{uuid4().hex}",
            role="operator",
            is_active=True,
            password_hash="not-a-login-hash",
        )
        session.add(other)
        session.commit()
        from app.core.security import create_access_token

        token = create_access_token(other.id, auth_db.settings)
    outsider = {"Authorization": f"Bearer {token}"}
    path = f"{ROOT}/{ticket['id']}"
    for suffix in ("", "/history", "/verifications"):
        assert auth_db.client.get(path + suffix, headers=outsider).status_code == 404
    assert auth_db.client.get(ROOT, headers=outsider).json()["total"] == 0
    assert (
        auth_db.client.patch(
            path, headers=outsider, json={"expected_version": 1, "title": "bad"}
        ).status_code
        == 404
    )
    assert move(auth_db, outsider, ticket, "IN_PROGRESS").status_code == 404
    assert verify(auth_db, outsider, ticket, True).status_code == 404
    admin = auth_db.header("admin")
    assert auth_db.client.get(path, headers=admin).status_code == 200
    assert auth_db.client.get(path + "/history", headers=admin).status_code == 200
    assert auth_db.client.get(path + "/verifications", headers=admin).status_code == 200
    assert auth_db.client.get(ROOT, headers=admin).json()["total"] == 1
    assert (
        auth_db.client.post(
            ROOT, headers=admin, json={"title": "t", "service_name": "s", "description": "d"}
        ).status_code
        == 403
    )
    assert (
        auth_db.client.patch(
            path, headers=admin, json={"expected_version": 1, "title": "bad"}
        ).status_code
        == 403
    )
    assert move(auth_db, admin, ticket, "IN_PROGRESS").status_code == 403
    assert verify(auth_db, admin, ticket, True).status_code == 403
    reviewer = auth_db.header("reviewer")
    for suffix in ("", "/history", "/verifications"):
        assert auth_db.client.get(path + suffix, headers=reviewer).status_code == 403
    assert auth_db.client.get(ROOT, headers=reviewer).status_code == 403


@pytest.mark.parametrize("suffix", ["", "/history", "/verifications"])
def test_missing_ticket_and_unauthenticated(
    auth_db: AuthDatabase, owner: dict, suffix: str
) -> None:
    path = f"{ROOT}/{uuid4()}{suffix}"
    assert auth_db.client.get(path).status_code == 401
    assert auth_db.client.get(path, headers=owner).status_code == 404


def test_filters_pagination_and_literal_wildcards(auth_db: AuthDatabase, owner: dict) -> None:
    first = create(auth_db, owner, severity="HIGH")
    create(auth_db, owner, title="Other failure", service_name="search", severity="LOW")
    for query in (
        "severity=HIGH",
        "service_name=payments",
        "q=50%25_",
        "status=PENDING&severity=HIGH",
    ):
        response = auth_db.client.get(ROOT + "?" + query, headers=owner)
        assert response.status_code == 200
        assert [row["id"] for row in response.json()["items"]] == [first["id"]]
        assert "logs" not in response.json()["items"][0]
    rows = auth_db.client.get(ROOT, headers=owner).json()
    page = auth_db.client.get(ROOT + "?limit=1&offset=1", headers=owner).json()
    assert page["total"] == 2 and page["items"] == rows["items"][1:]
    assert auth_db.client.get(ROOT + "?offset=5", headers=owner).json()["items"] == []
    assert auth_db.client.get(ROOT + "?status=CLOSED", headers=owner).json()["total"] == 0


@pytest.mark.parametrize(
    "query", ["limit=0", "limit=101", "offset=-1", "offset=10001", "status=BAD", "q="]
)
def test_list_rejects_unbounded_or_invalid_queries(
    auth_db: AuthDatabase, owner: dict, query: str
) -> None:
    assert auth_db.client.get(ROOT + "?" + query, headers=owner).status_code == 422


def test_no_unverified_resolution_and_close_guard(auth_db: AuthDatabase, owner: dict) -> None:
    ticket = create(auth_db, owner)
    assert verify(auth_db, owner, ticket, True).status_code == 409
    assert move(auth_db, owner, ticket, "RESOLVED").status_code == 409
    ticket = move(auth_db, owner, ticket, "IN_PROGRESS").json()
    assert move(auth_db, owner, ticket, "RESOLVED").status_code == 409
    # A raw, inconsistent historical state must not bypass the evidence guard.
    with auth_db.sessions() as session:
        row = session.get(Ticket, UUID(ticket["id"]))
        row.status, row.resolved_by = "RESOLVED", auth_db.ids["operator"]
        row.resolved_at = row.created_at
        session.commit()
    ticket["status"] = "RESOLVED"
    assert move(auth_db, owner, ticket, "CLOSED").status_code == 409


def test_failed_history_insert_rolls_back_ticket_and_verification(
    auth_db: AuthDatabase, owner: dict
) -> None:
    ticket = move(auth_db, owner, create(auth_db, owner), "IN_PROGRESS").json()

    def invalidate_history(mapper, connection, target):
        if target.action == "RESOLVED":
            target.note = ""  # Force an actual PostgreSQL check-constraint failure.

    event.listen(TicketHistory, "before_insert", invalidate_history)
    try:
        response = verify(auth_db, owner, ticket, True)
    finally:
        event.remove(TicketHistory, "before_insert", invalidate_history)
    assert response.status_code == 503
    assert response.json() == {"detail": "Service temporarily unavailable"}
    actual = auth_db.client.get(f"{ROOT}/{ticket['id']}", headers=owner).json()
    assert (actual["status"], actual["version"], actual["resolved_at"]) == ("IN_PROGRESS", 2, None)
    assert (
        auth_db.client.get(f"{ROOT}/{ticket['id']}/verifications", headers=owner).json()["total"]
        == 0
    )
    assert auth_db.client.get(f"{ROOT}/{ticket['id']}/history", headers=owner).json()["total"] == 2


@pytest.mark.parametrize(
    ("field", "value", "sqlstate"),
    [
        ("status", "UNKNOWN", "23514"),
        ("severity", "URGENT", "23514"),
        ("version", 0, "23514"),
        ("title", " ", "23514"),
        ("description", "", "23514"),
        ("logs", "x" * 20001, "23514"),
        ("status", "RESOLVED", "23514"),
        ("created_by", uuid4(), "23503"),
        ("description", None, "23502"),
    ],
)
def test_ticket_database_constraints(
    auth_db: AuthDatabase, owner: dict, field: str, value, sqlstate: str
) -> None:
    ticket = create(auth_db, owner)
    with auth_db.sessions() as session:
        with pytest.raises(IntegrityError) as error:
            with session.begin_nested():
                row = session.get(Ticket, UUID(ticket["id"]))
                setattr(row, field, value)
                session.flush()
        assert error.value.orig.sqlstate == sqlstate
        assert session.scalar(text("SELECT 1")) == 1


def test_evidence_uniqueness_and_restrict_user_fk(auth_db: AuthDatabase, owner: dict) -> None:
    ticket = move(auth_db, owner, create(auth_db, owner), "IN_PROGRESS").json()
    ticket = verify(auth_db, owner, ticket, False).json()
    with auth_db.sessions() as session:
        with pytest.raises(IntegrityError) as error:
            with session.begin_nested():
                session.add(
                    TicketVerification(
                        ticket_id=UUID(ticket["id"]),
                        recorded_by=auth_db.ids["operator"],
                        ticket_version=ticket["version"],
                        is_successful=True,
                        summary="duplicate",
                    )
                )
                session.flush()
        assert error.value.orig.sqlstate == "23505"
        assert session.scalar(select(func.count()).select_from(TicketVerification)) == 1
        assert session.scalar(select(func.count()).select_from(TicketHistory)) == 3
