from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.dependencies import get_actor
from app.domain.actors import Actor
from app.domain.jobs import ClearHistoryError, CollectionProfile, JobError, OutputProfile
from app.models.jobs import ActivityEvent, DownloadJob
from app.repositories import activity
from app.services.job_mapping import job_to_dto
from app.services.job_service import (
    APP_LIBRARY_DESTINATION,
    HISTORY_DEFAULT_LIMIT,
    HISTORY_MAX_LIMIT,
    InvalidJobCursor,
    JobService,
)
from app.utils.datetime import utc_isoformat

router = APIRouter(tags=["jobs"])


class CreateJobRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis_id: str = Field(min_length=1, max_length=32)
    variant_id: str | None = Field(default=None, min_length=1, max_length=128)
    item_ids: list[str] | None = Field(default=None, min_length=1, max_length=200, strict=True)
    collection_mode: Literal["audio", "video"] | None = None
    collection_profile: CollectionProfile | None = None
    # Common to single and collection; outside the mutual-exclusion set.
    output_profile: OutputProfile | None = None
    destination: str = APP_LIBRARY_DESTINATION
    # Request-only opt-in for the extra App Library copy (PRODUCT_SPEC §11);
    # meaningful only with a Plex primary destination.
    library_copy: bool = Field(default=False, strict=True)
    # Request-only opt-in `Save selected tracks to one album folder`
    # (PRODUCT_SPEC §11); meaningful only for a Plex Music audio collection.
    group_album_folder: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_choice(self) -> "CreateJobRequest":
        if self.library_copy and self.destination == APP_LIBRARY_DESTINATION:
            raise ValueError("The extra App Library copy requires a Plex destination")
        if self.group_album_folder and (
            self.destination == APP_LIBRARY_DESTINATION or self.variant_id is not None
        ):
            raise ValueError("The album folder option requires a Plex Music collection")
        if self.variant_id is not None:
            if any(key in self.model_fields_set for key in (
                "item_ids", "collection_mode", "collection_profile"
            )):
                raise ValueError("Single variant and collection selection are exclusive")
        elif self.item_ids is None or self.collection_mode is None:
            raise ValueError("Collection selection and mode are required")
        return self


async def _job_response(service: JobService, actor: Actor, record: DownloadJob) -> Any:
    items = (
        await service.list_job_items(actor, record.id)
        if record.job_type == "collection" else None
    )
    return job_to_dto(record, items).model_dump(mode="json")


def _error_response(exc: JobError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "error": {
                "code": exc.code.value,
                "message": exc.message,
                "retryable": exc.retryable,
                "job_id": exc.job_id,
            }
        },
    )


def _not_found_response() -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "error": {
                "code": "job_not_found",
                "message": "This job does not exist.",
                "retryable": False,
                "job_id": None,
            }
        },
    )


@router.post("/jobs")
async def create_job(
    request: CreateJobRequest,
    http_request: Request,
    actor: Actor = Depends(get_actor),
) -> Any:
    service: JobService = http_request.app.state.job_service
    try:
        record = await service.create_job(
            actor,
            analysis_id=request.analysis_id,
            variant_id=request.variant_id,
            destination=request.destination,
            item_ids=request.item_ids,
            collection_mode=request.collection_mode,
            collection_profile=request.collection_profile,
            output_profile=request.output_profile,
            library_copy=request.library_copy,
            group_album_folder=request.group_album_folder,
        )
    except JobError as exc:
        return _error_response(exc)
    return await _job_response(service, actor, record)


def _invalid_query(field: str, value: Any) -> RequestValidationError:
    # Raised (not returned) so the app-level handler emits the identical 422 body.
    return RequestValidationError([{
        "type": "value_error", "loc": ("query", field),
        "msg": "Invalid job listing query", "input": value,
    }])


@router.get("/jobs")
async def list_jobs(
    http_request: Request,
    actor: Actor = Depends(get_actor),
    scope: Literal["active", "history"] | None = None,
    limit: int | None = Query(default=None, ge=1, le=HISTORY_MAX_LIMIT),
    cursor: str | None = None,
) -> Any:
    service: JobService = http_request.app.state.job_service
    if scope != "history":
        if limit is not None:
            raise _invalid_query("limit", limit)
        if cursor is not None:
            raise _invalid_query("cursor", cursor)
    if scope is None:
        # Legacy contract: newest 50, collection items included, no next_cursor.
        pairs = await service.list_jobs_with_items(actor)
        return {
            "jobs": [job_to_dto(record, items).model_dump(mode="json") for record, items in pairs]
        }
    if scope == "active":
        records = await service.list_active_jobs(actor)
        next_cursor = None
    else:
        try:
            records, next_cursor = await service.list_history_jobs(
                actor, limit=HISTORY_DEFAULT_LIMIT if limit is None else limit, cursor=cursor
            )
        except InvalidJobCursor:
            raise _invalid_query("cursor", cursor) from None
    return {
        "jobs": [job_to_dto(record).model_dump(mode="json") for record in records],
        "next_cursor": next_cursor,
    }


class ClearHistoryPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    include_cancelled: bool = Field(default=False, strict=True)


class ClearHistoryConfirmRequest(BaseModel):
    # Only the server-issued token: no client job ids, counts or paths.
    model_config = ConfigDict(extra="forbid")
    preview_id: str = Field(min_length=1, max_length=128, strict=True)


def _clear_error_response(exc: ClearHistoryError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.http_status,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "retryable": exc.retryable,
                "job_id": None,
            }
        },
    )


@router.post("/jobs/clear-history/preview")
async def clear_history_preview(
    request: ClearHistoryPreviewRequest,
    http_request: Request,
    actor: Actor = Depends(get_actor),
) -> Any:
    service: JobService = http_request.app.state.job_service
    try:
        preview_id, job_count = await service.clear_history_preview(
            actor, include_cancelled=request.include_cancelled,
        )
    except ClearHistoryError as exc:
        return _clear_error_response(exc)
    return {"preview_id": preview_id, "job_count": job_count}


@router.post("/jobs/clear-history/confirm")
async def clear_history_confirm(
    request: ClearHistoryConfirmRequest,
    http_request: Request,
    actor: Actor = Depends(get_actor),
) -> Any:
    service: JobService = http_request.app.state.job_service
    try:
        result = await service.clear_history_confirm(actor, request.preview_id)
    except ClearHistoryError as exc:
        return _clear_error_response(exc)
    return {"deleted_count": result.deleted_count, "failed_count": result.failed_count}


@router.get("/jobs/{job_id}")
async def get_job(
    job_id: str, http_request: Request, actor: Actor = Depends(get_actor)
) -> Any:
    service: JobService = http_request.app.state.job_service
    record = await service.get_job(actor, job_id)
    if record is None:
        return _not_found_response()
    return await _job_response(service, actor, record)


def _activity_item(event: ActivityEvent) -> dict[str, Any]:
    """Same field set as the SSE ``activity.created`` payload (events.py)."""
    return {
        "id": event.id,
        "job_id": event.job_id,
        "level": event.level,
        "event_type": event.event_type,
        "message": event.message,
        "created_at": utc_isoformat(event.created_at),
    }


@router.get("/jobs/{job_id}/activity")
async def get_job_activity(
    job_id: str, http_request: Request, actor: Actor = Depends(get_actor)
) -> Any:
    """Full activity history for one job, id ASC.

    Owner-scoped exactly like ``get_job`` (unknown or foreign jobs are
    404). This is the initial history source for the Activity panel; the
    live lane is the SSE stream, whose first connect replays nothing.
    """
    service: JobService = http_request.app.state.job_service
    record = await service.get_job(actor, job_id)
    if record is None:
        return _not_found_response()
    session_factory = http_request.app.state.sessionmaker
    async with session_factory() as session:
        events = await activity.list_events_for_job(session, job_id)
    return {"events": [_activity_item(event) for event in events]}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(
    job_id: str, http_request: Request, actor: Actor = Depends(get_actor)
) -> Any:
    service: JobService = http_request.app.state.job_service
    try:
        record = await service.cancel_job(actor, job_id)
    except JobError as exc:
        return _error_response(exc)
    return await _job_response(service, actor, record)


@router.post("/jobs/{job_id}/retry")
async def retry_job(
    job_id: str, http_request: Request, actor: Actor = Depends(get_actor)
) -> Any:
    service: JobService = http_request.app.state.job_service
    try:
        record = await service.retry_job(actor, job_id)
    except JobError as exc:
        return _error_response(exc)
    if record is None:
        return _not_found_response()
    return await _job_response(service, actor, record)
