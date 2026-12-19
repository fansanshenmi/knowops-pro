"""Two server-bound, read-only tools. No user identifier is accepted from a model."""

from uuid import UUID

from sqlalchemy import select

from app.agent.synthetic import CASES, SCENARIOS, AgentFailure, approved_piece, registered_context
from app.models import DiagnosticRun, KnowledgeChunk, KnowledgeDocument, KnowledgeVersion, User
from app.schemas.knowledge import SearchRequest
from app.services import knowledge_search, tickets


def observe(version, snapshot):
    """Select only relevant local probes against one consistent resource version."""
    probes = {
        "S01": (
            "pool_metrics",
            ("active_connections", "idle_connections", "waiting_requests", "db_capacity"),
        ),
        "S02": ("cache_metrics", ("stale_orders",)),
        "S03": ("health_probe", ("health_check_failures", "request_timeout_ms")),
    }
    name, keys = probes[snapshot["scenario"]]
    metrics = snapshot["metrics"]
    return {
        "version": version,
        "scenario": snapshot["scenario"],
        "logs": snapshot["logs"],
        "healthy": snapshot["healthy"],
        "metrics": {key: metrics[key] for key in keys if key in metrics},
        "probe": name,
    }


def active_user(session, identifier, *, write=False):
    from fastapi import HTTPException

    user = session.get(User, identifier, populate_existing=True)
    if user is None or not user.is_active:
        raise HTTPException(401, "Invalid authentication credentials")
    if user.role not in ({"operator"} if write else {"admin", "operator"}):
        raise HTTPException(403, "Insufficient permissions")
    return user


def valid_evidence(session, evidence, settings, *, lock=False):
    """Revalidate versions and exact chunk text before generation and publication."""
    from app.knowledge.embedding import PIPELINE

    # Publication/review locks documents in stable order; network nodes use read-only checks.
    for item in sorted(evidence, key=lambda value: (value["document_id"], value["chunk_id"])):
        statement = (
            select(KnowledgeChunk, KnowledgeVersion, KnowledgeDocument)
            .join(KnowledgeVersion, KnowledgeChunk.version_id == KnowledgeVersion.id)
            .join(KnowledgeDocument, KnowledgeVersion.document_id == KnowledgeDocument.id)
            .where(KnowledgeChunk.id == UUID(item["chunk_id"]))
        )
        if lock:
            statement = statement.with_for_update(of=KnowledgeDocument)
        row = session.execute(statement).one_or_none()
        if row is None:
            return False
        chunk, version, document = row
        if (
            document.deleted_at is not None
            or document.active_version_id != version.id
            or version.status != "COMPLETED"
            or version.pipeline_version != PIPELINE
            or version.embedding_model != settings.embedding_model
            or version.embedding_dimension != 1024
            or chunk.content != item["content"]
            or str(document.id) != item["document_id"]
            or version.version_number != item["version_number"]
            or any(
                getattr(chunk, key) != item[key]
                for key in ("chunk_index", "page_start", "page_end", "char_start", "char_end")
            )
        ):
            return False
    return bool(evidence)


class Tools:
    def __init__(self, sessions, settings, run_id, embedding=None):
        self.sessions, self.settings, self.run_id = sessions, settings, run_id
        self.embedding = embedding
        if (
            embedding is None
            and settings.diagnostic_llm_backend == "mock"
            and settings.knowledge_embedding_backend != "api"
        ):
            self.embedding = MockEmbedding()

    def call(self, name, state):
        if name not in {"get_ticket_context", "search_knowledge"}:
            raise AgentFailure("TOOL_FORBIDDEN")
        if state.get("tool_calls", 0) >= 2:
            raise AgentFailure("TOOL_BUDGET_EXCEEDED")
        with self.sessions() as session:
            run = session.get(DiagnosticRun, self.run_id)
            user = active_user(session, run.requested_by, write=True)
            ticket = tickets.get_ticket(session, user, run.ticket_id)
            if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
                raise AgentFailure("TICKET_STALE")
            query_id, context = registered_context(ticket)
            if name == "get_ticket_context":
                result = {
                    "ticket_context": context,
                    "retrieval_query_id": query_id,
                    "tool_calls": 1,
                }
                if query_id in SCENARIOS:
                    from app.services.operations import resource

                    version, snapshot = resource(session, ticket)
                    result["observation"] = observe(version, snapshot)
                return result
            rows = knowledge_search.search(
                session,
                user,
                SearchRequest(query=CASES[query_id]["query"], top_k=5),
                self.settings,
                self.embedding,
            )
            evidence = []
            for row in rows:
                # Reject unrelated or modified content rather than sending it to an LLM.
                if not approved_piece(query_id, row["content"]):
                    continue
                evidence.append(
                    {
                        k: str(v) if isinstance(v, UUID) else v
                        for k, v in dict(row).items()
                        if k != "distance"
                    }
                )
                evidence[-1]["document_title"] = CASES[query_id]["source"]
            return {"evidence": evidence, "tool_calls": 2}

    def revalidate(self, evidence):
        with self.sessions() as session:
            run = session.get(DiagnosticRun, self.run_id)
            user = active_user(session, run.requested_by, write=True)
            ticket = tickets.get_ticket(session, user, run.ticket_id)
            if ticket.status == "CLOSED" or ticket.version != run.ticket_version:
                raise AgentFailure("TICKET_STALE")
            return valid_evidence(session, evidence, self.settings)


class MockEmbedding:
    """Nonsemantic integration fixture. Only enabled by the _test-only mock backend."""

    def encode(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]
