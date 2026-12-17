"""Real independent PostgreSQL connections for ownership and delete/publication races."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi import UploadFile
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.db.session import create_db_engine
from app.knowledge.parsing import chunks, parse
from app.knowledge.storage import FileStore
from app.models import Base, User
from app.models.knowledge import BackgroundJob, KnowledgeDocument
from app.services.knowledge import add_version, delete_document
from app.tasks.jobs import claim_job, publish

pytestmark = pytest.mark.postgres


@pytest.fixture
def concurrent_index(postgres_settings, fixture_password_hash, tmp_path):
    schema = "m4_race_" + uuid4().hex
    base = create_db_engine(postgres_settings)
    with base.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    config = postgres_settings.model_copy(
        update={"db_schema": schema, "knowledge_storage_path": tmp_path}
    )
    engine = create_db_engine(config)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        Base.metadata.create_all(engine.execution_options(schema_translate_map={None: schema}))
        user = uuid4()
        with sessions.begin() as session:
            session.add(
                User(
                    id=user,
                    username="race_admin",
                    role="admin",
                    password_hash=fixture_password_hash,
                    is_active=True,
                )
            )
        store = FileStore(tmp_path)
        stored = store.save(UploadFile(filename="x.txt", file=BytesIO(b"synthetic race evidence")))
        with sessions() as session:
            data = add_version(session, user, stored, store, title="Race fixture")
        yield config, sessions, user, data, chunks(parse(store.path(stored.key), "text/plain"))
    finally:
        engine.dispose()
        with base.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        base.dispose()


def test_two_connections_only_one_lease(concurrent_index):
    config, sessions, _, data, _ = concurrent_index
    barrier = Barrier(2)

    def claim():
        barrier.wait(timeout=10)
        return claim_job(sessions, data["job_id"], config)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: claim(), range(2)))
    assert sum(result is not None for result in results) == 1
    with sessions() as session:
        assert session.get(BackgroundJob, data["job_id"]).attempt_count == 1


def test_delete_publication_race_cannot_resurrect(concurrent_index):
    config, sessions, _, data, pieces = concurrent_index
    claim = claim_job(sessions, data["job_id"], config)
    barrier = Barrier(2)

    def remove():
        barrier.wait(timeout=10)
        with sessions() as session:
            delete_document(session, data["document_id"])

    def finish():
        barrier.wait(timeout=10)
        return publish(sessions, claim, pieces, [[1.0] + [0.0] * 1023], "test", "test")

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = pool.submit(remove), pool.submit(finish)
        left.result(timeout=15)
        right.result(timeout=15)
    with sessions() as session:
        document = session.get(KnowledgeDocument, data["document_id"])
        assert document.deleted_at is not None and document.active_version_id is None


def test_late_old_target_cannot_replace_new(concurrent_index):
    config, sessions, user, data, pieces = concurrent_index
    old = claim_job(sessions, data["job_id"], config)
    store = FileStore(config.knowledge_storage_path)
    stored = store.save(UploadFile(filename="new.txt", file=BytesIO(b"synthetic newer evidence")))
    with sessions() as session:
        newer = add_version(session, user, stored, store, document_id=data["document_id"])
    claim = claim_job(sessions, newer["job_id"], config)
    new_pieces = chunks(parse(store.path(stored.key), "text/plain"))
    assert publish(sessions, claim, new_pieces, [[1.0] + [0.0] * 1023], "test", "test")
    assert not publish(sessions, old, pieces, [[1.0] + [0.0] * 1023], "test", "test")
    with sessions() as session:
        assert (
            session.get(KnowledgeDocument, data["document_id"]).active_version_id
            == newer["version_id"]
        )
