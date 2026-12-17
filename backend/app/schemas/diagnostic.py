from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, computed_field

BoundedText = Annotated[str, Field(min_length=1, max_length=2000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Hypothesis(StrictModel):
    cause: BoundedText
    reason: BoundedText
    evidence_ids: list[UUID] = Field(min_length=1, max_length=5)


class Diagnosis(StrictModel):
    summary: BoundedText
    hypotheses: list[Hypothesis] = Field(min_length=1, max_length=5)
    recommended_steps: list[BoundedText] = Field(min_length=1, max_length=8)
    uncertainties: list[BoundedText] = Field(min_length=1, max_length=8)
    needs_human_review: StrictBool


class StartDiagnosis(StrictModel):
    expected_ticket_version: int = Field(strict=True, ge=1)


class ReviewDiagnosis(StrictModel):
    decision: Literal["APPROVE", "REJECT"]
    note: str = Field(min_length=1, max_length=2000)
    expected_run_version: int = Field(strict=True, ge=1)
    expected_ticket_version: int = Field(strict=True, ge=1)


class RetryResume(StrictModel):
    expected_run_version: int = Field(strict=True, ge=1)
    expected_ticket_version: int = Field(strict=True, ge=1)


class FollowupDiagnosis(RetryResume):
    followup_request_id: UUID
    followup_key: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_]*$")


class FollowupOption(BaseModel):
    key: str
    label: str


class TurnResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    run_id: UUID
    round_number: int
    followup_request_id: UUID | None
    approved_followup_key: str | None
    ticket_version: int
    evidence_snapshot: list[dict]
    result: dict | None
    error_code: str | None
    created_at: datetime
    completed_at: datetime | None


class TurnPage(BaseModel):
    items: list[TurnResponse]
    total: int
    limit: int
    offset: int


class ReviewResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    reviewer_id: UUID
    decision: str
    note: str
    expected_run_version: int
    ticket_version_at_review: int
    created_at: datetime


class RunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    ticket_id: UUID
    ticket_version: int
    requested_by: UUID
    status: str
    run_version: int
    model_name: str | None
    model_config_version: str | None
    evidence_snapshot: list[dict]
    result: dict | None
    error_code: str | None
    attempt_count: int
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime
    review: ReviewResponse | None = None
    is_current: bool = True

    @computed_field
    @property
    def run_id(self) -> UUID:
        return self.id


class RunPage(BaseModel):
    items: list[RunResponse]
    total: int
    limit: int
    offset: int
