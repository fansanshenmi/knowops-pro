"""Knowledge identities, immutable source versions and durable job intent."""

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class IdentityTime:
    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class KnowledgeDocument(IdentityTime, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        CheckConstraint("version_counter >= 0", name="counter_nonnegative"),
        CheckConstraint("char_length(btrim(title)) BETWEEN 1 AND 200", name="title_length"),
        ForeignKeyConstraint(
            ["id", "active_version_id"],
            ["knowledge_document_versions.document_id", "knowledge_document_versions.id"],
            name="fk_knowledge_active_owner",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["id", "target_version_id"],
            ["knowledge_document_versions.document_id", "knowledge_document_versions.id"],
            name="fk_knowledge_target_owner",
            use_alter=True,
        ),
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    active_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    target_version_id: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    version_counter: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class KnowledgeVersion(IdentityTime, Base):
    __tablename__ = "knowledge_document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version_number", name="uq_knowledge_version_number"),
        UniqueConstraint("document_id", "id", name="uq_knowledge_version_owner"),
        UniqueConstraint("storage_key", name="uq_knowledge_storage_key"),
        CheckConstraint("version_number > 0", name="number_positive"),
        CheckConstraint("file_size > 0 AND file_size <= 5242880", name="file_size_bounds"),
        CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="sha256_format"),
        CheckConstraint("storage_key ~ '^[0-9a-f]{32}$'", name="storage_key_format"),
        CheckConstraint(
            "mime_type IN ('text/plain','text/markdown','application/pdf')", name="mime_allowed"
        ),
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','COMPLETED','FAILED')", name="status_allowed"
        ),
        CheckConstraint("embedding_dimension = 1024", name="dimension_fixed"),
        CheckConstraint("chunk_count >= 0", name="chunks_nonnegative"),
        CheckConstraint(
            "status <> 'COMPLETED' OR (chunk_count > 0 AND completed_at IS NOT NULL)",
            name="completion_evidence",
        ),
    )
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("knowledge_documents.id", ondelete="RESTRICT"), nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(32), nullable=False)
    content_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="PENDING")
    embedding_model: Mapped[str] = mapped_column(
        String(200), nullable=False, server_default="text-embedding-v4"
    )
    embedding_dimension: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1024")
    )
    pipeline_version: Mapped[str] = mapped_column(
        String(100), nullable=False, server_default="knowledge-v1"
    )
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error_code: Mapped[str | None] = mapped_column(String(100))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KnowledgeChunk(IdentityTime, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("version_id", "chunk_index", name="uq_knowledge_chunk_index"),
        CheckConstraint("chunk_index >= 0", name="index_nonnegative"),
        CheckConstraint("length(content) > 0", name="content_nonempty"),
        CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name="hash_format"),
        CheckConstraint(
            "(page_start IS NULL AND page_end IS NULL) OR "
            "(page_start IS NOT NULL AND page_end IS NOT NULL "
            "AND page_start > 0 AND page_end >= page_start)",
            name="page_bounds",
        ),
        CheckConstraint(
            "(char_start IS NULL AND char_end IS NULL) OR "
            "(char_start IS NOT NULL AND char_end IS NOT NULL "
            "AND char_start >= 0 AND char_end > char_start)",
            name="char_bounds",
        ),
    )
    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("knowledge_document_versions.id", ondelete="RESTRICT"), nullable=False
    )
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    page_start: Mapped[int | None] = mapped_column(Integer)
    page_end: Mapped[int | None] = mapped_column(Integer)
    char_start: Mapped[int | None] = mapped_column(Integer)
    char_end: Mapped[int | None] = mapped_column(Integer)
    embedding: Mapped[list[float]] = mapped_column(Vector(1024), nullable=False)


class BackgroundJob(IdentityTime, Base):
    __tablename__ = "background_jobs"
    __table_args__ = (
        UniqueConstraint("job_type", "resource_id", name="uq_background_job_resource"),
        CheckConstraint("job_type = 'INDEX_KNOWLEDGE'", name="type_allowed"),
        CheckConstraint(
            "status IN ('PENDING','DISPATCHED','RUNNING','RETRY','SUCCEEDED','FAILED')",
            name="status_allowed",
        ),
        CheckConstraint("attempt_count >= 0", name="attempt_nonnegative"),
        CheckConstraint(
            "(lease_token IS NULL AND lease_until IS NULL) OR "
            "(lease_token IS NOT NULL AND lease_until IS NOT NULL)",
            name="lease_pair",
        ),
        CheckConstraint("status <> 'RUNNING' OR lease_token IS NOT NULL", name="running_lease"),
    )
    job_type: Mapped[str] = mapped_column(
        String(50), nullable=False, server_default="INDEX_KNOWLEDGE"
    )
    resource_id: Mapped[UUID] = mapped_column(
        ForeignKey("knowledge_document_versions.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    lease_token: Mapped[UUID | None] = mapped_column(PG_UUID(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(100))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
