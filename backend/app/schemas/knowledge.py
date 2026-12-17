from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt

VersionStatus = Literal["PENDING", "PROCESSING", "COMPLETED", "FAILED"]


class UploadResult(BaseModel):
    document_id: UUID
    version_id: UUID
    version_number: int
    status: VersionStatus
    job_id: UUID


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    title: str
    created_by: UUID
    active_version_id: UUID | None
    target_version_id: UUID | None
    version_counter: int
    created_at: datetime
    updated_at: datetime


class VersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    version_number: int
    original_filename: str
    content_sha256: str
    mime_type: str
    file_size: int
    status: VersionStatus
    embedding_model: str
    embedding_dimension: int
    pipeline_version: str
    chunk_count: int
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None


class DocumentDetail(DocumentResponse):
    versions: list[VersionResponse]


class DocumentPage(BaseModel):
    items: list[DocumentResponse]
    total: int
    limit: int
    offset: int


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=2000)
    top_k: StrictInt = Field(default=5, ge=1, le=20)
    document_ids: list[UUID] | None = Field(default=None, max_length=50)


class SearchHit(BaseModel):
    document_id: UUID
    document_title: str
    version_number: int
    chunk_id: UUID
    chunk_index: int
    content: str
    page_start: int | None
    page_end: int | None
    char_start: int | None
    char_end: int | None
    distance: float


class SearchResult(BaseModel):
    items: list[SearchHit]
