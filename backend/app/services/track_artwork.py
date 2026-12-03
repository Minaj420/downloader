"""M6.7 track artwork for new audio downloads (PRODUCT_SPEC §14, ARCHITECTURE §14).

A track's own source thumbnail is written by the existing single-item yt-dlp
download into the item's own staging (a fresh per-attempt name, never the
playlist image), read through the storage boundary with a byte cap, square
cropped by the FFmpeg adapter and embedded with the text tags on the single
storage-owned staged copy. A missing thumbnail is silent; a broken or
unprocessable one only adds a warning. Cancellation, storage/containment and
other direct errors propagate. No HTTP, no persistent state, no album
``cover.jpg``.
"""

import asyncio
import logging
import secrets
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple

from app.integrations.ffmpeg import (
    COVER_OUTPUT_LIMIT_BYTES,
    ConversionProfile,
    CoverInputFormat,
    FFmpegError,
    FFmpegProcessor,
)
from app.integrations.mutagen_tags import (
    SaveStarted,
    TagError,
    TagOutcome,
    TagWork,
    write_tags,
)
from app.services.storage_service import StagedEditResult, StorageService
from app.services.text_tags import TextTags

logger = logging.getLogger(__name__)

# Real input bound: larger thumbnails are a processing failure, never read whole.
THUMBNAIL_INPUT_LIMIT_BYTES = 16 * 1024 * 1024
# Extensions yt-dlp gives the thumbnails this pipeline can decode; the real
# type is still sniffed from the bytes.
_THUMBNAIL_EXTENSIONS = ("jpg", "jpeg", "png", "webp")
_JPEG_START = b"\xff\xd8\xff"
_JPEG_END = b"\xff\xd9"


def new_thumbnail_stem() -> str:
    """Fresh per-attempt name: a Retry never picks up an earlier thumbnail."""
    return f"thumbnail-{secrets.token_hex(8)}"


def wants_track_artwork(kind: str, output: ConversionProfile | None) -> bool:
    """Ask for a thumbnail only where a cover can be embedded (no WAV, no video)."""
    return kind == "audio_only" and output != "wav"


def sniff_image_format(data: bytes) -> CoverInputFormat | None:
    if data.startswith(_JPEG_START):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def is_complete_jpeg(data: bytes) -> bool:
    return (
        len(data) > len(_JPEG_START) + len(_JPEG_END)
        and len(data) < COVER_OUTPUT_LIMIT_BYTES
        and data.startswith(_JPEG_START)
        and data.endswith(_JPEG_END)
    )


class CoverResult(NamedTuple):
    """``image`` is a verified square JPEG; ``failed`` asks for the warning."""

    image: bytes | None
    failed: bool


_NO_COVER = CoverResult(None, False)


async def prepare_track_cover(
    *,
    storage: StorageService,
    staging_key: str,
    stem: str,
    ffmpeg: FFmpegProcessor,
    check_cancelled: Callable[[], Awaitable[None]],
    on_process_started: Callable[[asyncio.subprocess.Process], Any],
) -> CoverResult:
    """The square cover from this attempt's own thumbnail in ``staging_key``.

    Only ``<stem>.<ext>`` inside ``staging_key``'s own staging is considered.
    No file: no cover and no warning. Oversized, unrecognised, undecodable or
    otherwise unprocessable images: no cover plus ``failed``. A failed
    FFmpeg run re-checks cancellation first (a SIGTERM exit may be a Cancel).
    Storage/containment errors and cancellation propagate unchanged.
    """
    await check_cancelled()
    staging_dir = storage.job_staging_dir(staging_key)
    data: bytes | None = None
    for extension in _THUMBNAIL_EXTENSIONS:
        data = await storage.read_staged_bytes(
            staging_key, staging_dir / f"{stem}.{extension}", limit=THUMBNAIL_INPUT_LIMIT_BYTES,
        )
        if data is not None:
            break
    if data is None:
        return _NO_COVER
    if len(data) > THUMBNAIL_INPUT_LIMIT_BYTES:
        return _failed(staging_key, "thumbnail exceeds input limit")
    image_format = sniff_image_format(data)
    if image_format is None:
        return _failed(staging_key, "thumbnail is not a supported image")
    await check_cancelled()
    try:
        cover = await ffmpeg.square_cover(data, image_format, on_process_started)
    except FFmpegError as exc:
        await check_cancelled()
        cause = exc.cause.value if exc.cause is not None else "none"
        return _failed(staging_key, f"ffmpeg {exc.kind.value}/{cause}")
    await check_cancelled()
    if not is_complete_jpeg(cover):
        return _failed(staging_key, "ffmpeg output is not a complete JPEG")
    return CoverResult(cover, False)


def _failed(staging_key: str, reason: str) -> CoverResult:
    # Private log only; the Activity warning is fixed text.
    logger.warning("track artwork skipped: staging_key=%s reason=%s", staging_key, reason)
    return CoverResult(None, True)


Editor = Callable[[BinaryIO], bool]
EditorFactory = Callable[..., Editor]
# Async Activity writer for one fixed progress line (runner-owned transaction).
Announce = Callable[[str], Awaitable[None]]

# Fixed Activity progress labels (PRODUCT_SPEC §18).
METADATA_PROGRESS = "Writing metadata"
COVER_PROGRESS = "Embedding cover art"
METADATA_AND_COVER_PROGRESS = "Writing metadata and embedding cover art"


def progress_message(work: TagWork) -> str:
    """The one fixed line for the native save that is starting."""
    if work.metadata and work.cover:
        return METADATA_AND_COVER_PROGRESS
    return COVER_PROGRESS if work.cover else METADATA_PROGRESS


def tag_editor(
    suffix: str, tags: TextTags | None, failures: list[TagError], cover: bytes | None = None,
    *, on_save_start: SaveStarted | None = None,
) -> Editor:
    """Storage edit callback: keep the copy only when something was written.

    Only a typed ``TagError`` is captured (into ``failures``) and reported as
    "nothing kept", so storage still rechecks and pins the original. Genuine
    I/O and every other error propagate unchanged. ``on_save_start`` is passed
    to the writer (called on the storage worker thread just before saving).
    """

    def edit(candidate: BinaryIO) -> bool:
        try:
            outcome = write_tags(
                candidate, suffix=suffix, tags=tags or TextTags(), cover=cover,
                on_save_start=on_save_start,
            )
        except TagError as exc:
            failures.append(exc)
            return False
        return outcome is TagOutcome.WRITTEN

    return edit


class TaggedCopy(NamedTuple):
    """The pinned staged file to publish and which optional parts failed."""

    selection: StagedEditResult | None
    errors: list[TagError]
    tags_failed: bool
    cover_failed: bool


async def stage_tagged_copy(
    storage: StorageService,
    staging_key: str,
    media: Path,
    *,
    tags: TextTags | None,
    cover: bytes | None,
    make_editor: EditorFactory = tag_editor,
    announce: Announce | None = None,
) -> TaggedCopy:
    """Text tags and cover on one storage-owned staged copy, verified (§14).

    Exactly one edit attempt. A typed tag failure never publishes the failed
    copy: storage returns the rechecked, still pinned prepared file, which is
    published byte for byte unchanged. With a cover, any typed failure counts
    as a cover failure (artwork warning); without one it is a text-tag
    failure (tag warning). There is no text-only retry. Every other error
    propagates. ``make_editor`` is called as ``(suffix, tags, failures)``
    plus ``cover=`` only when there is one and ``on_save_start=`` only with
    ``announce``.

    ``announce`` (PRODUCT_SPEC §18) gets the one fixed progress line when the
    native save actually starts, while it is still in flight; it is awaited
    before this returns or raises. Its failure is logged and changes nothing.
    """
    if tags is None and cover is None:
        return TaggedCopy(None, [], False, False)
    errors: list[TagError] = []
    options: dict[str, Any] = {} if cover is None else {"cover": cover}
    if announce is None:
        edit = make_editor(media.suffix, tags, errors, **options)
        selection = await storage.stage_edited_copy(staging_key, media, edit)
    else:
        selection = await _announced_edit(
            storage, staging_key, media,
            lambda notify: make_editor(media.suffix, tags, errors, **options,
                                       on_save_start=notify),
            announce,
        )
    failed = bool(errors)
    return TaggedCopy(selection, errors, failed and cover is None, failed and cover is not None)


async def _announced_edit(
    storage: StorageService,
    staging_key: str,
    media: Path,
    build: Callable[[SaveStarted], Editor],
    announce: Announce,
) -> StagedEditResult:
    """``stage_edited_copy`` plus an owned watcher for the save-start line.

    The storage worker thread only hands the ``TagWork`` to the loop once,
    without raising; DB and bus work happen only in the watcher on the loop.
    The watcher is released with ``None`` once the edit returned or raised
    (nothing announced) and is always drained, through repeated caller
    cancellation, before this returns or raises; cancellation is re-raised
    afterwards. A selection storage already returned is discarded exactly
    here if the drain ends in cancellation or an error.
    """
    loop = asyncio.get_running_loop()
    started: asyncio.Future[TagWork | None] = loop.create_future()
    sent = threading.Event()

    def resolve(work: TagWork | None) -> None:
        if not started.done():
            started.set_result(work)

    def notify(work: TagWork) -> None:
        # Storage worker thread: a one-shot, nonthrowing hand-off only.
        if sent.is_set():
            return
        sent.set()
        try:
            loop.call_soon_threadsafe(resolve, work)
        except RuntimeError:  # loop already closed: nothing to announce to
            pass

    async def watch() -> None:
        work = await started
        if work is None:
            return
        try:
            await announce(progress_message(work))
        except Exception as exc:
            # Best effort: the tagged result, cancellation and publish are unchanged.
            logger.warning(
                "tag progress activity not recorded: staging_key=%s error=%s",
                staging_key, type(exc).__name__,
            )

    watcher = loop.create_task(watch())
    try:
        selection = await storage.stage_edited_copy(staging_key, media, build(notify))
    except BaseException:
        # Storage already drained its worker and released what it produced.
        resolve(None)
        await _drain(watcher)
        raise
    # The worker's hand-off was queued before storage's completion callback,
    # so an unresolved future here means nothing was announced.
    resolve(None)
    try:
        await _drain(watcher)
    except BaseException:
        selection.discard()
        raise
    return selection


async def _drain(task: asyncio.Task[None]) -> None:
    """Wait for ``task`` without cancelling it; re-raise caller cancellation after."""
    cancelled = False
    while not task.done():
        try:
            await asyncio.wait((task,))
        except asyncio.CancelledError:
            cancelled = True
    if not task.cancelled():
        task.exception()  # retrieve; ``watch`` itself handles ordinary errors
    if cancelled:
        raise asyncio.CancelledError
