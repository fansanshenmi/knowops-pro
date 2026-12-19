"""Evidence-only retrieval, suitable for future Agent callers; no execution of source text."""

from fastapi import HTTPException
from sqlalchemy import literal, select, union

from app.knowledge.embedding import PIPELINE, ApiEmbedding
from app.knowledge.ranking import concepts, lexical_score, rerank
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeVersion


def search(session, user, data, settings, adapter=None):
    if not user.is_active:
        raise HTTPException(401, "Invalid authentication credentials")
    if user.role not in {"admin", "operator"}:
        raise HTTPException(403, "Insufficient permissions")
    if data.document_ids == []:
        return []
    vector = (
        adapter.encode([data.query])[0]
        if adapter is not None
        else ApiEmbedding(settings).query_vector(data.query)
    )
    rows = candidates(session, data.query, vector, settings, data.document_ids, data.top_k)
    return rerank(data.query, rows, data.top_k)


def candidates(session, query, vector, settings, document_ids, top_k, *, mode="hybrid"):
    """Internal candidate query for the authorized search service and offline evaluation."""
    if mode not in {"hybrid", "keyword", "vector"}:
        raise ValueError("Unknown retrieval mode")
    groups = concepts(query) if mode != "vector" else []
    matches = lexical_score(KnowledgeChunk.content, groups) if groups else literal(0)
    distance = (
        literal(0.0) if mode == "keyword" else KnowledgeChunk.embedding.cosine_distance(vector)
    ).label("distance")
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
            matches.label("matches"),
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
    if document_ids is not None:
        statement = statement.where(KnowledgeDocument.id.in_(document_ids))
    if mode == "keyword":
        statement = statement.where(matches > 0).order_by(matches.desc(), KnowledgeChunk.id)
        return session.execute(statement.limit(top_k)).mappings().all()
    if mode == "vector":
        statement = statement.order_by(distance, KnowledgeChunk.id)
        return session.execute(statement.limit(top_k)).mappings().all()
    eligible = statement.cte("eligible")
    cols = eligible.c
    limit = max(20, top_k * 3)
    nearest = select(cols.chunk_id).order_by(cols.distance, cols.chunk_id).limit(limit)
    candidates = nearest
    if groups:
        keywords = (
            select(cols.chunk_id)
            .where(cols.matches > 0)
            .order_by(cols.matches.desc(), cols.distance, cols.chunk_id)
            .limit(limit)
        )
        candidates = union(nearest, keywords)
    return session.execute(select(eligible).where(cols.chunk_id.in_(candidates))).mappings().all()
