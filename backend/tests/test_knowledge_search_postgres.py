from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.knowledge.embedding import PIPELINE
from app.knowledge.parsing import chunks, parse
from app.knowledge.storage import FileStore
from app.models import User
from app.models.knowledge import BackgroundJob, KnowledgeChunk, KnowledgeDocument, KnowledgeVersion
from app.schemas.knowledge import SearchRequest
from app.services.knowledge import add_version, delete_document
from app.services.knowledge_search import search
from app.tasks.jobs import claim_job, publish

pytestmark = pytest.mark.postgres


class QueryVector:
    def encode(self, *args, **kwargs):
        return [[1.0] + [0.0] * 1023]


@pytest.fixture
def indexed(auth_db, tmp_path):
    db = auth_db
    db.settings.knowledge_storage_path = tmp_path
    data = []
    for index in range(2):
        store = FileStore(tmp_path)
        stored = store.save(
            UploadFile(filename="x.txt", file=BytesIO(f"Synthetic {index}".encode()))
        )
        with db.sessions() as session:
            row = add_version(session, db.ids["admin"], stored, store, title=f"Source {index}")
        claim = claim_job(db.sessions, row["job_id"], db.settings)
        pieces = chunks(parse(tmp_path / stored.key, "text/plain"))
        vector = [0.0] * 1024
        vector[index] = 1.0
        publish(db.sessions, claim, pieces, [vector], db.settings.embedding_model, PIPELINE)
        data.append(row)
    return db, data


def test_exact_cosine_active_scope_and_deletion(indexed):
    db, data = indexed
    with db.sessions() as session:
        user = session.get(User, db.ids["operator"])
        result = search(
            session, user, SearchRequest(query="test", top_k=1), db.settings, QueryVector()
        )
        assert result[0]["document_id"] == data[0]["document_id"]
        assert result[0]["distance"] == pytest.approx(0.0)
        assert result[0]["content"] == "Synthetic 0"
        assert (
            search(
                session,
                user,
                SearchRequest(query="test", document_ids=[]),
                db.settings,
                QueryVector(),
            )
            == []
        )
        delete_document(session, data[0]["document_id"])
        result = search(session, user, SearchRequest(query="test"), db.settings, QueryVector())
        assert all(row["document_id"] != data[0]["document_id"] for row in result)


def test_failed_new_version_preserves_old_search(indexed):
    db, data = indexed
    store = FileStore(db.settings.knowledge_storage_path)
    stored = store.save(UploadFile(filename="x.txt", file=BytesIO(b"new unfinished source")))
    with db.sessions() as session:
        row = add_version(
            session, db.ids["admin"], stored, store, document_id=data[0]["document_id"]
        )
        session.get(KnowledgeVersion, row["version_id"]).status = "FAILED"
        session.commit()
        user = session.get(User, db.ids["operator"])
        result = search(
            session, user, SearchRequest(query="test", top_k=1), db.settings, QueryVector()
        )
        assert result[0]["version_number"] == 1
        assert result[0]["content"] == "Synthetic 0"


def test_bilingual_rerank_keeps_document_scope_and_distance(indexed):
    db, data = indexed
    store = FileStore(db.settings.knowledge_storage_path)
    stored = store.save(UploadFile(filename="probe.txt", file=BytesIO(b"Probe URL path")))
    with db.sessions() as session:
        row = add_version(session, db.ids["admin"], stored, store, title="Probe")
    claim = claim_job(db.sessions, row["job_id"], db.settings)
    pieces = chunks(parse(store.path(stored.key), stored.mime))
    vector = [0.9, 0.19**0.5] + [0.0] * 1022
    publish(db.sessions, claim, pieces, [vector], db.settings.embedding_model, PIPELINE)
    with db.sessions() as session:
        user = session.get(User, db.ids["operator"])
        request = SearchRequest(query="探针路径", top_k=1)
        hits = search(session, user, request, db.settings, QueryVector())
        assert hits[0]["content"] == "Probe URL path"
        assert hits[0]["distance"] == pytest.approx(0.1, abs=1e-6)
        assert "matches" not in hits[0]
        request.document_ids = [data[0]["document_id"]]
        hits = search(session, user, request, db.settings, QueryVector())
        assert hits[0]["content"] == "Synthetic 0"
        request.document_ids = [data[1]["document_id"]]
        assert search(session, user, request, db.settings, QueryVector()) == []


def test_reviewer_denied_before_embedding(indexed):
    db, _ = indexed
    with db.sessions() as session, pytest.raises(HTTPException) as error:
        search(
            session,
            session.get(User, db.ids["reviewer"]),
            SearchRequest(query="test"),
            db.settings,
            QueryVector(),
        )
    assert error.value.status_code == 403


def test_database_insert_failure_rolls_back_all(indexed):
    db, data = indexed
    store = FileStore(db.settings.knowledge_storage_path)
    stored = store.save(UploadFile(filename="x.txt", file=BytesIO(b"new source")))
    with db.sessions() as session:
        row = add_version(
            session, db.ids["admin"], stored, store, document_id=data[0]["document_id"]
        )
    claim = claim_job(db.sessions, row["job_id"], db.settings)
    piece = chunks(parse(store.path(stored.key), "text/plain"))[0]
    # Actual PostgreSQL UNIQUE violation at flush, after scheduling all version writes.
    with pytest.raises(IntegrityError):
        publish(
            db.sessions,
            claim,
            [piece, piece],
            [[1.0] + [0.0] * 1023] * 2,
            db.settings.embedding_model,
            PIPELINE,
        )
    with db.sessions() as session:
        assert (
            session.get(KnowledgeDocument, claim.document_id).active_version_id
            == data[0]["version_id"]
        )
        assert session.get(KnowledgeVersion, claim.version_id).status == "PROCESSING"
        assert not session.scalars(
            select(KnowledgeChunk).where(KnowledgeChunk.version_id == claim.version_id)
        ).all()
        assert session.get(BackgroundJob, claim.job_id).status == "RUNNING"


@pytest.mark.parametrize("role", ["operator", "reviewer"])
def test_retry_remains_admin_only(auth_db, role):
    response = auth_db.client.post(
        "/api/v1/knowledge/documents/00000000-0000-0000-0000-000000000001/retry",
        headers=auth_db.header(role),
    )
    assert response.status_code == 403
