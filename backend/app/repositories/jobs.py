from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, and_, case, delete, func, inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.jobs import (
    ACTIVE_JOB_STATUSES,
    PLEX_DESTINATION_MEDIA_KINDS,
    SINGLE_RETRYABLE_ANY_CODE_STATUSES,
    TERMINAL_JOB_STATUSES,
    JobErrorCode,
    JobStatus,
    job_error_code_retryable,
)
from app.models.jobs import DownloadJob, JobItem
from app.repositories.activity import retry_marker


def _now() -> datetime:
    return datetime.now(UTC)


async def add_job(session: AsyncSession, record: DownloadJob) -> None:
    """Stage a new job row in the caller's transaction.

    Flushes so the insert (and any generated defaults) are visible inside
    the current transaction, but leaves the commit to the caller. This
    keeps job creation atomic with related writes, such as the initial
    "Queued" activity event, within a single commit.
    """
    session.add(record)
    await session.flush()


async def get_job(
    session: AsyncSession, job_id: str, owner_id: str
) -> DownloadJob | None:
    result = await session.execute(
        select(DownloadJob).where(
            DownloadJob.id == job_id,
            DownloadJob.owner_id == owner_id,
        )
    )
    record = result.scalar_one_or_none()
    if record is not None:
        await _preload_collection_retry_children(session, [record])
    return record


async def _preload_collection_retry_children(
    session: AsyncSession, records: Sequence[DownloadJob],
) -> None:
    """Internal read enrichment for synchronous snapshots; no DTO/model fields.

    Queries only already owner-scoped collection IDs, in one bounded read.
    Unknown statuses remain raw facts, not invented DTO enum values.
    """
    collections = {record.id: record for record in records if record.job_type == "collection"}
    if not collections:
        return
    facts: dict[str, list[tuple[str, str | None]]] = {job_id: [] for job_id in collections}
    rows = await session.execute(select(JobItem.job_id, JobItem.status, JobItem.error_code)
                                 .where(JobItem.job_id.in_(collections)))
    for job_id, status, code in rows:
        facts[job_id].append((status, code))
    for job_id, record in collections.items():
        record.__dict__["_collection_retry_children"] = facts[job_id]


async def stage_collection_job(
    session: AsyncSession,
    parent: DownloadJob,
    children: Sequence[JobItem],
    *,
    owner_id: str,
) -> None:
    """Insert a new owned parent and selection in the caller's transaction.

    Only structural integrity is checked here; owned snapshot validation,
    selection limits and profile support belong to the create service.
    On any flush failure the caller must roll back, including its activity writes.
    No existing parent or child can be mutated through this insertion helper.
    """
    if not inspect(parent).transient or parent.owner_id != owner_id:
        raise ValueError("A new parent owned by the caller is required")
    if parent.job_type != "collection":
        raise ValueError("A collection parent is required")
    ids: set[str] = set()
    item_ids: set[str] = set()
    orders: set[int] = set()
    for child in children:
        if not inspect(child).transient or child.job_id != parent.id:
            raise ValueError("Each new child must reference this parent")
        if not child.id or not child.item_id or child.source_order < 1:
            raise ValueError("Child identity and positive source order are required")
        if child.id in ids or child.item_id in item_ids or child.source_order in orders:
            raise ValueError("Duplicate child identity or source order")
        ids.add(child.id)
        item_ids.add(child.item_id)
        orders.add(child.source_order)
    parent.total_items = len(children)
    session.add(parent)
    # Explicit ordering avoids relying on an ORM relationship for FK insert order.
    await session.flush()
    session.add_all(children)
    await session.flush()


async def list_job_items(
    session: AsyncSession, job_id: str, owner_id: str
) -> list[JobItem]:
    """Read selected children in raw snapshot order, scoped through parent ownership."""
    result = await session.execute(
        select(JobItem)
        .join(DownloadJob, JobItem.job_id == DownloadJob.id)
        .where(DownloadJob.id == job_id, DownloadJob.owner_id == owner_id)
        .order_by(JobItem.source_order.asc())
    )
    return list(result.scalars().all())


async def list_job_items_for_jobs(
    session: AsyncSession, job_ids: Sequence[str], owner_id: str
) -> dict[str, list[JobItem]]:
    """Batched ``list_job_items`` for one page: one owner-scoped read, same order."""
    grouped: dict[str, list[JobItem]] = {job_id: [] for job_id in job_ids}
    if not grouped:
        return grouped
    result = await session.execute(
        select(JobItem)
        .join(DownloadJob, JobItem.job_id == DownloadJob.id)
        .where(DownloadJob.id.in_(grouped), DownloadJob.owner_id == owner_id)
        .order_by(JobItem.job_id.asc(), JobItem.source_order.asc())
    )
    for item in result.scalars().all():
        grouped[item.job_id].append(item)
    return grouped


async def get_job_any_owner(session: AsyncSession, job_id: str) -> DownloadJob | None:
    record = await session.get(DownloadJob, job_id)
    if record is not None:
        await _preload_collection_retry_children(session, [record])
    return record


async def stage_collection_claim(
    session: AsyncSession, job_id: str, owner_id: str
) -> bool:
    """Internal only: caller owns commit; does not activate queue dispatch."""
    result = await session.execute(
        update(DownloadJob).where(
            DownloadJob.id == job_id, DownloadJob.owner_id == owner_id,
            DownloadJob.job_type == "collection", DownloadJob.status == "queued",
            DownloadJob.collection_cancel_requested_at.is_(None),
        ).values(status="analyzing", started_at=_now(), updated_at=_now())
        .execution_options(autoflush=False)
    )
    return cast(CursorResult[Any], result).rowcount == 1


async def _stage_collection_child_cas(
    session: AsyncSession, job_id: str, owner_id: str, child_id: str,
    expected_status: str, values: dict[str, Any],
) -> bool:
    """First statement acquires SQLite's write lock, before any catalog read.

    Private primitive: only field-scoped service operations may call this.
    Status-only attempt eligibility requires draining old helpers before reset.
    No commit; a failed subsequent write requires caller rollback.
    """
    eligible_parent = select(DownloadJob.id).where(
        DownloadJob.id == job_id, DownloadJob.owner_id == owner_id,
        DownloadJob.job_type == "collection",
        DownloadJob.status.in_([status.value for status in ACTIVE_JOB_STATUSES]),
    )
    # Only actual active -> failed recording may bypass the request marker.
    # Derive this from the scoped write, never from an arbitrary caller flag.
    actual_failure = (
        expected_status in {s.value for s in ACTIVE_JOB_STATUSES}
        and values.get("status") == "failed"
        and values.get("error_code") is not None
    )
    if not actual_failure:
        eligible_parent = eligible_parent.where(
            DownloadJob.collection_cancel_requested_at.is_(None)
        )
    result = await session.execute(
        update(JobItem).where(
            JobItem.id == child_id, JobItem.job_id == job_id,
            JobItem.status == expected_status,
            JobItem.status.in_(["queued", *[s.value for s in ACTIVE_JOB_STATUSES]]),
            JobItem.job_id.in_(eligible_parent),
        ).values(**values, updated_at=_now()).execution_options(autoflush=False)
    )
    return cast(CursorResult[Any], result).rowcount == 1


async def _stage_collection_published_completion_cas(
    session: AsyncSession, job_id: str, owner_id: str, child_id: str,
    published_destination: str, values: dict[str, Any],
) -> bool:
    """finalizing -> completed only, after THIS attempt's proven Plex publication.

    Private primitive for ``stage_child_completion``; the caller supplies the
    storage-returned primary placement root as ``published_destination``,
    which must be the parent's durable destination. The request marker is
    bypassed only when that parent also durably opted in to the extra copy
    (PRODUCT_SPEC §11 M7-LibraryCopyPolicy); opt-in alone is never proof.
    Owner/kind/active-parent and child-status guards are unchanged; claims,
    forward transitions, progress, failure and recovery keep their own CAS.
    First statement acquires SQLite's write lock. No commit.
    """
    if published_destination not in PLEX_DESTINATION_MEDIA_KINDS:
        raise ValueError("Published completion requires a Plex primary placement")
    if values.get("status") != "completed":
        raise ValueError("Published completion only writes completed")
    eligible_parent = select(DownloadJob.id).where(
        DownloadJob.id == job_id, DownloadJob.owner_id == owner_id,
        DownloadJob.job_type == "collection",
        DownloadJob.status.in_([status.value for status in ACTIVE_JOB_STATUSES]),
        DownloadJob.destination == published_destination,
        or_(
            DownloadJob.collection_cancel_requested_at.is_(None),
            DownloadJob.library_copy_requested.is_(True),
        ),
    )
    result = await session.execute(
        update(JobItem).where(
            JobItem.id == child_id, JobItem.job_id == job_id,
            JobItem.status == "finalizing",
            JobItem.job_id.in_(eligible_parent),
        ).values(**values, updated_at=_now()).execution_options(autoflush=False)
    )
    return cast(CursorResult[Any], result).rowcount == 1


async def stage_collection_aggregates(
    session: AsyncSession, job_id: str, owner_id: str
) -> None:
    """Recompute facts under the preceding child CAS lock; never settle parent."""
    n, c, f = (await session.execute(select(
        func.count(JobItem.id),
        func.coalesce(func.sum(case((JobItem.status == "completed", 1), else_=0)), 0),
        func.coalesce(func.sum(case((JobItem.status == "failed", 1), else_=0)), 0),
    ).where(JobItem.job_id == job_id))).one()
    await session.execute(update(DownloadJob).where(
        DownloadJob.id == job_id, DownloadJob.owner_id == owner_id,
        DownloadJob.job_type == "collection",
        DownloadJob.status.in_([s.value for s in ACTIVE_JOB_STATUSES]),
    ).values(
        total_items=n, completed_items=c, failed_items=f,
        progress_percent=100.0 * c / n if n else 0.0,
        downloaded_bytes=None, total_bytes=None, eta_seconds=None,
        speed_bytes_per_second=None, updated_at=_now(),
    ))


async def list_jobs(
    session: AsyncSession, owner_id: str, *, limit: int = 50
) -> list[DownloadJob]:
    result = await session.execute(
        select(DownloadJob)
        .where(DownloadJob.owner_id == owner_id)
        .order_by(DownloadJob.created_at.desc())
        .limit(limit)
    )
    records = list(result.scalars().all())
    await _preload_collection_retry_children(session, records)
    return records


_SCOPE_ACTIVE_STATUSES = [JobStatus.QUEUED.value, *(s.value for s in ACTIVE_JOB_STATUSES)]
_SCOPE_HISTORY_STATUSES = [s.value for s in TERMINAL_JOB_STATUSES]


async def list_active_jobs(session: AsyncSession, owner_id: str) -> list[DownloadJob]:
    """Every owned queued/active job, oldest first with id tie-break; no limit."""
    result = await session.execute(
        select(DownloadJob)
        .where(
            DownloadJob.owner_id == owner_id,
            DownloadJob.status.in_(_SCOPE_ACTIVE_STATUSES),
        )
        .order_by(DownloadJob.created_at.asc(), DownloadJob.id.asc())
    )
    records = list(result.scalars().all())
    await _preload_collection_retry_children(session, records)
    return records


async def list_history_jobs(
    session: AsyncSession,
    owner_id: str,
    *,
    limit: int,
    before: tuple[datetime, str] | None = None,
) -> list[DownloadJob]:
    """Owned terminal jobs, newest first with id tie-break, keyset after ``before``.

    ``before`` is an aware UTC ``(created_at, id)``; rows are stored as UTC,
    so the bound is compared as naive UTC at microsecond precision.
    """
    query = select(DownloadJob).where(
        DownloadJob.owner_id == owner_id,
        DownloadJob.status.in_(_SCOPE_HISTORY_STATUSES),
    )
    if before is not None:
        created_at = before[0].astimezone(UTC).replace(tzinfo=None)
        query = query.where(or_(
            DownloadJob.created_at < created_at,
            and_(DownloadJob.created_at == created_at, DownloadJob.id < before[1]),
        ))
    result = await session.execute(
        query.order_by(DownloadJob.created_at.desc(), DownloadJob.id.desc()).limit(limit)
    )
    records = list(result.scalars().all())
    await _preload_collection_retry_children(session, records)
    return records


@dataclass(frozen=True)
class ClearHistoryCandidate:
    """Internal point-in-time selection; not a deletion grant or preview snapshot.

    ``staging_keys`` are backend staging identities, never paths: the job id for
    a single job, every child ``JobItem.id`` (any status) for a collection.
    """

    job_id: str
    job_type: str
    staging_keys: tuple[str, ...]


def _clear_history_filter(owner_id: str, include_cancelled: bool) -> tuple[Any, ...]:
    """Shared by count and list: owner plus an explicit parent status allowlist.

    Queued (even with a cancel request), active and unknown statuses never match.
    """
    statuses = [JobStatus.COMPLETED.value, JobStatus.FAILED.value]
    if include_cancelled:
        statuses.append(JobStatus.CANCELLED.value)
    return (DownloadJob.owner_id == owner_id, DownloadJob.status.in_(statuses))


async def count_clear_history_candidates(
    session: AsyncSession, owner_id: str, *, include_cancelled: bool
) -> int:
    result = await session.execute(
        select(func.count(DownloadJob.id)).where(
            *_clear_history_filter(owner_id, include_cancelled)
        ).execution_options(autoflush=False)
    )
    return int(result.scalar_one())


async def list_clear_history_candidates(
    session: AsyncSession, owner_id: str, *, include_cancelled: bool
) -> list[ClearHistoryCandidate]:
    """One joined read, oldest first; children by ``source_order`` then id.

    An unknown ``job_type`` raises instead of assuming staging ownership.
    Both readers skip autoflush: pending caller changes are never written here.
    """
    result = await session.execute(
        select(DownloadJob.id, DownloadJob.job_type, JobItem.id)
        .outerjoin(JobItem, and_(
            JobItem.job_id == DownloadJob.id, DownloadJob.job_type == "collection",
        ))
        .where(*_clear_history_filter(owner_id, include_cancelled))
        .order_by(
            DownloadJob.created_at.asc(), DownloadJob.id.asc(),
            JobItem.source_order.asc(), JobItem.id.asc(),
        )
        .execution_options(autoflush=False)
    )
    types: dict[str, str] = {}
    children: dict[str, list[str]] = {}
    for job_id, job_type, child_id in result:
        if job_type not in ("single", "collection"):
            raise ValueError(f"Unsupported job type for Clear History: {job_type!r}")
        types[job_id] = job_type
        keys = children.setdefault(job_id, [])
        if child_id is not None:
            keys.append(child_id)
    return [
        ClearHistoryCandidate(
            job_id=job_id,
            job_type=job_type,
            staging_keys=(job_id,) if job_type == "single" else tuple(children[job_id]),
        )
        for job_id, job_type in types.items()
    ]


@dataclass(frozen=True)
class ClearHistoryMember:
    """Immutable Clear History snapshot member and its fresh re-read form.

    ``retry_marker`` is the attempt proof (``activity.retry_marker``); the
    timestamps are only extra mismatch guards. Equality of two members is the
    "still the same terminal attempt" test.
    """

    job_id: str
    job_type: str
    status: str
    retry_marker: int | None
    updated_at: datetime
    completed_at: datetime | None


def _clear_history_member_query(owner_id: str) -> Any:
    marker = retry_marker(DownloadJob.id).correlate(DownloadJob)
    return select(
        DownloadJob.id, DownloadJob.job_type, DownloadJob.status, marker,
        DownloadJob.updated_at, DownloadJob.completed_at,
    ).where(DownloadJob.owner_id == owner_id).execution_options(autoflush=False)


async def list_clear_history_snapshot(
    session: AsyncSession, owner_id: str, *, include_cancelled: bool
) -> list[ClearHistoryMember]:
    """One read of the exact eligible owned members, ``created_at, id`` ASC.

    Same owner/status filter as ``count_clear_history_candidates``; an unknown
    ``job_type`` raises instead of assuming staging ownership.
    """
    result = await session.execute(
        _clear_history_member_query(owner_id)
        .where(*_clear_history_filter(owner_id, include_cancelled))
        .order_by(DownloadJob.created_at.asc(), DownloadJob.id.asc())
    )
    members = [ClearHistoryMember(*row) for row in result]
    for member in members:
        if member.job_type not in ("single", "collection"):
            raise ValueError(f"Unsupported job type for Clear History: {member.job_type!r}")
    return members


async def get_clear_history_member(
    session: AsyncSession, job_id: str, owner_id: str
) -> ClearHistoryMember | None:
    """Fresh owner-scoped read of one member's fingerprint (any status)."""
    row = (await session.execute(
        _clear_history_member_query(owner_id).where(DownloadJob.id == job_id)
    )).one_or_none()
    return None if row is None else ClearHistoryMember(*row)


async def list_clear_history_staging_keys(
    session: AsyncSession, member: ClearHistoryMember, owner_id: str
) -> tuple[str, ...]:
    """DB-derived staging keys: the job id (single) or its ``job_items.id`` values."""
    if member.job_type == "single":
        return (member.job_id,)
    if member.job_type != "collection":
        raise ValueError(f"Unsupported job type for Clear History: {member.job_type!r}")
    result = await session.execute(
        select(JobItem.id)
        .join(DownloadJob, JobItem.job_id == DownloadJob.id)
        .where(DownloadJob.id == member.job_id, DownloadJob.owner_id == owner_id)
        .order_by(JobItem.source_order.asc(), JobItem.id.asc())
        .execution_options(autoflush=False)
    )
    return tuple(result.scalars().all())


async def stage_clear_history_delete(
    session: AsyncSession, member: ClearHistoryMember, owner_id: str
) -> int:
    """Conditional job DELETE (children cascade); caller owns Activity and commit.

    Matches id, owner, type, status and timestamps, with the attempt marker
    re-checked by null-safe equality (``IS``) in the same statement. Returns
    the raw rowcount: only 1 may continue.
    """
    result = await session.execute(
        delete(DownloadJob)
        .where(
            DownloadJob.id == member.job_id,
            DownloadJob.owner_id == owner_id,
            DownloadJob.job_type == member.job_type,
            DownloadJob.status == member.status,
            DownloadJob.updated_at == member.updated_at,
            DownloadJob.completed_at.is_not_distinct_from(member.completed_at),
            retry_marker(member.job_id).is_not_distinct_from(member.retry_marker),
        )
        .execution_options(autoflush=False, synchronize_session=False)
    )
    return int(cast(CursorResult[Any], result).rowcount)


async def job_exists(session: AsyncSession, job_id: str, owner_id: str) -> bool:
    row = await session.scalar(
        select(DownloadJob.id)
        .where(DownloadJob.id == job_id, DownloadJob.owner_id == owner_id)
        .execution_options(autoflush=False)
    )
    return row is not None


async def update_job(
    session: AsyncSession, job_id: str, values: dict[str, Any]
) -> None:
    await session.execute(
        update(DownloadJob)
        .where(DownloadJob.id == job_id)
        .values(**values, updated_at=_now())
    )
    await session.commit()


async def stage_job_update_if_status(
    session: AsyncSession,
    job_id: str,
    expected_statuses: set[str],
    values: dict[str, Any],
) -> bool:
    """Atomically update a job only while its status still matches, without
    committing.

    The caller keeps the transaction open so related rows (for example the
    Library catalog written at completion) commit together with this
    update or not at all.
    """
    result = await session.execute(
        update(DownloadJob)
        .where(DownloadJob.id == job_id, DownloadJob.status.in_(expected_statuses))
        .values(**values, updated_at=_now())
    )
    return cast(CursorResult[Any], result).rowcount > 0


async def update_job_if_status(
    session: AsyncSession,
    job_id: str,
    expected_statuses: set[str],
    values: dict[str, Any],
) -> bool:
    """Atomically update a job only while its status still matches.

    Returns ``False`` when the job was concurrently transitioned (for example
    cancelled), so callers never revive a terminal job from a stale
    in-memory snapshot.
    """
    won = await stage_job_update_if_status(session, job_id, expected_statuses, values)
    if won:
        await session.commit()
    return won


async def claimable_queued_jobs(
    session: AsyncSession, *, limit: int, include_collections: bool = True
) -> list[DownloadJob]:
    result = await session.execute(
        select(DownloadJob)
        # Supported parent kinds share the global queue, before LIMIT.
        .where(
            DownloadJob.status == JobStatus.QUEUED.value,
            DownloadJob.job_type.in_(
                ("single", "collection") if include_collections else ("single",)
            ),
        )
        .order_by(DownloadJob.created_at.asc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def stage_retry_job(session: AsyncSession, job_id: str, owner_id: str) -> bool:
    """Compare-and-set at the actual write; caller owns activity and commit.

    Same predicate as ``single_job_retryable``: any cancelled single job, or a
    failed one with a retryable persisted code. Job staging (keyed by job id)
    is never touched here, so a retained partial can be resumed.
    """
    result = await session.execute(
        update(DownloadJob)
        .where(
            DownloadJob.id == job_id,
            DownloadJob.owner_id == owner_id,
            DownloadJob.job_type == "single",
            or_(
                DownloadJob.status.in_(
                    [status.value for status in SINGLE_RETRYABLE_ANY_CODE_STATUSES]
                ),
                and_(
                    DownloadJob.status == JobStatus.FAILED.value,
                    DownloadJob.error_code.in_(
                        [code.value for code in JobErrorCode if job_error_code_retryable(code)]
                    ),
                ),
            ),
        )
        .values(
            status=JobStatus.QUEUED.value,
            progress_percent=0.0,
            downloaded_bytes=None,
            total_bytes=None,
            speed_bytes_per_second=None,
            eta_seconds=None,
            error_code=None,
            error_message=None,
            error_detail=None,
            started_at=None,
            completed_at=None,
            final_path=None,
            staging_path=None,
            updated_at=_now(),
        )
    )
    return cast(CursorResult[Any], result).rowcount > 0


async def mark_interrupted_active_jobs(session: AsyncSession) -> list[str]:
    """Restart recovery (ARCHITECTURE.md §21): active jobs become retryable failures."""
    now = _now()
    result = await session.execute(
        update(DownloadJob)
        .where(
            DownloadJob.job_type == "single",
            DownloadJob.status.in_([status.value for status in ACTIVE_JOB_STATUSES]),
        )
        .values(
            status=JobStatus.FAILED.value,
            error_code="interrupted_by_restart",
            error_message=(
                "The application restarted while this job was running. You can retry it."
            ),
            updated_at=now,
            completed_at=now,
        )
        .returning(DownloadJob.id)
    )
    return [row[0] for row in result.all()]
