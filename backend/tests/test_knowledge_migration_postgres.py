"""Exercise the actual published 0004/0005 migration code in fresh disposable schemas."""

import importlib.util
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.db.session import create_db_engine
from app.models import Base, User

pytestmark = pytest.mark.postgres


def load(name):
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / name
    spec = importlib.util.spec_from_file_location("migration_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("occupied", [False, True])
def test_1024_migration_preserves_existing_index(
    postgres_settings, fixture_password_hash, occupied
):
    schema = "m3_migration_" + uuid4().hex
    engine = create_db_engine(postgres_settings)
    try:
        with engine.begin() as conn:
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        with engine.begin() as conn:
            conn.execute(text(f'SET LOCAL search_path TO "{schema}",public'))
            User.__table__.create(conn.execution_options(schema_translate_map={None: schema}))
            with Operations.context(
                MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            ):
                load("0004_create_knowledge.py").upgrade()
            if occupied:
                ids = {key: uuid4() for key in ("user", "doc", "version", "chunk")}
                conn.execute(
                    text(
                        "INSERT INTO users(id,username,password_hash,role,is_active) "
                        "VALUES(:user,'synthetic_migration',:hash,'admin',true)"
                    ),
                    {**ids, "hash": fixture_password_hash},
                )
                conn.execute(
                    text(
                        "INSERT INTO knowledge_documents(id,title,created_by) "
                        "VALUES(:doc,'Synthetic',:user)"
                    ),
                    ids,
                )
                conn.execute(
                    text(
                        "INSERT INTO knowledge_document_versions(id,document_id,version_number,"
                        "original_filename,storage_key,content_sha256,mime_type,file_size) VALUES "
                        "(:version,:doc,1,'x.txt',:key,:hash,'text/plain',1)"
                    ),
                    {**ids, "key": "a" * 32, "hash": "b" * 64},
                )
                conn.execute(
                    text(
                        "INSERT INTO knowledge_chunks(id,version_id,chunk_index,content,"
                        "content_hash,embedding) "
                        "VALUES(:chunk,:version,0,'x',:hash,CAST(:vector AS vector))"
                    ),
                    {**ids, "hash": "c" * 64, "vector": "[" + ",".join(["1"] + ["0"] * 511) + "]"},
                )
            with Operations.context(
                MigrationContext.configure(conn, opts={"target_metadata": Base.metadata})
            ):
                if occupied:
                    with pytest.raises(RuntimeError, match="empty, idle index"):
                        load("0005_embedding_api_1024.py").upgrade()
                    assert (
                        conn.execute(
                            text("SELECT vector_dims(embedding) FROM knowledge_chunks")
                        ).scalar_one()
                        == 512
                    )
                else:
                    load("0005_embedding_api_1024.py").upgrade()
                    assert (
                        conn.execute(
                            text(
                                "SELECT format_type(atttypid,atttypmod) FROM pg_attribute "
                                "WHERE attrelid='knowledge_chunks'::regclass "
                                "AND attname='embedding'"
                            )
                        ).scalar_one()
                        == "vector(1024)"
                    )
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
