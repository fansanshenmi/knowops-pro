"""Short database transactions, with compensating cleanup for source files."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.knowledge.storage import FileStore, StoredFile
from app.models.knowledge import BackgroundJob, KnowledgeDocument, KnowledgeVersion


def document_for_update(session: Session, identifier: UUID) -> KnowledgeDocument:
    row = session.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == identifier, KnowledgeDocument.deleted_at.is_(None))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise HTTPException(404, "Document not found")
    return row


def add_version(
    session: Session,
    user_id: UUID,
    stored: StoredFile,
    store: FileStore,
    document_id: UUID | None = None,
    title: str | None = None,
) -> dict:
    try:
        if document_id is None:
            document = KnowledgeDocument(
                id=uuid4(), title=title, created_by=user_id, version_counter=0
            )
            session.add(document)
            session.flush()
        else:
            document = document_for_update(session, document_id)
        document.version_counter += 1
        version = KnowledgeVersion(
            id=uuid4(),
            document_id=document.id,
            version_number=document.version_counter,
            original_filename=stored.filename,
            storage_key=stored.key,
            content_sha256=stored.sha256,
            mime_type=stored.mime,
            file_size=stored.size,
        )
        session.add(version)
        session.flush()
        document.target_version_id = version.id
        document.updated_at = datetime.now(UTC)
        job = BackgroundJob(id=uuid4(), resource_id=version.id)
        session.add(job)
        session.flush()
        result = dict(
            document_id=document.id,
            version_id=version.id,
            version_number=version.version_number,
            status=version.status,
            job_id=job.id,
        )
        session.commit()
        return result
    except BaseException:
        session.rollback()
        # Commit outcome can be uncertain after connection loss: retain source if referenced
        # or if verification itself is unavailable. The audit reports true orphans later.
        try:
            referenced = session.scalar(
                select(KnowledgeVersion.id).where(KnowledgeVersion.storage_key == stored.key)
            )
        except Exception:
            referenced = True
        if not referenced:
            store.discard(stored.key)
        raise


def delete_document(session: Session, identifier: UUID) -> None:
    document = document_for_update(session, identifier)
    document.deleted_at = datetime.now(UTC)
    document.updated_at = document.deleted_at
    document.active_version_id = None
    document.target_version_id = None
    session.commit()


def list_documents(session: Session, limit: int, offset: int, status: str | None):
    statement = select(KnowledgeDocument).where(KnowledgeDocument.deleted_at.is_(None))
    if status:
        statement = statement.join(
            KnowledgeVersion, KnowledgeDocument.target_version_id == KnowledgeVersion.id
        ).where(KnowledgeVersion.status == status)
    total = session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = session.scalars(
        statement.order_by(KnowledgeDocument.created_at.desc(), KnowledgeDocument.id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return rows, total


def retry_document(session: Session, identifier: UUID):
    document = document_for_update(session, identifier)
    if document.target_version_id is None:
        raise HTTPException(409, "No target version")
    version = session.scalar(
        select(KnowledgeVersion)
        .where(KnowledgeVersion.id == document.target_version_id)
        .with_for_update()
    )
    job = session.scalar(
        select(BackgroundJob).where(BackgroundJob.resource_id == version.id).with_for_update()
    )
    if version.status != "FAILED" or job is None or job.status != "FAILED":
        raise HTTPException(409, "Only failed target jobs can be retried")
    version.status, version.error_code = "PENDING", None
    job.status, job.last_error_code = "PENDING", None
    job.attempt_count = 0
    job.lease_token = job.lease_until = None
    job.next_retry_at = datetime.now(UTC)
    session.commit()
    return dict(
        document_id=document.id,
        version_id=version.id,
        version_number=version.version_number,
        status=version.status,
        job_id=job.id,
    )
