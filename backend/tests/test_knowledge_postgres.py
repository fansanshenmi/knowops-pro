"""Real database, HTTP and constraint checks, isolated by the existing rollback fixture."""

from uuid import UUID

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.models.knowledge import BackgroundJob, KnowledgeDocument, KnowledgeVersion

pytestmark = pytest.mark.postgres


def upload(db, role="admin", document=None, data=b"# Knowledge\nExample source"):
    url = "/api/v1/knowledge/documents" + (f"/{document}/versions" if document else "")
    return db.client.post(
        url,
        headers=db.header(role),
        data={} if document else {"title": "Example"},
        files={"file": ("example.md", data, "text/markdown")},
    )


@pytest.fixture
def knowledge_db(auth_db, tmp_path):
    auth_db.settings.knowledge_storage_path = tmp_path
    yield auth_db


@pytest.mark.parametrize("role", ["operator", "reviewer"])
def test_knowledge_roles(knowledge_db, role):
    assert upload(knowledge_db, role).status_code == 403
    assert (
        knowledge_db.client.get(
            "/api/v1/knowledge/documents", headers=knowledge_db.header(role)
        ).status_code
        == 403
    )


def test_knowledge_roundtrip(knowledge_db):
    db = knowledge_db
    result = upload(db)
    assert result.status_code == 202
    data = result.json()
    assert data["status"] == "PENDING" and data["version_number"] == 1
    doc = data["document_id"]
    with db.sessions() as session:
        version = session.get(KnowledgeVersion, UUID(data["version_id"]))
        job = session.get(BackgroundJob, UUID(data["job_id"]))
        assert job.resource_id == version.id and job.status == "PENDING"
        assert (
            (db.settings.knowledge_storage_path / version.storage_key)
            .read_bytes()
            .startswith(b"# Knowledge")
        )
    second = upload(db, document=doc)
    assert second.status_code == 202 and second.json()["version_number"] == 2
    detail = db.client.get(f"/api/v1/knowledge/documents/{doc}", headers=db.header("admin"))
    assert detail.status_code == 200
    assert len(detail.json()["versions"]) == 2
    assert detail.json()["active_version_id"] is None
    assert detail.json()["target_version_id"] == second.json()["version_id"]
    listing = db.client.get(
        "/api/v1/knowledge/documents?status=PENDING", headers=db.header("admin")
    )
    assert listing.status_code == 200 and listing.json()["total"] == 1
    assert (
        db.client.delete(
            f"/api/v1/knowledge/documents/{doc}", headers=db.header("admin")
        ).status_code
        == 204
    )
    assert upload(db, document=doc).status_code == 404
    assert (
        db.client.get(f"/api/v1/knowledge/documents/{doc}", headers=db.header("admin")).status_code
        == 404
    )
    assert len(list(db.settings.knowledge_storage_path.iterdir())) == 2


@pytest.mark.parametrize("field", ["active_version_id", "target_version_id"])
def test_cross_document_pointer_rejected(knowledge_db, field):
    db = knowledge_db
    first = upload(db).json()
    second = upload(db).json()
    with db.sessions() as session, pytest.raises(IntegrityError), session.begin_nested():
        session.execute(
            text(f"UPDATE knowledge_documents SET {field} = :version WHERE id = :id"),
            {"version": UUID(second["version_id"]), "id": UUID(first["document_id"])},
        )


def test_unique_job_and_version(knowledge_db):
    data = upload(knowledge_db).json()
    with knowledge_db.sessions() as session, pytest.raises(IntegrityError), session.begin_nested():
        session.add(BackgroundJob(resource_id=UUID(data["version_id"])))
        session.flush()
    with knowledge_db.sessions() as session, pytest.raises(IntegrityError), session.begin_nested():
        row = session.get(KnowledgeVersion, UUID(data["version_id"]))
        row.version_number = 0
        session.flush()


def test_invalid_upload_leaves_no_rows(knowledge_db):
    assert upload(knowledge_db, data=b"\x00invalid").status_code == 415
    with knowledge_db.sessions() as session:
        assert session.scalar(select(func.count()).select_from(KnowledgeDocument)) == 0
    assert not list(knowledge_db.settings.knowledge_storage_path.iterdir())


def test_anonymous_and_disabled(knowledge_db):
    db = knowledge_db
    assert db.client.get("/api/v1/knowledge/documents").status_code == 401
    header = db.header("admin")
    with db.sessions() as session:
        from app.models import User

        session.get(User, db.ids["admin"]).is_active = False
        session.commit()
    assert db.client.get("/api/v1/knowledge/documents", headers=header).status_code == 401


def test_failed_commit_cleans_source(knowledge_db, monkeypatch):
    from app.knowledge.storage import FileStore, StoredFile
    from app.services.knowledge import add_version

    db = knowledge_db
    key = "a" * 32
    (db.settings.knowledge_storage_path / key).write_bytes(b"hello")
    with db.sessions() as session:

        def fail():
            raise RuntimeError("Injected before commit")

        monkeypatch.setattr(session, "commit", fail)
        with pytest.raises(RuntimeError):
            add_version(
                session,
                db.ids["admin"],
                StoredFile(key, "x.txt", "b" * 64, 5, "text/plain"),
                FileStore(db.settings.knowledge_storage_path),
                title="fail",
            )
    assert not list(db.settings.knowledge_storage_path.iterdir())


def test_concurrent_http_versions(postgres_settings, fixture_password_hash, tmp_path):
    """Separate connections and real HTTP requests, committed in a disposable test schema."""
    import json
    import socket
    import time
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import asynccontextmanager
    from threading import Barrier, Thread
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from uuid import uuid4

    import uvicorn
    from sqlalchemy.orm import sessionmaker

    from app.core.security import create_access_token
    from app.db.session import create_db_engine
    from app.main import create_app
    from app.models import Base, User

    engine = create_db_engine(postgres_settings)
    schema = "m1_concurrency_" + uuid4().hex
    # Only objects created by THIS test are removed; public and pre-existing data are untouched.
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    isolated = engine.execution_options(schema_translate_map={None: schema})
    sessions = sessionmaker(bind=isolated, expire_on_commit=False)
    try:
        Base.metadata.create_all(isolated)
        user_id, doc_id = uuid4(), uuid4()
        with sessions() as session:
            session.add(
                User(
                    id=user_id,
                    username="concurrent_admin",
                    role="admin",
                    password_hash=fixture_password_hash,
                    is_active=True,
                )
            )
            session.flush()
            session.add(KnowledgeDocument(id=doc_id, title="concurrent", created_by=user_id))
            session.commit()
        config = postgres_settings.model_copy(update={"knowledge_storage_path": tmp_path})
        application = create_app(config)
        original_lifespan = application.router.lifespan_context

        @asynccontextmanager
        async def isolated_lifespan(app):
            async with original_lifespan(app):
                app.state.session_factory = sessions
                yield

        application.router.lifespan_context = isolated_lifespan
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            address = f"http://127.0.0.1:{listener.getsockname()[1]}"
            server = uvicorn.Server(
                uvicorn.Config(application, log_level="error", access_log=False)
            )
            thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 10
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert server.started, "Temporary HTTP server must start"
                token = create_access_token(user_id, config)
                barrier = Barrier(2)

                def request(method, path, data=None, content_type=None, authenticated=True):
                    headers = {"Authorization": f"Bearer {token}"} if authenticated else {}
                    if content_type:
                        headers["Content-Type"] = content_type
                    req = Request(address + path, data=data, method=method, headers=headers)
                    try:
                        with urlopen(req, timeout=15) as response:
                            body = response.read()
                            return response.status, json.loads(body) if body else None
                    except HTTPError as error:
                        return error.code, None

                assert request("GET", "/api/v1/knowledge/documents", authenticated=False)[0] == 401
                boundary = "knowops-m1-live"
                body = (
                    f"--{boundary}\r\nContent-Disposition: form-data; "
                    'name="file"; filename="x.txt"\r\nContent-Type: text/plain\r\n\r\n'
                    f"concurrent source\r\n--{boundary}--\r\n"
                ).encode()

                def send():
                    barrier.wait(timeout=10)
                    return request(
                        "POST",
                        f"/api/v1/knowledge/documents/{doc_id}/versions",
                        body,
                        f"multipart/form-data; boundary={boundary}",
                    )

                with ThreadPoolExecutor(max_workers=2) as pool:
                    responses = list(pool.map(lambda _: send(), range(2)))
                assert [status for status, _ in responses] == [202, 202]
                assert sorted(data["version_number"] for _, data in responses) == [1, 2]
                with sessions() as session:
                    document = session.get(KnowledgeDocument, doc_id)
                    assert document.version_counter == 2
                    target = session.get(KnowledgeVersion, document.target_version_id)
                    assert target.version_number == 2
                    assert session.scalar(select(func.count()).select_from(BackgroundJob)) == 2
                status, detail = request("GET", f"/api/v1/knowledge/documents/{doc_id}")
                assert status == 200 and len(detail["versions"]) == 2
                assert request("DELETE", f"/api/v1/knowledge/documents/{doc_id}")[0] == 204
                assert request("GET", f"/api/v1/knowledge/documents/{doc_id}")[0] == 404
            finally:
                server.should_exit = True
                thread.join(timeout=10)
                assert not thread.is_alive(), "Temporary HTTP server must stop"
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        engine.dispose()


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE knowledge_document_versions SET status='UNKNOWN' WHERE id=:id",
        "UPDATE knowledge_document_versions SET file_size=5242881 WHERE id=:id",
        "UPDATE knowledge_document_versions SET embedding_dimension=511 WHERE id=:id",
        "UPDATE knowledge_document_versions SET chunk_count=-1 WHERE id=:id",
        "UPDATE knowledge_document_versions SET status='COMPLETED' WHERE id=:id",
        "UPDATE knowledge_document_versions SET content_sha256='invalid' WHERE id=:id",
        "UPDATE knowledge_document_versions SET mime_type='application/octet-stream' WHERE id=:id",
        "UPDATE knowledge_document_versions SET version_number=NULL WHERE id=:id",
        "UPDATE knowledge_document_versions SET "
        "document_id='00000000-0000-0000-0000-000000000000' WHERE id=:id",
    ],
)
def test_version_constraints(knowledge_db, sql):
    data = upload(knowledge_db).json()
    with knowledge_db.sessions() as session, pytest.raises(IntegrityError), session.begin_nested():
        session.execute(text(sql), {"id": UUID(data["version_id"])})


def test_active_preserved_and_sources_immutable(knowledge_db):
    from datetime import UTC, datetime

    db = knowledge_db
    first = upload(db).json()
    with db.sessions() as session:
        document = session.get(KnowledgeDocument, UUID(first["document_id"]))
        version = session.get(KnowledgeVersion, UUID(first["version_id"]))
        version.status = "COMPLETED"
        version.chunk_count = 1
        version.completed_at = datetime.now(UTC)
        document.active_version_id = version.id
        key = version.storage_key
        original = (db.settings.knowledge_storage_path / key).read_bytes()
        session.commit()
    second = upload(db, document=first["document_id"], data=b"second version")
    assert second.status_code == 202
    with db.sessions() as session:
        document = session.get(KnowledgeDocument, UUID(first["document_id"]))
        assert str(document.active_version_id) == first["version_id"]
        assert str(document.target_version_id) == second.json()["version_id"]
        assert (db.settings.knowledge_storage_path / key).read_bytes() == original


@pytest.mark.parametrize(
    "url", ["?limit=0", "?limit=101", "?offset=-1", "?offset=10001", "?status=UNKNOWN"]
)
def test_list_boundaries(knowledge_db, url):
    assert (
        knowledge_db.client.get(
            "/api/v1/knowledge/documents" + url, headers=knowledge_db.header("admin")
        ).status_code
        == 422
    )


@pytest.mark.parametrize("method,suffix", [("post", "/versions"), ("delete", ""), ("get", "")])
def test_operator_all_writes_and_detail(knowledge_db, method, suffix):
    doc = upload(knowledge_db).json()["document_id"]
    assert (
        getattr(knowledge_db.client, method)(
            f"/api/v1/knowledge/documents/{doc}{suffix}", headers=knowledge_db.header("operator")
        ).status_code
        == 403
    )
