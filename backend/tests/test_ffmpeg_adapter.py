import asyncio
import contextlib
import errno
import os
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any, get_args

import pytest

from app.domain.jobs import AUDIO_OUTPUT_PROFILES, ORIGINAL_OUTPUT_PROFILE, VIDEO_OUTPUT_PROFILES
from app.integrations import ffmpeg as ffmpeg_module
from app.integrations.ffmpeg import (
    ConversionProfile,
    FFmpegError,
    FFmpegFailureCause,
    FFmpegFailureKind,
    FFmpegProcessor,
    output_extension,
)

MERGE_SCRIPT = """#!/bin/sh
out=""
for a in "$@"; do out="$a"; done
printf 'merged' > "$out"
"""

FAIL_SCRIPT = """#!/bin/sh
echo 'Error: invalid codec' >&2
exit 1
"""

SLOW_SCRIPT = """#!/bin/sh
touch {started}
exec sleep 30
"""

IGNORE_TERM_SCRIPT = """#!/bin/sh
trap '' TERM
touch {started}
sleep 30
"""


def _write_script(directory: Path, name: str, body: str) -> str:
    path = directory / name
    path.write_text(body)
    path.chmod(0o755)
    return str(path)


def _merge_inputs(tmp_path: Path) -> tuple[Path, Path, Path]:
    video = tmp_path / "video.mp4"
    audio = tmp_path / "audio.m4a"
    output = tmp_path / "merged.mkv"
    video.write_text("v")
    audio.write_text("a")
    return video, audio, output


async def _wait_for_started(started: Path, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not started.exists():
        if time.monotonic() > deadline:
            raise AssertionError("ffmpeg child never signalled startup")
        await asyncio.sleep(0.01)


def test_merge_streams_copies_without_reencode(tmp_path: Path) -> None:
    binary = _write_script(tmp_path, "ffmpeg", MERGE_SCRIPT)
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video = tmp_path / "video.mp4"
    audio = tmp_path / "audio.m4a"
    output = tmp_path / "merged.mkv"
    video.write_text("v")
    audio.write_text("a")

    asyncio.run(processor.merge_streams(video, audio, output))

    assert output.read_text() == "merged"


def test_merge_failure_raises(tmp_path: Path) -> None:
    binary = _write_script(tmp_path, "ffmpeg", FAIL_SCRIPT)
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(
            processor.merge_streams(
                tmp_path / "v.mp4", tmp_path / "a.m4a", tmp_path / "out.mkv"
            )
        )

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.EXIT_STATUS
    assert "invalid codec" in (exc_info.value.detail or "")


def test_merge_missing_binary(tmp_path: Path) -> None:
    processor = FFmpegProcessor(binary=str(tmp_path / "missing-ffmpeg"), timeout_seconds=10)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(
            processor.merge_streams(
                tmp_path / "v.mp4", tmp_path / "a.m4a", tmp_path / "out.mkv"
            )
        )

    assert exc_info.value.kind is FFmpegFailureKind.BINARY_MISSING
    assert exc_info.value.cause is None


def test_ffmpeg_error_positional_signature_is_compatible() -> None:
    error = FFmpegError(FFmpegFailureKind.FAILED, "boom")

    assert error.kind is FFmpegFailureKind.FAILED
    assert error.detail == "boom"
    assert error.cause is None
    assert str(error) == "failed: boom"

    classified = FFmpegError(
        FFmpegFailureKind.FAILED, "boom", cause=FFmpegFailureCause.NO_OUTPUT
    )
    assert classified.cause is FFmpegFailureCause.NO_OUTPUT
    assert str(classified) == "failed: boom"


def test_cancellation_terminates_child_process(tmp_path: Path) -> None:
    """A cancelled merge must not leave an orphaned FFmpeg process behind."""
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, output = _merge_inputs(tmp_path)
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(
            processor.merge_streams(video, audio, output, on_process_started=seen.append)
        )
        await _wait_for_started(started)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(seen) == 1
    assert seen[0].returncode is not None
    assert not output.exists()


def test_cancellation_kills_process_that_ignores_termination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the grace period the child is force killed, not left running."""
    monkeypatch.setattr(ffmpeg_module, "_TERMINATION_GRACE_SECONDS", 0.2)
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", IGNORE_TERM_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, output = _merge_inputs(tmp_path)
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(
            processor.merge_streams(video, audio, output, on_process_started=seen.append)
        )
        await _wait_for_started(started)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(seen) == 1
    assert seen[0].returncode == -9
    assert not output.exists()


def test_merge_timeout_terminates_process_and_raises(tmp_path: Path) -> None:
    """The timeout path still raises TIMEOUT and reaps the child."""
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=0.5)
    video, audio, output = _merge_inputs(tmp_path)
    seen: list[asyncio.subprocess.Process] = []

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(
            processor.merge_streams(video, audio, output, on_process_started=seen.append)
        )

    assert exc_info.value.kind is FFmpegFailureKind.TIMEOUT
    assert exc_info.value.cause is None
    assert len(seen) == 1
    assert seen[0].returncode is not None
    assert not output.exists()


# Fakes below write partial output to the last argument first, so cleanup
# assertions prove deletion rather than "never written".

ARGV_SCRIPT = """#!/bin/sh
printf '%s\\n' "$@" > {argv}
out=""
for a in "$@"; do out="$a"; done
printf 'converted' > "$out"
"""

PARTIAL_FAIL_SCRIPT = """#!/bin/sh
out=""
for a in "$@"; do out="$a"; done
printf 'partial' > "$out"
echo 'Error: encoder failed' >&2
exit 1
"""

PARTIAL_SLOW_SCRIPT = """#!/bin/sh
out=""
for a in "$@"; do out="$a"; done
printf 'partial' > "$out"
touch {started}
exec sleep 30
"""

PARTIAL_IGNORE_TERM_SCRIPT = """#!/bin/sh
trap '' TERM
out=""
for a in "$@"; do out="$a"; done
printf 'partial' > "$out"
touch {started}
exec sleep 30
"""

LONG_STDERR_SCRIPT = """#!/bin/sh
i=0
while [ $i -lt 600 ]; do printf 'noise-line\\n' >&2; i=$((i+1)); done
echo 'FINAL-MARKER' >&2
exit 1
"""

DELAYED_OK_SCRIPT = """#!/bin/sh
sleep 1
out=""
for a in "$@"; do out="$a"; done
printf 'done' > "$out"
"""

NO_OUTPUT_OK_SCRIPT = """#!/bin/sh
exit 0
"""

EMPTY_OUTPUT_OK_SCRIPT = """#!/bin/sh
out=""
for a in "$@"; do out="$a"; done
: > "$out"
exit 0
"""

_HEAD = ["-hide_banner", "-nostats", "-nostdin", "-y", "-i"]
_AUDIO_MAP = ["-map", "0:a:0", "-vn", "-sn", "-dn"]
_VIDEO_MAP = ["-map", "0:v:0", "-map", "0:a:0", "-sn", "-dn"]
_X264 = ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "medium",
         "-crf", "20", "-pix_fmt", "yuv420p", "-profile:v", "high"]

EXPECTED_PROFILE_ARGS: dict[str, list[str]] = {
    "mp3": [*_AUDIO_MAP, "-c:a", "libmp3lame", "-q:a", "0", "-id3v2_version", "3",
            "-f", "mp3"],
    "wav": [*_AUDIO_MAP, "-c:a", "pcm_s16le", "-rf64", "auto", "-f", "wav"],
    "m4a": [*_AUDIO_MAP, "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart",
            "-f", "ipod"],
    "opus": [*_AUDIO_MAP, "-c:a", "libopus", "-b:a", "160k", "-vbr", "on", "-f", "opus"],
    "flac": [*_AUDIO_MAP, "-c:a", "flac", "-sample_fmt", "s16", "-f", "flac"],
    "mp4": [*_VIDEO_MAP, *_X264, "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-f", "mp4"],
}

EXPECTED_COPY_AUDIO_ARGS: dict[str, list[str]] = {
    "mp3": [*_AUDIO_MAP, "-c:a", "copy", "-id3v2_version", "3", "-f", "mp3"],
    "wav": [*_AUDIO_MAP, "-c:a", "copy", "-rf64", "auto", "-f", "wav"],
    "m4a": [*_AUDIO_MAP, "-c:a", "copy", "-movflags", "+faststart", "-f", "ipod"],
    "opus": [*_AUDIO_MAP, "-c:a", "copy", "-f", "opus"],
    "flac": [*_AUDIO_MAP, "-c:a", "copy", "-f", "flac"],
    "mp4": [*_VIDEO_MAP, *_X264, "-c:a", "copy", "-movflags", "+faststart", "-f", "mp4"],
}

EXPECTED_EXTENSIONS = {
    "mp3": "mp3", "wav": "wav", "m4a": "m4a", "opus": "opus", "flac": "flac", "mp4": "mp4",
}


def _convert_paths(tmp_path: Path, profile: str) -> tuple[Path, Path]:
    source = tmp_path / "source.webm"
    source.write_text("source-media")
    return source, tmp_path / f"out.{EXPECTED_EXTENSIONS[profile]}"


def _run_argv_capture(
    tmp_path: Path, profile: ConversionProfile, *, copy_audio: bool = False,
    copy_video: bool = False,
) -> tuple[list[str], str, Path, Path]:
    argv_file = tmp_path / "argv.txt"
    binary = _write_script(tmp_path, "ffmpeg", ARGV_SCRIPT.format(argv=argv_file))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    source, output = _convert_paths(tmp_path, profile)
    asyncio.run(
        processor.convert(
            source, output, profile, copy_audio=copy_audio, copy_video=copy_video
        )
    )
    return argv_file.read_text().splitlines(), binary, source, output


def test_conversion_profiles_match_domain_minus_original() -> None:
    domain = (AUDIO_OUTPUT_PROFILES | VIDEO_OUTPUT_PROFILES) - {ORIGINAL_OUTPUT_PROFILE}
    assert set(get_args(ConversionProfile)) == domain
    assert set(ffmpeg_module._PROFILES) == domain


@pytest.mark.parametrize("profile", sorted(EXPECTED_EXTENSIONS))
def test_output_extension(profile: ConversionProfile) -> None:
    assert output_extension(profile) == EXPECTED_EXTENSIONS[profile]


@pytest.mark.parametrize("profile", sorted(EXPECTED_PROFILE_ARGS))
def test_convert_exact_argv(tmp_path: Path, profile: ConversionProfile) -> None:
    argv, _, source, output = _run_argv_capture(tmp_path, profile)

    assert argv == [*_HEAD, str(source), *EXPECTED_PROFILE_ARGS[profile], str(output)]
    assert output.read_text() == "converted"
    assert source.read_text() == "source-media"


@pytest.mark.parametrize("profile", sorted(EXPECTED_COPY_AUDIO_ARGS))
def test_convert_copy_audio_argv(tmp_path: Path, profile: ConversionProfile) -> None:
    argv, _, source, output = _run_argv_capture(tmp_path, profile, copy_audio=True)

    assert argv == [*_HEAD, str(source), *EXPECTED_COPY_AUDIO_ARGS[profile], str(output)]


def test_convert_mp4_copy_video_argv(tmp_path: Path) -> None:
    argv, _, source, output = _run_argv_capture(tmp_path, "mp4", copy_video=True)

    assert argv == [
        *_HEAD, str(source), *_VIDEO_MAP, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", "-f", "mp4", str(output),
    ]
    assert "-vf" not in argv


def test_convert_mp4_copy_both_argv(tmp_path: Path) -> None:
    argv, _, source, output = _run_argv_capture(
        tmp_path, "mp4", copy_audio=True, copy_video=True
    )

    assert argv == [
        *_HEAD, str(source), *_VIDEO_MAP, "-c:v", "copy", "-c:a", "copy",
        "-movflags", "+faststart", "-f", "mp4", str(output),
    ]


def test_merge_argv_unchanged(tmp_path: Path) -> None:
    argv_file = tmp_path / "argv.txt"
    binary = _write_script(tmp_path, "ffmpeg", ARGV_SCRIPT.format(argv=argv_file))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, output = _merge_inputs(tmp_path)

    asyncio.run(processor.merge_streams(video, audio, output))

    assert argv_file.read_text().splitlines() == [
        "-y", "-i", str(video), "-i", str(audio), "-c", "copy", str(output),
    ]


@pytest.mark.parametrize(
    ("profile", "output_name"),
    [("mp3", "out.m4a"), ("m4a", "out.mp4"), ("mp4", "out.mkv"), ("opus", "out"),
     ("flac", "out.FLAC")],
)
def test_convert_rejects_suffix_mismatch(
    tmp_path: Path, profile: ConversionProfile, output_name: str
) -> None:
    processor = FFmpegProcessor(binary=str(tmp_path / "missing-ffmpeg"))
    source = tmp_path / "source.webm"

    with pytest.raises(ValueError):
        asyncio.run(processor.convert(source, tmp_path / output_name, profile))


def test_convert_rejects_output_equal_to_input(tmp_path: Path) -> None:
    processor = FFmpegProcessor(binary=str(tmp_path / "missing-ffmpeg"))
    (tmp_path / "sub").mkdir()
    source = tmp_path / "track.mp3"
    source.write_text("source-media")

    with pytest.raises(ValueError):
        asyncio.run(processor.convert(source, tmp_path / "sub" / ".." / "track.mp3", "mp3"))
    assert source.read_text() == "source-media"


@pytest.mark.parametrize("profile", ["mp3", "wav", "m4a", "opus", "flac"])
def test_convert_rejects_copy_video_for_audio_profiles(
    tmp_path: Path, profile: ConversionProfile
) -> None:
    processor = FFmpegProcessor(binary=str(tmp_path / "missing-ffmpeg"))
    source, output = _convert_paths(tmp_path, profile)

    with pytest.raises(ValueError):
        asyncio.run(processor.convert(source, output, profile, copy_video=True))


def test_convert_missing_binary(tmp_path: Path) -> None:
    processor = FFmpegProcessor(binary=str(tmp_path / "missing-ffmpeg"))
    source, output = _convert_paths(tmp_path, "mp3")

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "mp3"))

    assert exc_info.value.kind is FFmpegFailureKind.BINARY_MISSING
    assert exc_info.value.cause is None
    assert source.read_text() == "source-media"


def test_convert_unstartable_binary_fails(tmp_path: Path) -> None:
    binary = tmp_path / "ffmpeg"
    binary.write_text("not executable")
    binary.chmod(0o644)
    processor = FFmpegProcessor(binary=str(binary))
    source, output = _convert_paths(tmp_path, "mp3")

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "mp3"))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.SPAWN
    assert "could not be started" in (exc_info.value.detail or "")


def test_convert_failure_removes_partial_output_and_keeps_input(tmp_path: Path) -> None:
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_FAIL_SCRIPT)
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "opus")
    seen: list[asyncio.subprocess.Process] = []

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "opus", on_process_started=seen.append))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.EXIT_STATUS
    assert "encoder failed" in (exc_info.value.detail or "")
    assert len(seen) == 1
    assert seen[0].returncode == 1
    assert not output.exists()
    assert source.read_text() == "source-media"


def test_convert_failure_stderr_is_tail_only(tmp_path: Path) -> None:
    binary = _write_script(tmp_path, "ffmpeg", LONG_STDERR_SCRIPT)
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "wav")

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "wav"))

    detail = exc_info.value.detail or ""
    assert len(detail) == ffmpeg_module._STDERR_TAIL_BYTES
    assert detail.endswith("FINAL-MARKER\n")


def test_convert_timeout_removes_partial_output_and_reaps(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(
        binary=binary, timeout_seconds=10, conversion_timeout_seconds=0.5
    )
    source, output = _convert_paths(tmp_path, "mp4")
    seen: list[asyncio.subprocess.Process] = []

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "mp4", on_process_started=seen.append))

    assert exc_info.value.kind is FFmpegFailureKind.TIMEOUT
    assert exc_info.value.cause is None
    assert "0.5s" in (exc_info.value.detail or "")
    assert started.exists()
    assert len(seen) == 1
    assert seen[0].returncode is not None
    assert not output.exists()
    assert source.read_text() == "source-media"


def test_conversion_timeout_is_separate_from_merge_timeout(tmp_path: Path) -> None:
    """Convert ignores the short merge timeout; merge still honours it."""
    binary = _write_script(tmp_path, "ffmpeg", DELAYED_OK_SCRIPT)
    processor = FFmpegProcessor(
        binary=binary, timeout_seconds=0.3, conversion_timeout_seconds=10
    )
    source, output = _convert_paths(tmp_path, "flac")

    asyncio.run(processor.convert(source, output, "flac"))
    assert output.read_text() == "done"

    video, audio, merged = _merge_inputs(tmp_path)
    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.merge_streams(video, audio, merged))
    assert exc_info.value.kind is FFmpegFailureKind.TIMEOUT


def test_default_timeouts() -> None:
    processor = FFmpegProcessor()
    assert processor._timeout_seconds == 600.0
    assert processor._conversion_timeout_seconds == 3600.0


def test_convert_cancellation_removes_partial_output_and_reaps(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "m4a")
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(
            processor.convert(source, output, "m4a", on_process_started=seen.append)
        )
        await _wait_for_started(started)
        assert output.read_text() == "partial"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(seen) == 1
    assert seen[0].returncode is not None
    assert not output.exists()
    assert source.read_text() == "source-media"


def test_convert_cancellation_kills_process_ignoring_termination(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ffmpeg_module, "_TERMINATION_GRACE_SECONDS", 0.2)
    started = tmp_path / "started"
    binary = _write_script(
        tmp_path, "ffmpeg", PARTIAL_IGNORE_TERM_SCRIPT.format(started=started)
    )
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "mp3")
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(
            processor.convert(source, output, "mp3", on_process_started=seen.append)
        )
        await _wait_for_started(started)
        assert output.read_text() == "partial"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(seen) == 1
    assert seen[0].returncode == -9
    assert not output.exists()
    assert source.read_text() == "source-media"


def test_cleanup_oserror_does_not_mask_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_FAIL_SCRIPT)
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "mp3")
    original_unlink = Path.unlink

    def failing_unlink(self: Path, missing_ok: bool = False) -> None:
        if self == output:
            raise PermissionError("denied")
        original_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", failing_unlink)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "mp3"))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert source.read_text() == "source-media"


def test_merge_failure_removes_partial_output_and_keeps_inputs(tmp_path: Path) -> None:
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_FAIL_SCRIPT)
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, output = _merge_inputs(tmp_path)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.merge_streams(video, audio, output))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert not output.exists()
    assert video.read_text() == "v"
    assert audio.read_text() == "a"


def test_merge_timeout_removes_partial_output(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=0.5)
    video, audio, output = _merge_inputs(tmp_path)
    seen: list[asyncio.subprocess.Process] = []

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(
            processor.merge_streams(video, audio, output, on_process_started=seen.append)
        )

    assert exc_info.value.kind is FFmpegFailureKind.TIMEOUT
    assert started.exists()
    assert seen[0].returncode is not None
    assert not output.exists()
    assert video.read_text() == "v"
    assert audio.read_text() == "a"


def test_merge_cancellation_removes_partial_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ffmpeg_module, "_TERMINATION_GRACE_SECONDS", 0.2)
    started = tmp_path / "started"
    binary = _write_script(
        tmp_path, "ffmpeg", PARTIAL_IGNORE_TERM_SCRIPT.format(started=started)
    )
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, output = _merge_inputs(tmp_path)
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(
            processor.merge_streams(video, audio, output, on_process_started=seen.append)
        )
        await _wait_for_started(started)
        assert output.read_text() == "partial"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert seen[0].returncode == -9
    assert not output.exists()
    assert video.read_text() == "v"
    assert audio.read_text() == "a"


@pytest.mark.parametrize(
    ("script", "written"), [(NO_OUTPUT_OK_SCRIPT, False), (EMPTY_OUTPUT_OK_SCRIPT, True)]
)
def test_convert_without_output_fails_and_removes_file(
    tmp_path: Path, script: str, written: bool
) -> None:
    binary = _write_script(tmp_path, "ffmpeg", script)
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "flac")

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "flac"))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.NO_OUTPUT
    assert exc_info.value.detail == "ffmpeg produced no output"
    assert not output.exists()
    assert source.read_text() == "source-media"


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO, errno.ENOTDIR])
def test_convert_unverifiable_output_after_success_fails_and_removes_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    binary = _write_script(tmp_path, "ffmpeg", MERGE_SCRIPT)
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "flac")
    original_stat = Path.stat
    raised: list[OSError] = []

    def failing_stat(self: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if self == output and follow_symlinks:
            error = OSError(code, os.strerror(code))
            raised.append(error)
            raise error
        return original_stat(self, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", failing_stat)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(processor.convert(source, output, "flac"))

    monkeypatch.undo()
    assert raised, "post-run output stat was not exercised"
    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.OUTPUT_UNVERIFIABLE
    assert "could not be checked" in (exc_info.value.detail or "")
    assert exc_info.value.__cause__ is raised[-1]
    if code == errno.EACCES:
        assert isinstance(exc_info.value.__cause__, PermissionError)
    assert not output.exists()
    assert source.read_text() == "source-media"


def test_merge_does_not_require_output(tmp_path: Path) -> None:
    binary = _write_script(tmp_path, "ffmpeg", NO_OUTPUT_OK_SCRIPT)
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, output = _merge_inputs(tmp_path)

    asyncio.run(processor.merge_streams(video, audio, output))

    assert not output.exists()


def _assert_reaped_now(process: asyncio.subprocess.Process) -> None:
    # Synchronous on purpose: no await between the adapter returning and this
    # check, so nothing else can reap the child and mask a missing reap.
    assert process.returncode == -9
    with pytest.raises(ProcessLookupError):
        os.kill(process.pid, 0)


async def _reap_leftovers(
    processes: list[asyncio.subprocess.Process],
    wait: Callable[[], Awaitable[int]] | None = None,
) -> None:
    # Test fallback only, after all observations.
    for process in processes:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await asyncio.wait_for((wait or process.wait)(), timeout=5.0)


def test_second_cancel_during_grace_kills_child_and_removes_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real second task.cancel() while the first cancel waits out the grace period."""
    monkeypatch.setattr(ffmpeg_module, "_TERMINATION_GRACE_SECONDS", 10.0)
    started = tmp_path / "started"
    binary = _write_script(
        tmp_path, "ffmpeg", PARTIAL_IGNORE_TERM_SCRIPT.format(started=started)
    )
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "mp3")
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(
            processor.convert(source, output, "mp3", on_process_started=seen.append)
        )
        try:
            await _wait_for_started(started)
            task.cancel()
            await asyncio.sleep(0.3)
            # The child ignores SIGTERM, so the task is still inside the grace wait.
            assert not task.done()
            assert seen[0].returncode is None
            began = time.monotonic()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            _assert_reaped_now(seen[0])
            assert time.monotonic() - began < 5.0
        finally:
            await _reap_leftovers(seen)

    asyncio.run(run())

    assert not output.exists()
    assert source.read_text() == "source-media"


def test_interrupted_termination_on_timeout_kills_child_and_removes_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deterministic variant: termination itself raises CancelledError on timeout."""

    async def cancelled_termination(
        process: asyncio.subprocess.Process, grace_seconds: float
    ) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(ffmpeg_module, "ensure_process_terminated", cancelled_termination)
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", PARTIAL_SLOW_SCRIPT.format(started=started))
    # The production wait_for limit is only a wide safety bound; the timeout
    # itself is triggered below, after the real child wrote output and marker.
    processor = FFmpegProcessor(binary=binary, conversion_timeout_seconds=60.0)
    source, output = _convert_paths(tmp_path, "wav")
    seen: list[asyncio.subprocess.Process] = []
    precondition_errors: list[BaseException] = []

    def on_started(process: asyncio.subprocess.Process) -> None:
        seen.append(process)

        async def timeout_after_partial_output() -> tuple[bytes, bytes]:
            try:
                await _wait_for_started(started)
                assert output.read_text() == "partial"
            except BaseException as exc:  # reported after the run, not masked
                precondition_errors.append(exc)
            raise TimeoutError

        monkeypatch.setattr(process, "communicate", timeout_after_partial_output)

    async def run() -> None:
        try:
            with pytest.raises(asyncio.CancelledError):
                await processor.convert(source, output, "wav", on_process_started=on_started)
            _assert_reaped_now(seen[0])
        finally:
            await _reap_leftovers(seen)

    asyncio.run(run())

    assert not precondition_errors, precondition_errors
    assert started.exists()
    assert not output.exists()
    assert source.read_text() == "source-media"


class _GatedReap:
    """Holds the post-kill ``process.wait()`` until released.

    Only waits issued after the adapter's own ``kill()`` are gated, so the
    grace-period wait inside ``ensure_process_terminated`` stays real.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._monkeypatch = monkeypatch
        self.task: asyncio.Task[None] | None = None
        self.terminate_sent = asyncio.Event()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.extra_cancels: list[bool] = []
        self.waiter: asyncio.Task[object] | None = None
        self.waiter_cancelled = False
        self.waiter_completed = False
        self.original_wait: Callable[[], Awaitable[int]] | None = None
        self._armed = False
        self._cancel_on_enter = False

    def cancel_on_enter(self) -> None:
        self._cancel_on_enter = True

    def install(self, process: asyncio.subprocess.Process) -> None:
        original_wait = process.wait
        original_kill = process.kill
        original_terminate = process.terminate
        self.original_wait = original_wait

        def terminate() -> None:
            original_terminate()
            self.terminate_sent.set()

        def kill() -> None:
            self._armed = True
            original_kill()

        async def wait() -> int:
            if not self._armed:
                return await original_wait()
            self.waiter = asyncio.current_task()
            self.entered.set()
            if self._cancel_on_enter:
                asyncio.get_running_loop().call_soon(self._extra_cancel)
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.waiter_cancelled = True
                raise
            result = await original_wait()
            self.waiter_completed = True
            return result

        self._monkeypatch.setattr(process, "terminate", terminate)
        self._monkeypatch.setattr(process, "kill", kill)
        self._monkeypatch.setattr(process, "wait", wait)

    def _extra_cancel(self) -> None:
        assert self.task is not None
        self.extra_cancels.append(self.task.cancel())


def test_extra_cancel_during_reap_does_not_abort_reap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A third cancel while the killed child is being reaped is absorbed."""
    monkeypatch.setattr(ffmpeg_module, "_TERMINATION_GRACE_SECONDS", 10.0)
    started = tmp_path / "started"
    binary = _write_script(
        tmp_path, "ffmpeg", PARTIAL_IGNORE_TERM_SCRIPT.format(started=started)
    )
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "opus")
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        gate = _GatedReap(monkeypatch)
        gate.cancel_on_enter()

        def on_started(process: asyncio.subprocess.Process) -> None:
            seen.append(process)
            gate.install(process)

        task = asyncio.create_task(
            processor.convert(source, output, "opus", on_process_started=on_started)
        )
        gate.task = task
        try:
            await _wait_for_started(started)
            assert output.read_text() == "partial"
            task.cancel()
            await asyncio.wait_for(gate.terminate_sent.wait(), timeout=5.0)
            began = time.monotonic()
            task.cancel()
            await asyncio.wait_for(gate.entered.wait(), timeout=5.0)
            for _ in range(10):
                await asyncio.sleep(0)
            # The third cancel was applied to the live task but did not end it
            # nor tear down the single reap waiter.
            assert gate.extra_cancels == [True]
            assert task.cancelling() == 3
            assert not task.done()
            assert gate.waiter is not None and not gate.waiter.done()
            assert not gate.waiter_cancelled
            gate.release.set()
            with pytest.raises(asyncio.CancelledError):
                await task
            _assert_reaped_now(seen[0])
            assert gate.waiter_completed
            assert gate.waiter.done() and not gate.waiter.cancelled()
            assert asyncio.all_tasks() == {asyncio.current_task()}
            assert time.monotonic() - began < 5.0
        finally:
            gate.release.set()
            await _reap_leftovers(seen, gate.original_wait)

    asyncio.run(run())

    assert not output.exists()
    assert source.read_text() == "source-media"


def test_reap_wait_is_bounded_and_waiter_is_drained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If the reap never completes, the adapter gives up after the bound and
    cancels and drains its own waiter instead of leaking it."""
    monkeypatch.setattr(ffmpeg_module, "_TERMINATION_GRACE_SECONDS", 10.0)
    monkeypatch.setattr(ffmpeg_module, "_REAP_TIMEOUT_SECONDS", 0.3)
    started = tmp_path / "started"
    binary = _write_script(
        tmp_path, "ffmpeg", PARTIAL_IGNORE_TERM_SCRIPT.format(started=started)
    )
    processor = FFmpegProcessor(binary=binary)
    source, output = _convert_paths(tmp_path, "flac")
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        gate = _GatedReap(monkeypatch)

        def on_started(process: asyncio.subprocess.Process) -> None:
            seen.append(process)
            gate.install(process)

        task = asyncio.create_task(
            processor.convert(source, output, "flac", on_process_started=on_started)
        )
        try:
            await _wait_for_started(started)
            task.cancel()
            await asyncio.wait_for(gate.terminate_sent.wait(), timeout=5.0)
            began = time.monotonic()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            elapsed = time.monotonic() - began
            assert gate.entered.is_set()
            assert gate.waiter is not None
            assert gate.waiter.done() and gate.waiter.cancelled()
            assert gate.waiter_cancelled
            assert not gate.waiter_completed
            assert asyncio.all_tasks() == {asyncio.current_task()}
            assert 0.3 <= elapsed < 5.0
        finally:
            gate.release.set()
            await _reap_leftovers(seen, gate.original_wait)

    asyncio.run(run())

    assert not output.exists()
    assert source.read_text() == "source-media"


# Existing output targets: the adapter refuses them before any spawn/callback.

MARKER_SCRIPT = """#!/bin/sh
touch {marker}
out=""
for a in "$@"; do out="$a"; done
printf 'clobbered' > "$out"
"""

EXISTING_KINDS = ["regular", "symlink", "dangling", "directory"]

Call = Callable[[Path], Coroutine[Any, Any, None]]


def _plant_existing(kind: str, output: Path, tmp_path: Path) -> Callable[[], None]:
    """Create ``kind`` at ``output``; return a check that it is fully intact."""
    target = tmp_path / "link-target.bin"
    if kind == "regular":
        output.write_text("existing")

        def check() -> None:
            assert not output.is_symlink() and output.read_text() == "existing"
    elif kind == "symlink":
        target.write_text("target")
        output.symlink_to(target)

        def check() -> None:
            assert output.is_symlink() and os.readlink(output) == str(target)
            assert target.read_text() == "target"
    elif kind == "dangling":
        output.symlink_to(target)

        def check() -> None:
            assert output.is_symlink() and os.readlink(output) == str(target)
            assert not os.path.lexists(target)
    else:
        output.mkdir()
        (output / "keep.txt").write_text("kept")

        def check() -> None:
            assert output.is_dir() and not output.is_symlink()
            assert [p.name for p in output.iterdir()] == ["keep.txt"]
            assert (output / "keep.txt").read_text() == "kept"
    return check


def _guarded_call(
    tmp_path: Path, operation: str, seen: list[asyncio.subprocess.Process]
) -> tuple[Path, Call, Callable[[], None]]:
    """Marker fake binary plus intact inputs; returns (output, call, inputs_intact)."""
    marker = tmp_path / "spawned"
    binary = _write_script(tmp_path, "ffmpeg", MARKER_SCRIPT.format(marker=marker))
    processor = FFmpegProcessor(binary=binary, timeout_seconds=10)
    video, audio, merged = _merge_inputs(tmp_path)
    source, converted = _convert_paths(tmp_path, "mp3")

    async def call(output: Path) -> None:
        if operation == "merge":
            await processor.merge_streams(video, audio, output, on_process_started=seen.append)
        else:
            await processor.convert(source, output, "mp3", on_process_started=seen.append)

    def inputs_intact() -> None:
        assert not marker.exists()
        assert not seen
        assert video.read_text() == "v" and audio.read_text() == "a"
        assert source.read_text() == "source-media"

    return (merged if operation == "merge" else converted), call, inputs_intact


@pytest.mark.parametrize("operation", ["merge", "convert"])
@pytest.mark.parametrize("kind", EXISTING_KINDS)
def test_existing_output_is_refused_before_spawn(
    tmp_path: Path, operation: str, kind: str
) -> None:
    seen: list[asyncio.subprocess.Process] = []
    output, call, inputs_intact = _guarded_call(tmp_path, operation, seen)
    intact = _plant_existing(kind, output, tmp_path)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(call(output))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.OUTPUT_GUARD
    assert "already exists" in (exc_info.value.detail or "")
    intact()
    inputs_intact()


@pytest.mark.parametrize("operation", ["merge", "convert"])
def test_unverifiable_output_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    seen: list[asyncio.subprocess.Process] = []
    output, call, inputs_intact = _guarded_call(tmp_path, operation, seen)
    output.write_text("existing")
    original_lstat = Path.lstat

    def denied_lstat(self: Path) -> os.stat_result:
        if self == output:
            raise PermissionError("denied")
        return original_lstat(self)

    monkeypatch.setattr(Path, "lstat", denied_lstat)

    with pytest.raises(FFmpegError) as exc_info:
        asyncio.run(call(output))

    assert exc_info.value.kind is FFmpegFailureKind.FAILED
    assert exc_info.value.cause is FFmpegFailureCause.OUTPUT_GUARD
    assert "could not be checked" in (exc_info.value.detail or "")
    monkeypatch.undo()
    assert output.read_text() == "existing"
    inputs_intact()


@pytest.mark.parametrize("case", ["suffix", "same_as_input", "copy_video"])
def test_convert_value_errors_keep_priority_over_existing_output(
    tmp_path: Path, case: str
) -> None:
    marker = tmp_path / "spawned"
    binary = _write_script(tmp_path, "ffmpeg", MARKER_SCRIPT.format(marker=marker))
    processor = FFmpegProcessor(binary=binary)
    source = tmp_path / "track.mp3"
    source.write_text("source-media")
    if case == "suffix":
        output = tmp_path / "out.m4a"
        output.write_text("existing")
    elif case == "same_as_input":
        output = tmp_path / "alias.mp3"
        output.symlink_to(source)
    else:
        output = tmp_path / "out.mp3"
        output.write_text("existing")

    with pytest.raises(ValueError):
        asyncio.run(
            processor.convert(source, output, "mp3", copy_video=case == "copy_video")
        )

    assert not marker.exists()
    assert source.read_text() == "source-media"
    if case == "same_as_input":
        assert output.is_symlink() and os.readlink(output) == str(source)
    else:
        assert output.read_text() == "existing"


# --- ffprobe dimension measurement (read-only, best effort) ---------------------------

PROBE_SCRIPT = """#!/bin/sh
printf '%s\\n' "$@" > {argv}
cat <<'JSON'
{payload}
JSON
exit {code}
"""


def _probe_binary(
    tmp_path: Path, payload: str, *, code: int = 0, argv: Path | None = None
) -> str:
    return _write_script(
        tmp_path, "ffprobe",
        PROBE_SCRIPT.format(argv=argv or tmp_path / "argv", payload=payload, code=code),
    )


def _probe(
    tmp_path: Path, binary: str, **kwargs: Any
) -> ffmpeg_module.VideoDimensions | None:
    media = tmp_path / "media.mp4"
    media.write_text("staged")
    processor = FFmpegProcessor(ffprobe_binary=binary, **kwargs)
    result = asyncio.run(processor.probe_video_dimensions(media))
    assert media.read_text() == "staged"  # probing never touches the staged media
    return result


@pytest.mark.parametrize("width, height, label", [
    (1920, 1080, "1080p"),
    (1080, 1920, "1080p"),  # portrait: short edge names the label
    (1280, 720, "720p"),
    (853, 480, "480p"),
])
def test_probe_returns_dimensions_and_short_edge_label(
    tmp_path: Path, width: int, height: int, label: str
) -> None:
    payload = f'{{"streams": [{{"width": {width}, "height": {height}}}]}}'
    argv = tmp_path / "argv"
    result = _probe(tmp_path, _probe_binary(tmp_path, payload, argv=argv))

    assert result == (width, height)
    assert result is not None and result.height == height and result.label == label
    # Fixed argv, width/height only (no rotation or side data), container and
    # protocol whitelists before the input, local path last.
    assert argv.read_text().splitlines() == [
        "-v", "error", "-select_streams", "V:0", "-show_entries", "stream=width,height",
        "-of", "json", "-format_whitelist", "mov,matroska", "-protocol_whitelist", "file",
        "-i", str(tmp_path / "media.mp4"),
    ]


@pytest.mark.parametrize("payload", [
    "",
    "not json",
    "[]",
    '{"streams": []}',
    '{"streams": {}}',
    '{"streams": [1]}',
    '{"streams": [{"width": 1920}]}',
    '{"streams": [{"height": 1080}]}',
    '{"streams": [{"width": 0, "height": 1080}]}',
    '{"streams": [{"width": 1920, "height": -1}]}',
    '{"streams": [{"width": 19.2, "height": 1080}]}',
    '{"streams": [{"width": "1920", "height": 1080}]}',
    '{"streams": [{"width": true, "height": 1080}]}',
    '{"streams": [{"width": null, "height": 1080}]}',
    '{"streams": [{"width": 1920, "height": 1080}, {"width": 1, "height": 1}]}',
])
def test_probe_invalid_stream_data_is_unknown(tmp_path: Path, payload: str) -> None:
    assert _probe(tmp_path, _probe_binary(tmp_path, payload)) is None


def test_probe_nonzero_exit_is_unknown_even_with_valid_output(tmp_path: Path) -> None:
    payload = '{"streams": [{"width": 1920, "height": 1080}]}'
    assert _probe(tmp_path, _probe_binary(tmp_path, payload, code=1)) is None


def test_probe_missing_binary_is_unknown(tmp_path: Path) -> None:
    assert _probe(tmp_path, str(tmp_path / "missing-ffprobe")) is None


def test_probe_timeout_is_unknown_and_reaps_child(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffprobe", SLOW_SCRIPT.format(started=started))
    media = tmp_path / "media.mp4"
    media.write_text("staged")
    processor = FFmpegProcessor(ffprobe_binary=binary, probe_timeout_seconds=0.5)
    seen: list[asyncio.subprocess.Process] = []

    assert asyncio.run(processor.probe_video_dimensions(media, seen.append)) is None

    assert len(seen) == 1 and seen[0].returncode is not None
    assert media.read_text() == "staged"


def test_probe_cancellation_propagates_reaps_child_and_keeps_media(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffprobe", SLOW_SCRIPT.format(started=started))
    media = tmp_path / "media.mp4"
    media.write_text("staged")
    processor = FFmpegProcessor(ffprobe_binary=binary)
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(processor.probe_video_dimensions(media, seen.append))
        await _wait_for_started(started)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(seen) == 1 and seen[0].returncode is not None
    assert media.read_text() == "staged"


# --- M6.7 square track cover ------------------------------------------------

COVER_SCRIPT = """#!/bin/sh
for a in "$@"; do printf '%s\\n' "$a" >> '{argv}'; done
cat > '{stdin}'
printf '\\377\\330\\377cover\\377\\331'
"""

COVER_EMPTY_SCRIPT = """#!/bin/sh
cat > /dev/null
"""

COVER_HUGE_SCRIPT = """#!/bin/sh
cat > /dev/null
dd if=/dev/zero bs=1048576 count=4 2>/dev/null
"""

COVER_FAIL_SCRIPT = """#!/bin/sh
cat > /dev/null
echo 'Invalid data found when processing input' >&2
exit 1
"""

THUMBNAIL = b"\x89PNG\r\n\x1a\n" + b"thumbnail bytes"


def _cover(binary: str, image_format: Any = "png", **kwargs: Any) -> bytes:
    processor = FFmpegProcessor(binary=binary, **kwargs)
    return asyncio.run(processor.square_cover(THUMBNAIL, image_format))


@pytest.mark.parametrize("image_format, demuxer", [
    ("jpeg", "jpeg_pipe"), ("png", "png_pipe"), ("webp", "webp_pipe"),
])
def test_square_cover_exact_argv_and_pipes_only(
    tmp_path: Path, image_format: Any, demuxer: str,
) -> None:
    argv, stdin = tmp_path / "argv", tmp_path / "stdin"
    binary = _write_script(tmp_path, "ffmpeg", COVER_SCRIPT.format(argv=argv, stdin=stdin))

    assert _cover(binary, image_format) == b"\xff\xd8\xffcover\xff\xd9"

    # Image bytes arrive on stdin, the JPEG leaves on stdout: no path at all.
    assert stdin.read_bytes() == THUMBNAIL
    assert argv.read_text().splitlines() == [
        "-hide_banner", "-nostats", "-nostdin", "-loglevel", "error",
        "-protocol_whitelist", "pipe",
        "-max_pixels", "50000000",
        "-f", demuxer, "-i", "pipe:0",
        "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn",
        "-vf", "crop=w=trunc(min(iw\\,ih)/2)*2:h=trunc(min(iw\\,ih)/2)*2,"
               "scale=w=min(iw\\,1000):h=min(ih\\,1000):flags=lanczos,format=yuvj420p",
        "-c:v", "mjpeg", "-q:v", "2",
        "-fs", str(ffmpeg_module.COVER_OUTPUT_LIMIT_BYTES),
        "-f", "mjpeg", "pipe:1",
    ]
    # No temporary input/output file was created anywhere next to it.
    assert sorted(tmp_path.iterdir()) == sorted([tmp_path / "ffmpeg", argv, stdin])


def test_square_cover_nonzero_exit_is_exit_status(tmp_path: Path) -> None:
    with pytest.raises(FFmpegError) as caught:
        _cover(_write_script(tmp_path, "ffmpeg", COVER_FAIL_SCRIPT))
    assert caught.value.kind is FFmpegFailureKind.FAILED
    assert caught.value.cause is FFmpegFailureCause.EXIT_STATUS


def test_square_cover_empty_output_is_no_output(tmp_path: Path) -> None:
    with pytest.raises(FFmpegError) as caught:
        _cover(_write_script(tmp_path, "ffmpeg", COVER_EMPTY_SCRIPT))
    assert caught.value.kind is FFmpegFailureKind.FAILED
    assert caught.value.cause is FFmpegFailureCause.NO_OUTPUT


def test_square_cover_output_at_the_limit_fails_unclassified(tmp_path: Path) -> None:
    with pytest.raises(FFmpegError) as caught:
        _cover(_write_script(tmp_path, "ffmpeg", COVER_HUGE_SCRIPT))
    assert caught.value.kind is FFmpegFailureKind.FAILED
    assert caught.value.cause is None


def test_square_cover_missing_binary(tmp_path: Path) -> None:
    with pytest.raises(FFmpegError) as caught:
        _cover(str(tmp_path / "missing-ffmpeg"))
    assert caught.value.kind is FFmpegFailureKind.BINARY_MISSING


def test_square_cover_unstartable_binary_is_spawn(tmp_path: Path) -> None:
    binary = tmp_path / "ffmpeg"
    binary.write_text("not executable")
    binary.chmod(0o644)
    with pytest.raises(FFmpegError) as caught:
        _cover(str(binary))
    assert caught.value.cause is FFmpegFailureCause.SPAWN


def test_square_cover_timeout_terminates_and_reaps(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary, cover_timeout_seconds=0.5)
    seen: list[asyncio.subprocess.Process] = []

    with pytest.raises(FFmpegError) as caught:
        asyncio.run(processor.square_cover(THUMBNAIL, "png", seen.append))

    assert caught.value.kind is FFmpegFailureKind.TIMEOUT
    assert len(seen) == 1 and seen[0].returncode is not None


def test_square_cover_cancellation_terminates_reaps_and_propagates(tmp_path: Path) -> None:
    started = tmp_path / "started"
    binary = _write_script(tmp_path, "ffmpeg", SLOW_SCRIPT.format(started=started))
    processor = FFmpegProcessor(binary=binary)
    seen: list[asyncio.subprocess.Process] = []

    async def run() -> None:
        task = asyncio.create_task(processor.square_cover(THUMBNAIL, "png", seen.append))
        await _wait_for_started(started)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(seen) == 1 and seen[0].returncode is not None


def test_cover_timeout_default_is_separate() -> None:
    processor = FFmpegProcessor()
    assert processor._cover_timeout_seconds == 30.0
    assert processor._timeout_seconds == 600.0
