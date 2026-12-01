"""M7-PlexLayout S3: runner wiring of Plex Music folders for collections.

PRODUCT_SPEC §11 "Plex Music folder layout", ARCHITECTURE §31. Real
``uuid4().hex``-shaped IDs throughout (no legacy ID mapping): a default child
publishes into ``<child title> [item-<child id>]``, a grouped collection into
``<collection title> [job-<parent id>]``; names are recomputed from persisted
identity and title, so Retry and restart recovery reuse the same folder.
"""

import os
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, update

from app.domain.actors import Actor
from app.domain.jobs import JobError, JobErrorCode
from app.models.jobs import DownloadJob, JobItem
from app.models.library import MediaFile
from app.repositories import jobs
from app.services.collection_parent_runner import ParentRunOutcome, run_collection_parent
from app.utils.filenames import plex_music_folder_name
from tests.test_collection_cancel import runtime
from tests.test_collection_child_runner import Harness, _plex_harness
from tests.test_collection_repository import child, parent

PARENT = "1" * 32
OTHER_PARENT = "4" * 32
FIRST = "2" * 32
SECOND = "3" * 32
THIRD = "5" * 32
FOURTH = "6" * 32


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def seed(
    h: Harness, *, job_id: str = PARENT, grouped: bool = False,
    child_ids: tuple[str, ...] = (FIRST, SECOND), titles: tuple[str | None, ...] = (
        "Track", "Track"), destination: str = "plex_music", mode: str = "audio",
    library_copy: bool = False, title: str = "My Album",
) -> None:
    async with h.sessions() as session:
        await jobs.stage_collection_job(session, parent(
            job_id, title=title, collection_mode=mode, destination=destination,
            keep_app_copy=False, plex_music_grouped=grouped,
            library_copy_requested=library_copy,
        ), [
            child(order, job_id=job_id, id=child_id, title=child_title,
                  item_id=f"{job_id}:item:{order}")
            for order, (child_id, child_title) in enumerate(
                zip(child_ids, titles, strict=True), start=1)
        ], owner_id="owner")
        await session.commit()


async def run(h: Harness, job_id: str = PARENT) -> ParentRunOutcome:
    return await run_collection_parent(
        job_id, "owner", deps=h.deps, cancel_event=h.adapters.cancel,
        processes=h.processes, cancel_gate=h.gate,
    )


async def catalog(h: Harness) -> dict[str, tuple[str, str]]:
    """``library_item_id`` (= child id) -> (storage type, relative path)."""
    async with h.sessions() as session:
        rows = (await session.execute(select(
            MediaFile.library_item_id, MediaFile.storage_type, MediaFile.path,
        ))).all()
    return {item: (storage, path) for item, storage, path in rows}


async def child_statuses(h: Harness, job_id: str = PARENT) -> list[str]:
    async with h.sessions() as session:
        return list((await session.scalars(
            select(JobItem.status).where(JobItem.job_id == job_id)
            .order_by(JobItem.source_order))).all())


def tree(root: Path) -> dict[str, list[str]]:
    return {name: sorted(os.listdir(root / name)) for name in sorted(os.listdir(root))}


@pytest.mark.anyio
async def test_default_children_with_same_title_get_separate_item_folders(
    tmp_path: Path,
) -> None:
    h, music, video = _plex_harness(tmp_path)
    try:
        await seed(h)
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        first = plex_music_folder_name("item", FIRST, "Track")
        second = plex_music_folder_name("item", SECOND, "Track")
        # Per-child isolation: same title, no numbered copy, no shared folder.
        assert tree(music) == {first: ["Track.mp4"], second: ["Track.mp4"]}
        assert await catalog(h) == {
            FIRST: ("plex_music", f"{first}/Track.mp4"),
            SECOND: ("plex_music", f"{second}/Track.mp4"),
        }
        async with h.sessions() as session:
            items = (await session.scalars(
                select(JobItem).order_by(JobItem.source_order))).all()
        assert [item.final_path for item in items] == [
            f"{first}/Track.mp4", f"{second}/Track.mp4"]
        assert os.listdir(video) == []
        assert not list((tmp_path / "library" / "audio").iterdir())
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("title", [None, "", "   "])
async def test_default_child_without_title_uses_untitled_folder(
    tmp_path: Path, title: str | None,
) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, child_ids=(FIRST,), titles=(title,))
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        folder = f"Untitled [item-{FIRST}]"
        assert list(tree(music)) == [folder]
        [(storage, path)] = (await catalog(h)).values()
        assert storage == "plex_music" and path.startswith(f"{folder}/")
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_grouped_children_share_parent_job_folder_without_clobber(
    tmp_path: Path,
) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, grouped=True)
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        folder = plex_music_folder_name("job", PARENT, "My Album")
        assert folder == f"My Album [job-{PARENT}]"
        # Same-title tracks inside one grouped job: numbered, never overwritten.
        assert tree(music) == {folder: ["Track (2).mp4", "Track.mp4"]}
        assert await catalog(h) == {
            FIRST: ("plex_music", f"{folder}/Track.mp4"),
            SECOND: ("plex_music", f"{folder}/Track (2).mp4"),
        }
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_separate_grouped_jobs_with_same_title_never_share_a_folder(
    tmp_path: Path,
) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, grouped=True, child_ids=(FIRST,), titles=("Track",))
        await seed(h, job_id=OTHER_PARENT, grouped=True, child_ids=(SECOND,),
                   titles=("Track",))
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        assert await run(h, OTHER_PARENT) == ParentRunOutcome.EXHAUSTED
        assert tree(music) == {
            plex_music_folder_name("job", PARENT, "My Album"): ["Track.mp4"],
            plex_music_folder_name("job", OTHER_PARENT, "My Album"): ["Track.mp4"],
        }
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_grouped_extra_library_copy_stays_flat(tmp_path: Path) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, grouped=True, library_copy=True)
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        folder = plex_music_folder_name("job", PARENT, "My Album")
        assert tree(music) == {folder: ["Track (2).mp4", "Track.mp4"]}
        # The extra App Library copy keeps its own flat layout (§11).
        assert sorted(os.listdir(tmp_path / "library" / "audio")) == [
            "Track (2).mp4", "Track.mp4"]
        async with h.sessions() as session:
            rows = (await session.execute(select(
                MediaFile.storage_type, MediaFile.path))).all()
        assert sorted(path for storage, path in rows if storage == "app_library") == [
            "audio/Track (2).mp4", "audio/Track.mp4"]
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("grouped", [False, True])
async def test_plex_video_collection_stays_flat_whatever_the_flag(
    tmp_path: Path, grouped: bool,
) -> None:
    h, music, video = _plex_harness(tmp_path)
    try:
        await seed(h, destination="plex_video", mode="video", grouped=grouped)
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        assert sorted(os.listdir(video)) == ["01 - Track.mp4", "02 - Track.mp4"]
        assert all("/" not in path for _, path in (await catalog(h)).values())
        assert os.listdir(music) == []
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("grouped", [False, True])
async def test_app_library_collection_layout_unchanged(tmp_path: Path, grouped: bool) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, destination="app_library", grouped=grouped)
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        assert sorted(os.listdir(tmp_path / "library" / "audio")) == [
            "Track (2).mp4", "Track.mp4"]
        assert sorted(path for _, path in (await catalog(h)).values()) == [
            "audio/Track (2).mp4", "audio/Track.mp4"]
        assert os.listdir(music) == []
    finally:
        await h.engine.dispose()


def fail_second_probe(h: Harness, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """The second child's probe fails retryably until the returned flag is cleared."""
    failing = [True]
    real_probe = h.adapters.probe_child

    async def probe(url: str) -> dict[str, Any]:
        if failing[0] and url.endswith("/2"):
            raise JobError(JobErrorCode.NETWORK_ERROR, detail="test network failure")
        return await real_probe(url)

    monkeypatch.setattr(h.adapters, "probe_child", probe)
    return failing


@pytest.mark.anyio
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize("restart", [False, True])
async def test_retry_and_restart_recovery_reuse_the_same_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, grouped: bool, restart: bool,
) -> None:
    h, music, _ = _plex_harness(tmp_path)
    service, manager, _ = runtime(h.sessions)
    failing = fail_second_probe(h, monkeypatch)
    try:
        await seed(h, grouped=grouped)
        await run(h)
        assert await child_statuses(h) == ["completed", "failed"]
        group = plex_music_folder_name("job", PARENT, "My Album")
        first = group if grouped else plex_music_folder_name("item", FIRST, "Track")
        second = group if grouped else plex_music_folder_name("item", SECOND, "Track")
        assert tree(music) == {first: ["Track.mp4"]}
        kept = os.stat(music / first / "Track.mp4")
        folder_before = os.stat(music / first)
        if restart:
            # Simulated crash while the second child was running.
            async with h.sessions() as session:
                await session.execute(update(DownloadJob).values(status="downloading"))
                await session.execute(update(JobItem).where(JobItem.id == SECOND).values(
                    status="downloading", error_code=None))
                await session.commit()
            await manager._recover_interrupted_jobs()
        failing[0] = False
        retried = await service.retry_job(Actor(id="owner"), PARENT)
        assert retried is not None and retried.status == "queued"
        async with h.sessions() as session:
            record = await jobs.get_job_any_owner(session, PARENT)
        assert record is not None and record.plex_music_grouped is grouped
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        assert await child_statuses(h) == ["completed", "completed"]
        if grouped:
            # Same parent folder recomputed: reused, the earlier file untouched.
            assert tree(music) == {group: ["Track (2).mp4", "Track.mp4"]}
            second_path = f"{group}/Track (2).mp4"
        else:
            assert tree(music) == {first: ["Track.mp4"], second: ["Track.mp4"]}
            second_path = f"{second}/Track.mp4"
        folder_after = os.stat(music / first)
        assert (folder_after.st_dev, folder_after.st_ino) == (
            folder_before.st_dev, folder_before.st_ino)
        again = os.stat(music / first / "Track.mp4")
        assert (again.st_ino, again.st_mtime_ns) == (kept.st_ino, kept.st_mtime_ns)
        assert await catalog(h) == {
            FIRST: ("plex_music", f"{first}/Track.mp4"),
            SECOND: ("plex_music", second_path),
        }
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_retry_after_post_publish_crash_reuses_item_folder_as_numbered_copy(
    tmp_path: Path,
) -> None:
    """Accepted residual (§31): a published but uncatalogued earlier attempt."""
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, child_ids=(FIRST,), titles=("Track",))
        folder = plex_music_folder_name("item", FIRST, "Track")
        (music / folder).mkdir()
        (music / folder / "Track.mp4").write_text("earlier attempt")
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        assert tree(music) == {folder: ["Track (2).mp4", "Track.mp4"]}
        assert (music / folder / "Track.mp4").read_text() == "earlier attempt"
        assert await catalog(h) == {FIRST: ("plex_music", f"{folder}/Track (2).mp4")}
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_delete_of_one_grouped_file_keeps_folder_and_sibling(tmp_path: Path) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, grouped=True)
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        folder = plex_music_folder_name("job", PARENT, "My Album")
        paths = await catalog(h)
        prepared = h.storage.prepare_media_file("plex_music", paths[FIRST][1])
        try:
            prepared.delete()
        finally:
            prepared.close()
        assert tree(music) == {folder: ["Track (2).mp4"]}
        prepared = h.storage.prepare_media_file("plex_music", paths[SECOND][1])
        prepared.close()
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_non_directory_at_child_folder_fails_closed_without_fallback(
    tmp_path: Path,
) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, child_ids=(FIRST,), titles=("Track",))
        folder = plex_music_folder_name("item", FIRST, "Track")
        (music / folder).write_text("user file")
        # Existing typed storage error mapping: a technical stop, fail closed.
        with pytest.raises(JobError) as caught:
            await run(h)
        assert caught.value.code == JobErrorCode.INTERNAL_ERROR
        assert (music / folder).read_text() == "user file"
        assert os.listdir(music) == [folder]
        assert not list((tmp_path / "library" / "audio").iterdir())
        assert await catalog(h) == {}
    finally:
        await h.engine.dispose()


@pytest.mark.anyio
async def test_four_children_mixed_titles_each_isolated(tmp_path: Path) -> None:
    h, music, _ = _plex_harness(tmp_path)
    try:
        await seed(h, child_ids=(FIRST, SECOND, THIRD, FOURTH),
                   titles=("A/B", "Track", "Track", "../x"))
        assert await run(h) == ParentRunOutcome.EXHAUSTED
        folders = sorted(os.listdir(music))
        assert folders == sorted([
            plex_music_folder_name("item", FIRST, "A/B"),
            plex_music_folder_name("item", SECOND, "Track"),
            plex_music_folder_name("item", THIRD, "Track"),
            plex_music_folder_name("item", FOURTH, "../x"),
        ])
        assert all(len(os.listdir(music / name)) == 1 for name in folders)
        assert all(Path(name).name == name for name in folders)
    finally:
        await h.engine.dispose()
