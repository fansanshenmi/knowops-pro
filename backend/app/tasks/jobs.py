"""PostgreSQL job ownership; broker operations never run under database row locks."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, func, or_, select

from app.core.config import Settings
from app.models.knowledge import BackgroundJob, KnowledgeChunk, KnowledgeDocument, KnowledgeVersion


@dataclass(frozen=True)
class Claim:
    job_id: UUID
    token: UUID
    version_id: UUID
    document_id: UUID
    storage_key: str
    mime: str
    sha256: str


def lock_resource(session, identifier):
    resource = session.get(BackgroundJob, identifier)
    if resource is None:
        return None
    version = session.get(KnowledgeVersion, resource.resource_id)
    document = session.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == version.document_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    version = session.scalar(
        select(KnowledgeVersion)
        .where(KnowledgeVersion.id == version.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    job = session.scalar(
        select(BackgroundJob)
        .where(BackgroundJob.id == identifier)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return document, version, job


def clear_lease(job):
    job.lease_token = job.lease_until = None


def terminal(version, job, code):
    job.status, job.last_error_code = "FAILED", code
    clear_lease(job)
    if version.status != "COMPLETED":
        version.status, version.error_code = "FAILED", code


def claim_job(sessions, identifier: UUID, config: Settings) -> Claim | None:
    with sessions.begin() as session:
        rows = lock_resource(session, identifier)
        if rows is None:
            return None
        document, version, job = rows
        now = datetime.now(UTC)
        if job.status in {"SUCCEEDED", "FAILED"}:
            return None
        if job.status == "RUNNING" and job.lease_until > now:
            return None
        if job.status == "RETRY" and job.next_retry_at > now:
            return None
        if document.deleted_at or document.target_version_id != version.id:
            terminal(version, job, "DOCUMENT_DELETED" if document.deleted_at else "SUPERSEDED")
            return None
        if job.attempt_count >= config.knowledge_max_attempts:
            terminal(version, job, "ATTEMPTS_EXHAUSTED")
            return None
        token = uuid4()
        job.status, job.lease_token = "RUNNING", token
        job.lease_until = now + timedelta(seconds=config.knowledge_lease_seconds)
        job.attempt_count += 1
        job.last_error_code = None
        version.status, version.error_code = "PROCESSING", None
        return Claim(
            job.id,
            token,
            version.id,
            document.id,
            version.storage_key,
            version.mime_type,
            version.content_sha256,
        )


def owns(job, token):
    return (
        job.status == "RUNNING"
        and job.lease_token == token
        and job.lease_until is not None
        and job.lease_until > datetime.now(UTC)
    )


def renew(sessions, claim: Claim, config: Settings) -> bool:
    with sessions.begin() as session:
        job = session.scalar(
            select(BackgroundJob).where(BackgroundJob.id == claim.job_id).with_for_update()
        )
        if job is None or not owns(job, claim.token):
            return False
        job.lease_until = datetime.now(UTC) + timedelta(seconds=config.knowledge_lease_seconds)
        return True


def fail(sessions, claim: Claim, config: Settings, code: str, transient: bool = False):
    with sessions.begin() as session:
        document, version, job = lock_resource(session, claim.job_id)
        if not owns(job, claim.token):
            return False
        if transient and job.attempt_count < config.knowledge_max_attempts:
            job.status, job.last_error_code = "RETRY", code
            job.next_retry_at = datetime.now(UTC) + timedelta(
                seconds=min(300, 5 * 2**job.attempt_count)
            )
            clear_lease(job)
            version.status, version.error_code = "PENDING", code
        else:
            terminal(version, job, code)
        return True


def publish(sessions, claim, pieces, vectors, model, pipeline):
    with sessions.begin() as session:
        document, version, job = lock_resource(session, claim.job_id)
        if not owns(job, claim.token):
            return False
        if document.deleted_at or document.target_version_id != version.id:
            terminal(version, job, "DOCUMENT_DELETED" if document.deleted_at else "SUPERSEDED")
            return False
        if version.status != "PROCESSING":
            return False
        if session.scalar(
            select(func.count())
            .select_from(KnowledgeChunk)
            .where(KnowledgeChunk.version_id == version.id)
        ):
            raise ValueError("INDEX_CONFLICT")
        if not pieces or len(pieces) != len(vectors):
            raise ValueError("INDEX_LENGTH")
        import hashlib
        import math

        for piece, vector in zip(pieces, vectors, strict=True):
            if len(vector) != 1024 or not all(math.isfinite(x) for x in vector):
                raise ValueError("VECTOR_DIMENSION")
            if sum(x * x for x in vector) < 1e-12:
                raise ValueError("VECTOR_ZERO")
            session.add(
                KnowledgeChunk(
                    version_id=version.id,
                    chunk_index=piece.index,
                    content=piece.content,
                    content_hash=hashlib.sha256(piece.content.encode()).hexdigest(),
                    page_start=piece.page_start,
                    page_end=piece.page_end,
                    char_start=piece.char_start,
                    char_end=piece.char_end,
                    embedding=vector,
                )
            )
        version.status, version.chunk_count = "COMPLETED", len(pieces)
        version.completed_at = datetime.now(UTC)
        version.error_code = None
        version.embedding_model, version.pipeline_version = model, pipeline
        document.active_version_id = version.id
        document.updated_at = datetime.now(UTC)
        job.status, job.last_error_code = "SUCCEEDED", None
        clear_lease(job)
        return True


def dispatch(sessions, send, config: Settings, limit: int = 50) -> dict:
    now = datetime.now(UTC)
    with sessions.begin() as session:
        due = or_(
            and_(
                BackgroundJob.status.in_(["PENDING", "RETRY", "DISPATCHED"]),
                BackgroundJob.next_retry_at <= now,
            ),
            and_(BackgroundJob.status == "RUNNING", BackgroundJob.lease_until <= now),
        )
        jobs = session.scalars(
            select(BackgroundJob)
            .where(due)
            .order_by(BackgroundJob.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
        ).all()
        identifiers = []
        for job in jobs:
            job.status = "DISPATCHED"
            clear_lease(job)
            # A lost message, crash after marking, or failed broker call becomes due again.
            job.next_retry_at = now + timedelta(seconds=30)
            identifiers.append(job.id)
    sent = 0
    for identifier in identifiers:
        try:
            send(str(identifier))
            sent += 1
        except Exception:
            # Database intent remains. Never log credentials, source, or broker exception text.
            continue
    return {"selected": len(identifiers), "sent": sent}
