from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import AppSettings, CurrentUser, DatabaseSession
from app.schemas.diagnostic import (
    FollowupDiagnosis,
    FollowupOption,
    RetryResume,
    ReviewDiagnosis,
    RunPage,
    RunResponse,
    StartDiagnosis,
    TurnPage,
    TurnResponse,
)
from app.services import diagnostics


def no_store(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/api/v1", tags=["diagnostics"], dependencies=[Depends(no_store)])


@router.post("/tickets/{ticket_id}/diagnostics", response_model=RunResponse, status_code=202)
def create(
    ticket_id: UUID,
    data: StartDiagnosis,
    session: DatabaseSession,
    user: CurrentUser,
    settings: AppSettings,
):
    return diagnostics.create(session, user, ticket_id, data, settings)


@router.get("/diagnostics/{run_id}", response_model=RunResponse)
def detail(run_id: UUID, session: DatabaseSession, user: CurrentUser, settings: AppSettings):
    return diagnostics.detail(session, user, run_id, settings)


@router.get("/tickets/{ticket_id}/diagnostics", response_model=RunPage)
def listing(
    ticket_id: UUID,
    session: DatabaseSession,
    user: CurrentUser,
    settings: AppSettings,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    return diagnostics.listing(session, user, ticket_id, limit, offset, settings)


@router.post("/diagnostics/{run_id}/followups", response_model=TurnResponse, status_code=202)
def followup(
    run_id: UUID,
    data: FollowupDiagnosis,
    session: DatabaseSession,
    user: CurrentUser,
    settings: AppSettings,
):
    return diagnostics.followup(session, user, run_id, data, settings)


@router.get("/diagnostics/{run_id}/turns", response_model=TurnPage)
def turns(
    run_id: UUID,
    session: DatabaseSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
):
    return diagnostics.turn_history(session, user, run_id, limit, offset)


@router.get("/diagnostics/{run_id}/followup-options", response_model=list[FollowupOption])
def followup_options(
    run_id: UUID, session: DatabaseSession, user: CurrentUser, settings: AppSettings
):
    return diagnostics.available_followups(session, user, run_id, settings)


@router.post("/diagnostics/{run_id}/review", response_model=RunResponse, status_code=202)
def review(
    run_id: UUID,
    data: ReviewDiagnosis,
    session: DatabaseSession,
    user: CurrentUser,
    settings: AppSettings,
):
    return diagnostics.review(session, user, run_id, data, settings)


@router.post("/diagnostics/{run_id}/resume", response_model=RunResponse, status_code=202)
def retry_resume(
    run_id: UUID,
    data: RetryResume,
    session: DatabaseSession,
    user: CurrentUser,
    settings: AppSettings,
):
    return diagnostics.retry_resume(session, user, run_id, data, settings)
