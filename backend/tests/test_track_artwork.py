"""M6.7 track artwork service (PRODUCT_SPEC §14, ARCHITECTURE §14).

Deterministic and network-free: real staging storage and Mutagen on a tiny
FLAC, a stub FFmpeg cover step. Real FFmpeg image processing is covered in
``test_ffmpeg_real_smoke.py``.
"""

import asyncio
import logging
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO

import pytest
from mutagen.flac import FLAC, Picture

from app.integrations.ffmpeg import FFmpegError, FFmpegFailureCause, FFmpegFailureKind
from app.integrations.mutagen_tags import TagError, TagErrorKind, TagWork
from app.services import track_artwork
from app.services.storage_service import (
    MediaFileNotRegularError,
    StoragePathError,
    StorageService,
)
from app.services.text_tags import TextTags
from app.services.track_artwork import (
    CoverResult,
    is_complete_jpeg,
    new_thumbnail_stem,
    prepare_track_cover,
    sniff_image_format,
    stage_tagged_copy,
    tag_editor,
    wants_track_artwork,
)
from tests.test_staged_tag_copy import KEY, leftovers, make_storage, no_fd_leak, tiny_flac

COVER = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"square-cover" + b"\xff\xd9"
JPEG_IN = b"\xff\xd8\xff\xdb" + b"thumbnail" + b"\xff\xd9"
PNG_IN = b"\x89PNG\r\n\x1a\n" + b"thumbnail"
WEBP_IN = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"thumbnail"
STEM = "thumbnail-0123456789abcdef"
TAGS = TextTags(title="Şarkı", artists=("A",))


class StubCover:
    """Stands in for ``FFmpegProcessor.square_cover``."""

    def __init__(
        self, result: bytes = COVER, error: BaseException | None = None,
        on_call: Callable[[], None] | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.on_call = on_call
        self.calls: list[tuple[bytes, str]] = []
        self.registered: list[Any] = []

    async def square_cover(
        self, image: bytes, image_format: str, on_process_started: Any = None,
    ) -> bytes:
        self.calls.append((image, image_format))
        self.registered.append(on_process_started)
        if self.on_call is not None:
            self.on_call()
        if self.error is not None:
            raise self.error
        return self.result


class Cancel:
    def __init__(self) -> None:
        self.cancelled = False
        self.checks = 0

    async def __call__(self) -> None:
        self.checks += 1
        if self.cancelled:
            raise asyncio.CancelledError


def thumbnail(storage: StorageService, data: bytes, name: str = f"{STEM}.jpg",
              key: str = KEY) -> Path:
    path = storage.job_staging_dir(key) / name
    path.write_bytes(data)
    return path


def cover_for(
    storage: StorageService, ffmpeg: StubCover, *, check: Cancel | None = None,
    stem: str = STEM,
) -> CoverResult:
    return asyncio.run(prepare_track_cover(
        storage=storage, staging_key=KEY, stem=stem, ffmpeg=ffmpeg,  # type: ignore[arg-type]
        check_cancelled=check or Cancel(), on_process_started=lambda process: None,
    ))


# --- small helpers ------------------------------------------------------------


def test_thumbnail_stem_is_fresh_and_a_single_segment() -> None:
    first, second = new_thumbnail_stem(), new_thumbnail_stem()
    assert first != second
    assert first.startswith("thumbnail-") and Path(first).name == first and "." not in first


@pytest.mark.parametrize("kind, output, wanted", [
    ("audio_only", None, True),
    ("audio_only", "mp3", True),
    ("audio_only", "m4a", True),
    ("audio_only", "flac", True),
    ("audio_only", "opus", True),
    ("audio_only", "wav", False),
    ("muxed", None, False),
    ("video_only", "mp4", False),
])
def test_only_audio_that_can_carry_a_cover_asks_for_a_thumbnail(
    kind: str, output: Any, wanted: bool,
) -> None:
    assert wants_track_artwork(kind, output) is wanted


@pytest.mark.parametrize("data, expected", [
    (JPEG_IN, "jpeg"), (PNG_IN, "png"), (WEBP_IN, "webp"),
    (b"GIF89a....", None), (b"RIFF\x00\x00\x00\x00WAVE", None), (b"", None),
])
def test_real_image_type_is_sniffed(data: bytes, expected: str | None) -> None:
    assert sniff_image_format(data) == expected


@pytest.mark.parametrize("data, ok", [
    (COVER, True), (COVER[:-2], False), (b"\x89PNG\r\n\x1a\n\xff\xd9", False),
    (b"\xff\xd8\xff\xd9", False),
])
def test_cover_output_must_be_a_complete_jpeg(data: bytes, ok: bool) -> None:
    assert is_complete_jpeg(data) is ok


# --- preparing the cover --------------------------------------------------------


def test_missing_thumbnail_is_silent_and_starts_no_process(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    ffmpeg = StubCover()
    with no_fd_leak():
        assert cover_for(storage, ffmpeg) == CoverResult(None, False)
    assert ffmpeg.calls == []


@pytest.mark.parametrize("extension, data, image_format", [
    ("jpg", JPEG_IN, "jpeg"), ("jpeg", JPEG_IN, "jpeg"), ("png", PNG_IN, "png"),
    ("webp", WEBP_IN, "webp"), ("jpg", PNG_IN, "png"),  # real type wins over the name
])
def test_own_thumbnail_bytes_are_square_cropped(
    tmp_path: Path, extension: str, data: bytes, image_format: str,
) -> None:
    storage = make_storage(tmp_path)
    source = thumbnail(storage, data, f"{STEM}.{extension}")
    ffmpeg = StubCover()
    with no_fd_leak():
        assert cover_for(storage, ffmpeg) == CoverResult(COVER, False)
    assert ffmpeg.calls == [(data, image_format)]
    assert ffmpeg.registered[0] is not None  # the caller's process registration
    assert source.read_bytes() == data  # never modified


def test_other_attempt_other_item_and_playlist_images_are_never_used(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN, "thumbnail-ffffffffffffffff.jpg")  # earlier attempt
    thumbnail(storage, JPEG_IN, "media.jpg")
    thumbnail(storage, JPEG_IN, "playlist.jpg")
    thumbnail(storage, JPEG_IN, f"{STEM}.jpg", key="other-child")  # another item
    ffmpeg = StubCover()
    assert cover_for(storage, ffmpeg) == CoverResult(None, False)
    assert ffmpeg.calls == []


def test_input_above_the_limit_is_a_warning_without_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(track_artwork, "THUMBNAIL_INPUT_LIMIT_BYTES", len(JPEG_IN) - 1)
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    ffmpeg = StubCover()
    with caplog.at_level(logging.WARNING, logger="app.services.track_artwork"):
        assert cover_for(storage, ffmpeg) == CoverResult(None, True)
    assert ffmpeg.calls == []
    assert "input limit" in caplog.text and str(tmp_path) not in caplog.text


def test_input_at_the_limit_is_processed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(track_artwork, "THUMBNAIL_INPUT_LIMIT_BYTES", len(JPEG_IN))
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    ffmpeg = StubCover()
    assert cover_for(storage, ffmpeg) == CoverResult(COVER, False)
    assert ffmpeg.calls == [(JPEG_IN, "jpeg")]


def test_read_is_bounded_to_limit_plus_one(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    path = thumbnail(storage, b"x" * 100)
    assert asyncio.run(storage.read_staged_bytes(KEY, path, limit=10)) == b"x" * 11
    assert asyncio.run(storage.read_staged_bytes(KEY, path, limit=100)) == b"x" * 100
    assert asyncio.run(storage.read_staged_bytes(KEY, path.with_name("gone.jpg"), limit=10)) is None


def test_unrecognised_image_is_a_warning_without_processing(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, b"GIF89a not decodable here")
    ffmpeg = StubCover()
    assert cover_for(storage, ffmpeg) == CoverResult(None, True)
    assert ffmpeg.calls == []


@pytest.mark.parametrize("error", [
    FFmpegError(FFmpegFailureKind.FAILED, "/secret/path", cause=FFmpegFailureCause.EXIT_STATUS),
    FFmpegError(FFmpegFailureKind.FAILED, None, cause=FFmpegFailureCause.NO_OUTPUT),
    FFmpegError(FFmpegFailureKind.FAILED, "too big"),
    FFmpegError(FFmpegFailureKind.TIMEOUT, "slow"),
    FFmpegError(FFmpegFailureKind.BINARY_MISSING, "missing"),
], ids=["exit", "no_output", "limit", "timeout", "missing"])
def test_broken_or_unprocessable_image_is_only_a_warning(
    tmp_path: Path, error: FFmpegError, caplog: pytest.LogCaptureFixture,
) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    with caplog.at_level(logging.WARNING, logger="app.services.track_artwork"):
        assert cover_for(storage, StubCover(error=error)) == CoverResult(None, True)
    assert "/secret/path" not in caplog.text


@pytest.mark.parametrize("output", [COVER[:-2], b"", PNG_IN], ids=["truncated", "empty", "png"])
def test_output_that_is_not_a_complete_jpeg_is_a_warning(tmp_path: Path, output: bytes) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    assert cover_for(storage, StubCover(result=output)) == CoverResult(None, True)


def test_cancellation_wins_over_a_failed_cover_process(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    check = Cancel()

    def cancel() -> None:
        check.cancelled = True  # e.g. the SIGTERM sent for Cancel made FFmpeg exit

    error = FFmpegError(FFmpegFailureKind.FAILED, "", cause=FFmpegFailureCause.EXIT_STATUS)
    with pytest.raises(asyncio.CancelledError):
        cover_for(storage, StubCover(error=error, on_call=cancel), check=check)


def test_cancellation_after_a_successful_cover_propagates(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    check = Cancel()

    def cancel() -> None:
        check.cancelled = True

    with pytest.raises(asyncio.CancelledError):
        cover_for(storage, StubCover(on_call=cancel), check=check)


def test_cancellation_before_reading_starts_nothing(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    thumbnail(storage, JPEG_IN)
    check = Cancel()
    check.cancelled = True
    ffmpeg = StubCover()
    with pytest.raises(asyncio.CancelledError):
        cover_for(storage, ffmpeg, check=check)
    assert ffmpeg.calls == []


def test_symlinked_thumbnail_is_a_containment_error_not_a_warning(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(JPEG_IN)
    os.symlink(outside, storage.job_staging_dir(KEY) / f"{STEM}.jpg")
    ffmpeg = StubCover()
    with no_fd_leak(), pytest.raises(StoragePathError):
        cover_for(storage, ffmpeg)
    assert ffmpeg.calls == [] and outside.read_bytes() == JPEG_IN


def test_non_regular_thumbnail_entry_is_a_storage_error(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    (storage.job_staging_dir(KEY) / f"{STEM}.jpg").mkdir()
    with pytest.raises(MediaFileNotRegularError):
        cover_for(storage, StubCover())


def test_invalid_staging_key_is_rejected_before_any_read(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    with pytest.raises(ValueError):
        asyncio.run(prepare_track_cover(
            storage=storage, staging_key="../escape", stem=STEM,
            ffmpeg=StubCover(),  # type: ignore[arg-type]
            check_cancelled=Cancel(), on_process_started=lambda process: None,
        ))


# --- one staged copy for tags and cover ---------------------------------------------


def staged_flac(storage: StorageService, data: bytes | None = None) -> Path:
    path = storage.job_staging_dir(KEY) / "media.flac"
    path.write_bytes(tiny_flac() if data is None else data)
    return path


def tagged(
    storage: StorageService, media: Path, *, tags: TextTags | None, cover: bytes | None,
    make_editor: Any = tag_editor,
) -> track_artwork.TaggedCopy:
    return asyncio.run(stage_tagged_copy(
        storage, KEY, media, tags=tags, cover=cover, make_editor=make_editor,
    ))


def front_covers(path: Path) -> list[bytes]:
    return [p.data for p in FLAC(path).pictures if p.type == 3]


def test_tags_and_cover_share_one_verified_copy(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    with no_fd_leak():
        result = tagged(storage, media, tags=TAGS, cover=COVER)
        assert result.selection is not None and result.selection.edited
        assert (result.tags_failed, result.cover_failed, result.errors) == (False, False, [])
        audio = FLAC(result.selection.path)
        assert audio.tags is not None and audio["title"] == ["Şarkı"]
        assert front_covers(result.selection.path) == [COVER]
        result.selection.discard()
    assert media.read_bytes() == tiny_flac()  # prepared output never edited
    assert leftovers(storage) == ["media.flac"]


def test_cover_without_metadata_is_still_embedded(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    result = tagged(storage, media, tags=None, cover=COVER)
    assert result.selection is not None and result.selection.edited
    assert front_covers(result.selection.path) == [COVER]
    assert "title" not in FLAC(result.selection.path)
    result.selection.discard()


def test_nothing_to_write_does_not_touch_storage(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    assert tagged(storage, media, tags=None, cover=None) == (None, [], False, False)
    assert leftovers(storage) == ["media.flac"]


def test_existing_front_cover_is_kept_and_no_copy_is_made_without_tags(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    audio = FLAC(media)
    old = Picture()
    old.type, old.mime, old.data = 3, "image/png", b"\x89PNG old cover"
    audio.add_picture(old)
    audio.save()
    before = media.read_bytes()
    result = tagged(storage, media, tags=None, cover=COVER)
    assert result.selection is not None and not result.selection.edited
    assert (result.tags_failed, result.cover_failed) == (False, False)
    result.selection.discard()
    assert media.read_bytes() == before
    assert leftovers(storage) == ["media.flac"]


def cover_refusing_editor(suffix: str, tags: Any, failures: list[TagError],
                          cover: bytes | None = None) -> Callable[[BinaryIO], bool]:
    if cover is None:
        return tag_editor(suffix, tags, failures)

    def refuse(handle: BinaryIO) -> bool:
        handle.write(b"half written")  # a failed candidate must never be published
        failures.append(TagError(TagErrorKind.VERIFY, "cover re-read differs"))
        return False

    return refuse


def test_failed_cover_embed_keeps_the_prepared_output_without_text_retry(
    tmp_path: Path,
) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    calls: list[bytes | None] = []

    def counting(suffix: str, tags: Any, failures: list[TagError],
                 cover: bytes | None = None) -> Callable[[BinaryIO], bool]:
        calls.append(cover)
        return cover_refusing_editor(suffix, tags, failures, cover)

    with no_fd_leak():
        result = tagged(storage, media, tags=TAGS, cover=COVER, make_editor=counting)
        # The rechecked, pinned prepared file is chosen; nothing is retried.
        assert result.selection is not None and not result.selection.edited
        assert result.selection.path == media
        assert (result.tags_failed, result.cover_failed) == (False, True)
        assert [error.kind for error in result.errors] == [TagErrorKind.VERIFY]
        result.selection.discard()
    assert calls == [COVER]
    assert media.read_bytes() == tiny_flac()
    assert leftovers(storage) == ["media.flac"]


def test_text_only_failure_is_a_tag_failure(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage, b"fLaC")
    with no_fd_leak():
        result = tagged(storage, media, tags=TAGS, cover=None)
        assert result.selection is not None and not result.selection.edited
        assert (result.tags_failed, result.cover_failed) == (True, False)
        result.selection.discard()
    assert media.read_bytes() == b"fLaC"


def test_failed_cover_only_keeps_the_prepared_output(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    with no_fd_leak():
        result = tagged(storage, media, tags=None, cover=COVER,
                        make_editor=cover_refusing_editor)
        assert result.selection is not None and not result.selection.edited
        assert result.selection.path == media
        assert (result.tags_failed, result.cover_failed) == (False, True)
        result.selection.discard()
    assert media.read_bytes() == tiny_flac()
    assert leftovers(storage) == ["media.flac"]


def test_unparseable_media_with_cover_is_one_cover_failure(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage, b"fLaC")
    with no_fd_leak():
        result = tagged(storage, media, tags=TAGS, cover=COVER)
        assert result.selection is not None and not result.selection.edited
        assert (result.tags_failed, result.cover_failed) == (False, True)
        assert len(result.errors) == 1
        result.selection.discard()
    assert media.read_bytes() == b"fLaC"
    assert leftovers(storage) == ["media.flac"]


def test_genuine_io_error_in_the_edit_propagates(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)

    def broken(suffix: str, tags: Any, failures: Any, cover: Any = None) -> Any:
        def edit(handle: BinaryIO) -> bool:
            raise OSError(28, "No space left on device")
        return edit

    with no_fd_leak(), pytest.raises(OSError):
        tagged(storage, media, tags=TAGS, cover=COVER, make_editor=broken)
    assert leftovers(storage) == ["media.flac"]


# --- save-start progress line (UI-ACTIVITY-TAG-PROGRESS, PRODUCT_SPEC §18) ----------


async def loop_turn() -> None:
    """One deterministic event-loop turn (no timing sleep)."""
    turned = asyncio.get_running_loop().create_future()
    asyncio.get_running_loop().call_soon(turned.set_result, None)
    await turned


def with_front_cover(media: Path) -> None:
    audio = FLAC(media)
    old = Picture()
    old.type, old.mime, old.data = 3, "image/png", b"\x89PNG old cover"
    audio.add_picture(old)
    audio.save()


async def announced(
    storage: StorageService, media: Path, *, tags: TextTags | None, cover: bytes | None,
    announce: Any, make_editor: Any = tag_editor,
) -> track_artwork.TaggedCopy:
    result = await stage_tagged_copy(
        storage, KEY, media, tags=tags, cover=cover, make_editor=make_editor,
        announce=announce,
    )
    # The watcher is owned and drained: no task outlives the call.
    assert asyncio.all_tasks() == {asyncio.current_task()}
    return result


@pytest.mark.parametrize("tags, cover, held, expected", [
    (TAGS, None, False, ["Writing metadata"]),
    (None, COVER, False, ["Embedding cover art"]),
    (TAGS, COVER, False, ["Writing metadata and embedding cover art"]),
    (TAGS, COVER, True, ["Writing metadata"]),  # existing cover kept
    (None, COVER, True, []),  # existing cover kept, nothing else to write
], ids=["metadata", "cover", "both", "held_cover_with_tags", "held_cover_only"])
def test_one_fixed_progress_line_for_the_actual_work(
    tmp_path: Path, tags: TextTags | None, cover: bytes | None, held: bool,
    expected: list[str],
) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    if held:
        with_front_cover(media)
    lines: list[str] = []

    async def announce(message: str) -> None:
        lines.append(message)

    with no_fd_leak():
        result = asyncio.run(announced(storage, media, tags=tags, cover=cover,
                                       announce=announce))
        assert result.selection is not None
        assert result.selection.edited is bool(expected)
        result.selection.discard()
    assert lines == expected
    assert leftovers(storage) == ["media.flac"]


@pytest.mark.parametrize("data, tags_failed, cover_failed", [
    (b"OggS\x00\x02 not flac", False, False),  # unsupported: unchanged, silent
    (b"fLaC", False, True),  # refused before saving: the existing fallback
], ids=["unsupported", "refused"])
def test_unsupported_or_refused_edit_announces_nothing(
    tmp_path: Path, data: bytes, tags_failed: bool, cover_failed: bool,
) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage, data)
    lines: list[str] = []

    async def announce(message: str) -> None:
        lines.append(message)

    with no_fd_leak():
        result = asyncio.run(announced(storage, media, tags=TAGS, cover=COVER,
                                       announce=announce))
        assert result.selection is not None and not result.selection.edited
        assert (result.tags_failed, result.cover_failed) == (tags_failed, cover_failed)
        result.selection.discard()
    assert lines == [] and media.read_bytes() == data


def test_progress_line_is_delivered_while_the_save_is_still_in_flight(
    tmp_path: Path,
) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    release, saved = threading.Event(), threading.Event()

    def holding_editor(suffix: str, tags: Any, failures: list[TagError], cover: Any = None,
                       *, on_save_start: Any) -> Callable[[BinaryIO], bool]:
        def hold(work: Any) -> None:
            on_save_start(work)
            assert release.wait(5), "test did not release the save"

        edit = tag_editor(suffix, tags, failures, cover, on_save_start=hold)

        def run(handle: BinaryIO) -> bool:
            try:
                return edit(handle)
            finally:
                saved.set()

        return run

    async def main() -> track_artwork.TaggedCopy:
        delivered = asyncio.Event()
        lines: list[tuple[str, bool]] = []

        async def announce(message: str) -> None:
            lines.append((message, saved.is_set()))
            delivered.set()

        task = asyncio.create_task(stage_tagged_copy(
            storage, KEY, media, tags=TAGS, cover=COVER, make_editor=holding_editor,
            announce=announce,
        ))
        await asyncio.wait_for(delivered.wait(), 5)
        # Delivered live, while the storage worker still holds the save.
        assert lines == [("Writing metadata and embedding cover art", False)]
        assert not task.done()
        release.set()
        result = await task
        assert lines == [("Writing metadata and embedding cover art", False)]
        return result

    try:
        with no_fd_leak():
            result = asyncio.run(main())
            assert result.selection is not None and result.selection.edited
            assert front_covers(result.selection.path) == [COVER]
            result.selection.discard()
    finally:
        release.set()


def test_failed_announcement_changes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)

    async def announce(message: str) -> None:
        raise RuntimeError("database is locked")

    with no_fd_leak(), caplog.at_level(logging.WARNING, logger="app.services.track_artwork"):
        result = asyncio.run(announced(storage, media, tags=TAGS, cover=COVER,
                                       announce=announce))
        assert result.selection is not None and result.selection.edited
        assert (result.tags_failed, result.cover_failed, result.errors) == (False, False, [])
        assert front_covers(result.selection.path) == [COVER]
        result.selection.discard()
    assert "tag progress activity not recorded" in caplog.text
    assert "database is locked" not in caplog.text


def test_edit_error_after_the_announcement_drains_then_propagates(tmp_path: Path) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    lines: list[str] = []

    def failing_after_start(suffix: str, tags: Any, failures: Any, cover: Any = None,
                            *, on_save_start: Any) -> Callable[[BinaryIO], bool]:
        def edit(handle: BinaryIO) -> bool:
            on_save_start(TagWork(metadata=True, cover=False))
            raise OSError(28, "No space left on device")
        return edit

    async def announce(message: str) -> None:
        await loop_turn()  # still running when storage has already raised
        lines.append(message)

    async def main() -> None:
        with pytest.raises(OSError):
            await announced(storage, media, tags=TAGS, cover=None, announce=announce,
                            make_editor=failing_after_start)
        assert asyncio.all_tasks() == {asyncio.current_task()}

    with no_fd_leak():
        asyncio.run(main())
    assert lines == ["Writing metadata"]
    assert leftovers(storage) == ["media.flac"]


def test_repeated_cancel_during_post_storage_drain_discards_selection_once(
    tmp_path: Path,
) -> None:
    storage = make_storage(tmp_path)
    media = staged_flac(storage)
    real_stage = storage.stage_edited_copy
    selections: list[Any] = []

    async def main() -> None:
        entered, release, returned = asyncio.Event(), asyncio.Event(), asyncio.Event()
        lines: list[str] = []

        async def spy(staging_key: str, source: Path, edit: Any) -> Any:
            result = await real_stage(staging_key, source, edit)
            selections.append(result)
            returned.set()
            return result

        async def announce(message: str) -> None:
            entered.set()
            await release.wait()
            lines.append(message)

        storage.stage_edited_copy = spy  # type: ignore[method-assign]
        task = asyncio.create_task(stage_tagged_copy(
            storage, KEY, media, tags=TAGS, cover=None, announce=announce,
        ))
        await asyncio.wait_for(entered.wait(), 5)
        await asyncio.wait_for(returned.wait(), 5)
        # Storage returned a pinned edited copy; only the watcher is draining.
        [selection] = selections
        assert selection.edited and selection.path.exists()
        for _ in range(3):
            task.cancel()
            await loop_turn()
            assert not task.done()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert lines == ["Writing metadata"]  # the announcement itself completed
        assert asyncio.all_tasks() == {asyncio.current_task()}

    with no_fd_leak():
        asyncio.run(main())
    [selection] = selections
    assert not selection.path.exists()  # own copy unlinked, pin closed
    assert leftovers(storage) == ["media.flac"]
    assert media.read_bytes() == tiny_flac()
