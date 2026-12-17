"""Committed, isolated PostgreSQL fixture for independent connections and workers."""

import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.agent.checkpoint import initialize
from app.agent.synthetic import CASES, FIELDS, ROOT
from app.core.config import Settings
from app.db.session import create_db_engine, create_session_factory
from app.knowledge.embedding import PIPELINE
from app.knowledge.parsing import chunks, parse
from app.models import Base, KnowledgeChunk, KnowledgeDocument, KnowledgeVersion, User
from app.schemas.diagnostic import StartDiagnosis
from app.schemas.tickets import CreateTicket
from app.services import diagnostics, tickets


@pytest.fixture
def diagnostic_db(postgres_settings: Settings, fixture_password_hash):
    schema = "agent_test_" + uuid4().hex
    cp_schema = "agent_cp_" + uuid4().hex
    config = postgres_settings.model_copy(
        update={
            "db_schema": schema,
            "agent_checkpoint_schema": cp_schema,
            "diagnostic_llm_backend": "mock",
            "diagnostic_queue": schema,
            "diagnostic_dispatch_enabled": True,
        }
    )
    base = create_db_engine(postgres_settings)
    with base.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_db_engine(config)
    sessions = create_session_factory(engine)
    try:
        Base.metadata.create_all(engine.execution_options(schema_translate_map={None: schema}))
        initialize(config)
        users = {}
        with sessions.begin() as session:
            for label, role in (
                ("operator", "operator"),
                ("other", "operator"),
                ("admin", "admin"),
                ("reviewer", "reviewer"),
            ):
                user = User(
                    id=uuid4(),
                    username="synthetic_" + label,
                    role=role,
                    is_active=True,
                    password_hash=fixture_password_hash,
                )
                session.add(user)
                users[label] = user
            session.flush()
            for source in ("S01.txt", "S02.md", "D06.txt"):
                doc = KnowledgeDocument(
                    id=uuid4(), title="Synthetic reference", created_by=users["admin"].id
                )
                session.add(doc)
                session.flush()
                version = KnowledgeVersion(
                    id=uuid4(),
                    document_id=doc.id,
                    version_number=1,
                    original_filename=source,
                    storage_key=uuid4().hex,
                    content_sha256=hashlib.sha256((ROOT / source).read_bytes()).hexdigest(),
                    mime_type="text/plain",
                    file_size=(ROOT / source).stat().st_size,
                    status="COMPLETED",
                    embedding_model=config.embedding_model,
                    embedding_dimension=1024,
                    pipeline_version=PIPELINE,
                    chunk_count=1,
                    completed_at=datetime.now(UTC),
                )
                session.add(version)
                session.flush()
                for piece in chunks(parse(ROOT / source, "text/plain")):
                    session.add(
                        KnowledgeChunk(
                            version_id=version.id,
                            chunk_index=piece.index,
                            content=piece.content,
                            content_hash=hashlib.sha256(piece.content.encode()).hexdigest(),
                            char_start=piece.char_start,
                            char_end=piece.char_end,
                            page_start=piece.page_start,
                            page_end=piece.page_end,
                            embedding=[1.0] + [0.0] * 1023,
                        )
                    )
                doc.active_version_id = version.id

        def create(case="pool", owner="operator"):
            with sessions() as session:
                ticket = tickets.create_ticket(
                    session, users[owner], CreateTicket(**{k: CASES[case][k] for k in FIELDS})
                )
                return diagnostics.create(
                    session,
                    users[owner],
                    ticket.id,
                    StartDiagnosis(expected_ticket_version=ticket.version),
                )

        yield SimpleNamespace(config=config, sessions=sessions, users=users, create=create)
    finally:
        engine.dispose()
        # Only newly-created, fixture-owned namespaces are removed, never pre-existing data.
        with base.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{cp_schema}" CASCADE'))
        base.dispose()
