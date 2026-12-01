"""M7-PlexLayout S1: Plex Music job folder naming and storage support.

ARCHITECTURE §31 "M7-PlexLayout" / "Folder name format (N2)". These tests
exercise the storage boundary only; runner wiring is covered by
``test_plex_music_layout.py`` and the single-job Plex tests in ``test_jobs.py``.
"""

import asyncio
import os
import shutil
import threading
from pathlib import Path
from typing import Any

import pytest

from app.services.storage_service import (
    DestinationUnavailableError,
    LibraryCopyPlaced,
    PlacementCancelled,
    StoragePathError,
    StorageService,
    StorageTargetError,
)
from app.utils.filenames import (
    plex_music_folder_name,
    sanitize_path_segment,
    validate_plex_music_folder_name,
)
from tests.test_storage_utils import _exdev_for_source

JOB_ID = "0123456789abcdef0123456789abcdef"
ITEM_ID = "fedcba9876543210fedcba9876543210"
FOLDER = f"Song [job-{JOB_ID}]"


# --- N2 name helper ---------------------------------------------------------


class TestFolderName:
    def test_job_and_item_scopes(self) -> None:
        assert plex_music_folder_name("job", JOB_ID, "Song") == FOLDER
        assert plex_music_folder_name("item", ITEM_ID, "Track") == f"Track [item-{ITEM_ID}]"

    def test_same_id_in_different_scopes_never_collides(self) -> None:
        assert plex_music_folder_name("job", JOB_ID, "T") != plex_music_folder_name(
            "item", JOB_ID, "T"
        )

    def test_deterministic_for_same_identity(self) -> None:
        title = "Çok  Güzel / Şarkı: \x07Live?"
        assert plex_music_folder_name("item", ITEM_ID, title) == plex_music_folder_name(
            "item", ITEM_ID, title
        )

    @pytest.mark.parametrize(
        ("title", "readable"),
        [
            ("../../etc", ".._.._etc"),
            ("a/b\\c", "a_b_c"),
            ("  spaced. . ", "spaced"),
            ("bell\x07​", "bell"),
            ("...", "download"),
        ],
    )
    def test_title_is_cleaned_into_one_segment(self, title: str, readable: str) -> None:
        name = plex_music_folder_name("job", JOB_ID, title)
        assert name == f"{readable} [job-{JOB_ID}]"
        assert "/" not in name and Path(name).name == name

    @pytest.mark.parametrize("title", [None, "", "   "])
    def test_missing_title_uses_untitled(self, title: str | None) -> None:
        assert plex_music_folder_name("item", ITEM_ID, title) == f"Untitled [item-{ITEM_ID}]"

    def test_long_unicode_title_is_cut_and_suffix_kept(self) -> None:
        name = plex_music_folder_name("item", ITEM_ID, "ğ" * 400)
        assert len(name.encode()) <= 150
        assert name.endswith(f" [item-{ITEM_ID}]")
        assert name.startswith("ğ")
        validate_plex_music_folder_name(name)

    @pytest.mark.parametrize("scope", ["job", "item"])
    @pytest.mark.parametrize(
        ("title", "readable"),
        [
            # Unicode whitespace exposed only once the trailing dot is trimmed.
            ("Şarkı .", "Şarkı"),
            ("Live  .", "Live"),
            ("abc . . .", "abc"),
            (" .", "download"),
        ],
    )
    def test_unicode_space_before_trailing_dot_passes_own_validator(
        self, scope: str, title: str, readable: str
    ) -> None:
        identity = JOB_ID if scope == "job" else ITEM_ID
        name = plex_music_folder_name(scope, identity, title)
        assert name == f"{readable} [{scope}-{identity}]"
        assert validate_plex_music_folder_name(name) == name

    @pytest.mark.parametrize("scope", ["job", "item"])
    @pytest.mark.parametrize(
        ("room", "tail", "kept"),
        [
            (3, "　bbb", ""),   # cut ends right after an ideographic space
            (3, " .zzz", ""),  # cut ends on NBSP + dot
            (2, " xyz", ""),   # cut ends right after NBSP
            (2, "ğğğ", "ğ"),        # control: a plain multi-byte cut is kept
        ],
    )
    def test_utf8_cut_exposing_unicode_space_passes_own_validator(
        self, scope: str, room: int, tail: str, kept: str
    ) -> None:
        identity = JOB_ID if scope == "job" else ITEM_ID
        suffix = f" [{scope}-{identity}]"
        budget = 150 - len(suffix.encode())
        # ``room`` bytes of the tail fit exactly at the 150-byte cut.
        head = "a" * (budget - room)
        name = plex_music_folder_name(scope, identity, head + tail)
        assert validate_plex_music_folder_name(name) == name
        assert len(name.encode()) <= 150
        assert name.endswith(suffix)
        assert name == f"{head}{kept}{suffix}"

    @pytest.mark.parametrize("scope", ["job", "item"])
    @pytest.mark.parametrize(
        "title",
        [
            "Song",
            "Test Video",
            "Çok  Güzel / Şarkı: \x07Live?",
            "  spaced. . ",
            "a [b]",
            "...",
            "é",  # decomposed input is stored NFC
            "ğ" * 400,
            "x" * 300,
            "日本語のタイトル " * 20,
            "a b",  # inner NBSP is kept
        ],
    )
    def test_previously_valid_names_are_byte_identical(
        self, scope: str, title: str
    ) -> None:
        """A title that passed with one cleaning pass keeps the exact same name."""
        identity = JOB_ID if scope == "job" else ITEM_ID
        suffix = f" [{scope}-{identity}]"
        budget = 150 - len(suffix.encode())
        single_pass = f"{sanitize_path_segment(title, max_bytes=budget)}{suffix}"
        assert validate_plex_music_folder_name(single_pass) == single_pass
        assert plex_music_folder_name(scope, identity, title).encode() == single_pass.encode()

    @pytest.mark.parametrize(
        ("scope", "identity"),
        [
            ("album", JOB_ID),
            ("", JOB_ID),
            ("job", JOB_ID.upper()),
            ("job", JOB_ID[:-1]),
            ("job", JOB_ID + "0"),
            ("job", "../" + JOB_ID[3:]),
        ],
    )
    def test_invalid_scope_or_identity_rejected(self, scope: str, identity: str) -> None:
        with pytest.raises(ValueError):
            plex_music_folder_name(scope, identity, "Song")


class TestFolderValidator:
    @pytest.mark.parametrize(
        "name",
        [
            FOLDER,
            f"Untitled [item-{ITEM_ID}]",
            f"a [b] [job-{JOB_ID}]",
            f"download [job-{JOB_ID}]",
        ],
    )
    def test_accepts_well_formed_names(self, name: str) -> None:
        assert validate_plex_music_folder_name(name) == name

    @pytest.mark.parametrize(
        "name",
        [
            "Song",
            ".",
            "..",
            f"[job-{JOB_ID}]",
            f" [job-{JOB_ID}]",
            f"Song [job-{JOB_ID.upper()}]",
            f"Song [job-{JOB_ID[:-1]}]",
            f"Song [album-{JOB_ID}]",
            f"Song [job-{JOB_ID}] ",
            f"Song [job-{JOB_ID}]/x",
            f"a/b [job-{JOB_ID}]",
            f"../x [job-{JOB_ID}]",
            f"a\\b [job-{JOB_ID}]",
            f" Song [job-{JOB_ID}]",
            f"Song. [job-{JOB_ID}]",
            f"So\x00ng [job-{JOB_ID}]",
            f"So\nng [job-{JOB_ID}]",
            f"Song:1 [job-{JOB_ID}]",
            f"{'x' * 120} [job-{JOB_ID}]",
        ],
    )
    def test_rejects_malformed_names(self, name: str) -> None:
        with pytest.raises(ValueError):
            validate_plex_music_folder_name(name)

    @pytest.mark.parametrize("name", [None, b"Song", 1])
    def test_rejects_non_strings(self, name: Any) -> None:
        with pytest.raises(TypeError):
            validate_plex_music_folder_name(name)


# --- Storage: optional job folder on Plex Music placement --------------------


def _storage(tmp_path: Path) -> tuple[StorageService, Path, Path]:
    music, video = tmp_path / "plex-music", tmp_path / "plex-video"
    music.mkdir()
    video.mkdir()
    storage = StorageService(
        tmp_path / "staging", tmp_path / "library",
        plex_music_root=music, plex_video_root=video,
    )
    storage.ensure_layout()
    storage.initialize_delete_roots()
    return storage, music, video


def _staged(storage: StorageService, key: str = "job", name: str = "media.m4a") -> Path:
    source = storage.job_staging_dir(key) / name
    source.write_text("media")
    return source


def _place(
    storage: StorageService, source: Path, folder: str | None = FOLDER, **kwargs: Any
) -> Any:
    options: dict[str, Any] = {
        "media_kind": "audio", "title": "Song", "staging_key": "job",
        "destination": "plex_music", **kwargs,
    }
    return asyncio.run(storage.place_final(source, plex_folder=folder, **options))


def _visible(directory: Path) -> list[str]:
    return sorted(name for name in os.listdir(directory) if not name.startswith("."))


def test_single_publishes_into_job_folder_with_nested_catalog_path(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    source = _staged(storage)

    result = _place(storage, source)

    assert result.storage_type == "plex_music"
    assert result.relative_path == f"{FOLDER}/Song.m4a"
    assert os.listdir(music) == [FOLDER]
    assert os.listdir(music / FOLDER) == ["Song.m4a"]
    assert (music / FOLDER / "Song.m4a").read_text() == "media"
    assert not source.exists()
    assert storage.verify_media_file(
        "plex_music", result.relative_path, result.identity
    ) == music.resolve() / FOLDER / "Song.m4a"


def test_child_publishes_into_item_folder(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    folder = plex_music_folder_name("item", ITEM_ID, "Track")
    source = _staged(storage, "child")

    result = asyncio.run(storage.place_child_final(
        "child", source, media_kind="audio", title="Track",
        destination="plex_music", plex_folder=folder,
    ))

    assert result.relative_path == f"{folder}/Track.m4a"
    assert os.listdir(music / folder) == ["Track.m4a"]
    assert not source.exists()
    prepared = storage.prepare_media_file("plex_music", result.relative_path)
    try:
        assert prepared.identity == result.identity
    finally:
        prepared.close()


def test_same_title_in_separate_folders_is_isolated(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    other = plex_music_folder_name("job", ITEM_ID, "Song")

    first = _place(storage, _staged(storage))
    second = _place(storage, _staged(storage), folder=other)

    assert first.relative_path == f"{FOLDER}/Song.m4a"
    assert second.relative_path == f"{other}/Song.m4a"
    assert sorted(os.listdir(music)) == sorted([FOLDER, other])


def test_existing_folder_is_reused_and_existing_file_kept(tmp_path: Path) -> None:
    """Retry/restart or a grouped job reuse the same real directory, no clobber."""
    storage, music, _ = _storage(tmp_path)
    first = _place(storage, _staged(storage))
    folder_before = (music / FOLDER).stat()
    file_before = (music / FOLDER / "Song.m4a").stat()

    second = _place(storage, _staged(storage))

    assert second.relative_path == f"{FOLDER}/Song (2).m4a"
    folder_after = (music / FOLDER).stat()
    assert (folder_after.st_dev, folder_after.st_ino) == (
        folder_before.st_dev, folder_before.st_ino
    )
    kept = (music / FOLDER / "Song.m4a").stat()
    assert (kept.st_ino, kept.st_mtime_ns) == (file_before.st_ino, file_before.st_mtime_ns)
    assert first.identity != second.identity


def test_flat_placement_unchanged_without_folder(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    result = _place(storage, _staged(storage), folder=None)
    assert result.relative_path == "Song.m4a"
    assert os.listdir(music) == ["Song.m4a"]


def test_library_copy_stays_flat_with_job_folder(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)

    result = _place(storage, _staged(storage), library_copy=True)

    assert result.relative_path == f"{FOLDER}/Song.m4a"
    assert isinstance(result.library_copy, LibraryCopyPlaced)
    assert result.library_copy.placement.relative_path == "audio/Song.m4a"
    assert os.listdir(tmp_path / "library" / "audio") == ["Song.m4a"]


@pytest.mark.parametrize(
    "folder",
    [
        "Song",
        "..",
        f"../Song [job-{JOB_ID}]",
        f"a/Song [job-{JOB_ID}]",
        f"Song [job-{JOB_ID.upper()}]",
        f"Song [job-{JOB_ID}]/..",
    ],
)
def test_malformed_folder_rejected_before_any_io(tmp_path: Path, folder: str) -> None:
    storage, music, _ = _storage(tmp_path)
    source = _staged(storage)

    with pytest.raises(ValueError):
        _place(storage, source, folder=folder)
    with pytest.raises(ValueError):
        asyncio.run(storage.place_child_final(
            "job", source, media_kind="audio", title="Song",
            destination="plex_music", plex_folder=folder,
        ))

    assert os.listdir(music) == []
    assert not (tmp_path / "Song").exists()
    assert source.read_text() == "media"


@pytest.mark.parametrize(
    ("destination", "media_kind"), [("plex_video", "video"), ("app_library", "audio")]
)
def test_folder_refused_outside_plex_music(
    tmp_path: Path, destination: str, media_kind: str
) -> None:
    storage, music, video = _storage(tmp_path)
    source = _staged(storage)

    with pytest.raises(StorageTargetError):
        _place(storage, source, destination=destination, media_kind=media_kind)
    with pytest.raises(StorageTargetError):
        asyncio.run(storage.place_child_final(
            "job", source, media_kind=media_kind, title="Song",
            destination=destination, plex_folder=FOLDER,
        ))

    assert os.listdir(music) == [] and os.listdir(video) == []
    assert not list((tmp_path / "library" / media_kind).iterdir())
    assert source.read_text() == "media"


def _plant_symlink_to_dir(music: Path, tmp_path: Path) -> Path:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (music / FOLDER).symlink_to(target, target_is_directory=True)
    return target


def _plant_inner_symlink(music: Path, tmp_path: Path) -> Path:
    inner = music / "inner"
    inner.mkdir()
    (music / FOLDER).symlink_to(inner, target_is_directory=True)
    return inner


def _plant_dangling_symlink(music: Path, tmp_path: Path) -> Path:
    (music / FOLDER).symlink_to(tmp_path / "missing")
    return tmp_path / "missing"


def _plant_file(music: Path, tmp_path: Path) -> Path:
    (music / FOLDER).write_text("user file")
    return music / FOLDER


def _plant_fifo(music: Path, tmp_path: Path) -> Path:
    os.mkfifo(music / FOLDER)
    return music / FOLDER


@pytest.mark.parametrize(
    "plant",
    [_plant_symlink_to_dir, _plant_inner_symlink, _plant_dangling_symlink, _plant_file,
     _plant_fifo],
)
def test_non_directory_at_folder_name_fails_closed_untouched(
    tmp_path: Path, plant: Any
) -> None:
    storage, music, _ = _storage(tmp_path)
    target = plant(music, tmp_path)
    before = os.lstat(music / FOLDER)
    source = _staged(storage)

    with pytest.raises(StoragePathError):
        _place(storage, source)

    after = os.lstat(music / FOLDER)
    assert (after.st_ino, after.st_mode, after.st_mtime_ns) == (
        before.st_ino, before.st_mode, before.st_mtime_ns
    )
    if target.is_dir():
        assert os.listdir(target) == []
    if plant is _plant_file:
        assert target.read_text() == "user file"
    assert source.read_text() == "media"
    assert not list((tmp_path / "library" / "audio").iterdir())  # no fallback


def test_folder_replaced_during_copy_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage, music, _ = _storage(tmp_path)
    source = _staged(storage)
    moved = music / "moved"
    real_copy = shutil.copyfileobj

    def copy_then_swap(original: Any, copied: Any) -> None:
        real_copy(original, copied)
        (music / FOLDER).rename(moved)
        (music / FOLDER).mkdir()

    monkeypatch.setattr(os, "link", _exdev_for_source(os.link))
    monkeypatch.setattr(shutil, "copyfileobj", copy_then_swap)

    with pytest.raises(StoragePathError):
        _place(storage, source)

    assert os.listdir(music / FOLDER) == []
    assert _visible(moved) == []
    assert source.read_text() == "media"


def test_root_replaced_during_copy_publishes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage, music, _ = _storage(tmp_path)
    source = _staged(storage)
    old_root = tmp_path / "plex-music-old"
    real_copy = shutil.copyfileobj

    def copy_then_swap(original: Any, copied: Any) -> None:
        real_copy(original, copied)
        music.rename(old_root)
        (music / FOLDER).mkdir(parents=True)

    monkeypatch.setattr(os, "link", _exdev_for_source(os.link))
    monkeypatch.setattr(shutil, "copyfileobj", copy_then_swap)

    with pytest.raises(DestinationUnavailableError):
        _place(storage, source)

    assert os.listdir(music / FOLDER) == []
    assert os.listdir(old_root / FOLDER) == []  # own temp removed, nothing visible
    assert source.read_text() == "media"


def test_root_replaced_before_placement_creates_no_folder(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    source = _staged(storage)
    music.rename(tmp_path / "plex-music-old")
    music.mkdir()

    with pytest.raises(DestinationUnavailableError):
        _place(storage, source)

    assert os.listdir(music) == []
    assert os.listdir(tmp_path / "plex-music-old") == []
    assert source.read_text() == "media"


def test_cancel_before_publish_leaves_only_empty_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    storage, music, _ = _storage(tmp_path)
    source = _staged(storage)
    cancelled = threading.Event()
    real_copy = shutil.copyfileobj

    def copy_then_cancel(original: Any, copied: Any) -> None:
        real_copy(original, copied)
        cancelled.set()

    monkeypatch.setattr(os, "link", _exdev_for_source(os.link))
    monkeypatch.setattr(shutil, "copyfileobj", copy_then_cancel)

    with pytest.raises(PlacementCancelled):
        _place(
            storage, source, cancel_requested=cancelled.is_set,
            publish_guard=threading.Lock(),
        )

    # Accepted residual (ARCH §31): the empty job folder may remain.
    assert os.listdir(music) == [FOLDER]
    assert os.listdir(music / FOLDER) == []
    assert source.read_text() == "media"


def test_cancel_after_publication_keeps_published_file(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    cancelled = threading.Event()
    guard = threading.Lock()

    result = _place(
        storage, _staged(storage), cancel_requested=cancelled.is_set, publish_guard=guard,
    )
    with guard:
        cancelled.set()

    assert (music / result.relative_path).read_text() == "media"


def test_catalog_delete_of_nested_file_keeps_folder_and_sibling(tmp_path: Path) -> None:
    storage, music, _ = _storage(tmp_path)
    first = _place(storage, _staged(storage))
    second = _place(storage, _staged(storage))

    prepared = storage.prepare_media_file("plex_music", first.relative_path)
    try:
        prepared.delete()
    finally:
        prepared.close()

    assert (music / FOLDER).is_dir()
    assert os.listdir(music / FOLDER) == ["Song (2).m4a"]
    assert storage.verify_media_file(
        "plex_music", second.relative_path, second.identity
    ) == music.resolve() / second.relative_path
