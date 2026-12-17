from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
)
from sqlalchemy import select

from app.api.deps import AppSettings, DatabaseSession, require_roles
from app.core.permissions import Role
from app.knowledge.storage import FileStore
from app.models import User
from app.models.knowledge import KnowledgeDocument, KnowledgeVersion
from app.schemas.knowledge import (
    DocumentDetail,
    DocumentPage,
    DocumentResponse,
    SearchRequest,
    SearchResult,
    UploadResult,
    VersionResponse,
    VersionStatus,
)
from app.services import knowledge

Admin = Annotated[User, Depends(require_roles(Role.ADMIN))]


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/v1/knowledge",
    tags=["knowledge"],
    dependencies=[Depends(no_store)],
)


@router.post("/documents", response_model=UploadResult, status_code=202)
def upload_document(
    user: Admin,
    session: DatabaseSession,
    settings: AppSettings,
    background: BackgroundTasks,
    title: Annotated[str, Form(min_length=1, max_length=200)],
    file: Annotated[UploadFile, File()],
):
    title = title.strip()
    if not title:
        raise HTTPException(422, "Title must not be blank")
    store = FileStore(settings.knowledge_storage_path, settings.knowledge_max_file_bytes)
    stored = store.save(file)
    result = knowledge.add_version(session, user.id, stored, store, title=title)
    schedule(background, settings)
    return result


@router.post("/documents/{document_id}/versions", response_model=UploadResult, status_code=202)
def upload_version(
    document_id: UUID,
    user: Admin,
    session: DatabaseSession,
    settings: AppSettings,
    background: BackgroundTasks,
    file: Annotated[UploadFile, File()],
):
    store = FileStore(settings.knowledge_storage_path, settings.knowledge_max_file_bytes)
    stored = store.save(file)
    result = knowledge.add_version(session, user.id, stored, store, document_id=document_id)
    schedule(background, settings)
    return result


@router.get("/documents", response_model=DocumentPage)
def documents(
    user: Admin,
    session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
    status: VersionStatus | None = None,
):
    rows, total = knowledge.list_documents(session, limit, offset, status)
    return DocumentPage(
        items=[DocumentResponse.model_validate(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def detail(document_id: UUID, session: DatabaseSession, user: Admin):
    document = session.scalar(
        select(KnowledgeDocument).where(
            KnowledgeDocument.id == document_id, KnowledgeDocument.deleted_at.is_(None)
        )
    )
    if document is None:
        raise HTTPException(404, "Document not found")
    versions = session.scalars(
        select(KnowledgeVersion)
        .where(KnowledgeVersion.document_id == document_id)
        .order_by(KnowledgeVersion.version_number)
    ).all()
    return DocumentDetail(
        **DocumentResponse.model_validate(document).model_dump(),
        versions=[VersionResponse.model_validate(row) for row in versions],
    )


@router.delete("/documents/{document_id}", status_code=204)
def delete(document_id: UUID, session: DatabaseSession, user: Admin):
    knowledge.delete_document(session, document_id)
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


def schedule(background, settings):
    if settings.knowledge_dispatch_enabled:
        from app.tasks.knowledge import dispatch_now

        background.add_task(dispatch_now, settings)


@router.post("/documents/{document_id}/retry", response_model=UploadResult, status_code=202)
def retry_document(
    document_id: UUID,
    session: DatabaseSession,
    settings: AppSettings,
    background: BackgroundTasks,
    user: Admin,
):
    result = knowledge.retry_document(session, document_id)
    schedule(background, settings)
    return result


SearchUser = Annotated[User, Depends(require_roles(Role.ADMIN, Role.OPERATOR))]


@router.post("/search", response_model=SearchResult)
def search_knowledge(
    data: SearchRequest, user: SearchUser, session: DatabaseSession, settings: AppSettings
):
    from app.knowledge.embedding import EmbeddingFailure
    from app.services.knowledge_search import search

    try:
        return {"items": search(session, user, data, settings)}
    except EmbeddingFailure as error:
        status = (
            422 if str(error) in {"EXTERNAL_QUERY_NOT_APPROVED", "EMBEDDING_INPUT_INVALID"} else 503
        )
        raise HTTPException(status, str(error)) from None
