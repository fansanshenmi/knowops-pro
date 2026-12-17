from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select

from app.knowledge.parsing import chunks, parse
from app.models.knowledge import BackgroundJob, KnowledgeChunk, KnowledgeDocument, KnowledgeVersion
from app.tasks.jobs import claim_job, dispatch, fail, publish, renew
from app.tasks.knowledge import execute

pytestmark = pytest.mark.postgres


@pytest.fixture
def job_data(auth_db, tmp_path):
    auth_db.settings.knowledge_storage_path = tmp_path
    auth_db.settings.knowledge_embedding_backend = "test"
    response = auth_db.client.post(
        "/api/v1/knowledge/documents",
        headers=auth_db.header("admin"),
        data={"title": "合成测试"},
        files={"file": ("x.txt", "合成数据库连接池资料".encode(), "text/plain")},
    )
    assert response.status_code == 202
    return auth_db, response.json()


def test_execute_and_duplicate(job_data):
    db, data = job_data
    identifier = UUID(data["job_id"])
    assert execute(identifier, db.sessions, db.settings) == "PUBLISHED"
    assert execute(identifier, db.sessions, db.settings) == "NOT_CLAIMED"
    with db.sessions() as session:
        version = session.get(KnowledgeVersion, UUID(data["version_id"]))
        assert version.status == "COMPLETED" and version.chunk_count == 1
        assert version.embedding_model == "test-nonsemantic-v1"
        assert len(session.scalars(select(KnowledgeChunk)).all()) == 1


def test_lease_expiry_fences_old_executor(job_data):
    db, data = job_data
    identifier = UUID(data["job_id"])
    first = claim_job(db.sessions, identifier, db.settings)
    assert claim_job(db.sessions, identifier, db.settings) is None
    assert renew(db.sessions, first, db.settings)
    with db.sessions() as session:
        session.get(BackgroundJob, identifier).lease_until = datetime.now(UTC) - timedelta(
            seconds=1
        )
        session.commit()
    second = claim_job(db.sessions, identifier, db.settings)
    assert second.token != first.token
    assert not renew(db.sessions, first, db.settings)
    piece = chunks(parse(db.settings.knowledge_storage_path / first.storage_key, first.mime))
    vectors = [[1.0] + [0.0] * 1023 for _ in piece]
    assert not publish(db.sessions, first, piece, vectors, "test", "test")
    assert publish(db.sessions, second, piece, vectors, "test", "test")


@pytest.mark.parametrize("action", ["delete", "supersede"])
def test_late_result_cannot_publish(job_data, action):
    db, data = job_data
    claim = claim_job(db.sessions, UUID(data["job_id"]), db.settings)
    if action == "delete":
        assert (
            db.client.delete(
                f"/api/v1/knowledge/documents/{data['document_id']}", headers=db.header("admin")
            ).status_code
            == 204
        )
    else:
        assert (
            db.client.post(
                f"/api/v1/knowledge/documents/{data['document_id']}/versions",
                headers=db.header("admin"),
                files={"file": ("new.txt", b"new source", "text/plain")},
            ).status_code
            == 202
        )
    piece = chunks(parse(db.settings.knowledge_storage_path / claim.storage_key, claim.mime))
    assert not publish(db.sessions, claim, piece, [[1.0] + [0.0] * 1023], "test", "test")
    with db.sessions() as session:
        assert session.get(KnowledgeDocument, claim.document_id).active_version_id is None


def test_broker_outage_leaves_dispatch_intent(job_data):
    db, data = job_data

    def unavailable(_):
        raise ConnectionError("synthetic outage")

    assert dispatch(db.sessions, unavailable, db.settings) == {"selected": 1, "sent": 0}
    with db.sessions() as session:
        job = session.get(BackgroundJob, UUID(data["job_id"]))
        assert job.status == "DISPATCHED"
        job.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    sent = []
    assert dispatch(db.sessions, sent.append, db.settings)["sent"] == 1
    assert sent == [data["job_id"]]


def test_retry_and_terminal_limit(job_data):
    db, data = job_data
    for attempt in range(db.settings.knowledge_max_attempts):
        claim = claim_job(db.sessions, UUID(data["job_id"]), db.settings)
        assert claim is not None
        fail(db.sessions, claim, db.settings, "SYNTHETIC_TRANSIENT", transient=True)
        with db.sessions() as session:
            job = session.get(BackgroundJob, claim.job_id)
            assert job.status == ("FAILED" if attempt == 2 else "RETRY")
            job.next_retry_at = datetime.now(UTC) - timedelta(seconds=1)
            session.commit()
    response = db.client.post(
        f"/api/v1/knowledge/documents/{data['document_id']}/retry", headers=db.header("admin")
    )
    assert response.status_code == 202 and response.json()["job_id"] == data["job_id"]


def test_publish_rolls_back_whole_result(job_data):
    db, data = job_data
    claim = claim_job(db.sessions, UUID(data["job_id"]), db.settings)
    pieces = chunks(parse(db.settings.knowledge_storage_path / claim.storage_key, claim.mime))
    from dataclasses import replace

    bad = [pieces[0], replace(pieces[0], index=1)]
    with pytest.raises(ValueError, match="VECTOR_DIMENSION"):
        publish(db.sessions, claim, bad, [[1.0] + [0.0] * 1023, [1.0]], "test", "test")
    with db.sessions() as session:
        assert not session.scalars(select(KnowledgeChunk)).all()
        assert session.get(KnowledgeVersion, claim.version_id).status == "PROCESSING"
