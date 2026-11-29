"""Library catalog persistence tests (Milestone 3, ARCHITECTURE.md §23/§37/§51).

Covers the real migration chain (applied on app startup, upgrade/downgrade),
catalog creation on successful App Library finalization, source-id carryover,
the media_files → library_items foreign key, and the completion+catalog
single-transaction guarantees.
"""

import asyncio
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.database import MIGRATIONS_DIR, create_engine_and_sessionmaker
from app.domain.actors import Actor
from app.domain.library import DeleteMediaFileOutcome, MediaStorageType
from app.models.library import LibraryItem, MediaFile
from app.repositories import jobs as job_repo
from app.repositories import library as library_repo
from app.services.library_service import (
    LibraryCopyCatalogInput,
    LibraryCopyCatalogOutcome,
    LibraryService,
    stage_media_catalog_reference,
)
from app.services.storage_service import (
    MediaFileMissingError,
    MediaFileTargetChangedError,
    PlacementResult,
    PreparedMediaFile,
    StorageService,
)
from tests.conftest import FakeAnalyzer, build_application
from tests.fake_binaries import (
    fake_ffmpeg_ok,
    fake_ytdlp_fail,
    fake_ytdlp_ok,
    fake_ytdlp_slow,
)
from tests.yt_dlp_samples import single_video_payload

YOUTUBE_URL = "https://www.youtube.com/watch?v=abc123"
MUXED_VARIANT = "video-720"
VIDEO_ONLY_VARIANT = "video-1080"
AUDIO_VARIANT = "audio-opus-160"


@pytest.fixture
def app_factory(
    settings: Settings, analyzer: FakeAnalyzer, tmp_path: Path
) -> Any:
    binaries = tmp_path / "bin"
    binaries.mkdir()

    def _make(
        *,
        yt_dlp: str | None = None,
        ffmpeg: str | None = None,
        ffprobe: str | None = None,
        concurrency: int = 2,
        analyzer_result: dict | None = None,
    ) -> TestClient:
        if analyzer_result is not None:
            analyzer.result = analyzer_result
        overrides: dict[str, Any] = {
            "download_concurrency": concurrency,
            "queue_poll_interval_seconds": 0.05,
            "progress_min_interval_seconds": 0.0,
        }
        if yt_dlp is not None:
            overrides["yt_dlp_binary"] = yt_dlp
        if ffmpeg is not None:
            overrides["ffmpeg_binary"] = ffmpeg
        if ffprobe is not None:
            overrides["ffprobe_binary"] = ffprobe
        return TestClient(build_application(settings, analyzer, overrides))

    _make.binaries = binaries  # type: ignore[attr-defined]
    return _make


def fake_ffprobe(directory: Path, stdout: str, code: int = 0) -> str:
    """Deterministic ffprobe stand-in printing ``stdout`` (never real ffprobe)."""
    path = directory / "ffprobe-fake"
    path.write_text(f"#!/bin/sh\ncat <<'JSON'\n{stdout}\nJSON\nexit {code}\n")
    path.chmod(0o755)
    return str(path)


def wait_for_job(
    client: TestClient,
    job_id: str,
    *,
    statuses: set[str],
    timeout_seconds: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout_seconds
    job: dict[str, Any] = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in statuses:
            return job
        time.sleep(0.05)
    pytest.fail(f"job did not reach {statuses}; last status: {job.get('status')}")


def create_analysis(client: TestClient) -> dict[str, Any]:
    response = client.post("/api/v1/analysis", json={"url": YOUTUBE_URL})
    assert response.status_code == 200
    return response.json()


def create_job(
    client: TestClient,
    analysis: dict[str, Any],
    variant_id: str = MUXED_VARIANT,
) -> Any:
    return client.post(
        "/api/v1/jobs",
        json={
            "analysis_id": analysis["analysis_id"],
            "variant_id": variant_id,
            "destination": "app_library",
        },
    )


def _connect(settings: Settings) -> sqlite3.Connection:
    return sqlite3.connect(settings.state_dir / "downloader.db")


def _fetch_one(settings: Settings, query: str, params: tuple = ()) -> tuple | None:
    with _connect(settings) as connection:
        return connection.execute(query, params).fetchone()


def _row_count(settings: Settings, table: str) -> int:
    row = _fetch_one(settings, f"SELECT COUNT(*) FROM {table}")
    assert row is not None
    return int(row[0])


def _table_names(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


class TestLibraryMigration:
    def test_app_startup_applies_library_migration(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            assert client.get("/api/v1/health").status_code == 200

        with _connect(settings) as connection:
            tables = _table_names(connection)
            version_row = connection.execute(
                "SELECT version_num FROM alembic_version"
            ).fetchone()
            item_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(library_items)")
            }
            file_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(media_files)")
            }
            # (id, seq, table, from, to, on_update, on_delete, match)
            foreign_keys = list(
                connection.execute("PRAGMA foreign_key_list(media_files)")
            )

        assert version_row is not None
        assert {"library_items", "media_files"} <= tables
        head_config = Config()
        head_config.set_main_option("script_location", str(MIGRATIONS_DIR))
        assert version_row[0] == ScriptDirectory.from_config(head_config).get_current_head()
        assert {
            "id",
            "owner_id",
            "job_id",
            "source_url",
            "platform",
            "media_type",
            "title",
            "artist",
            "album",
            "track_number",
            "disc_number",
            "year",
            "format",
            "codec",
            "bitrate",
            "resolution",
            "duration",
            "created_at",
        } <= item_columns
        assert {
            "id",
            "library_item_id",
            "storage_type",
            "path",
            "display_path",
            "size_bytes",
            "checksum_optional",
            "created_at",
        } <= file_columns
        # media_files.library_item_id → library_items.id, cascading on the
        # catalog level only (PRODUCT_SPEC.md §21 Remove from Library).
        assert foreign_keys, "media_files foreign key missing"
        assert all(
            row[2] == "library_items"
            and row[3] == "library_item_id"
            and row[4] == "id"
            for row in foreign_keys
        )
        assert any(row[6] == "CASCADE" for row in foreign_keys)

    def test_migration_upgrades_and_downgrades_cleanly(self, tmp_path: Path) -> None:
        database = tmp_path / "migrate.db"
        alembic_config = Config()
        alembic_config.set_main_option("script_location", str(MIGRATIONS_DIR))
        alembic_config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")

        command.upgrade(alembic_config, "head")
        with sqlite3.connect(database) as connection:
            assert {"library_items", "media_files"} <= _table_names(connection)

        command.downgrade(alembic_config, "0003")
        with sqlite3.connect(database) as connection:
            tables = _table_names(connection)
        assert "library_items" not in tables
        assert "media_files" not in tables

        command.upgrade(alembic_config, "head")
        with sqlite3.connect(database) as connection:
            assert {"library_items", "media_files"} <= _table_names(connection)


class TestLibraryCatalogCreation:
    def test_successful_muxed_download_creates_one_catalog_pair(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            ffprobe=fake_ffprobe(binaries, '{"streams": [{"width": 1280, "height": 720}]}'),
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        # The filename carries the same measured short edge as the catalog.
        assert final["status"] == "completed", final
        assert final["final_path"] == "video/Test Video (720p).mp4"

        item = _fetch_one(
            settings,
            "SELECT id, owner_id, job_id, source_url, source_id, platform, "
            "media_type, title, artist, album, track_number, disc_number, year, "
            "thumbnail_path, format, codec, bitrate, resolution, duration "
            "FROM library_items",
        )
        assert item is not None
        (
            item_id,
            owner_id,
            job_id,
            source_url,
            source_id,
            platform,
            media_type,
            title,
            artist,
            album,
            track_number,
            disc_number,
            year,
            thumbnail_path,
            format,
            codec,
            bitrate,
            resolution,
            duration,
        ) = item
        assert owner_id == "local"
        assert job_id == job["id"]
        assert source_url == YOUTUBE_URL
        # The raw source id from the persisted normalized analysis.
        assert source_id == "abc123"
        # No authoritative source exists yet for these fields.
        assert artist is None
        assert album is None
        assert track_number is None
        assert disc_number is None
        assert year is None
        assert thumbnail_path is None
        # Source-derived metadata.
        assert platform == "youtube"
        assert media_type == "video"
        assert title == "Test Video"
        assert format == "mp4"
        assert codec == "h264"
        assert bitrate is None  # video streams carry no normalized audio bitrate
        assert resolution == "720p"
        assert duration == pytest.approx(205.4)

        media = _fetch_one(
            settings,
            "SELECT library_item_id, storage_type, path, display_path, size_bytes, "
            "checksum_optional FROM media_files",
        )
        assert media is not None
        assert media[0] == item_id
        assert media[1] == "app_library"
        assert media[2] == "video/Test Video (720p).mp4"
        assert media[3] is None  # no display-path mapping configured for the App Library
        assert media[4] == len(b"fake media")
        assert media[5] is None

        assert _row_count(settings, "library_items") == 1
        assert _row_count(settings, "media_files") == 1

    @pytest.mark.parametrize("probe_stdout, probe_code, expected", [
        ('{"streams": [{"width": 1080, "height": 1920}]}', 0, "1080p"),
        ('{"streams": []}', 0, None),
        ('{"streams": [{"width": 1280, "height": 720}]}', 1, None),
    ])
    def test_video_catalog_resolution_is_measured_or_unknown_never_analysis_label(
        self, app_factory: Any, settings: Settings,
        probe_stdout: str, probe_code: int, expected: str | None,
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            ffprobe=fake_ffprobe(binaries, probe_stdout, probe_code),
        ) as client:
            job = create_job(client, create_analysis(client)).json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        # A probe failure is best effort: the job still completes.
        assert final["status"] == "completed", final
        row = _fetch_one(settings, "SELECT resolution FROM library_items")
        assert row is not None and row[0] == expected

    def test_missing_ffprobe_is_unknown_resolution_not_job_failure(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            ffprobe=str(binaries / "ffprobe-missing"),
        ) as client:
            job = create_job(client, create_analysis(client)).json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        row = _fetch_one(settings, "SELECT resolution FROM library_items")
        assert row is not None and row[0] is None

    def test_audio_download_catalogs_audio_metadata(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=AUDIO_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        assert final["final_path"] == "audio/Test Video.mp4"

        audio_row = _fetch_one(
            settings,
            "SELECT media_type, codec, bitrate, resolution FROM library_items",
        )
        assert audio_row is not None
        media_type, codec, bitrate, resolution = audio_row
        assert media_type == "audio"
        assert codec == "opus"
        assert bitrate == pytest.approx(160.0)
        assert resolution is None

        audio_file_row = _fetch_one(
            settings, "SELECT path, size_bytes FROM media_files"
        )
        assert audio_file_row is not None
        path, size_bytes = audio_file_row
        # The placed file (not the raw stream container) is the physical truth.
        assert path == "audio/Test Video.mp4"
        assert size_bytes == len(b"fake media")

    def test_merged_video_catalog_uses_placed_container(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=fake_ffmpeg_ok(binaries)
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        assert final["final_path"] == "video/Test Video.mkv"

        merged_row = _fetch_one(
            settings, "SELECT media_type, format, codec FROM library_items"
        )
        assert merged_row is not None
        media_type, format, codec = merged_row
        assert media_type == "video"
        assert format == "mkv"  # the merged container, not the raw stream ext
        assert codec == "h264"

        merged_file_row = _fetch_one(
            settings, "SELECT path, size_bytes FROM media_files"
        )
        assert merged_file_row is not None
        path, size_bytes = merged_file_row
        assert path == "video/Test Video.mkv"
        assert size_bytes == len(b"merged-media")

    def test_name_conflict_publishes_numbered_file_and_catalogs_it(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """A name conflict never reuses or overwrites the existing file.

        The existing (unmeasured-name) file stays byte-for-byte; the new
        download is published at the next free ``(2)`` name and its own
        catalog row points at that new file with the new file's size.
        No ffprobe here, so the video name carries no resolution suffix.
        """
        binaries = app_factory.binaries
        (settings.library_dir / "video").mkdir(parents=True, exist_ok=True)
        existing = settings.library_dir / "video" / "Test Video.mp4"
        existing.write_text("original")

        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        assert existing.read_text() == "original"

        numbered = settings.library_dir / "video" / "Test Video (2).mp4"
        assert numbered.is_file()
        assert final["final_path"] == "video/Test Video (2).mp4"

        assert _row_count(settings, "library_items") == 1
        placed_row = _fetch_one(
            settings, "SELECT path, size_bytes FROM media_files"
        )
        assert placed_row is not None
        path, size_bytes = placed_row
        assert path == "video/Test Video (2).mp4"
        assert size_bytes == numbered.stat().st_size

    def test_catalog_source_id_null_when_source_has_no_id(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """A source that reports no raw id leaves ``source_id`` null."""
        binaries = app_factory.binaries
        without_id = single_video_payload()
        del without_id["id"]
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=without_id,
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        source_id_row = _fetch_one(settings, "SELECT source_id FROM library_items")
        assert source_id_row is not None
        assert source_id_row[0] is None

    def test_failed_download_creates_no_library_rows(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        failing = fake_ytdlp_fail(binaries, "Unsupported URL: https://example.com/x")
        with app_factory(yt_dlp=failing, ffmpeg=str(binaries / "ffmpeg-missing")) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"failed", "cancelled"})

        assert final["status"] == "failed"
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    def test_cancelled_download_creates_no_library_rows(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            wait_for_job(client, job["id"], statuses={"downloading"})

            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            assert response.status_code == 200
            final = wait_for_job(client, job["id"], statuses={"cancelled"})

        assert final["status"] == "cancelled"
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0


class TestCatalogForeignKeys:
    """media_files → library_items foreign key (PRODUCT_SPEC.md §21).

    The cascade is catalog-level only: deleting a parent row removes its
    child catalog rows and never touches the physical file.
    """

    def test_migration_rejects_orphan_media_file_rows(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            assert client.get("/api/v1/health").status_code == 200

        with _connect(settings) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO media_files "
                    "(library_item_id, storage_type, path, size_bytes, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        "0" * 32,
                        "app_library",
                        "video/orphan.mp4",
                        11,
                        "2026-10-02 00:00:00",
                    ),
                )

    def test_app_engine_rejects_orphan_media_file_rows(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """The application engine enables foreign keys (ARCHITECTURE.md §22)."""
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            assert client.get("/api/v1/health").status_code == 200

        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def insert_orphan() -> None:
            async with session_factory() as session:
                session.add(
                    MediaFile(
                        library_item_id="0" * 32,
                        storage_type=MediaStorageType.APP_LIBRARY.value,
                        path="video/orphan.mp4",
                        size_bytes=1,
                        created_at=datetime.now(UTC),
                    )
                )
                await session.commit()

        try:
            with pytest.raises(IntegrityError):
                asyncio.run(insert_orphan())
        finally:
            asyncio.run(engine.dispose())

    def test_parent_delete_cascades_catalog_rows_and_keeps_physical_file(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        final_file = settings.library_dir / "video" / "Test Video.mp4"
        assert final_file.is_file()
        item_row = _fetch_one(settings, "SELECT id FROM library_items")
        assert item_row is not None
        assert _row_count(settings, "media_files") == 1

        with _connect(settings) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("DELETE FROM library_items WHERE id = ?", (item_row[0],))
            connection.commit()

        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0
        # Remove from Library (database-only) leaves the file untouched.
        assert final_file.read_text() == "fake media"


class TestCompletionTransaction:
    def test_catalog_insert_failure_rolls_back_completion(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed catalog write must not leave a completed job behind."""

        async def failing_add_media_file(session: Any, record: Any) -> None:
            raise RuntimeError("media file insert failed")

        monkeypatch.setattr(library_repo, "add_media_file", failing_add_media_file)
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(
                client, job["id"], statuses={"failed", "cancelled", "completed"}
            )

        assert final["status"] == "failed", final
        assert final["error"]["code"] == "internal_error"
        failed_row = _fetch_one(
            settings,
            "SELECT status, final_path FROM download_jobs WHERE id = ?",
            (job["id"],),
        )
        assert failed_row is not None
        status, final_path = failed_row
        assert status == "failed"
        assert final_path is None
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0
        # The finalized physical file remains on disk (ARCHITECTURE.md §51);
        # only the database reporting must stay honest.

    def test_cancel_wins_completion_race_writes_no_catalog(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A stale runner that lost the status race writes no catalog rows."""
        binaries = app_factory.binaries
        real_stage = job_repo.stage_job_update_if_status
        raced = {"done": False}

        def hooked_stage(
            session: Any,
            job_id: str,
            expected_statuses: set[str],
            values: dict[str, Any],
        ) -> Any:
            if not raced["done"] and values.get("status") == "completed":
                raced["done"] = True
                connection = sqlite3.connect(settings.state_dir / "downloader.db")
                try:
                    connection.execute(
                        "UPDATE download_jobs SET status = 'cancelled', "
                        "error_code = 'cancelled', error_message = 'cancelled', "
                        "completed_at = ? WHERE id = ?",
                        (datetime.now(UTC).isoformat(), job_id),
                    )
                    connection.commit()
                finally:
                    connection.close()
            return real_stage(session, job_id, expected_statuses, values)

        monkeypatch.setattr(
            job_repo, "stage_job_update_if_status", hooked_stage
        )
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(
                client,
                job["id"],
                statuses={"cancelled", "completed", "failed"},
            )

        assert final["status"] == "cancelled", final
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    def test_delete_file_win_rolls_back_completion(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """M3-LIB-6-R1: a Delete File that commits while the completion
        is committing its catalog rows must not leave a completed job or
        a dangling media_files row behind (ARCHITECTURE.md §38, §51)."""
        binaries = app_factory.binaries
        real_stage = job_repo.stage_job_update_if_status
        raced = {"done": False}

        def _delete_seeded_reference() -> None:
            engine, session_factory = create_engine_and_sessionmaker(
                f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
            )
            storage = StorageService(settings.staging_dir, settings.library_dir)
            storage.initialize_delete_roots()
            service = LibraryService(session_factory, storage)
            try:
                outcome = asyncio.run(
                    service.delete_media_file(
                        Actor(), item_id="d" * 32, media_file_id=1
                    )
                )
            finally:
                asyncio.run(engine.dispose())
            assert outcome is DeleteMediaFileOutcome.DELETED

        def hooked_stage(
            session: Any,
            job_id: str,
            expected_statuses: set[str],
            values: dict[str, Any],
        ) -> Any:
            if not raced["done"] and values.get("status") == "completed":
                raced["done"] = True
                # The delete wins the write lock and fully commits (row
                # and physical file) before the completion's first write
                # statement executes — exactly the state a completion
                # that waited on the delete's lock observes.
                thread = threading.Thread(target=_delete_seeded_reference)
                thread.start()
                thread.join(timeout=10)
            return real_stage(session, job_id, expected_statuses, values)

        monkeypatch.setattr(job_repo, "stage_job_update_if_status", hooked_stage)

        async def historical_shared_place_final(
            self: StorageService, source: Path, **_: Any
        ) -> PlacementResult:
            # Fixture for the real pre-3b-1 state: Skip Existing returned
            # the already catalogued file as this job's placement. Today's
            # placement publishes a new numbered file instead, but shared
            # historical references must still be protected.
            return TestConcurrentDeleteWriteProtocol._historical_shared_placement(
                settings, "video/Test Video.mp4"
            )

        monkeypatch.setattr(StorageService, "place_final", historical_shared_place_final)

        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            # A pre-existing catalogued copy at the exact path the job's
            # historical skip-existing placement observed.
            media_file = settings.library_dir / "video" / "Test Video.mp4"
            media_file.parent.mkdir(parents=True, exist_ok=True)
            media_file.write_text("real media bytes")
            with _connect(settings) as connection:
                connection.execute(
                    "INSERT INTO library_items "
                    "(id, owner_id, job_id, source_url, media_type, title, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        "d" * 32,
                        "local",
                        "j" * 32,
                        YOUTUBE_URL,
                        "video",
                        "Test Video",
                        "2026-10-01 10:00:00",
                    ),
                )
                connection.execute(
                    "INSERT INTO media_files "
                    "(library_item_id, storage_type, path, size_bytes, "
                    "created_at) VALUES (?, ?, ?, ?, ?)",
                    ("d" * 32, "app_library", "video/Test Video.mp4", 17,
                     "2026-10-01 10:00:00"),
                )
                connection.commit()

            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(
                client, job["id"], statuses={"failed", "cancelled", "completed"}
            )

        # The delete removed the file the placement had observed, so the
        # completion must not report success nor commit catalog rows.
        assert final["status"] == "failed", final
        assert final["error"]["code"] == "internal_error"
        failed_row = _fetch_one(
            settings,
            "SELECT status, final_path FROM download_jobs WHERE id = ?",
            (job["id"],),
        )
        assert failed_row is not None
        status, final_path = failed_row
        assert status == "failed"
        assert final_path is None
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0
        assert not media_file.exists()


class TestConcurrentDeleteWriteProtocol:
    """M3-LIB-6-R1 regression coverage for the catalog-write protocol.

    A catalog write that commits a ``media_files`` row must hold the
    SQLite write lock and re-verify its physical target through the
    storage boundary first: a Delete File that won the lock must never
    leave a dangling committed reference behind, while a writer that
    committed first blocks the delete as a shared reference without
    mutation, and unrelated paths keep flowing.
    """

    @staticmethod
    def _historical_shared_placement(
        settings: Settings, relative_path: str
    ) -> PlacementResult:
        """The real pre-3b-1 state: a writer referencing an existing file.

        Before numbered conflict names, Skip Existing returned the already
        present file as the placement, so two logical Library rows could
        share one physical file. New placements never do that any more,
        but such historical rows still exist; this fixture reproduces the
        old placement observation (lexical path plus the identity of the
        file present at it) without going through today's placement.
        """
        target = settings.library_dir / relative_path
        target_stat = target.stat()
        return PlacementResult(
            final_path=target,
            relative_path=relative_path,
            size_bytes=target_stat.st_size,
            identity=(target_stat.st_dev, target_stat.st_ino),
        )

    @staticmethod
    def _writer_rows(path: str, size_bytes: int) -> tuple[LibraryItem, MediaFile]:
        now = datetime.now(UTC)
        item = LibraryItem(
            id="2" * 32,
            owner_id="local",
            job_id="w" * 32,
            source_url=YOUTUBE_URL,
            media_type="video",
            title="Test Video",
            created_at=now,
        )
        media_file = MediaFile(
            library_item_id=item.id,
            storage_type=MediaStorageType.APP_LIBRARY.value,
            path=path,
            size_bytes=size_bytes,
            created_at=now,
        )
        return item, media_file

    @staticmethod
    def _seed_reference(settings: Settings, *, path: str) -> int:
        with _connect(settings) as connection:
            connection.execute(
                "INSERT INTO library_items "
                "(id, owner_id, job_id, source_url, media_type, title, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    "1" * 32,
                    "local",
                    "j" * 32,
                    YOUTUBE_URL,
                    "video",
                    "Test Video",
                    "2026-10-01 10:00:00",
                ),
            )
            cursor = connection.execute(
                "INSERT INTO media_files "
                "(library_item_id, storage_type, path, size_bytes, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                ("1" * 32, "app_library", path, 17, "2026-10-01 10:00:00"),
            )
            connection.commit()
            assert cursor.lastrowid is not None
            return cursor.lastrowid

    @staticmethod
    def _write_source(settings: Settings, name: str, content: str) -> Path:
        staging = settings.staging_dir / "protocol-src"
        staging.mkdir(parents=True, exist_ok=True)
        source = staging / name
        source.write_text(content)
        return source

    def test_waiting_writer_rolls_back_after_delete_commits(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The core R1 race: the writer's catalog insert genuinely waits
        on the delete's SQLite write lock (busy_timeout), the delete then
        commits its unlink, and the woken writer must refuse to commit —
        no dangling media_files row, no item row."""
        with app_factory():
            media_file = settings.library_dir / "video" / "Test Video.mp4"
            media_file.parent.mkdir(parents=True, exist_ok=True)
            media_file.write_text("real media bytes")
            copy_id = self._seed_reference(
                settings, path="video/Test Video.mp4"
            )

        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )
        storage = StorageService(settings.staging_dir, settings.library_dir)
        storage.initialize_delete_roots()
        service = LibraryService(session_factory, storage)

        delete_in_flight = threading.Event()
        allow_unlink = threading.Event()
        real_fs_delete = PreparedMediaFile.delete

        def gated_fs_delete(self: PreparedMediaFile) -> Path:
            delete_in_flight.set()
            assert allow_unlink.wait(timeout=5)
            return real_fs_delete(self)

        monkeypatch.setattr(PreparedMediaFile, "delete", gated_fs_delete)

        async def main() -> None:
            delete_task = asyncio.create_task(
                service.delete_media_file(
                    Actor(), item_id="1" * 32, media_file_id=copy_id
                )
            )
            assert await asyncio.to_thread(delete_in_flight.wait, 5)

            # The writer finalizes now and observes the still-existing
            # file: a historical skip-existing placement captured its
            # identity (fixture for the pre-3b-1 shared-file state).
            placement = self._historical_shared_placement(
                settings, "video/Test Video.mp4"
            )
            item, writer_media = self._writer_rows(
                placement.relative_path, placement.size_bytes
            )

            async with session_factory() as session:
                writer_task = asyncio.create_task(
                    stage_media_catalog_reference(
                        session,
                        storage,
                        item,
                        writer_media,
                        placement_identity=placement.identity,
                    )
                )
                # The writer's first write statement now genuinely waits
                # on the delete's write lock; nothing can commit yet.
                await asyncio.sleep(0.3)
                assert not writer_task.done()
                allow_unlink.set()
                assert (await delete_task) is DeleteMediaFileOutcome.DELETED
                with pytest.raises(MediaFileMissingError):
                    await writer_task
                await session.rollback()

        try:
            asyncio.run(main())
        finally:
            allow_unlink.set()
            asyncio.run(engine.dispose())

        assert not media_file.exists()
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    def test_writer_of_different_path_completes_after_delete_commits(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A writer targeting a different physical path waits for the
        lock like anyone else but must not be blocked beyond it: its
        verification passes and its catalog rows commit."""
        with app_factory():
            deleted_file = settings.library_dir / "video" / "Test Video.mp4"
            deleted_file.parent.mkdir(parents=True, exist_ok=True)
            deleted_file.write_text("real media bytes")
            copy_id = self._seed_reference(
                settings, path="video/Test Video.mp4"
            )

        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )
        storage = StorageService(settings.staging_dir, settings.library_dir)
        storage.initialize_delete_roots()
        service = LibraryService(session_factory, storage)

        delete_in_flight = threading.Event()
        allow_unlink = threading.Event()
        real_fs_delete = PreparedMediaFile.delete

        def gated_fs_delete(self: PreparedMediaFile) -> Path:
            # Only the Library Delete File is gated; the writer's own staged
            # source unlink (placement also uses a pinned handle) is not.
            if self.final_name == "Test Video.mp4":
                delete_in_flight.set()
                assert allow_unlink.wait(timeout=5)
            return real_fs_delete(self)

        monkeypatch.setattr(PreparedMediaFile, "delete", gated_fs_delete)

        async def main() -> None:
            delete_task = asyncio.create_task(
                service.delete_media_file(
                    Actor(), item_id="1" * 32, media_file_id=copy_id
                )
            )
            assert await asyncio.to_thread(delete_in_flight.wait, 5)

            source = self._write_source(settings, "Other.mp4", "other media")
            placement = await storage.place_final(
                source, media_kind="video", title="Other", staging_key="protocol-src"
            )
            assert placement.relative_path == "video/Other.mp4"
            item, writer_media = self._writer_rows(
                placement.relative_path, placement.size_bytes
            )

            async with session_factory() as session:
                writer_task = asyncio.create_task(
                    stage_media_catalog_reference(
                        session,
                        storage,
                        item,
                        writer_media,
                        placement_identity=placement.identity,
                    )
                )
                await asyncio.sleep(0.3)
                assert not writer_task.done()
                allow_unlink.set()
                assert (await delete_task) is DeleteMediaFileOutcome.DELETED
                await writer_task
                await session.commit()

        try:
            asyncio.run(main())
        finally:
            allow_unlink.set()
            asyncio.run(engine.dispose())

        assert not deleted_file.exists()
        other_file = settings.library_dir / "video" / "Other.mp4"
        assert other_file.read_text() == "other media"
        assert _row_count(settings, "library_items") == 1
        assert _row_count(settings, "media_files") == 1

    def test_committed_writer_reference_blocks_delete_without_mutation(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Writer wins: once the writer's row is committed, a delete of
        the older reference sees it in the catalog-wide scan and blocks
        as a shared reference — no database or filesystem mutation."""
        with app_factory():
            media_file = settings.library_dir / "video" / "Test Video.mp4"
            media_file.parent.mkdir(parents=True, exist_ok=True)
            media_file.write_text("real media bytes")
            copy_id = self._seed_reference(
                settings, path="video/Test Video.mp4"
            )

        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )
        storage = StorageService(settings.staging_dir, settings.library_dir)
        storage.initialize_delete_roots()
        service = LibraryService(session_factory, storage)

        async def main() -> DeleteMediaFileOutcome:
            # Historical shared-file writer (pre-3b-1 Skip Existing).
            placement = self._historical_shared_placement(
                settings, "video/Test Video.mp4"
            )
            item, writer_media = self._writer_rows(
                placement.relative_path, placement.size_bytes
            )
            async with session_factory() as session:
                await stage_media_catalog_reference(
                    session,
                    storage,
                    item,
                    writer_media,
                    placement_identity=placement.identity,
                )
                await session.commit()
            return await service.delete_media_file(
                Actor(), item_id="1" * 32, media_file_id=copy_id
            )

        try:
            outcome = asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert outcome is DeleteMediaFileOutcome.SHARED_PATH
        assert media_file.read_text() == "real media bytes"
        assert _row_count(settings, "library_items") == 2
        assert _row_count(settings, "media_files") == 2

    def test_replaced_target_identity_rolls_back_catalog_write(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Fail-closed identity validation: when the target was replaced
        by a different inode between placement and the catalog write,
        the protocol refuses to commit the referencing row."""
        with app_factory():
            media_file = settings.library_dir / "video" / "Test Video.mp4"
            media_file.parent.mkdir(parents=True, exist_ok=True)
            media_file.write_text("real media bytes")

        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )
        storage = StorageService(settings.staging_dir, settings.library_dir)
        storage.initialize_delete_roots()

        async def main() -> None:
            placement = self._historical_shared_placement(
                settings, "video/Test Video.mp4"
            )
            # Replace the observed file with a different inode.
            media_file.unlink()
            media_file.write_text("replacement media")
            item, writer_media = self._writer_rows(
                placement.relative_path, placement.size_bytes
            )
            async with session_factory() as session:
                with pytest.raises(MediaFileTargetChangedError):
                    await stage_media_catalog_reference(
                        session,
                        storage,
                        item,
                        writer_media,
                        placement_identity=placement.identity,
                    )
                await session.rollback()

        try:
            asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert media_file.read_text() == "replacement media"
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0


COPY_ITEM_ID = "c" * 32


def _identity(path: Path) -> tuple[int, int]:
    path_stat = path.stat()
    return (path_stat.st_dev, path_stat.st_ino)


class TestLibraryCopyCatalog:
    """M7-LibraryCopyCatalog: optional App Library copy row (§11, §35).

    One logical item gets a Plex primary row plus, only when its own
    placement still verifies under the held write lock, an App Library
    copy row; a failed optional copy never leaves a phantom row and never
    blocks the primary.
    """

    @staticmethod
    def _layout(app_factory: Any, settings: Settings) -> tuple[Path, Path, Path]:
        plex_root = settings.library_dir.parent / "plex-music"
        plex_root.mkdir()
        with app_factory():
            pass
        plex_file = plex_root / "Song.m4a"
        plex_file.write_text("plex media")
        copy_file = settings.library_dir / "audio" / "Song.m4a"
        copy_file.parent.mkdir(parents=True, exist_ok=True)
        copy_file.write_text("copy media")
        return plex_root, plex_file, copy_file

    @staticmethod
    def _storage(settings: Settings, plex_root: Path) -> StorageService:
        storage = StorageService(
            settings.staging_dir, settings.library_dir, plex_music_root=plex_root
        )
        storage.initialize_delete_roots()
        return storage

    @staticmethod
    def _rows(
        *,
        copy_item_id: str = COPY_ITEM_ID,
        primary_type: str = MediaStorageType.PLEX_MUSIC.value,
        copy_type: str = MediaStorageType.APP_LIBRARY.value,
    ) -> tuple[LibraryItem, MediaFile, MediaFile]:
        now = datetime.now(UTC)
        item = LibraryItem(
            id=COPY_ITEM_ID,
            owner_id="local",
            job_id="p" * 32,
            source_url=YOUTUBE_URL,
            media_type="audio",
            title="Song",
            created_at=now,
        )
        primary = MediaFile(
            library_item_id=COPY_ITEM_ID,
            storage_type=primary_type,
            path="Song.m4a",
            size_bytes=len(b"plex media"),
            created_at=now,
        )
        copy = MediaFile(
            library_item_id=copy_item_id,
            storage_type=copy_type,
            path="audio/Song.m4a",
            size_bytes=len(b"copy media"),
            created_at=now,
        )
        return item, primary, copy

    @staticmethod
    def _spy_verify(monkeypatch: pytest.MonkeyPatch) -> list[str]:
        calls: list[str] = []
        real_verify = StorageService.verify_media_file

        def spy(
            self: StorageService,
            storage_type: str,
            path: str,
            expected_identity: tuple[int, int],
        ) -> Path:
            calls.append(storage_type)
            return real_verify(self, storage_type, path, expected_identity)

        monkeypatch.setattr(StorageService, "verify_media_file", spy)
        return calls

    @staticmethod
    def _media_rows(settings: Settings) -> list[tuple[str, str, str]]:
        with _connect(settings) as connection:
            return [
                (row[0], row[1], row[2])
                for row in connection.execute(
                    "SELECT library_item_id, storage_type, path FROM media_files "
                    "ORDER BY id"
                )
            ]

    def test_default_call_is_primary_only(
        self, app_factory: Any, settings: Settings
    ) -> None:
        plex_root, plex_file, _copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> LibraryCopyCatalogOutcome:
            item, primary, _copy = self._rows()
            async with session_factory() as session:
                outcome = await stage_media_catalog_reference(
                    session, storage, item, primary,
                    placement_identity=_identity(plex_file),
                )
                await session.commit()
            return outcome

        try:
            outcome = asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert outcome is LibraryCopyCatalogOutcome.NOT_REQUESTED
        assert self._media_rows(settings) == [
            (COPY_ITEM_ID, "plex_music", "Song.m4a")
        ]

    def test_verified_copy_adds_second_row_to_same_item(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        calls = self._spy_verify(monkeypatch)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> LibraryCopyCatalogOutcome:
            item, primary, copy = self._rows()
            async with session_factory() as session:
                outcome = await stage_media_catalog_reference(
                    session, storage, item, primary,
                    placement_identity=_identity(plex_file),
                    library_copy=LibraryCopyCatalogInput(
                        copy, _identity(copy_file)
                    ),
                )
                await session.commit()
            return outcome

        try:
            outcome = asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert outcome is LibraryCopyCatalogOutcome.STAGED
        # Primary verified first, then the optional copy.
        assert calls == ["plex_music", "app_library"]
        assert _row_count(settings, "library_items") == 1
        assert self._media_rows(settings) == [
            (COPY_ITEM_ID, "plex_music", "Song.m4a"),
            (COPY_ITEM_ID, "app_library", "audio/Song.m4a"),
        ]

    @pytest.mark.parametrize("damage, expected", [
        ("missing", LibraryCopyCatalogOutcome.MISSING),
        ("changed", LibraryCopyCatalogOutcome.CHANGED),
        ("not_regular", LibraryCopyCatalogOutcome.NOT_REGULAR),
    ])
    def test_failed_copy_stages_no_row_and_primary_commits(
        self,
        app_factory: Any,
        settings: Settings,
        damage: str,
        expected: LibraryCopyCatalogOutcome,
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        copy_identity = _identity(copy_file)
        if damage == "changed":
            # Keep the original inode alive (moved aside) so the
            # replacement is guaranteed a distinct identity.
            original = copy_file.with_name("Song.original.m4a")
            copy_file.rename(original)
            copy_file.write_text("replacement copy")
            assert _identity(original) == copy_identity
            assert _identity(copy_file) != copy_identity
        else:
            copy_file.unlink()
            if damage == "not_regular":
                copy_file.mkdir()
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> LibraryCopyCatalogOutcome:
            item, primary, copy = self._rows()
            async with session_factory() as session:
                outcome = await stage_media_catalog_reference(
                    session, storage, item, primary,
                    placement_identity=_identity(plex_file),
                    library_copy=LibraryCopyCatalogInput(copy, copy_identity),
                )
                assert copy not in session
                await session.commit()
            return outcome

        try:
            outcome = asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert outcome is expected
        # Sanitized: a fixed token, never a path.
        assert outcome.value == expected.value and "/" not in outcome.value
        assert _row_count(settings, "library_items") == 1
        assert self._media_rows(settings) == [
            (COPY_ITEM_ID, "plex_music", "Song.m4a")
        ]

    def test_primary_failure_aborts_before_copy_verification(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        primary_identity = _identity(plex_file)
        plex_file.unlink()
        calls = self._spy_verify(monkeypatch)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> None:
            item, primary, copy = self._rows()
            async with session_factory() as session:
                with pytest.raises(MediaFileMissingError):
                    await stage_media_catalog_reference(
                        session, storage, item, primary,
                        placement_identity=primary_identity,
                        library_copy=LibraryCopyCatalogInput(
                            copy, _identity(copy_file)
                        ),
                    )
                await session.rollback()

        try:
            asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert calls == ["plex_music"]
        assert copy_file.read_text() == "copy media"
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    def test_copy_insert_sql_failure_escapes_and_rolls_back_all(
        self, app_factory: Any, settings: Settings
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> None:
            item, primary, copy = self._rows()
            # A real NOT NULL violation raised by the copy row's flush.
            copy.size_bytes = None  # type: ignore[assignment]
            async with session_factory() as session:
                with pytest.raises(IntegrityError):
                    await stage_media_catalog_reference(
                        session, storage, item, primary,
                        placement_identity=_identity(plex_file),
                        library_copy=LibraryCopyCatalogInput(
                            copy, _identity(copy_file)
                        ),
                    )
                await session.rollback()

        try:
            asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    def test_write_lock_is_held_during_copy_verification(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        database = settings.state_dir / "downloader.db"
        real_verify = StorageService.verify_media_file
        probes: list[str] = []

        def competing_writer() -> str:
            connection = sqlite3.connect(database, timeout=0, isolation_level=None)
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("ROLLBACK")
                return "acquired"
            except sqlite3.OperationalError as exc:
                return str(exc)
            finally:
                connection.close()

        def probing_verify(
            self: StorageService,
            storage_type: str,
            path: str,
            expected_identity: tuple[int, int],
        ) -> Path:
            if storage_type == MediaStorageType.APP_LIBRARY.value:
                probes.append(competing_writer())
            return real_verify(self, storage_type, path, expected_identity)

        monkeypatch.setattr(StorageService, "verify_media_file", probing_verify)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{database}"
        )

        async def main() -> LibraryCopyCatalogOutcome:
            item, primary, copy = self._rows()
            async with session_factory() as session:
                outcome = await stage_media_catalog_reference(
                    session, storage, item, primary,
                    placement_identity=_identity(plex_file),
                    library_copy=LibraryCopyCatalogInput(
                        copy, _identity(copy_file)
                    ),
                )
                await session.commit()
            return outcome

        try:
            outcome = asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert outcome is LibraryCopyCatalogOutcome.STAGED
        assert probes == ["database is locked"]
        # Control: once committed, the same competing writer succeeds.
        assert competing_writer() == "acquired"
        assert _row_count(settings, "media_files") == 2

    def test_cancellation_during_copy_verification_propagates(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Cancelling while the optional copy is being verified is never
        contained as a copy outcome: it escapes, and closing the caller's
        transaction leaves neither the item nor any media row behind."""
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        real_verify = StorageService.verify_media_file
        entered = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def blocking_verify(
            self: StorageService,
            storage_type: str,
            path: str,
            expected_identity: tuple[int, int],
        ) -> Path:
            if storage_type != MediaStorageType.APP_LIBRARY.value:
                return real_verify(self, storage_type, path, expected_identity)
            try:
                entered.set()
                assert release.wait(timeout=5)
                return real_verify(self, storage_type, path, expected_identity)
            finally:
                finished.set()

        monkeypatch.setattr(StorageService, "verify_media_file", blocking_verify)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> None:
            item, primary, copy = self._rows()
            try:
                async with session_factory() as session:
                    task = asyncio.create_task(
                        stage_media_catalog_reference(
                            session, storage, item, primary,
                            placement_identity=_identity(plex_file),
                            library_copy=LibraryCopyCatalogInput(
                                copy, _identity(copy_file)
                            ),
                        )
                    )
                    assert await asyncio.to_thread(entered.wait, 5)
                    assert not task.done()
                    task.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await task
                    assert copy not in session
                # The caller's transaction is closed (rolled back) here.
            finally:
                release.set()
                assert await asyncio.to_thread(finished.wait, 5)

        try:
            asyncio.run(main())
        finally:
            release.set()
            asyncio.run(engine.dispose())

        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    @pytest.mark.parametrize("case", [
        "foreign_item",
        "app_library_primary",
        "plex_copy",
        "same_identity",
        "same_row",
    ])
    def test_ownership_guard_rejects_before_any_write(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        case: str,
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        calls = self._spy_verify(monkeypatch)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> None:
            if case == "foreign_item":
                item, primary, copy = self._rows(copy_item_id="f" * 32)
            elif case == "app_library_primary":
                item, primary, copy = self._rows(
                    primary_type=MediaStorageType.APP_LIBRARY.value
                )
            elif case == "plex_copy":
                item, primary, copy = self._rows(
                    copy_type=MediaStorageType.PLEX_MUSIC.value
                )
            else:
                item, primary, copy = self._rows()
            primary_identity = _identity(plex_file)
            copy_identity = (
                primary_identity if case == "same_identity" else _identity(copy_file)
            )
            if case == "same_row":
                copy = primary
            async with session_factory() as session:
                with pytest.raises(ValueError):
                    await stage_media_catalog_reference(
                        session, storage, item, primary,
                        placement_identity=primary_identity,
                        library_copy=LibraryCopyCatalogInput(copy, copy_identity),
                    )
                # Nothing was staged: no transaction began, no row added.
                assert not session.in_transaction()
                assert not session.new

        try:
            asyncio.run(main())
        finally:
            asyncio.run(engine.dispose())

        assert calls == []
        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0

    def test_cancellation_drains_held_copy_verification_then_rolls_back(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        plex_root, plex_file, copy_file = self._layout(app_factory, settings)
        storage = self._storage(settings, plex_root)
        real_verify = StorageService.verify_media_file
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()

        def held(
            self: StorageService,
            storage_type: str,
            path: str,
            expected_identity: tuple[int, int],
        ) -> Path:
            if storage_type != MediaStorageType.APP_LIBRARY.value:
                return real_verify(self, storage_type, path, expected_identity)
            entered.set()
            try:
                assert release.wait(5), "test did not release the copy verification"
                return real_verify(self, storage_type, path, expected_identity)
            finally:
                finished.set()

        monkeypatch.setattr(StorageService, "verify_media_file", held)
        engine, session_factory = create_engine_and_sessionmaker(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )

        async def main() -> None:
            item, primary, copy = self._rows()
            async with session_factory() as session:
                task = asyncio.create_task(stage_media_catalog_reference(
                    session, storage, item, primary,
                    placement_identity=_identity(plex_file),
                    library_copy=LibraryCopyCatalogInput(copy, _identity(copy_file)),
                ))
                assert await asyncio.to_thread(entered.wait, 5)
                for _ in range(3):
                    task.cancel()
                    for _ in range(3):
                        await asyncio.sleep(0)  # Loop turns only, no timing.
                    # The worker still runs: cancellation is not propagated yet.
                    assert not task.done() and not finished.is_set()
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 5)
                # Propagated only after the worker itself completed.
                assert finished.is_set()
                await session.rollback()

        try:
            asyncio.run(main())
        finally:
            release.set()
            asyncio.run(engine.dispose())

        assert _row_count(settings, "library_items") == 0
        assert _row_count(settings, "media_files") == 0
