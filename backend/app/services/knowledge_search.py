"""Evidence-only retrieval, suitable for future Agent callers; no execution of source text."""

from fastapi import HTTPException
from sqlalchemy import select

from app.knowledge.embedding import PIPELINE, ApiEmbedding
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeVersion


def search(session, user, data, settings, adapter=None):
    if not user.is_active:
        raise HTTPException(401, "Invalid authentication credentials")
    if user.role not in {"admin", "operator"}:
        raise HTTPException(403, "Insufficient permissions")
    vector = (adapter or ApiEmbedding(settings)).encode([data.query])[0]
    distance = KnowledgeChunk.embedding.cosine_distance(vector).label("distance")
    statement = (
        select(
            KnowledgeDocument.id.label("document_id"),
            KnowledgeDocument.title.label("document_title"),
            KnowledgeVersion.version_number,
            KnowledgeChunk.id.label("chunk_id"),
            KnowledgeChunk.chunk_index,
            KnowledgeChunk.content,
            KnowledgeChunk.page_start,
            KnowledgeChunk.page_end,
            KnowledgeChunk.char_start,
            KnowledgeChunk.char_end,
            distance,
        )
        .join(KnowledgeVersion, KnowledgeVersion.id == KnowledgeDocument.active_version_id)
        .join(KnowledgeChunk, KnowledgeChunk.version_id == KnowledgeVersion.id)
        .where(
            KnowledgeDocument.deleted_at.is_(None),
            KnowledgeVersion.document_id == KnowledgeDocument.id,
            KnowledgeVersion.status == "COMPLETED",
            KnowledgeVersion.embedding_dimension == 1024,
            KnowledgeVersion.embedding_model == settings.embedding_model,
            KnowledgeVersion.pipeline_version == PIPELINE,
        )
    )
    # Current approved knowledge library is shared by Admin and Operator. No Reviewer access.
    if data.document_ids is not None:
        statement = statement.where(KnowledgeDocument.id.in_(data.document_ids))
    return list(
        session.execute(
            statement.order_by(distance, KnowledgeChunk.id).limit(data.top_k)
        ).mappings()
    )
