"""Executes a single download job through the state machine.

Flow (ARCHITECTURE.md §18, §28–29):

    downloading → post_processing (merge only when needed) → finalizing
        → completed

All state changes, progress, and activity events are persisted and published
to the SSE bus. Raw yt-dlp format ids never leave this module's inputs: the
runner resolves ``variant_id`` against the stored analysis session. A
successful App Library finalization also writes the job's Library catalog
rows in the same transaction as the completion transition (§37, §51).
"""

import asyncio
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, BinaryIO
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.analysis import NormalizedAnalysis, NormalizedFormat
from app.domain.jobs import (
    ACTIVE_JOB_STATUSES,
    JobError,
    JobErrorCode,
    JobStatus,
    destination_allows_media_kind,
)
from app.domain.library import MediaStorageType
from app.integrations.ffmpeg import (
    ConversionProfile,
    FFmpegError,
    FFmpegFailureKind,
    FFmpegProcessor,
    VideoDimensions,
)
from app.integrations.mutagen_tags import TAGGABLE_SUFFIXES, SaveStarted, TagError
from app.integrations.ytdlp import (
    DownloadProgress,
    YtDlpDownloader,
    YtDlpError,
    YtDlpFailureKind,
)
from app.models.analysis import AnalysisSession
from app.models.jobs import ActivityEvent, DownloadJob
from app.models.library import LibraryItem, MediaFile
from app.repositories import activity
from app.repositories import jobs as job_repo
from app.services.conversion_plan import (
    ConversionPlan,
    plan_conversion,
    resolve_output_profile,
)
from app.services.event_bus import EventBus
from app.services.job_mapping import job_to_dto
from app.services.library_service import (
    LibraryCopyCatalogInput,
    LibraryCopyCatalogOutcome,
    stage_media_catalog_reference,
)
from app.services.prepared_media import OriginalRemux, measure_final_dimensions, prepare_media
from app.services.storage_service import (
    DestinationUnavailableError,
    LibraryCopyFailed,
    LibraryCopyPlaced,
    MediaFileMissingError,
    MediaFileNotRegularError,
    MediaFileTargetChangedError,
    PlacementCancelled,
    PlacementResult,
    StagedEditResult,
    StorageDeleteFailedError,
    StoragePathError,
    StorageService,
    StorageTargetError,
)
from app.services.text_tags import TextTags, intended_text_tags
from app.services.track_artwork import (
    CoverResult,
    new_thumbnail_stem,
    prepare_track_cover,
    stage_tagged_copy,
    tag_editor,
    wants_track_artwork,
)
from app.utils.filenames import plex_music_folder_name
from app.utils.processes import ensure_process_terminated

logger = logging.getLogger(__name__)

_YT_DLP_KIND_TO_JOB_CODE: dict[YtDlpFailureKind, JobErrorCode] = {
    YtDlpFailureKind.BINARY_MISSING: JobErrorCode.YT_DLP_MISSING,
    YtDlpFailureKind.UNSUPPORTED_URL: JobErrorCode.UNSUPPORTED_URL,
    YtDlpFailureKind.AUTHENTICATION_REQUIRED: JobErrorCode.AUTHENTICATION_REQUIRED,
    YtDlpFailureKind.GEO_RESTRICTED: JobErrorCode.GEO_RESTRICTED,
    YtDlpFailureKind.MEDIA_UNAVAILABLE: JobErrorCode.MEDIA_UNAVAILABLE,
    YtDlpFailureKind.NETWORK_ERROR: JobErrorCode.NETWORK_ERROR,
    YtDlpFailureKind.TIMEOUT: JobErrorCode.TIMEOUT,
    YtDlpFailureKind.MALFORMED_OUTPUT: JobErrorCode.MALFORMED_OUTPUT,
    YtDlpFailureKind.EXTRACTOR_FAILED: JobErrorCode.EXTRACTOR_FAILED,
}

_FFMPEG_KIND_TO_JOB_CODE: dict[FFmpegFailureKind, JobErrorCode] = {
    FFmpegFailureKind.BINARY_MISSING: JobErrorCode.FFMPEG_MISSING,
    FFmpegFailureKind.FAILED: JobErrorCode.POST_PROCESSING_FAILED,
    FFmpegFailureKind.TIMEOUT: JobErrorCode.POST_PROCESSING_FAILED,
}

_REMUX_MESSAGE = "Post-processing (remuxing audio to .opus)"
# Fixed text only: never raw FFmpeg stderr, paths or details. EXIT_STATUS cannot
# separate a disk/permission error inside FFmpeg from a media error (§14).
_REMUX_UNCERTAINTY = (
    "This may also be caused by a disk or permission problem inside FFmpeg."
)
_REMUX_FALLBACK_SAVED = (
    "Opus packaging failed — saved the original WebM file. " + _REMUX_UNCERTAINTY
)

# Fixed text only: never the tag error detail, paths or tag values (§14).
_TAG_FALLBACK_SAVED = (
    "Music tags could not be written — saved the file without the new tags."
)
# Fixed text only: never the image/FFmpeg/tag detail, paths or names (§14, M6.7).
_ARTWORK_FALLBACK_SAVED = (
    "Cover art could not be embedded — saved the file without it."
)

# Fixed text only: never the storage reason token, paths or names (§11). The
# Plex file and its Library item are kept; no App Library copy is recorded.
_LIBRARY_COPY_FAILED = (
    "The extra App Library copy could not be saved — the Plex file was kept."
)

# Fixed Activity per destination (PRODUCT_SPEC §11 names).
_SAVED_MESSAGES: dict[str, str] = {
    MediaStorageType.APP_LIBRARY.value: "Saved to App Library",
    MediaStorageType.PLEX_MUSIC.value: "Saved to Plex Music",
    MediaStorageType.PLEX_VIDEO.value: "Saved to Plex Videos",
}
# Path-free private detail for a Plex root that is not the startup root.
_DESTINATION_UNAVAILABLE_DETAIL = "destination root unavailable or changed since startup"

_DETAIL_LIMIT = 4_000
_TERMINATION_GRACE_SECONDS = 5.0
_ACTIVE_STATUS_VALUES = {status.value for status in ACTIVE_JOB_STATUSES}


class _RunAborted(Exception):
    """The job left its expected state concurrently; stop without writing."""


@dataclass(slots=True)
class RunnerDeps:
    session_factory: async_sessionmaker[AsyncSession]
    downloader: YtDlpDownloader
    ffmpeg: FFmpegProcessor
    storage: StorageService
    bus: EventBus
    progress_min_interval: float


ProcessRegistry = dict[str, asyncio.subprocess.Process]
CancelGateRegistry = dict[str, threading.Lock]


def resolve_variant(
    normalized: NormalizedAnalysis, variant_id: str
) -> tuple[NormalizedFormat, NormalizedFormat | None]:
    """Resolve the selected variant and, for video-only, the audio companion.

    The companion is the best source-derived audio format; the browser never
    chooses it (ARCHITECTURE.md §10).
    """
    selected = next(
        (fmt for fmt in normalized.formats if fmt.variant_id == variant_id), None
    )
    if selected is None:
        raise JobError(
            JobErrorCode.INVALID_VARIANT, detail=f"unknown variant {variant_id}"
        )
    companion = None
    if selected.kind == "video_only":
        companion = next(
            (fmt for fmt in normalized.formats if fmt.kind == "audio_only"), None
        )
    return selected, companion


def build_app_library_catalog(
    job: DownloadJob,
    normalized: NormalizedAnalysis,
    selected: NormalizedFormat,
    placement: PlacementResult,
    plan: ConversionPlan | None = None,
    dimensions: VideoDimensions | None = None,
) -> tuple[LibraryItem, MediaFile]:
    """Derive the Library catalog rows for a finalized App Library download.

    Only fields with an authoritative existing source are populated — the
    job, the stored analysis (including the raw source id when the source
    provided one), the selected normalized format, and the storage
    placement (ARCHITECTURE.md §23, §37). Music metadata fields
    (artist/album/…) have no source until Milestone 6 and stay null; the
    physical row always carries the storage-controlled path and the real
    file size read inside the storage boundary.

    For a converted download the codec comes from the plan and the bitrate
    only survives a pure stream copy. The placement is always the newly
    published file (never an existing one), so these facts describe it.

    A video's resolution is the measured short-edge label of the staged
    output (``dimensions``), never the analysis label; unknown stays null.
    """
    now = datetime.now(UTC)
    audio = selected.kind == "audio_only"
    if audio:
        resolution = selected.resolution_label
    else:
        resolution = None if dimensions is None else dimensions.label
    if plan is None:
        codec = selected.audio_codec if audio else selected.video_codec
        bitrate = selected.bitrate_kbps
    else:
        codec = plan.output_codec
        bitrate = selected.bitrate_kbps if plan.keep_source_bitrate else None
    item = LibraryItem(
        id=uuid4().hex,
        owner_id=job.owner_id,
        job_id=job.id,
        source_url=job.source_url,
        source_id=normalized.source_id,
        platform=normalized.detected_platform,
        media_type="audio" if audio else "video",
        title=job.title,
        format=placement.final_path.suffix.lstrip(".") or None,
        codec=codec,
        bitrate=bitrate,
        resolution=resolution,
        duration=normalized.duration_seconds,
        created_at=now,
    )
    media_file = MediaFile(
        library_item_id=item.id,
        # The root the storage boundary actually published under (App
        # Library or a Plex root) with its storage-controlled relative path.
        storage_type=placement.storage_type,
        path=placement.relative_path,
        size_bytes=placement.size_bytes,
        created_at=now,
    )
    return item, media_file


def _text_tag_editor(
    suffix: str, tags: TextTags | None, failures: list[TagError],
    cover: bytes | None = None, *, on_save_start: SaveStarted | None = None,
) -> Callable[[BinaryIO], bool]:
    """Storage edit callback: keep the copy only when tags/cover were written.

    Only a typed ``TagError`` is captured (into ``failures``) and reported as
    "nothing kept", so storage still rechecks and pins the original. Genuine
    I/O and every other error propagate unchanged. The optional M6.7
    ``cover`` is embedded on the same candidate (``track_artwork``);
    ``on_save_start`` is the save-start progress hand-off (PRODUCT_SPEC §18).
    """
    return tag_editor(suffix, tags, failures, cover, on_save_start=on_save_start)


def _post_processing_message(merging: bool, output: ConversionProfile | None) -> str:
    if output is None:
        return "Post-processing (merging video and audio)"
    target = output.upper()
    if merging:
        return f"Post-processing (merging video and audio, converting to {target})"
    return f"Converting to {target}"


def _truncate_detail(detail: str | None) -> str | None:
    if detail is None:
        return None
    return detail[:_DETAIL_LIMIT]


async def _get_job(
    session_factory: async_sessionmaker[AsyncSession], job_id: str
) -> DownloadJob | None:
    async with session_factory() as session:
        return await job_repo.get_job_any_owner(session, job_id)


async def _get_analysis(
    session_factory: async_sessionmaker[AsyncSession],
    analysis_id: str,
    owner_id: str,
) -> AnalysisSession | None:
    async with session_factory() as session:
        result = await session.execute(
            select(AnalysisSession).where(
                AnalysisSession.id == analysis_id,
                AnalysisSession.owner_id == owner_id,
            )
        )
        return result.scalar_one_or_none()


async def run_download_job(
    job_id: str,
    *,
    deps: RunnerDeps,
    cancel_event: asyncio.Event,
    processes: ProcessRegistry,
    cancel_gates: CancelGateRegistry,
) -> None:
    execution = _JobExecution(job_id, deps, cancel_event, processes, cancel_gates)
    try:
        await execution.run()
    finally:
        await execution.drain_helpers()
        processes.pop(job_id, None)
        cancel_gates.pop(job_id, None)


class _JobExecution:
    def __init__(
        self,
        job_id: str,
        deps: RunnerDeps,
        cancel_event: asyncio.Event,
        processes: ProcessRegistry,
        cancel_gates: CancelGateRegistry,
    ) -> None:
        self._job_id = job_id
        self._deps = deps
        self._cancel_event = cancel_event
        self._processes = processes
        self._cancel_gate = cancel_gates.setdefault(job_id, threading.Lock())
        self._last_progress_emit = 0.0
        self._owner_id: str | None = None
        self._helpers: set[asyncio.Task[Any]] = set()
        self._closed = False

    async def drain_helpers(self) -> None:
        # Close callbacks before waiting: no old callback can schedule a write
        # after the queue manager observes this attempt's task as finished.
        self._closed = True
        if self._helpers:
            await asyncio.gather(*self._helpers, return_exceptions=True)

    async def run(self) -> None:
        record = await self._load_job()
        if record is None or record.status != JobStatus.QUEUED.value:
            return
        self._owner_id = record.owner_id
        try:
            if not await self._transition_to_downloading():
                return
            await self._execute(record)
        except _RunAborted:
            return
        except JobError as exc:
            await self._fail(exc)
        except YtDlpError as exc:
            # Raw extractor detail goes only to the private container log.
            logger.error(
                "yt-dlp job failed: job_id=%s kind=%s detail=%s",
                self._job_id,
                exc.kind.value,
                exc.detail if exc.detail is not None else "<none>",
            )
            await self._fail(
                JobError(_YT_DLP_KIND_TO_JOB_CODE[exc.kind], detail=exc.detail)
            )
        except FFmpegError as exc:
            await self._fail(
                JobError(_FFMPEG_KIND_TO_JOB_CODE[exc.kind], detail=exc.detail)
            )
        except PlacementCancelled:
            await self._fail(JobError(JobErrorCode.CANCELLED))
        except OSError as exc:
            await self._fail(JobError(JobErrorCode.DISK_WRITE_FAILED, detail=repr(exc)))
        except DestinationUnavailableError:
            await self._fail(JobError(
                JobErrorCode.DESTINATION_UNAVAILABLE, detail=_DESTINATION_UNAVAILABLE_DETAIL,
            ))
        except asyncio.CancelledError:
            await self._fail(JobError(JobErrorCode.INTERRUPTED_BY_RESTART))
            raise
        except Exception as exc:
            await self._fail(JobError(JobErrorCode.INTERNAL_ERROR, detail=repr(exc)))

    async def _execute(self, record: DownloadJob) -> None:
        # Fail closed on an unknown stored profile before analysis/download/storage.
        output = resolve_output_profile(record.output_profile)
        analysis = await _get_analysis(
            self._deps.session_factory, record.analysis_id, record.owner_id
        )
        if analysis is None or not analysis.normalized_result_json:
            raise JobError(
                JobErrorCode.ANALYSIS_NOT_FOUND,
                detail=f"analysis {record.analysis_id} missing",
            )
        normalized = NormalizedAnalysis.model_validate_json(
            analysis.normalized_result_json
        )
        selected, companion = resolve_variant(normalized, record.variant_id)
        media_kind = "audio" if selected.kind == "audio_only" else "video"
        # The persisted destination (kept by Retry/recovery) must still fit
        # the media kind; fail closed before staging and any media I/O.
        if not destination_allows_media_kind(record.destination, media_kind):
            raise JobError(
                JobErrorCode.INVALID_DESTINATION,
                detail=f"destination {record.destination!r} does not accept {media_kind}",
            )
        # Pure check: incompatible source/profile or missing companion fails
        # before the staging update and any media I/O.
        plan = (
            plan_conversion(output, selected, companion) if output is not None else None
        )

        await self._update(staging_path=self._job_id)

        merging = selected.kind == "video_only" and companion is not None

        async def before_merge() -> None:
            await self._set_status(
                JobStatus.POST_PROCESSING, _post_processing_message(merging, output)
            )

        async def before_remux() -> None:
            await self._set_status(JobStatus.POST_PROCESSING, _REMUX_MESSAGE)

        # Only recorded here; the warning is written with the completion
        # transaction so a rolled back or lost completion leaves none.
        remux_fallback = False

        def record_remux_fallback() -> None:
            nonlocal remux_fallback
            remux_fallback = True

        # M6.7: this attempt's own thumbnail name (fresh, so a Retry never
        # reuses an earlier file); only audio that can carry a cover asks.
        thumbnail_stem = (
            new_thumbnail_stem() if wants_track_artwork(selected.kind, output) else None
        )
        media_file = await prepare_media(
            selected=selected,
            companion=companion,
            source_url=record.source_url,
            staging_key=self._job_id,
            storage=self._deps.storage,
            downloader=self._deps.downloader,
            ffmpeg=self._deps.ffmpeg,
            check_cancelled=self._check_cancelled,
            on_process_started=self._register_process,
            progress_forwarder=self._progress_forwarder,
            before_merge=before_merge,
            output=output,
            original_remux=OriginalRemux(before_remux, record_remux_fallback),
            thumbnail_stem=thumbnail_stem,
        )

        # Best-effort read-only measurement of the staged video; audio is never
        # probed. Cancellation propagates; the staged file is untouched.
        dimensions = None
        if selected.kind != "audio_only":
            dimensions = await measure_final_dimensions(
                media_file, storage=self._deps.storage, staging_key=self._job_id,
                ffmpeg=self._deps.ffmpeg,
                check_cancelled=self._check_cancelled,
                on_process_started=self._register_process,
            )

        # Plex Music folder layout (PRODUCT_SPEC §11, ARCHITECTURE §31): a new
        # Plex Music placement goes into this job's own folder, recomputed from
        # the persisted job ID and title (no stored path), so Retry and restart
        # reuse it. Other destinations keep the legacy call shape. Computed
        # before the tagged copy is pinned, so a naming error can never leave
        # that copy outside the ``finally`` that discards it.
        folder_option: dict[str, Any] = (
            {"plex_folder": plex_music_folder_name("job", record.id, record.title)}
            if record.destination == MediaStorageType.PLEX_MUSIC.value else {}
        )

        # M6.5 text tags and M6.7 track cover (single audio only): one
        # storage-owned staged copy is edited and verified; the prepared file
        # itself is never touched. ``selection`` pins the chosen inode (edited
        # copy or the rechecked prepared file) until placement and cleanup
        # are finished. A missing thumbnail is silent (normal text tagging);
        # a broken one or a failed embed publishes the prepared output
        # unchanged with only the fixed artwork warning.
        selection: StagedEditResult | None = None
        tag_fallback = False
        artwork_fallback = False
        tags = intended_text_tags(normalized.source_metadata, source_title=normalized.title)
        if (
            selected.kind == "audio_only"
            and not remux_fallback
            and media_file.suffix.lower() in TAGGABLE_SUFFIXES
        ):
            cover = CoverResult(None, False)
            if thumbnail_stem is not None:
                cover = await prepare_track_cover(
                    storage=self._deps.storage, staging_key=self._job_id,
                    stem=thumbnail_stem, ffmpeg=self._deps.ffmpeg,
                    check_cancelled=self._check_cancelled,
                    on_process_started=self._register_process,
                )
            artwork_fallback = cover.failed
            # A failed cover preparation skips tagging entirely: the prepared
            # output is placed byte for byte through the normal path.
            if not cover.failed and (tags is not None or cover.image is not None):
                await self._check_cancelled()
                # The save-start progress line (PRODUCT_SPEC §18) is committed
                # and published live, and drained before this returns.
                edit = await stage_tagged_copy(
                    self._deps.storage, self._job_id, media_file,
                    tags=tags, cover=cover.image, make_editor=_text_tag_editor,
                    announce=self._progress_activity,
                )
                selection = edit.selection
                for failure in edit.errors:
                    # Only a typed tag failure is optional: the intact prepared
                    # output is published instead. Details stay in the private log.
                    logger.warning(
                        "text tagging failed: job_id=%s kind=%s detail=%s",
                        self._job_id, failure.kind.value, failure.detail,
                    )
                tag_fallback = edit.tags_failed
                artwork_fallback = artwork_fallback or edit.cover_failed

        # Persisted opt-in (PRODUCT_SPEC §11): only a stored ``True`` asks the
        # storage boundary for the extra App Library copy; otherwise the
        # legacy call shape is kept unchanged. Storage attempts the copy only
        # after a successful Plex publication and never consults cancellation
        # for it, so a cancel that lost the publish gate still completes here.
        copy_option: dict[str, Any] = (
            {"library_copy": True} if record.library_copy_requested is True else {}
        )
        try:
            await self._check_cancelled()
            await self._set_status(JobStatus.FINALIZING, "Finalizing")
            placement = await self._deps.storage.place_final(
                media_file if selection is None else selection.path,
                media_kind=media_kind,
                title=record.title,
                cancel_requested=self._cancel_event.is_set,
                publish_guard=self._cancel_gate,
                # The filename carries the same measured short edge as the catalog.
                video_short_edge=None if dimensions is None else dimensions.short_edge,
                # Ownership: the source must stay this job's own staged file.
                staging_key=self._job_id,
                # The verified, still pinned inode must be the one published.
                source_identity=None if selection is None else selection.identity,
                # Persisted job destination; no fallback to another root.
                destination=record.destination,
                **copy_option,
                **folder_option,
            )
        finally:
            if selection is not None:
                # Closes the pin; only an unpublished own copy is unlinked.
                selection.discard()
        await self._activity(_SAVED_MESSAGES[placement.storage_type])

        await self._complete(
            record, normalized, selected, placement, plan,
            remux_fallback=remux_fallback, tag_fallback=tag_fallback,
            artwork_fallback=artwork_fallback, dimensions=dimensions,
        )
        self._deps.storage.remove_staging(self._job_id)

    def _progress_forwarder(
        self, step_index: int, total_steps: int
    ) -> Callable[[DownloadProgress], asyncio.Task[Any] | None]:
        def forward(progress: DownloadProgress) -> asyncio.Task[Any] | None:
            if self._closed:
                return None
            now = time.monotonic()
            if now - self._last_progress_emit < self._deps.progress_min_interval:
                return None
            self._last_progress_emit = now
            total = progress.total_bytes or progress.total_bytes_estimate
            step_fraction = (
                progress.downloaded_bytes / total
                if total and progress.downloaded_bytes
                else 0.0
            )
            percent = min((step_index + step_fraction) / total_steps * 100.0, 100.0)
            task = asyncio.get_running_loop().create_task(
                self._update_progress(
                    progress_percent=percent,
                    downloaded_bytes=progress.downloaded_bytes,
                    total_bytes=progress.total_bytes,
                    speed_bytes_per_second=progress.speed_bytes_per_second,
                    eta_seconds=progress.eta_seconds,
                )
            )
            self._helpers.add(task)
            return task

        return forward

    async def _update_progress(self, **values: Any) -> None:
        async with self._deps.session_factory() as session:
            won = await job_repo.update_job_if_status(
                session, self._job_id, _ACTIVE_STATUS_VALUES, values
            )
        if won:
            await self._publish_job_event("job.updated")

    async def _transition_to_downloading(self) -> bool:
        """Claim the queued job atomically; a concurrent cancel wins here."""
        values: dict[str, Any] = {
            "status": JobStatus.DOWNLOADING.value,
            "started_at": datetime.now(UTC),
        }
        async with self._deps.session_factory() as session:
            won = await job_repo.update_job_if_status(
                session, self._job_id, {JobStatus.QUEUED.value}, values
            )
        if not won:
            return False
        await self._activity("Download started")
        await self._publish_job_event("job.updated")
        return True

    async def _set_status(self, status: JobStatus, message: str) -> None:
        async with self._deps.session_factory() as session:
            won = await job_repo.update_job_if_status(
                session,
                self._job_id,
                _ACTIVE_STATUS_VALUES,
                {"status": status.value},
            )
        if not won:
            raise _RunAborted
        await self._activity(message)

    async def _complete(
        self,
        record: DownloadJob,
        normalized: NormalizedAnalysis,
        selected: NormalizedFormat,
        placement: PlacementResult,
        plan: ConversionPlan | None = None,
        *,
        remux_fallback: bool = False,
        tag_fallback: bool = False,
        artwork_fallback: bool = False,
        dimensions: VideoDimensions | None = None,
    ) -> None:
        """Complete the job and write its Library catalog rows atomically.

        The conditional status update and the catalog inserts share one
        transaction (ARCHITECTURE.md §51): a stale runner that lost the
        status race writes no catalog rows, and a failed catalog insert
        rolls the completion back so the job never reports success without
        its database-backed Library record. The catalog rows go through
        ``stage_media_catalog_reference``: after the staged completion
        update has taken the SQLite write lock, the physical target is
        re-verified through the storage boundary, so a concurrent Delete
        File that committed while this completion waited on the lock
        fails the whole transaction instead of leaving a completed job
        with a dangling reference to a deleted file.

        ``remux_fallback`` adds the Original remux warning Activity inside the
        same transaction, after the catalog re-verification succeeded; it is
        published only once the completion has committed. ``tag_fallback``
        and ``artwork_fallback`` add the fixed text-tag and cover warnings
        the same way.

        An opt-in extra App Library copy (``placement.library_copy``,
        PRODUCT_SPEC.md §11, ARCHITECTURE.md §35) is staged as a second
        ``media_files`` row of the *same* item from the storage boundary's
        own ``LibraryCopyPlaced`` identity, path and size. A failed copy
        write or a failed copy re-verification stages no copy row and adds
        one fixed, path-free warning in this transaction (published after
        commit); the primary Plex row and completion are kept. Primary
        verification and database failures still roll everything back.
        """
        item, media_file = build_app_library_catalog(
            record, normalized, selected, placement, plan, dimensions
        )
        copy_input: LibraryCopyCatalogInput | None = None
        copy_failed = False
        outcome = placement.library_copy
        if isinstance(outcome, LibraryCopyPlaced):
            copy_placement = outcome.placement
            copy_input = LibraryCopyCatalogInput(
                MediaFile(
                    library_item_id=item.id,
                    storage_type=copy_placement.storage_type,
                    path=copy_placement.relative_path,
                    size_bytes=copy_placement.size_bytes,
                    created_at=media_file.created_at,
                ),
                copy_placement.identity,
            )
        elif isinstance(outcome, LibraryCopyFailed):
            copy_failed = True
        async with self._deps.session_factory() as session:
            won = await job_repo.stage_job_update_if_status(
                session,
                self._job_id,
                _ACTIVE_STATUS_VALUES,
                {
                    "status": JobStatus.COMPLETED.value,
                    "progress_percent": 100.0,
                    "final_path": placement.relative_path,
                    "completed_at": datetime.now(UTC),
                },
            )
            if not won:
                return
            try:
                copy_outcome = await stage_media_catalog_reference(
                    session,
                    self._deps.storage,
                    item,
                    media_file,
                    placement_identity=placement.identity,
                    library_copy=copy_input,
                )
            except (
                StorageTargetError,
                StoragePathError,
                MediaFileMissingError,
                MediaFileNotRegularError,
                MediaFileTargetChangedError,
                StorageDeleteFailedError,
            ) as exc:
                # The finalized file vanished or changed under a
                # concurrent Delete File (or its location became
                # unverifiable): committing the catalog rows would lie,
                # so the completion rolls back and the job must not
                # silently report success (ARCHITECTURE.md §51).
                raise JobError(
                    JobErrorCode.INTERNAL_ERROR,
                    detail=(
                        "finalized file failed storage re-validation "
                        f"before catalog commit: {exc!r}"
                    ),
                ) from exc
            if copy_input is not None and copy_outcome is not LibraryCopyCatalogOutcome.STAGED:
                # Only the copy's own re-verification failed; its row was not
                # staged, so the missing copy is never represented as present.
                logger.warning(
                    "extra App Library copy failed re-verification: job_id=%s outcome=%s",
                    self._job_id, copy_outcome.value,
                )
                copy_failed = True
            warnings: list[ActivityEvent] = []
            for enabled, message in (
                (remux_fallback, _REMUX_FALLBACK_SAVED),
                (tag_fallback, _TAG_FALLBACK_SAVED),
                (artwork_fallback, _ARTWORK_FALLBACK_SAVED),
                (copy_failed, _LIBRARY_COPY_FAILED),
            ):
                if enabled:
                    warnings.append(await activity.add_activity_event(
                        session,
                        job_id=self._job_id,
                        level="warning",
                        event_type="job",
                        message=message,
                    ))
            await session.commit()
        for warning in warnings:
            self._publish_activity(warning)
        await self._publish_job_event("job.completed")

    async def _fail(self, error: JobError) -> None:
        cancelled = self._cancel_event.is_set()
        now = datetime.now(UTC)
        if cancelled:
            status = JobStatus.CANCELLED
            code = JobErrorCode.CANCELLED
        else:
            status = JobStatus.FAILED
            code = error.code
        async with self._deps.session_factory() as session:
            won = await job_repo.update_job_if_status(
                session,
                self._job_id,
                _ACTIVE_STATUS_VALUES,
                {
                    "status": status.value,
                    "error_code": code.value,
                    "error_message": error.message,
                    "error_detail": _truncate_detail(error.detail),
                    "completed_at": now,
                },
            )
        # Cancelled staging is retained for an explicit Retry to resume from
        # (PRODUCT_SPEC §17 Q2); only a successful finish removes it. Nothing
        # partial is published: placement is gated and FFmpeg discards its output.
        if not won:
            return
        await self._activity(
            "Cancelled" if cancelled else f"Failed: {error.message}",
            level="info" if cancelled else "error",
        )
        await self._publish_job_event("job.cancelled" if cancelled else "job.failed")

    async def _check_cancelled(self) -> None:
        if self._cancel_event.is_set():
            raise JobError(JobErrorCode.CANCELLED)

    def _register_process(
        self, process: asyncio.subprocess.Process
    ) -> asyncio.Task[Any] | None:
        self._processes[self._job_id] = process
        if self._cancel_event.is_set() and process.returncode is None:
            # Cancellation arrived between the pre-step gate and this
            # registration; terminate instead of letting the step run on.
            task = asyncio.get_running_loop().create_task(
                ensure_process_terminated(process, _TERMINATION_GRACE_SECONDS)
            )
            self._helpers.add(task)
            return task
        return None

    async def _load_job(self) -> DownloadJob | None:
        return await _get_job(self._deps.session_factory, self._job_id)

    async def _update(self, **values: Any) -> None:
        async with self._deps.session_factory() as session:
            await job_repo.update_job(session, self._job_id, values)

    async def _activity(
        self,
        message: str,
        *,
        level: str = "info",
        details: dict[str, Any] | None = None,
    ) -> None:
        async with self._deps.session_factory() as session:
            event = await activity.add_activity_event(
                session,
                job_id=self._job_id,
                level=level,
                event_type="job",
                message=message,
                details=details,
            )
            await session.commit()
        self._publish_activity(event)

    async def _progress_activity(self, message: str) -> None:
        """Tag/cover progress line (PRODUCT_SPEC §18) in its own short transaction.

        A failed flush or COMMIT is rolled back explicitly (a failed SQLite
        COMMIT can leave the transaction open) and re-raised to the caller's
        best-effort watcher; only a committed row is published, once.
        """
        async with self._deps.session_factory() as session:
            try:
                event = await activity.add_activity_event(
                    session,
                    job_id=self._job_id,
                    level="info",
                    event_type="job",
                    message=message,
                )
                await session.commit()
            except BaseException:
                await session.rollback()
                raise
        self._publish_activity(event)

    def _publish_activity(self, event: ActivityEvent) -> None:
        """Publish an already committed Activity row as ``activity.created``."""
        payload = {
            "id": event.id,
            "job_id": event.job_id,
            "level": event.level,
            "event_type": event.event_type,
            "message": event.message,
            "created_at": event.created_at.isoformat(),
        }
        self._deps.bus.publish(
            {"event": "activity.created", "id": event.id, "data": payload}
        )

    async def _publish_job_event(self, event_name: str) -> None:
        record = await _get_job(self._deps.session_factory, self._job_id)
        if record is None:
            return
        self._deps.bus.publish(
            {
                "event": event_name,
                "id": None,
                "data": job_to_dto(record).model_dump(mode="json"),
            }
        )
