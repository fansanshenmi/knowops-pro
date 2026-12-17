"""Move empty knowledge indexes to the user-approved 1024-dimensional API model.

Never pad, truncate, delete, or silently relabel an existing published index.
"""

import sqlalchemy as sa
from alembic import op

revision = "0005_embedding_api_1024"
down_revision = "0004_create_knowledge"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "LOCK TABLE knowledge_documents, knowledge_document_versions, background_jobs, "
        "knowledge_chunks IN ACCESS EXCLUSIVE MODE"
    )
    occupied = (
        op.get_bind()
        .execute(
            sa.text("""
        SELECT EXISTS(SELECT 1 FROM knowledge_chunks)
        OR EXISTS(SELECT 1 FROM knowledge_document_versions
                  WHERE status IN ('PROCESSING','COMPLETED') OR chunk_count <> 0)
        OR EXISTS(SELECT 1 FROM knowledge_documents WHERE active_version_id IS NOT NULL)
        OR EXISTS(SELECT 1 FROM background_jobs WHERE status = 'RUNNING')
    """)
        )
        .scalar_one()
    )
    if occupied:
        raise RuntimeError(
            "1024 migration requires an empty, idle index; preserve existing indexes "
            "and obtain an approved reindex plan"
        )
    op.execute("ALTER TABLE knowledge_chunks ALTER COLUMN embedding TYPE vector(1024)")
    op.drop_constraint(
        op.f("ck_knowledge_document_versions_dimension_fixed"),
        "knowledge_document_versions",
        type_="check",
    )
    op.execute(
        "UPDATE knowledge_document_versions SET embedding_dimension=1024, "
        "embedding_model='text-embedding-v4'"
    )
    op.alter_column("knowledge_document_versions", "embedding_dimension", server_default="1024")
    op.alter_column(
        "knowledge_document_versions", "embedding_model", server_default="text-embedding-v4"
    )
    op.create_check_constraint(
        op.f("ck_knowledge_document_versions_dimension_fixed"),
        "knowledge_document_versions",
        "embedding_dimension = 1024",
    )


def downgrade() -> None:
    raise RuntimeError("Index model downgrade requires an approved reindex/recovery plan")
