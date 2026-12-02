import asyncio
import errno
import json
import os
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.v1.events import _replay_backlog
from app.config import Settings
from app.domain.jobs import job_error_code_retryable, single_job_retryable
from app.integrations.ytdlp import YtDlpDownloader, YtDlpError, YtDlpFailureKind
from app.models.jobs import ActivityEvent, DownloadJob
from app.repositories import activity as activity_repo
from app.repositories import jobs as job_repo
from app.repositories import library as library_repo
from app.services import job_runner
from app.services import queue_manager as queue_runtime
from app.services.analysis_normalizer import normalize_formats
from app.services.event_bus import EventBus
from app.services.job_runner import _JobExecution
from app.services.storage_service import (
    LibraryCopyFailed,
    LibraryCopyPlaced,
    StorageService,
)
from app.utils.filenames import plex_music_folder_name
from tests.conftest import FakeAnalyzer, build_application
from tests.fake_binaries import (
    fake_ffmpeg_fail,
    fake_ffmpeg_ok,
    fake_ffmpeg_slow,
    fake_ytdlp_fail,
    fake_ytdlp_ok,
    fake_ytdlp_slow,
    fake_ytdlp_steps,
)
from tests.yt_dlp_samples import muxed_and_video_only_payload, single_video_payload

YOUTUBE_URL = "https://www.youtube.com/watch?v=abc123"
MUXED_VARIANT = "video-720"
VIDEO_ONLY_VARIANT = "video-1080"
BEST_VARIANT = "video-best"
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
        concurrency: int = 2,
        analyzer_result: dict | None = None,
        extra: dict[str, Any] | None = None,
    ) -> TestClient:
        if analyzer_result is not None:
            analyzer.result = analyzer_result
        overrides: dict[str, Any] = {
            "download_concurrency": concurrency,
            "queue_poll_interval_seconds": 0.05,
            "progress_min_interval_seconds": 0.0,
            **(extra or {}),
        }
        if yt_dlp is not None:
            overrides["yt_dlp_binary"] = yt_dlp
        if ffmpeg is not None:
            overrides["ffmpeg_binary"] = ffmpeg
        application = build_application(settings, analyzer, overrides)
        return TestClient(application)

    _make.binaries = binaries  # type: ignore[attr-defined]
    return _make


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


def _job_rows(settings: Settings) -> list[tuple]:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        return connection.execute(
            "SELECT id, status, error_code, final_path FROM download_jobs"
        ).fetchall()


def _row_count(settings: Settings, table: str) -> int:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _activity_messages(settings: Settings, job_id: str) -> list[str]:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        rows = connection.execute(
            "SELECT message FROM activity_events WHERE job_id = ? ORDER BY id",
            (job_id,),
        ).fetchall()
    return [row[0] for row in rows]


def _expire_analysis(settings: Settings, analysis_id: str) -> None:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        connection.execute(
            "UPDATE analysis_sessions SET expires_at = ? WHERE id = ?",
            (datetime.now(UTC) - timedelta(hours=1), analysis_id),
        )
        connection.commit()


class TestJobCreation:
    def test_creates_job_for_valid_analysis_and_variant(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            response = create_job(client, analysis)

            assert response.status_code == 200
            job = response.json()
            assert job["status"] == "queued"
            assert job["variant_id"] == MUXED_VARIANT
            assert job["destination"] == "app_library"
            assert job["title"] == "Test Video"
            assert job["source_url"] == YOUTUBE_URL

    def test_unknown_analysis_returns_404(self, app_factory: Any) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            response = client.post(
                "/api/v1/jobs",
                json={
                    "analysis_id": "f" * 32,
                    "variant_id": MUXED_VARIANT,
                    "destination": "app_library",
                },
            )

            assert response.status_code == 404
            assert response.json()["error"]["code"] == "analysis_not_found"

    def test_expired_analysis_returns_422(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            _expire_analysis(settings, analysis["analysis_id"])

            response = create_job(client, analysis)

            assert response.status_code == 422
            assert response.json()["error"]["code"] == "analysis_expired"

    def test_invalid_variant_returns_422(self, app_factory: Any) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)

            response = create_job(client, analysis, variant_id="nope")

            assert response.status_code == 422
            assert response.json()["error"]["code"] == "invalid_variant"

    def test_raw_format_id_cannot_be_used_as_variant(self, app_factory: Any) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)

            # Even a raw yt-dlp id that belongs to a real source stream
            # (137 backs video-best/video-1080) must be rejected.
            response = create_job(client, analysis, variant_id="137")

            assert response.status_code == 422
            assert response.json()["error"]["code"] == "invalid_variant"

    def test_unconfigured_plex_destination_is_rejected(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)

            response = client.post(
                "/api/v1/jobs",
                json={
                    "analysis_id": analysis["analysis_id"],
                    "variant_id": AUDIO_VARIANT,
                    "destination": "plex_music",
                },
            )

            assert response.status_code == 422
            error = response.json()["error"]
            assert error["code"] == "destination_unavailable"
            assert error["retryable"] is False
            assert _row_count(settings, "download_jobs") == 0

    def test_unknown_destination_returns_422(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)

            response = client.post(
                "/api/v1/jobs",
                json={
                    "analysis_id": analysis["analysis_id"],
                    "variant_id": MUXED_VARIANT,
                    "destination": "device",
                },
            )

            assert response.status_code == 422
            assert response.json()["error"]["code"] == "invalid_destination"
            assert _row_count(settings, "download_jobs") == 0

    def test_wrong_owner_analysis_returns_404(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
                connection.execute(
                    "UPDATE analysis_sessions SET owner_id = 'someone-else' WHERE id = ?",
                    (analysis["analysis_id"],),
                )
                connection.commit()

            response = create_job(client, analysis)

            assert response.status_code == 404

    def test_activity_failure_rolls_back_job_row(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Job row and its initial "Queued" event commit atomically.

        If writing the initial activity event fails, the staged job row
        must be rolled back instead of surviving as an eventless job.
        """

        async def failing_add_activity_event(
            session: Any, **kwargs: Any
        ) -> ActivityEvent:
            raise RuntimeError("activity insert failed")

        monkeypatch.setattr(
            activity_repo, "add_activity_event", failing_add_activity_event
        )
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)

            with pytest.raises(RuntimeError, match="activity insert failed"):
                create_job(client, analysis)

            assert _row_count(settings, "download_jobs") == 0
            assert _row_count(settings, "activity_events") == 0

    def test_create_job_publishes_initial_queued_activity_to_live_bus(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """An open subscriber receives the initial "Queued" activity live.

        The event must be published exactly once, carry the real database
        id of the persisted activity row, and use the same payload schema
        as job_runner's ``activity.created`` events.
        """
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            bus = client.app.state.event_bus
            subscriber = bus.subscribe()
            try:
                response = create_job(client, analysis)
                assert response.status_code == 200
                job = response.json()
                wait_for_job(client, job["id"], statuses={"completed", "failed"})

                received: list[dict[str, Any]] = []
                while not subscriber.empty():
                    received.append(subscriber.get_nowait())
            finally:
                bus.unsubscribe(subscriber)

        queued_events = [
            event
            for event in received
            if event["event"] == "activity.created"
            and event["data"]["message"] == "Queued"
        ]
        assert len(queued_events) == 1
        published = queued_events[0]

        with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
            row = connection.execute(
                "SELECT id, job_id, level, event_type, message "
                "FROM activity_events WHERE job_id = ? AND message = 'Queued'",
                (job["id"],),
            ).fetchone()
        assert row is not None
        # The published id is the real database row id, and the payload
        # carries the same fields as job_runner activity events.
        assert set(published["data"]) == {
            "id",
            "job_id",
            "level",
            "event_type",
            "message",
            "created_at",
        }
        assert published["id"] == row[0]
        assert published["data"]["id"] == row[0]
        assert published["data"]["job_id"] == row[1] == job["id"]
        assert published["data"]["level"] == row[2] == "info"
        assert published["data"]["event_type"] == row[3] == "job"
        assert published["data"]["message"] == row[4] == "Queued"
        datetime.fromisoformat(published["data"]["created_at"])

    def test_activity_failure_publishes_nothing_to_the_bus(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A rolled-back creation must not emit any live activity event.

        Publishing happens only after a successful commit, so a failing
        activity insert must leave connected subscribers untouched.
        """

        async def failing_add_activity_event(
            session: Any, **kwargs: Any
        ) -> ActivityEvent:
            raise RuntimeError("activity insert failed")

        monkeypatch.setattr(
            activity_repo, "add_activity_event", failing_add_activity_event
        )
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            bus = client.app.state.event_bus
            subscriber = bus.subscribe()
            try:
                with pytest.raises(RuntimeError, match="activity insert failed"):
                    create_job(client, analysis)

                assert subscriber.empty()
            finally:
                bus.unsubscribe(subscriber)

    def test_get_unknown_job_returns_404(self, app_factory: Any) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            response = client.get("/api/v1/jobs/deadbeef")

            assert response.status_code == 404
            assert response.json()["error"]["code"] == "job_not_found"


class TestJobActivityEndpoint:
    def test_returns_seeded_events_in_id_order_for_owner(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            wait_for_job(client, job["id"], statuses={"completed"})
            # SQLite returns naïve datetimes; they are defined as UTC by the
            # API contract and must be serialized with an explicit offset.
            with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
                connection.execute(
                    "UPDATE activity_events SET created_at = ? WHERE job_id = ?",
                    ("2026-09-28 12:00:00", job["id"]),
                )
                connection.commit()

            response = client.get(f"/api/v1/jobs/{job['id']}/activity")

        assert response.status_code == 200
        events = response.json()["events"]
        assert len(events) >= 3
        ids = [event["id"] for event in events]
        assert ids == sorted(ids)
        assert events[0]["message"] == "Queued"
        for event in events:
            # Same field set as the SSE activity payload; details stay
            # backend-side in the basic M2 panel.
            assert set(event) == {
                "id",
                "job_id",
                "level",
                "event_type",
                "message",
                "created_at",
            }
            assert event["job_id"] == job["id"]
            parsed = datetime.fromisoformat(event["created_at"])
            assert parsed.utcoffset() == timedelta(0)

    def test_unknown_job_returns_404(self, app_factory: Any) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            response = client.get("/api/v1/jobs/deadbeef/activity")

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "job_not_found"

    def test_wrong_owner_job_returns_404(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
                connection.execute(
                    "UPDATE download_jobs SET owner_id = 'someone-else' WHERE id = ?",
                    (job["id"],),
                )
                connection.commit()

            response = client.get(f"/api/v1/jobs/{job['id']}/activity")

        assert response.status_code == 404
        assert response.json()["error"]["code"] == "job_not_found"


class TestJobExecution:
    def test_muxed_download_completes_into_app_library(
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
            assert final["progress"]["percent"] == 100.0
            assert final["final_path"] == "video/Test Video.mp4"

            final_file = settings.library_dir / "video" / "Test Video.mp4"
            assert final_file.read_text() == "fake media"
            assert not (settings.staging_dir / job["id"]).exists()

            messages = _activity_messages(settings, job["id"])
            assert messages[0] == "Queued"
            assert "Download started" in messages
            assert "Saved to App Library" in messages

            rows = _job_rows(settings)
            assert len(rows) == 1
            assert rows[0][1] == "completed"

    def test_audio_variant_places_into_audio_directory(
        self, app_factory: Any, settings: Settings
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=AUDIO_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            assert final["final_path"] == "audio/Test Video.mp4"
            assert (settings.library_dir / "audio" / "Test Video.mp4").is_file()

    def test_audio_best_job_downloads_exact_stored_stream(
        self, app_factory: Any, monkeypatch: pytest.MonkeyPatch, settings: Settings
    ) -> None:
        """``audio-best`` is an ordinary stored variant: create validates it
        with the audio profile set and the runner downloads its exact raw
        stream (the extractor's last audio, not the highest bitrate)."""
        selectors: list[str] = []
        real_download = YtDlpDownloader.download

        async def recording_download(downloader: YtDlpDownloader, **kwargs: Any) -> Any:
            selectors.append(kwargs["format_selector"])
            return await real_download(downloader, **kwargs)

        monkeypatch.setattr(YtDlpDownloader, "download", recording_download)
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            best = analysis["formats"][-1]
            assert (best["variant_id"], best["format_id"]) == ("audio-best", "599")
            # A video output profile stays rejected for the audio clone.
            rejected = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": "audio-best",
                "output_profile": "mp4", "destination": "app_library",
            })
            assert rejected.status_code == 422
            assert rejected.json()["error"]["code"] == "invalid_profile"
            assert _row_count(settings, "download_jobs") == 0

            response = create_job(client, analysis, variant_id="audio-best")
            assert response.status_code == 200
            job = response.json()
            assert job["variant_id"] == "audio-best"
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            assert final["variant_id"] == "audio-best"
            assert final["final_path"] == "audio/Test Video.mp4"
            assert selectors == ["599"]

    def test_audio_collision_variant_ids_resolve_to_their_raw_formats(
        self, app_factory: Any
    ) -> None:
        """Same codec+bitrate in two containers: both disambiguated variant
        ids are accepted and download their own raw stream directly."""
        binaries = app_factory.binaries
        two_containers = {
            **single_video_payload(),
            "formats": [
                {
                    "format_id": "251",
                    "ext": "webm",
                    "vcodec": "none",
                    "acodec": "opus",
                    "abr": 160.0,
                },
                {
                    "format_id": "620",
                    "ext": "ogg",
                    "vcodec": "none",
                    "acodec": "opus",
                    "abr": 160.0,
                },
            ],
        }
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=two_containers,
        ) as client:
            analysis = create_analysis(client)
            # The reserved automatic clone of the last stream comes last.
            assert analysis["formats"][-1]["variant_id"] == "audio-best"
            assert analysis["formats"][-1]["format_id"] == "620"
            variants = analysis["formats"][:-1]
            assert len(variants) == 2
            ids = [variant["variant_id"] for variant in variants]
            assert len(set(ids)) == 2

            by_raw = {variant["format_id"]: variant["variant_id"] for variant in variants}
            assert by_raw["251"].startswith("audio-alt-webm-opus-")
            assert by_raw["620"].startswith("audio-alt-ogg-opus-")

            # The second same-named output is published next to the first.
            expected_paths = ["audio/Test Video.mp4", "audio/Test Video (2).mp4"]
            for variant, expected_path in zip(variants, expected_paths, strict=True):
                job = create_job(
                    client, analysis, variant_id=variant["variant_id"]
                ).json()
                final = wait_for_job(
                    client, job["id"], statuses={"completed", "failed"}
                )
                assert final["status"] == "completed", final
                assert final["final_path"] == expected_path

    def test_long_codec_collision_ids_stay_bounded_and_selectable(
        self, app_factory: Any
    ) -> None:
        """A pathological source codec must not push collision ids past the
        API/DB 128-char limit: both bounded ids stay offered, unique,
        deterministic, and selectable, each mapping to its own raw stream."""
        binaries = app_factory.binaries
        long_codec = "x" * 200
        two_containers = {
            **single_video_payload(),
            "formats": [
                {
                    "format_id": "web-1",
                    "ext": "webm",
                    "vcodec": "none",
                    "acodec": long_codec,
                    "abr": 160.0,
                },
                {
                    "format_id": "ogg-1",
                    "ext": "ogg",
                    "vcodec": "none",
                    "acodec": long_codec,
                    "abr": 160.0,
                },
            ],
        }
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=two_containers,
        ) as client:
            analysis = create_analysis(client)
            assert analysis["formats"][-1]["variant_id"] == "audio-best"
            variants = analysis["formats"][:-1]
            ids = [variant["variant_id"] for variant in variants]
            assert len(ids) == len(set(ids)) == 2
            assert all(len(variant_id) <= 128 for variant_id in ids)

            # Deterministic: re-analyzing the same source yields identical ids.
            repeat = create_analysis(client)
            assert [v["variant_id"] for v in repeat["formats"]] == [*ids, "audio-best"]

            by_raw = {v["format_id"]: v["variant_id"] for v in variants}
            assert by_raw["web-1"].startswith("audio-alt-webm-")
            assert by_raw["ogg-1"].startswith("audio-alt-ogg-")

            # The second same-named output is published next to the first.
            expected_paths = ["audio/Test Video.mp4", "audio/Test Video (2).mp4"]
            for variant, expected_path in zip(variants, expected_paths, strict=True):
                job = create_job(
                    client, analysis, variant_id=variant["variant_id"]
                ).json()
                final = wait_for_job(
                    client, job["id"], statuses={"completed", "failed"}
                )
                assert final["status"] == "completed", final
                assert final["variant_id"] == variant["variant_id"]
                assert final["final_path"] == expected_path

    def test_oversized_single_audio_codec_routes_to_bounded_id(
        self, app_factory: Any
    ) -> None:
        """A lone long-codec audio stream must stay selectable.

        Its base id would embed the ~200-char codec and exceed the
        128-char API/DB limit, so even as a single-member group it routes
        through the bounded ``audio-alt-`` digest namespace; a normal
        short id in the same source keeps its exact existing form.
        """
        binaries = app_factory.binaries
        long_codec = "y" * 200
        raw_formats = [
            {
                "format_id": "900",
                "ext": "webm",
                "vcodec": "none",
                "acodec": long_codec,
                "abr": 160.0,
            },
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 128.0,
            },
        ]
        single_long_codec = {
            **single_video_payload(),
            "formats": raw_formats,
        }
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=single_long_codec,
        ) as client:
            analysis = create_analysis(client)
            assert analysis["formats"][-1]["variant_id"] == "audio-best"
            assert analysis["formats"][-1]["format_id"] == "140"
            by_raw = {f["format_id"]: f for f in analysis["formats"][:-1]}
            assert set(by_raw) == {"900", "140"}

            bounded_id = by_raw["900"]["variant_id"]
            assert bounded_id.startswith("audio-alt-webm-")
            assert len(bounded_id) <= 92  # bounded namespace bound (< 128)
            # Short unambiguous ids keep their exact existing form.
            assert by_raw["140"]["variant_id"] == "audio-aac-128"

            # Deterministic and stable across reversed source order.
            forward = [
                (f.variant_id, f.format_id)
                for f in normalize_formats(raw_formats)
            ]
            backward = [
                (f.variant_id, f.format_id)
                for f in normalize_formats(list(reversed(raw_formats)))
            ]
            assert forward == backward
            assert ("audio-aac-128", "140") in forward
            assert (bounded_id, "900") in forward

            job = create_job(client, analysis, variant_id=bounded_id).json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            assert final["variant_id"] == bounded_id
            assert final["final_path"] == "audio/Test Video.mp4"

    def test_video_only_variant_merges_with_ffmpeg(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=fake_ffmpeg_ok(binaries),
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            # h264 video + opus audio => mkv container
            assert final["final_path"] == "video/Test Video.mkv"
            merged = settings.library_dir / "video" / "Test Video.mkv"
            assert merged.read_text() == "merged-media"

            messages = _activity_messages(settings, job["id"])
            assert any("merging" in message for message in messages)

    def test_best_available_variant_resolves_to_best_source_format(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """video-best maps to the stored best real stream and merges normally."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=fake_ffmpeg_ok(binaries),
        ) as client:
            analysis = create_analysis(client)
            assert analysis["formats"][0]["variant_id"] == BEST_VARIANT
            job = create_job(client, analysis, variant_id=BEST_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            # Best source video (137, h264 video-only) + best audio (251,
            # opus) companion => FFmpeg merge into mkv, no conversion.
            assert final["final_path"] == "video/Test Video.mkv"
            assert (settings.library_dir / "video" / "Test Video.mkv").read_text() == (
                "merged-media"
            )
            messages = _activity_messages(settings, job["id"])
            assert any("merging" in message for message in messages)

    def test_best_available_without_audio_companion_downloads_muxed_directly(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """No audio-only companion: Best Available maps to the muxed stream.

        The same resolution also offers a higher-bitrate video-only stream;
        selecting it would download silent output with no companion to
        merge. Both video variants must map to the muxed raw id, and the
        job must complete by direct download even with FFmpeg unavailable.
        """
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=muxed_and_video_only_payload(),
        ) as client:
            analysis = create_analysis(client)
            variants = {f["variant_id"]: f for f in analysis["formats"]}
            assert set(variants) == {"video-best", "video-720"}
            assert variants["video-best"]["format_id"] == "62"
            assert variants["video-720"]["format_id"] == "62"
            job = create_job(client, analysis, variant_id=BEST_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            assert final["final_path"] == "video/Muxed Source Video.mp4"
            assert (
                settings.library_dir / "video" / "Muxed Source Video.mp4"
            ).read_text() == "fake media"

            messages = _activity_messages(settings, job["id"])
            assert not any("merging" in message for message in messages)

    def test_label_identity_variant_maps_to_real_format_for_jobs(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Exotic label-namespace variant ids resolve to their real stream.

        A source whose only resolution evidence is an unparseable label
        gets a digest-namespaced variant id; job creation and the runner
        must look it up exactly like any other representative id.
        """
        binaries = app_factory.binaries
        labeled = {
            **single_video_payload(),
            "formats": [
                {
                    "format_id": "77",
                    "ext": "mp4",
                    "vcodec": "avc1.640028",
                    "acodec": "mp4a.40.2",
                    "resolution": "variable",
                    "tbr": 1800.0,
                },
            ],
        }
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=labeled,
        ) as client:
            analysis = create_analysis(client)
            best = analysis["formats"][0]
            labelled = analysis["formats"][1]
            assert best["variant_id"] == "video-best"
            assert labelled["variant_id"].startswith("video-label-variable-")
            # Both representative ids map to the same real raw stream.
            assert best["format_id"] == labelled["format_id"] == "77"

            job = create_job(
                client, analysis, variant_id=labelled["variant_id"]
            ).json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            assert final["final_path"] == "video/Test Video.mp4"

    def test_progress_fields_update_during_download(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            deadline = time.monotonic() + 5.0
            seen_progress = False
            while time.monotonic() < deadline:
                current = client.get(f"/api/v1/jobs/{job['id']}").json()
                progress = current["progress"]
                if progress["total_bytes"]:
                    assert progress["downloaded_bytes"] == 3
                    assert progress["total_bytes"] == 10
                    assert progress["speed_bytes_per_second"] == 1_000_000
                    assert progress["eta_seconds"] == 7
                    seen_progress = True
                    break
                time.sleep(0.02)
            assert seen_progress

            wait_for_job(client, job["id"], statuses={"completed", "failed"})

    def test_download_failure_records_user_friendly_error(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        failing = fake_ytdlp_fail(binaries, "Unsupported URL: https://example.com/x")
        with app_factory(yt_dlp=failing, ffmpeg=str(binaries / "ffmpeg-missing")) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"failed", "cancelled"})
            assert final["status"] == "failed"
            assert final["error"]["code"] == "unsupported_url"
            assert "no longer supported" in final["error"]["message"].lower()

            messages = _activity_messages(settings, job["id"])
            assert any(message.startswith("Failed:") for message in messages)

    def test_missing_yt_dlp_binary_fails_job(self, app_factory: Any) -> None:
        with app_factory(
            yt_dlp="/nonexistent/yt-dlp-binary", ffmpeg="/nonexistent/ffmpeg"
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"failed"})
            assert final["error"]["code"] == "yt_dlp_missing"

    def test_missing_ffmpeg_binary_fails_merge_job(self, app_factory: Any) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg="/nonexistent/ffmpeg"
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"failed"})
            assert final["error"]["code"] == "ffmpeg_missing"

    def test_ffmpeg_failure_fails_job(self, app_factory: Any) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=fake_ffmpeg_fail(binaries)
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            final = wait_for_job(client, job["id"], statuses={"failed"})
            assert final["error"]["code"] == "post_processing_failed"

    def test_malformed_download_output_fails_job(self, app_factory: Any) -> None:
        binaries = app_factory.binaries
        body = "#!/bin/sh\nprintf 'nothing useful\\n'\n"
        path = binaries / "yt-dlp-empty"
        path.write_text(body)
        path.chmod(0o755)
        with app_factory(
            yt_dlp=str(path), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"failed"})
            assert final["error"]["code"] == "malformed_output"

    def test_dangerous_title_is_sanitized_in_final_path(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        malicious = single_video_payload()
        malicious["title"] = "../../etc/passwd:\u0000evil?"
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=malicious,
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            final_path = final["final_path"]
            safe_name = final_path.rsplit("/", 1)[-1]
            assert safe_name.startswith(".._.._etc_passwd")
            assert "\u0000" not in safe_name
            assert (settings.library_dir / "video" / safe_name).is_file()

    def test_long_title_keeps_extension_and_byte_budget(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        long_title = single_video_payload()
        long_title["title"] = "T" * 200
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result=long_title,
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            safe_name = final["final_path"].rsplit("/", 1)[-1]
            # 150 bytes minus ".mp4" and the reserved widest " (999)" counter.
            assert safe_name == "T" * 140 + ".mp4"
            assert len(safe_name.encode("utf-8")) <= 150
            assert (settings.library_dir / "video" / safe_name).is_file()

    def test_existing_final_file_is_kept_and_new_file_numbered(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        (settings.library_dir / "video").mkdir(parents=True, exist_ok=True)
        (settings.library_dir / "video" / "Test Video.mp4").write_text("original")

        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            existing = settings.library_dir / "video" / "Test Video.mp4"
            assert existing.read_text() == "original"
            # No ffprobe here: unmeasured, so no resolution suffix; (2) only.
            assert final["final_path"] == "video/Test Video (2).mp4"
            assert (settings.library_dir / "video" / "Test Video (2).mp4").is_file()
            messages = _activity_messages(settings, job["id"])
            assert "Saved to App Library" in messages
            assert not any("already exists" in message for message in messages)


class TestQueueConcurrency:
    @pytest.mark.parametrize(
        ("concurrency", "first_status"),
        [(2, "completed"), (1, "completed"), (1, "failed")],
    )
    def test_occupied_slots_bound_execution_and_release_drains_queue(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
        concurrency: int,
        first_status: str,
    ) -> None:
        """Observe the real lifespan loop; gate only the downloader boundary.

        Runner instrumentation counts whole executions, including finalization
        and helper drain. The loop spy is passive: tests never claim work or
        notify the queue to make the waiting job advance.
        """
        condition = threading.Condition()
        releases = [threading.Event() for _ in range(concurrency + 1)]
        started: list[str] = []
        blocked: set[str] = set()
        active: set[str] = set()
        active_history: list[frozenset[str]] = []
        cycles = 0
        real_runner = queue_runtime.run_download_job
        real_download = YtDlpDownloader.download
        real_claim = queue_runtime.QueueManager._claim_and_run

        async def observed_runner(job_id: str, **kwargs: Any) -> None:
            with condition:
                started.append(job_id)
                active.add(job_id)
                active_history.append(frozenset(active))
                condition.notify_all()
            try:
                await real_runner(job_id, **kwargs)
            finally:
                with condition:
                    active.remove(job_id)
                    active_history.append(frozenset(active))
                    condition.notify_all()

        async def gated_download(downloader: YtDlpDownloader, **kwargs: Any) -> list[str]:
            job_id = Path(kwargs["output_template"]).parent.name
            with condition:
                index = started.index(job_id)
                blocked.add(job_id)
                condition.notify_all()
            assert await asyncio.to_thread(releases[index].wait, 10), "release timed out"
            if index == 0 and first_status == "failed":
                raise YtDlpError(YtDlpFailureKind.NETWORK_ERROR, "controlled failure")
            return await real_download(downloader, **kwargs)

        async def observed_claim(manager: queue_runtime.QueueManager) -> None:
            nonlocal cycles
            await real_claim(manager)
            with condition:
                cycles += 1
                condition.notify_all()

        def wait_until(predicate: Callable[[], bool]) -> None:
            with condition:
                assert condition.wait_for(predicate, timeout=10), (
                    f"queue barrier timed out: started={started}, active={active}, "
                    f"blocked={blocked}, cycles={cycles}"
                )

        def wait_for_download(job_id: str) -> None:
            wait_until(lambda: job_id in blocked)

        monkeypatch.setattr(queue_runtime, "run_download_job", observed_runner)
        monkeypatch.setattr(YtDlpDownloader, "download", gated_download)
        monkeypatch.setattr(queue_runtime.QueueManager, "_claim_and_run", observed_claim)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), concurrency=concurrency
        ) as client:
            try:
                analysis = create_analysis(client)
                jobs = []
                for _ in range(concurrency):
                    response = create_job(client, analysis)
                    assert response.status_code == 200
                    job = response.json()
                    assert job["status"] == "queued"
                    assert job["analysis_id"] == analysis["analysis_id"]
                    assert job["variant_id"] == MUXED_VARIANT
                    assert job["destination"] == "app_library"
                    jobs.append(job)
                    wait_for_download(job["id"])

                occupied = {job["id"] for job in jobs}
                with condition:
                    assert active == occupied
                    assert frozenset(occupied) in active_history

                response = create_job(client, analysis)
                assert response.status_code == 200
                queued = response.json()
                assert queued["status"] == "queued"
                assert queued["analysis_id"] == analysis["analysis_id"]
                assert queued["variant_id"] == MUXED_VARIANT
                assert queued["destination"] == "app_library"
                jobs.append(queued)

                # Several actual automatic loop passes with occupied slots,
                # not a fixed sleep that might precede the first queue check.
                with condition:
                    observed_cycles = cycles
                wait_until(lambda: cycles >= observed_cycles + 3)
                current = client.get(f"/api/v1/jobs/{queued['id']}")
                assert current.status_code == 200
                assert current.json()["status"] == "queued"
                with condition:
                    assert active == occupied
                    assert queued["id"] not in started
                for job_id in occupied:
                    current = client.get(f"/api/v1/jobs/{job_id}")
                    assert current.status_code == 200
                    assert current.json()["status"] == "downloading"

                releases[0].set()
                wait_for_download(queued["id"])
                first = wait_for_job(
                    client, jobs[0]["id"], statuses={"completed", "failed"}
                )
                assert first["status"] == first_status, first
                if first_status == "failed":
                    assert first["error"]["code"] == "network_error"
                with condition:
                    assert active == (occupied - {jobs[0]["id"]}) | {queued["id"]}
                if concurrency == 2:
                    current = client.get(f"/api/v1/jobs/{jobs[1]['id']}")
                    assert current.status_code == 200
                    assert current.json()["status"] == "downloading"

                for release in releases:
                    release.set()
                for job in jobs[1:]:
                    final = wait_for_job(
                        client, job["id"], statuses={"completed", "failed"}
                    )
                    assert final["status"] == "completed", final
                wait_until(lambda: not active)
                with condition:
                    assert started == [job["id"] for job in jobs]
                    assert max(map(len, active_history)) == concurrency
                    assert all(len(snapshot) <= concurrency for snapshot in active_history)
                assert {row[0]: row[1] for row in _job_rows(settings)} == {
                    job["id"]: first_status if index == 0 else "completed"
                    for index, job in enumerate(jobs)
                }
            finally:
                # Release before TestClient exits, even if any assertion fails.
                for release in releases:
                    release.set()


class TestCancellation:
    def test_cancel_running_job_terminates_and_keeps_staging(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            wait_for_job(client, job["id"], statuses={"downloading"})
            staging_dir = settings.staging_dir / job["id"]
            # The downloading claim commits before the runner creates the
            # staging directory; wait for it instead of assuming it exists.
            deadline = time.monotonic() + 3.0
            while not staging_dir.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert staging_dir.exists()

            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            assert response.status_code == 200
            final = wait_for_job(client, job["id"], statuses={"cancelled"})
            assert final["status"] == "cancelled"
            assert final["error"]["code"] == "cancelled"
            # Cancelled single Retry (PRODUCT_SPEC §17 Q2): staging is kept.
            assert final["error"]["retryable"] is True
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            assert staging_dir.exists()

    def test_cancel_during_cross_filesystem_finalization_does_not_publish_file(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        binaries = app_factory.binaries
        real_link = os.link
        real_copy = shutil.copyfileobj
        copy_started = threading.Event()
        allow_copy = threading.Event()

        def cross_device_link(src: Any, dst: Any, **kwargs: Any) -> None:
            # EXDEV only for staging → hidden temp (different directory
            # descriptors); temp → visible name is the real dir_fd link.
            if kwargs.get("src_dir_fd") != kwargs.get("dst_dir_fd"):
                raise OSError(errno.EXDEV, "cross-device link")
            real_link(src, dst, **kwargs)

        def blocked_copy(original: Any, copied: Any) -> None:
            copy_started.set()
            assert allow_copy.wait(timeout=5)
            real_copy(original, copied)

        monkeypatch.setattr(os, "link", cross_device_link)
        monkeypatch.setattr(shutil, "copyfileobj", blocked_copy)

        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            assert copy_started.wait(timeout=5)

            try:
                response = client.post(f"/api/v1/jobs/{job['id']}/cancel")
            finally:
                allow_copy.set()

            assert response.status_code == 200
            final = wait_for_job(client, job["id"], statuses={"cancelled", "completed"})
            assert final["status"] == "cancelled", final
            assert not (settings.library_dir / "video" / "Test Video.mp4").exists()

    def test_cancel_queued_job_never_runs_it(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            concurrency=1,
        ) as client:
            analysis = create_analysis(client)
            first = create_job(client, analysis).json()
            wait_for_job(client, first["id"], statuses={"downloading"})

            second = create_job(client, analysis, variant_id=AUDIO_VARIANT).json()
            assert second["status"] == "queued"

            response = client.post(f"/api/v1/jobs/{second['id']}/cancel")
            assert response.status_code == 200

            final = wait_for_job(client, second["id"], statuses={"cancelled"})
            assert final["status"] == "cancelled"
            messages = _activity_messages(settings, second["id"])
            assert "Download started" not in messages

            client.post(f"/api/v1/jobs/{first['id']}/cancel")
            wait_for_job(client, first["id"], statuses={"cancelled"})

    def test_cancel_queued_publishes_committed_activity_before_job_snapshot(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """A stale REST history is completed once by ordered live cancellation."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
            concurrency=1,
        ) as client:
            analysis = create_analysis(client)
            first = create_job(client, analysis).json()
            wait_for_job(client, first["id"], statuses={"downloading"})
            queued = create_job(client, analysis, variant_id=AUDIO_VARIANT).json()

            # This authoritative snapshot predates the cancellation insert.
            stale_events = client.get(
                f"/api/v1/jobs/{queued['id']}/activity"
            ).json()["events"]
            assert all(event["message"] != "Cancelled" for event in stale_events)

            bus = client.app.state.event_bus
            subscriber = bus.subscribe()
            try:
                response = client.post(f"/api/v1/jobs/{queued['id']}/cancel")
                assert response.status_code == 200
                received: list[dict[str, Any]] = []
                while not subscriber.empty():
                    received.append(subscriber.get_nowait())
            finally:
                bus.unsubscribe(subscriber)

            matching = [
                event
                for event in received
                if event["data"].get("job_id", event["data"].get("id"))
                == queued["id"]
            ]
            assert [event["event"] for event in matching] == [
                "activity.created",
                "job.cancelled",
            ]
            live_activity = matching[0]
            assert live_activity["data"]["message"] == "Cancelled"
            assert live_activity["id"] == live_activity["data"]["id"]
            created_at = datetime.fromisoformat(live_activity["data"]["created_at"])
            assert created_at.utcoffset() == timedelta(0)

            with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
                row = connection.execute(
                    "SELECT id FROM activity_events "
                    "WHERE job_id = ? AND message = 'Cancelled'",
                    (queued["id"],),
                ).fetchone()
            assert row is not None
            assert live_activity["id"] == row[0]

            merged = {
                event["id"]: event for event in [*stale_events, live_activity["data"]]
            }
            assert sum(
                event["message"] == "Cancelled" for event in merged.values()
            ) == 1

            client.post(f"/api/v1/jobs/{first['id']}/cancel")
            wait_for_job(client, first["id"], statuses={"cancelled"})

    def test_cancel_completed_job_returns_409(self, app_factory: Any) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            wait_for_job(client, job["id"], statuses={"completed"})

            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            assert response.status_code == 409
            assert response.json()["error"]["code"] == "invalid_state"

    def test_cancel_wins_claim_race_and_job_never_runs(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Cancel lands between the runner's queued read and its transition."""
        binaries = app_factory.binaries
        real_update_if_status = job_repo.update_job_if_status
        race_triggered = {"done": False}

        def hooked_update_if_status(session, job_id, expected_statuses, values):
            if not race_triggered["done"] and values.get("status") == "downloading":
                race_triggered["done"] = True
                connection = sqlite3.connect(settings.state_dir / "downloader.db")
                try:
                    connection.execute(
                        "UPDATE download_jobs SET status = 'cancelled', "
                        "error_code = 'cancelled', error_message = 'cancelled', "
                        "completed_at = ? WHERE id = ? AND status = 'queued'",
                        (datetime.now(UTC).isoformat(), job_id),
                    )
                    connection.commit()
                finally:
                    connection.close()
            return real_update_if_status(session, job_id, expected_statuses, values)

        monkeypatch.setattr(job_repo, "update_job_if_status", hooked_update_if_status)
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            final = wait_for_job(
                client, job["id"], statuses={"cancelled", "completed", "failed"}
            )

            assert final["status"] == "cancelled", final
            messages = _activity_messages(settings, job["id"])
            assert "Download started" not in messages
            assert not (settings.staging_dir / job["id"]).exists()

    def test_cancel_with_stale_queued_snapshot_stops_active_job(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """The cancel API read `queued` while the runner already started."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            wait_for_job(client, job["id"], statuses={"downloading"})

            service = client.app.state.job_service
            real_get_job = service.get_job
            staled = {"done": False}

            async def stale_first_get_job(actor, job_id):
                record = await real_get_job(actor, job_id)
                if not staled["done"] and record is not None:
                    staled["done"] = True
                    record.status = "queued"
                return record

            service.get_job = stale_first_get_job  # type: ignore[method-assign]

            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            assert response.status_code == 200
            assert response.json()["status"] in {"downloading", "cancelled"}
            final = wait_for_job(client, job["id"], statuses={"cancelled"})
            assert final["status"] == "cancelled"
            assert final["error"]["code"] == "cancelled"
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            assert (settings.staging_dir / job["id"]).exists()

    def test_cancel_between_video_and_audio_steps(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Cancel at the step boundary must not start the audio download."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_steps(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            video_file = settings.staging_dir / job["id"] / "video.mp4"
            deadline = time.monotonic() + 5.0
            while not video_file.exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            assert video_file.exists()

            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            assert response.status_code == 200
            final = wait_for_job(client, job["id"], statuses={"cancelled"})
            assert final["status"] == "cancelled"
            assert not (settings.library_dir / "video" / "Test Video.mkv").exists()
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            assert video_file.exists()

    def test_cancel_during_merge_does_not_place_file(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Cancel while FFmpeg is merging must not finalize the media."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=fake_ffmpeg_slow(binaries)
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                current = client.get(f"/api/v1/jobs/{job['id']}").json()
                if current["status"] == "post_processing":
                    break
                time.sleep(0.02)
            assert current["status"] == "post_processing"

            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            assert response.status_code == 200
            final = wait_for_job(client, job["id"], statuses={"cancelled"})
            assert final["status"] == "cancelled"
            assert not (settings.library_dir / "video" / "Test Video.mkv").exists()
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            # Downloaded sources stay for Retry; the half-written merge output
            # is still discarded by the FFmpeg adapter and never published.
            staged = sorted(p.name for p in (settings.staging_dir / job["id"]).iterdir())
            assert staged and not any(name.startswith("merged") for name in staged)
            assert not [p for p in settings.library_dir.rglob("*") if p.is_file()]

    def test_process_registered_after_cancel_is_terminated(
        self,
        app_factory: Any,
        settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A subprocess registered after cancellation must be terminated."""
        binaries = app_factory.binaries
        real_check = _JobExecution._check_cancelled
        armed = {"done": False}

        async def hooked_check_cancelled(execution):
            if not armed["done"]:
                armed["done"] = True
                execution._cancel_event.set()
                return
            await real_check(execution)

        monkeypatch.setattr(_JobExecution, "_check_cancelled", hooked_check_cancelled)
        with app_factory(
            yt_dlp=fake_ytdlp_steps(binaries),
            ffmpeg=str(binaries / "ffmpeg-missing"),
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis, variant_id=VIDEO_ONLY_VARIANT).json()

            final = wait_for_job(
                client, job["id"], statuses={"cancelled", "completed", "failed"}
            )

            assert final["status"] == "cancelled", final
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            assert (settings.staging_dir / job["id"]).exists()

    def test_publish_wins_when_cancel_arrives_at_publish_boundary(
        self, app_factory: Any, settings: Settings, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """If the atomic publish wins the gate, the job completes instead."""
        binaries = app_factory.binaries
        real_link = os.link
        published = threading.Event()

        def hooked_link(src: Any, dst: Any, **kwargs: Any) -> None:
            real_link(src, dst, **kwargs)
            if str(dst) == "Test Video.mp4":  # the visible name, not the hidden temp
                published.set()

        monkeypatch.setattr(os, "link", hooked_link)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()

            assert published.wait(timeout=5), "final file was never published"
            response = client.post(f"/api/v1/jobs/{job['id']}/cancel")

            final = wait_for_job(client, job["id"], statuses={"completed"})
            assert final["status"] == "completed"
            assert final["final_path"] == "video/Test Video.mp4"
            assert (settings.library_dir / "video" / "Test Video.mp4").exists()
            assert response.status_code in {200, 409}


class TestRestartRecovery:
    def test_active_jobs_marked_interrupted_on_restart(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)

        async def _insert_active_job() -> None:
            engine = create_async_engine(
                f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
            )
            factory = async_sessionmaker(engine)
            now = datetime.now(UTC)
            async with factory() as session:
                session.add(
                    DownloadJob(
                        id="a" * 32,
                        owner_id="local",
                        analysis_id=analysis["analysis_id"],
                        source_url=YOUTUBE_URL,
                        title="Stuck Job",
                        variant_id=MUXED_VARIANT,
                        destination="app_library",
                        conflict_policy="skip",
                        keep_app_copy=False,
                        status="downloading",
                        progress_percent=40.0,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.commit()
            await engine.dispose()

        asyncio.run(_insert_active_job())

        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            response = client.get(f"/api/v1/jobs/{'a' * 32}")

        assert response.status_code == 200
        job = response.json()
        assert job["status"] == "failed"
        assert job["error"]["code"] == "interrupted_by_restart"
        assert job["error"]["retryable"] is True

    def test_queued_jobs_survive_restart(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)

        async def _insert_queued_job() -> None:
            engine = create_async_engine(
                f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
            )
            factory = async_sessionmaker(engine)
            now = datetime.now(UTC)
            async with factory() as session:
                session.add(
                    DownloadJob(
                        id="b" * 32,
                        owner_id="local",
                        analysis_id=analysis["analysis_id"],
                        source_url=YOUTUBE_URL,
                        title="Queued Job",
                        variant_id=MUXED_VARIANT,
                        destination="app_library",
                        conflict_policy="skip",
                        keep_app_copy=False,
                        status="queued",
                        progress_percent=0.0,
                        created_at=now,
                        updated_at=now,
                    )
                )
                await session.commit()
            await engine.dispose()

        asyncio.run(_insert_queued_job())

        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            final = wait_for_job(client, "b" * 32, statuses={"completed", "failed"})

        assert final["status"] == "completed"


def _plex_overrides(tmp_path: Path, *, create: bool = True) -> dict[str, Any]:
    music, video = tmp_path / "plex-music", tmp_path / "plex-video"
    if create:
        music.mkdir()
        video.mkdir()
    return {"plex_music_dir": music, "plex_video_dir": video}


def _job_folder(job_id: str, title: str = "Test Video") -> str:
    """Plex Music single-job folder (ARCHITECTURE §31 N2)."""
    return plex_music_folder_name("job", job_id, title)


def _media_file_rows(settings: Settings) -> list[tuple]:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        return connection.execute(
            "SELECT storage_type, path FROM media_files ORDER BY id"
        ).fetchall()


def _post_job(
    client: TestClient, analysis: dict[str, Any], variant_id: str, destination: str
) -> Any:
    return client.post("/api/v1/jobs", json={
        "analysis_id": analysis["analysis_id"],
        "variant_id": variant_id,
        "destination": destination,
    })


class TestPlexDestination:
    """M7-PlexDownload single jobs (PRODUCT_SPEC §11): direct Plex targets."""

    def test_audio_downloads_into_own_plex_music_job_folder_with_catalog(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            response = _post_job(client, analysis, AUDIO_VARIANT, "plex_music")
            assert response.status_code == 200, response.json()
            job = response.json()
            assert job["destination"] == "plex_music"
            folder = _job_folder(job["id"])
            nested = f"{folder}/Test Video.mp4"

            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            assert final["destination"] == "plex_music"
            assert final["final_path"] == nested
            library = client.get("/api/v1/library").json()

        # M7-PlexLayout (§11): the single job gets its own folder.
        music = extra["plex_music_dir"]
        assert sorted(os.listdir(music)) == [folder]
        assert os.listdir(music / folder) == ["Test Video.mp4"]
        assert (music / nested).read_text() == "fake media"
        assert os.listdir(extra["plex_video_dir"]) == []
        assert not list((settings.library_dir / "audio").iterdir())
        assert _media_file_rows(settings) == [("plex_music", nested)]
        assert "Saved to Plex Music" in _activity_messages(settings, job["id"])
        assert "Saved to App Library" not in _activity_messages(settings, job["id"])
        [item] = library["items"]
        assert [(copy["storage_type"], copy["path"]) for copy in item["media_files"]] == [
            ("plex_music", nested),
        ]
        assert not (settings.staging_dir / job["id"]).exists()

    def test_same_title_single_jobs_get_separate_folders(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            ids = []
            for _ in range(2):
                job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
                final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
                assert final["status"] == "completed", final
                ids.append(job["id"])

        music = extra["plex_music_dir"]
        folders = [_job_folder(job_id) for job_id in ids]
        assert sorted(os.listdir(music)) == sorted(folders)
        # No shared folder, so neither file is a numbered copy of the other.
        for folder in folders:
            assert os.listdir(music / folder) == ["Test Video.mp4"]
        assert sorted(_media_file_rows(settings)) == sorted(
            ("plex_music", f"{folder}/Test Video.mp4") for folder in folders
        )

    def test_delete_file_removes_only_the_nested_file(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert final["status"] == "completed", final
            folder = _job_folder(job["id"])
            sibling = extra["plex_music_dir"] / folder / "cover.jpg"
            sibling.write_text("user file")
            [item] = client.get("/api/v1/library").json()["items"]
            [media] = item["media_files"]
            response = client.delete(
                f"/api/v1/library/{item['id']}/media-files/{media['id']}"
            )
            assert response.status_code == 204, response.text

        music = extra["plex_music_dir"]
        assert (music / folder).is_dir()
        assert os.listdir(music / folder) == ["cover.jpg"]
        assert sibling.read_text() == "user file"
        assert _media_file_rows(settings) == []

    def test_video_downloads_flat_into_plex_videos(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            job = _post_job(client, analysis, MUXED_VARIANT, "plex_video").json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        assert sorted(os.listdir(extra["plex_video_dir"])) == [final["final_path"]]
        assert os.listdir(extra["plex_music_dir"]) == []
        assert _media_file_rows(settings) == [("plex_video", final["final_path"])]
        assert "Saved to Plex Videos" in _activity_messages(settings, job["id"])

    @pytest.mark.parametrize(
        ("variant_id", "destination"),
        [(AUDIO_VARIANT, "plex_video"), (MUXED_VARIANT, "plex_music"),
         (VIDEO_ONLY_VARIANT, "plex_music")],
    )
    def test_incompatible_plex_destination_is_rejected(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        variant_id: str, destination: str,
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            response = _post_job(client, analysis, variant_id, destination)

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_destination"
        assert _row_count(settings, "download_jobs") == 0
        assert _row_count(settings, "activity_events") == 0

    def test_plex_failing_startup_check_is_rejected(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        # Configured but missing at startup: the write check fails.
        extra = _plex_overrides(tmp_path, create=False)
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=extra) as client:
            analysis = create_analysis(client)
            response = _post_job(client, analysis, AUDIO_VARIANT, "plex_music")

        assert response.status_code == 422
        body = response.json()["error"]
        assert body["code"] == "destination_unavailable"
        assert str(tmp_path) not in response.text
        assert _row_count(settings, "download_jobs") == 0
        assert not extra["plex_music_dir"].exists()

    def test_root_replaced_after_startup_fails_clearly_without_fallback(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        music = extra["plex_music_dir"]
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            # The startup check passed, but it does not guarantee later writes.
            music.rename(tmp_path / "plex-music-old")
            music.mkdir()
            analysis = create_analysis(client)
            job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            response = client.get(f"/api/v1/jobs/{job['id']}")

        assert final["status"] == "failed"
        assert final["error"]["code"] == "destination_unavailable"
        assert final["error"]["retryable"] is True
        assert str(tmp_path) not in response.text
        assert os.listdir(music) == []
        assert os.listdir(tmp_path / "plex-music-old") == []
        assert not list((settings.library_dir / "audio").iterdir())
        assert _media_file_rows(settings) == []
        messages = _activity_messages(settings, job["id"])
        assert all(str(tmp_path) not in message for message in messages)
        assert not any(message.startswith("Saved to") for message in messages)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
    def test_unwritable_plex_root_at_run_time_is_a_path_free_disk_error(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        music = extra["plex_music_dir"]
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            music.chmod(0o555)
            try:
                analysis = create_analysis(client)
                job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
                final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
                response = client.get(f"/api/v1/jobs/{job['id']}")
            finally:
                music.chmod(0o755)

        assert final["status"] == "failed"
        assert final["error"]["code"] == "disk_write_failed"
        assert str(tmp_path) not in response.text
        assert os.listdir(music) == []
        assert _media_file_rows(settings) == []

    def test_retry_keeps_the_plex_destination(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_slow(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
            wait_for_job(client, job["id"], statuses={"downloading"})
            assert client.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200
            wait_for_job(client, job["id"], statuses={"cancelled"})
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            fake_ytdlp_ok(binaries)  # same binary path, now succeeding

            retried = client.post(f"/api/v1/jobs/{job['id']}/retry")
            assert retried.status_code == 200, retried.json()
            assert retried.json()["destination"] == "plex_music"
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        assert final["destination"] == "plex_music"
        # Retry recomputes the same job folder from the persisted ID and title.
        folder = _job_folder(job["id"])
        assert sorted(os.listdir(extra["plex_music_dir"])) == [folder]
        assert os.listdir(extra["plex_music_dir"] / folder) == ["Test Video.mp4"]
        assert _media_file_rows(settings) == [("plex_music", f"{folder}/Test Video.mp4")]

    @pytest.mark.parametrize(
        ("title", "readable"),
        [
            # Unicode space exposed once the trailing dot is trimmed (N2).
            ("Canlı Şarkı .", "Canlı Şarkı"),
            # The 150-byte cut ends right after an ideographic space (N2).
            ("a" * 108 + "　" + "b" * 20, "a" * 108),
        ],
    )
    def test_unicode_title_saves_into_its_job_folder(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        title: str, readable: str,
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result={**single_video_payload(), "title": title}, extra=extra,
        ) as client:
            analysis = create_analysis(client)
            job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        folder = f"{readable} [job-{job['id']}]"
        assert _job_folder(job["id"], title) == folder
        music = extra["plex_music_dir"]
        assert os.listdir(music) == [folder]
        [name] = os.listdir(music / folder)
        assert final["final_path"] == f"{folder}/{name}"
        assert (music / folder / name).read_text() == "fake media"
        assert _media_file_rows(settings) == [("plex_music", f"{folder}/{name}")]
        assert not (settings.staging_dir / job["id"]).exists()

    def test_unicode_title_retry_saves_into_the_same_job_folder(
        self, app_factory: Any, settings: Settings, tmp_path: Path
    ) -> None:
        title = "Canlı Şarkı ."
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        failing = fake_ytdlp_fail(binaries, "Network error: connection reset")
        with app_factory(
            yt_dlp=failing, ffmpeg=str(binaries / "ffmpeg-missing"),
            analyzer_result={**single_video_payload(), "title": title}, extra=extra,
        ) as client:
            analysis = create_analysis(client)
            job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
            failed = wait_for_job(client, job["id"], statuses={"failed"})
            assert failed["error"]["retryable"]
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            fake_ytdlp_ok(binaries)  # same binary path, now succeeding

            assert client.post(f"/api/v1/jobs/{job['id']}/retry").status_code == 200
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})

        assert final["status"] == "completed", final
        folder = f"Canlı Şarkı [job-{job['id']}]"
        music = extra["plex_music_dir"]
        assert os.listdir(music) == [folder]
        [name] = os.listdir(music / folder)
        assert final["final_path"] == f"{folder}/{name}"
        assert _media_file_rows(settings) == [("plex_music", f"{folder}/{name}")]

    @pytest.mark.parametrize("name_fails", [False, True])
    def test_folder_name_is_computed_before_the_tagged_copy(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch, name_fails: bool,
    ) -> None:
        """No naming error can occur while a pinned tagged copy is outside the
        ``finally`` that discards it: the folder is named before the copy."""
        order: list[str] = []
        real_name = job_runner.plex_music_folder_name
        real_stage = StorageService.stage_edited_copy

        def recording_name(*args: Any) -> str:
            order.append("folder_name")
            if name_fails:
                raise ValueError("folder name")
            return real_name(*args)

        async def recording_stage(self: StorageService, *args: Any) -> Any:
            order.append("tagged_copy")
            return await real_stage(self, *args)

        # The fake download is ``.mp4``; make it eligible for the tagged copy.
        monkeypatch.setattr(job_runner, "TAGGABLE_SUFFIXES", frozenset({".mp4"}))
        monkeypatch.setattr(job_runner, "plex_music_folder_name", recording_name)
        monkeypatch.setattr(StorageService, "stage_edited_copy", recording_stage)
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            job = _post_job(client, analysis, AUDIO_VARIANT, "plex_music").json()
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])

        music = extra["plex_music_dir"]
        if name_fails:
            assert order == ["folder_name"]
            assert final["status"] == "failed", final
            assert os.listdir(music) == []
            assert _media_file_rows(settings) == []
        else:
            assert order == ["folder_name", "tagged_copy"]
            assert final["status"] == "completed", final
            folder = _job_folder(job["id"])
            assert os.listdir(music) == [folder]
            assert os.listdir(music / folder) == ["Test Video.mp4"]
            assert not (settings.staging_dir / job["id"]).exists()


_COPY_WARNING = (
    "The extra App Library copy could not be saved — the Plex file was kept."
)
_COPY_JOB_ID = "c" * 32
# M7-PlexLayout: the single Plex Music job publishes into its own folder.
_PLEX_FOLDER = plex_music_folder_name("job", _COPY_JOB_ID, "Test Video")
_PLEX_NAME = f"{_PLEX_FOLDER}/Test Video.mp4"
_COPY_PATH = "audio/Test Video.mp4"


def _insert_queued_single_job(
    settings: Settings, analysis_id: str, *, library_copy_requested: bool
) -> None:
    """Persist a queued single Plex Music job directly (API path: TestLibraryCopyRequest)."""

    async def _insert() -> None:
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
        )
        factory = async_sessionmaker(engine)
        now = datetime.now(UTC)
        async with factory() as session:
            session.add(DownloadJob(
                id=_COPY_JOB_ID,
                owner_id="local",
                analysis_id=analysis_id,
                source_url=YOUTUBE_URL,
                title="Test Video",
                variant_id=AUDIO_VARIANT,
                destination="plex_music",
                conflict_policy="skip",
                keep_app_copy=False,
                library_copy_requested=library_copy_requested,
                status="queued",
                progress_percent=0.0,
                created_at=now,
                updated_at=now,
            ))
            await session.commit()
        await engine.dispose()

    asyncio.run(_insert())


def _catalog_rows(settings: Settings) -> tuple[list[tuple], list[tuple]]:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        items = connection.execute("SELECT id, job_id FROM library_items").fetchall()
        files = connection.execute(
            "SELECT library_item_id, storage_type, path, size_bytes "
            "FROM media_files ORDER BY id"
        ).fetchall()
    return items, files


class TestSingleLibraryCopy:
    """M7-LibraryCopySingle: persisted opt-in extra App Library copy (§11, §35)."""

    def _run(
        self,
        app_factory: Any,
        settings: Settings,
        extra: dict[str, Any],
        *,
        library_copy_requested: bool,
        during: Callable[[TestClient], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        binaries = app_factory.binaries
        missing_ffmpeg = str(binaries / "ffmpeg-missing")
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=missing_ffmpeg, extra=extra
        ) as client:
            analysis = create_analysis(client)
        _insert_queued_single_job(
            settings, analysis["analysis_id"],
            library_copy_requested=library_copy_requested,
        )
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=missing_ffmpeg, extra=extra
        ) as client:
            if during is not None:
                during(client)
            final = wait_for_job(
                client, _COPY_JOB_ID, statuses={"completed", "failed", "cancelled"}
            )
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, _COPY_JOB_ID)
            library = client.get("/api/v1/library").json()
        return final, library

    @staticmethod
    def _record_place_final(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []
        real_place = StorageService.place_final

        async def recording_place(self: StorageService, source: Path, **kwargs: Any) -> Any:
            calls.append(dict(kwargs))
            return await real_place(self, source, **kwargs)

        monkeypatch.setattr(StorageService, "place_final", recording_place)
        return calls

    def test_default_off_keeps_plex_only_and_legacy_call_shape(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = self._record_place_final(monkeypatch)
        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=False
        )

        assert final["status"] == "completed", final
        assert final["final_path"] == _PLEX_NAME
        [call] = calls
        assert "library_copy" not in call
        assert call["destination"] == "plex_music"
        assert call["plex_folder"] == _PLEX_FOLDER
        assert sorted(os.listdir(extra["plex_music_dir"])) == [_PLEX_FOLDER]
        assert os.listdir(extra["plex_music_dir"] / _PLEX_FOLDER) == ["Test Video.mp4"]
        assert not list((settings.library_dir / "audio").iterdir())
        assert _media_file_rows(settings) == [("plex_music", _PLEX_NAME)]
        assert len(library["items"]) == 1
        assert _COPY_WARNING not in _activity_messages(settings, _COPY_JOB_ID)

    def test_opt_in_stages_two_files_for_one_library_item(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls = self._record_place_final(monkeypatch)
        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert final["status"] == "completed", final
        # The job's primary result stays the Plex file.
        assert final["final_path"] == _PLEX_NAME
        [call] = calls
        assert call["library_copy"] is True
        plex_file = extra["plex_music_dir"] / _PLEX_NAME
        copy_file = settings.library_dir / _COPY_PATH
        assert plex_file.read_text() == "fake media"
        assert copy_file.read_text() == "fake media"
        plex_stat, copy_stat = plex_file.stat(), copy_file.stat()
        # An actual additional physical copy: its own inode.
        assert (plex_stat.st_dev, plex_stat.st_ino) != (copy_stat.st_dev, copy_stat.st_ino)

        items, files = _catalog_rows(settings)
        [(item_id, job_id)] = items
        assert job_id == _COPY_JOB_ID
        assert files == [
            (item_id, "plex_music", _PLEX_NAME, plex_stat.st_size),
            (item_id, "app_library", _COPY_PATH, copy_stat.st_size),
        ]
        [item] = library["items"]
        assert item["id"] == item_id
        assert [(copy["storage_type"], copy["path"]) for copy in item["media_files"]] == [
            ("plex_music", _PLEX_NAME), ("app_library", _COPY_PATH),
        ]
        assert _COPY_WARNING not in _activity_messages(settings, _COPY_JOB_ID)
        assert not (settings.staging_dir / _COPY_JOB_ID).exists()

    def test_copy_write_failure_warns_and_keeps_plex_primary(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        def failed_copy(self: StorageService, *args: Any) -> LibraryCopyFailed:
            return StorageService._library_copy_failed("write_failed")

        monkeypatch.setattr(StorageService, "_copy_to_library", failed_copy)
        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert final["status"] == "completed", final
        assert final["final_path"] == _PLEX_NAME
        assert (extra["plex_music_dir"] / _PLEX_NAME).read_text() == "fake media"
        assert not list((settings.library_dir / "audio").iterdir())
        assert _media_file_rows(settings) == [("plex_music", _PLEX_NAME)]
        [item] = library["items"]
        assert [copy["storage_type"] for copy in item["media_files"]] == ["plex_music"]
        messages = _activity_messages(settings, _COPY_JOB_ID)
        assert messages.count(_COPY_WARNING) == 1
        assert all(str(tmp_path) not in message for message in messages)
        assert all("write_failed" not in message for message in messages)

    @staticmethod
    def _fail_copy_write(monkeypatch: pytest.MonkeyPatch) -> None:
        def failed_copy(self: StorageService, *args: Any) -> LibraryCopyFailed:
            return StorageService._library_copy_failed("write_failed")

        monkeypatch.setattr(StorageService, "_copy_to_library", failed_copy)

    @staticmethod
    def _record_published(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
        published: list[dict[str, Any]] = []
        real_publish = EventBus.publish

        def recording_publish(self: EventBus, event: dict[str, Any]) -> None:
            published.append(event)
            real_publish(self, event)

        monkeypatch.setattr(EventBus, "publish", recording_publish)
        return published

    @staticmethod
    def _is_copy_warning(event: dict[str, Any]) -> bool:
        data = event.get("data", {})
        return (
            event.get("event") == "activity.created"
            and data.get("job_id") == _COPY_JOB_ID
            and data.get("message") == _COPY_WARNING
        )

    def test_completion_commit_failure_after_staged_warning_leaves_nothing(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._fail_copy_write(monkeypatch)
        published = self._record_published(monkeypatch)
        real_add_activity = activity_repo.add_activity_event
        staged: list[int] = []

        async def add_then_break_commit(session: Any, **kwargs: Any) -> ActivityEvent:
            event = await real_add_activity(session, **kwargs)
            if kwargs.get("message") == _COPY_WARNING:
                staged.append(event.id)

                async def failing_commit() -> None:
                    raise OperationalError("COMMIT", {}, Exception("disk I/O error"))

                # Only this completion session's commit fails, after the
                # warning row (and the completion and catalog rows) are staged.
                session.commit = failing_commit
            return event

        monkeypatch.setattr(activity_repo, "add_activity_event", add_then_break_commit)
        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert len(staged) == 1
        assert final["status"] == "failed", final
        assert final["error"]["code"] == "internal_error"
        assert final["final_path"] is None
        # Independent connection: no durable completion, catalog or warning.
        [(job_id, status, error_code, final_path)] = _job_rows(settings)
        assert (job_id, status, error_code, final_path) == (
            _COPY_JOB_ID, "failed", "internal_error", None,
        )
        assert _catalog_rows(settings) == ([], [])
        assert library["items"] == []
        messages = _activity_messages(settings, _COPY_JOB_ID)
        assert _COPY_WARNING not in messages
        assert any(message.startswith("Failed:") for message in messages)
        # No live warning and no live completion for the rolled back attempt.
        assert not [event for event in published if self._is_copy_warning(event)]
        assert not [
            event for event in published
            if event.get("event") == "job.completed"
            and event["data"].get("id") == _COPY_JOB_ID
        ]
        # The Plex file stays on disk.
        assert (extra["plex_music_dir"] / _PLEX_NAME).exists()

    def test_live_warning_is_published_after_completion_commit(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self._fail_copy_write(monkeypatch)
        database = settings.state_dir / "downloader.db"
        observed: list[dict[str, Any]] = []
        published: list[dict[str, Any]] = []
        real_publish = EventBus.publish

        def observing_publish(self: EventBus, event: dict[str, Any]) -> None:
            published.append(event)
            if TestSingleLibraryCopy._is_copy_warning(event):
                # Independent connection at the moment of live publication.
                with sqlite3.connect(database) as connection:
                    job = connection.execute(
                        "SELECT status, final_path FROM download_jobs WHERE id = ?",
                        (_COPY_JOB_ID,),
                    ).fetchone()
                    warning = connection.execute(
                        "SELECT job_id, level, message FROM activity_events WHERE id = ?",
                        (event["id"],),
                    ).fetchone()
                    files = connection.execute(
                        "SELECT storage_type, path FROM media_files ORDER BY id"
                    ).fetchall()
                    items = connection.execute(
                        "SELECT COUNT(*) FROM library_items"
                    ).fetchone()[0]
                observed.append(
                    {"job": job, "warning": warning, "files": files, "items": items}
                )
            real_publish(self, event)

        monkeypatch.setattr(EventBus, "publish", observing_publish)
        extra = _plex_overrides(tmp_path)
        final, _library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert final["status"] == "completed", final
        [snapshot] = observed
        assert snapshot["job"] == ("completed", _PLEX_NAME)
        assert snapshot["warning"] == (_COPY_JOB_ID, "warning", _COPY_WARNING)
        assert snapshot["files"] == [("plex_music", _PLEX_NAME)]
        assert snapshot["items"] == 1
        [warning_event] = [event for event in published if self._is_copy_warning(event)]
        assert warning_event["data"]["level"] == "warning"
        assert warning_event["id"] == warning_event["data"]["id"]
        assert str(tmp_path) not in json.dumps(warning_event)

    def test_copy_reverification_failure_warns_and_keeps_plex_primary(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real_copy = StorageService._copy_to_library

        def vanishing_copy(self: StorageService, *args: Any) -> Any:
            outcome = real_copy(self, *args)
            assert isinstance(outcome, LibraryCopyPlaced)
            # The copy disappears before the catalog re-verification.
            outcome.placement.final_path.unlink()
            return outcome

        monkeypatch.setattr(StorageService, "_copy_to_library", vanishing_copy)
        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert final["status"] == "completed", final
        assert final["final_path"] == _PLEX_NAME
        assert (extra["plex_music_dir"] / _PLEX_NAME).read_text() == "fake media"
        assert _media_file_rows(settings) == [("plex_music", _PLEX_NAME)]
        assert len(library["items"]) == 1
        messages = _activity_messages(settings, _COPY_JOB_ID)
        assert messages.count(_COPY_WARNING) == 1
        assert all(str(tmp_path) not in message for message in messages)

    def test_primary_reverification_failure_is_not_optional_success(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        extra = _plex_overrides(tmp_path)
        real_copy = StorageService._copy_to_library

        def primary_vanishes(self: StorageService, *args: Any) -> Any:
            outcome = real_copy(self, *args)
            (extra["plex_music_dir"] / _PLEX_NAME).unlink()
            return outcome

        monkeypatch.setattr(StorageService, "_copy_to_library", primary_vanishes)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert final["status"] == "failed", final
        assert final["error"]["code"] == "internal_error"
        assert final["final_path"] is None
        assert _catalog_rows(settings) == ([], [])
        assert library["items"] == []
        assert _COPY_WARNING not in _activity_messages(settings, _COPY_JOB_ID)
        # Published files are never auto-deleted by a rolled back completion.
        assert (settings.library_dir / _COPY_PATH).exists()

    def test_copy_row_database_error_rolls_back_whole_completion(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real_add = library_repo.add_media_file

        async def failing_copy_insert(session: Any, record: Any) -> None:
            if record.storage_type == "app_library":
                raise OperationalError("INSERT", {}, Exception("disk I/O error"))
            await real_add(session, record)

        monkeypatch.setattr(library_repo, "add_media_file", failing_copy_insert)
        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True
        )

        assert final["status"] == "failed", final
        assert final["error"]["code"] == "internal_error"
        assert final["final_path"] is None
        assert _catalog_rows(settings) == ([], [])
        assert library["items"] == []
        assert _COPY_WARNING not in _activity_messages(settings, _COPY_JOB_ID)
        assert (extra["plex_music_dir"] / _PLEX_NAME).exists()

    def test_cancel_before_plex_publication_cancels_without_copy(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        reached, allow = threading.Event(), threading.Event()
        copy_calls: list[None] = []
        real_publish = StorageService._publish_pinned
        real_copy = StorageService._copy_to_library

        def gated_publish(self: StorageService, *args: Any, **kwargs: Any) -> Any:
            reached.set()
            assert allow.wait(timeout=5)
            return real_publish(self, *args, **kwargs)

        def counted_copy(self: StorageService, *args: Any) -> Any:
            copy_calls.append(None)
            return real_copy(self, *args)

        monkeypatch.setattr(StorageService, "_publish_pinned", gated_publish)
        monkeypatch.setattr(StorageService, "_copy_to_library", counted_copy)

        def cancel_before_publish(client: TestClient) -> None:
            try:
                assert reached.wait(timeout=5)
                response = client.post(f"/api/v1/jobs/{_COPY_JOB_ID}/cancel")
                assert response.status_code == 200
            finally:
                allow.set()

        extra = _plex_overrides(tmp_path)
        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True,
            during=cancel_before_publish,
        )

        assert final["status"] == "cancelled", final
        assert final["error"]["code"] == "cancelled"
        assert copy_calls == []
        # Accepted residual (ARCHITECTURE §31): only the empty job folder remains.
        assert os.listdir(extra["plex_music_dir"]) == [_PLEX_FOLDER]
        assert os.listdir(extra["plex_music_dir"] / _PLEX_FOLDER) == []
        assert not list((settings.library_dir / "audio").iterdir())
        assert _catalog_rows(settings) == ([], [])
        assert library["items"] == []
        messages = _activity_messages(settings, _COPY_JOB_ID)
        assert "Cancelled" in messages
        assert _COPY_WARNING not in messages
        # Cancelled staging is retained for Retry (§17 Q2).
        assert (settings.staging_dir / _COPY_JOB_ID).exists()

    def test_cancel_after_plex_publication_completes_with_copy(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        extra = _plex_overrides(tmp_path)
        reached, allow = threading.Event(), threading.Event()
        real_copy = StorageService._copy_to_library

        def gated_copy(self: StorageService, *args: Any) -> Any:
            reached.set()
            assert allow.wait(timeout=5)
            return real_copy(self, *args)

        monkeypatch.setattr(StorageService, "_copy_to_library", gated_copy)

        def cancel_after_publish(client: TestClient) -> None:
            try:
                assert reached.wait(timeout=5)
                # The Plex publication already won the cancel gate.
                assert (extra["plex_music_dir"] / _PLEX_NAME).exists()
                response = client.post(f"/api/v1/jobs/{_COPY_JOB_ID}/cancel")
                assert response.status_code == 200
                app: Any = client.app
                assert app.state.queue_manager.cancel_event_for(_COPY_JOB_ID).is_set()
            finally:
                allow.set()

        final, library = self._run(
            app_factory, settings, extra, library_copy_requested=True,
            during=cancel_after_publish,
        )

        assert final["status"] == "completed", final
        assert final["final_path"] == _PLEX_NAME
        assert (settings.library_dir / _COPY_PATH).read_text() == "fake media"
        items, files = _catalog_rows(settings)
        [(item_id, _job_id)] = items
        assert [(row[0], row[1], row[2]) for row in files] == [
            (item_id, "plex_music", _PLEX_NAME), (item_id, "app_library", _COPY_PATH),
        ]
        assert len(library["items"]) == 1
        messages = _activity_messages(settings, _COPY_JOB_ID)
        assert "Cancelled" not in messages
        assert _COPY_WARNING not in messages


def _copy_flags(settings: Settings) -> list[tuple[int, int]]:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        return connection.execute(
            "SELECT library_copy_requested, keep_app_copy FROM download_jobs ORDER BY id"
        ).fetchall()


def _grouped_flags(settings: Settings) -> list[int]:
    with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
        return [row[0] for row in connection.execute(
            "SELECT plex_music_grouped FROM download_jobs ORDER BY id"
        ).fetchall()]


_INVALID_REQUEST = {
    "code": "invalid_request",
    "message": "The request payload is invalid.",
    "retryable": False,
    "analysis_id": None,
}


class TestLibraryCopyRequest:
    """M7-LibraryCopyAPI: request-only ``library_copy`` on POST /jobs (§11)."""

    @pytest.mark.parametrize("value", ["true", "false", 1, 0, None, [], {}])
    def test_non_bool_values_are_rejected(
        self, app_factory: Any, settings: Settings, tmp_path: Path, value: Any,
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": AUDIO_VARIANT,
                "destination": "plex_music", "library_copy": value,
            })

        assert response.status_code == 422
        assert response.json()["error"] == _INVALID_REQUEST
        assert _row_count(settings, "download_jobs") == 0
        assert _row_count(settings, "activity_events") == 0

    @pytest.mark.parametrize("destination", ["app_library", None])
    def test_true_with_app_library_or_default_is_rejected(
        self, app_factory: Any, settings: Settings, destination: str | None,
    ) -> None:
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            body: dict[str, Any] = {
                "analysis_id": analysis["analysis_id"], "variant_id": MUXED_VARIANT,
                "library_copy": True,
            }
            if destination is not None:
                body["destination"] = destination
            response = client.post("/api/v1/jobs", json=body)

        assert response.status_code == 422
        assert response.json()["error"] == _INVALID_REQUEST
        assert _row_count(settings, "download_jobs") == 0
        assert _row_count(settings, "activity_events") == 0

    def test_service_rejects_true_with_app_library_for_direct_callers(
        self, app_factory: Any, settings: Settings,
    ) -> None:
        from app.domain.actors import Actor
        from app.domain.jobs import JobError, JobErrorCode

        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries)) as client:
            analysis = create_analysis(client)
            service = client.app.state.job_service  # type: ignore[attr-defined]

            async def create() -> None:
                await service.create_job(
                    Actor(id="local"), analysis_id=analysis["analysis_id"],
                    variant_id=MUXED_VARIANT, destination="app_library", library_copy=True,
                )

            assert client.portal is not None
            with pytest.raises(JobError) as caught:
                client.portal.call(create)

        assert caught.value.code == JobErrorCode.INVALID_DESTINATION
        assert caught.value.http_status == 422
        assert _row_count(settings, "download_jobs") == 0

    @pytest.mark.parametrize("body", [{}, {"library_copy": False}])
    def test_omitted_or_false_persists_false_with_unchanged_envelope(
        self, app_factory: Any, settings: Settings, tmp_path: Path, body: dict[str, Any],
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            app_job = create_job(client, analysis).json()
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": AUDIO_VARIANT,
                "destination": "plex_music", **body,
            })

        assert response.status_code == 200, response.json()
        job = response.json()
        assert set(job) == set(app_job)
        assert "library_copy" not in job and "library_copy_requested" not in job
        assert sorted(_copy_flags(settings)) == [(0, 0), (0, 0)]
        # M7-PlexLayout grouped flag: persisted False, never exposed.
        assert not any("grouped" in key for key in job)
        assert _grouped_flags(settings) == [0, 0]

    @pytest.mark.parametrize(
        ("variant_id", "destination"),
        [(AUDIO_VARIANT, "plex_video"), (MUXED_VARIANT, "plex_music"),
         (MUXED_VARIANT, "device")],
    )
    def test_true_keeps_mismatch_and_unknown_destination_errors(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        variant_id: str, destination: str,
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": variant_id,
                "destination": destination, "library_copy": True,
            })

        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_destination"
        assert _row_count(settings, "download_jobs") == 0
        assert _row_count(settings, "activity_events") == 0

    @pytest.mark.parametrize(
        ("variant_id", "destination"),
        [(AUDIO_VARIANT, "plex_music"), (MUXED_VARIANT, "plex_video")],
    )
    @pytest.mark.parametrize("configured", [False, True])
    def test_true_keeps_unavailable_destination_error(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        variant_id: str, destination: str, configured: bool,
    ) -> None:
        extra = _plex_overrides(tmp_path, create=False) if configured else None
        with app_factory(yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=extra) as client:
            analysis = create_analysis(client)
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": variant_id,
                "destination": destination, "library_copy": True,
            })

        assert response.status_code == 422
        error = response.json()["error"]
        assert error["code"] == "destination_unavailable"
        assert error["retryable"] is False
        assert str(tmp_path) not in response.text
        assert _row_count(settings, "download_jobs") == 0

    @pytest.mark.parametrize(
        ("variant_id", "destination", "plex_key", "kind_dir"),
        [(AUDIO_VARIANT, "plex_music", "plex_music_dir", "audio"),
         (MUXED_VARIANT, "plex_video", "plex_video_dir", "video")],
    )
    def test_api_opt_in_runs_plex_primary_plus_physical_copy(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        variant_id: str, destination: str, plex_key: str, kind_dir: str,
    ) -> None:
        binaries = app_factory.binaries
        extra = _plex_overrides(tmp_path)
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing"),
            extra=extra,
        ) as client:
            analysis = create_analysis(client)
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": variant_id,
                "destination": destination, "library_copy": True,
            })
            assert response.status_code == 200, response.json()
            job = response.json()
            assert job["destination"] == destination
            assert "library_copy" not in job and "library_copy_requested" not in job
            final = wait_for_job(client, job["id"], statuses={"completed", "failed"})
            assert client.portal is not None
            client.portal.call(client.app.state.queue_manager.wait_for_attempt, job["id"])
            listed = client.get("/api/v1/jobs").json()["jobs"]
            library = client.get("/api/v1/library").json()

        assert final["status"] == "completed", final
        assert set(final) == set(job)
        assert [entry["id"] for entry in listed] == [job["id"]]
        assert set(listed[0]) == set(job)
        assert _copy_flags(settings) == [(1, 0)]
        assert _grouped_flags(settings) == [0]
        name = final["final_path"].rsplit("/", 1)[-1]
        if destination == "plex_music":
            # Plex Music job folder; the extra App Library copy stays flat.
            folder = _job_folder(job["id"])
            assert final["final_path"] == f"{folder}/{name}"
            assert sorted(os.listdir(extra[plex_key])) == [folder]
            assert os.listdir(extra[plex_key] / folder) == [name]
        else:
            # Plex Videos stays flat (§11).
            assert final["final_path"] == name
            assert sorted(os.listdir(extra[plex_key])) == [name]
        copies = list((settings.library_dir / kind_dir).iterdir())
        assert [path.name for path in copies] == [name]
        assert copies[0].read_text() == "fake media"
        [item] = library["items"]
        assert [copy["storage_type"] for copy in item["media_files"]] == [
            destination, "app_library",
        ]
        assert _COPY_WARNING not in _activity_messages(settings, job["id"])


class TestGroupAlbumFolderSingleRequest:
    """M7-PlexLayout-S3: ``group_album_folder`` is refused for single jobs (§11)."""

    @pytest.mark.parametrize(
        ("variant_id", "destination"),
        [(AUDIO_VARIANT, "plex_music"), (AUDIO_VARIANT, "app_library"),
         (MUXED_VARIANT, "plex_video"), (MUXED_VARIANT, None)],
    )
    def test_true_on_single_job_is_rejected(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        variant_id: str, destination: str | None,
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            body: dict[str, Any] = {
                "analysis_id": analysis["analysis_id"], "variant_id": variant_id,
                "group_album_folder": True,
            }
            if destination is not None:
                body["destination"] = destination
            response = client.post("/api/v1/jobs", json=body)

        assert response.status_code == 422
        assert response.json()["error"] == _INVALID_REQUEST
        assert _row_count(settings, "download_jobs") == 0
        assert _row_count(settings, "activity_events") == 0

    @pytest.mark.parametrize("value", ["true", 1, None])
    def test_non_bool_values_are_rejected(
        self, app_factory: Any, settings: Settings, tmp_path: Path, value: Any,
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": AUDIO_VARIANT,
                "destination": "plex_music", "group_album_folder": value,
            })

        assert response.status_code == 422
        assert response.json()["error"] == _INVALID_REQUEST
        assert _row_count(settings, "download_jobs") == 0

    def test_false_keeps_single_plex_music_job_ungrouped(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
    ) -> None:
        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            response = client.post("/api/v1/jobs", json={
                "analysis_id": analysis["analysis_id"], "variant_id": AUDIO_VARIANT,
                "destination": "plex_music", "group_album_folder": False,
            })

        assert response.status_code == 200, response.json()
        assert not any("group" in key for key in response.json())
        assert _grouped_flags(settings) == [0]

    @pytest.mark.parametrize(
        ("variant_id", "destination"),
        [(AUDIO_VARIANT, "plex_music"), (MUXED_VARIANT, "plex_video"),
         (MUXED_VARIANT, "app_library")],
    )
    def test_service_rejects_true_for_single_direct_callers(
        self, app_factory: Any, settings: Settings, tmp_path: Path,
        variant_id: str, destination: str,
    ) -> None:
        from app.domain.actors import Actor
        from app.domain.jobs import JobError, JobErrorCode

        with app_factory(
            yt_dlp=fake_ytdlp_ok(app_factory.binaries), extra=_plex_overrides(tmp_path),
        ) as client:
            analysis = create_analysis(client)
            service = client.app.state.job_service  # type: ignore[attr-defined]

            async def create() -> None:
                await service.create_job(
                    Actor(id="local"), analysis_id=analysis["analysis_id"],
                    variant_id=variant_id, destination=destination,
                    group_album_folder=True,
                )

            assert client.portal is not None
            with pytest.raises(JobError) as caught:
                client.portal.call(create)

        assert caught.value.code == JobErrorCode.INVALID_DESTINATION
        assert caught.value.http_status == 422
        assert _row_count(settings, "download_jobs") == 0


class TestJobErrorRetryabilityTaxonomy:
    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            ("interrupted_by_restart", True),
            ("network_error", True),
            ("timeout", True),
            ("cancelled", False),
            ("authentication_required", False),
            ("no_such_code", False),
            # A Plex root unavailable at run time can be fixed and retried.
            ("destination_unavailable", True),
            ("invalid_destination", False),
        ],
    )
    def test_job_error_code_retryable(self, code: str, expected: bool) -> None:
        assert job_error_code_retryable(code) is expected

    @pytest.mark.parametrize(
        ("status", "code", "expected"),
        [
            ("cancelled", "cancelled", True),
            ("cancelled", None, True),
            ("cancelled", "unsupported_url", True),
            ("failed", "network_error", True),
            ("failed", "cancelled", False),
            ("failed", "unsupported_url", False),
            ("failed", None, False),
            ("completed", "network_error", False),
            ("queued", "network_error", False),
            ("downloading", "cancelled", False),
        ],
    )
    def test_single_job_retryable_is_status_aware(
        self, status: str, code: str | None, expected: bool
    ) -> None:
        # Cancelled single Retry (Q2) is status-based; the code list is unchanged.
        assert single_job_retryable(status, code) is expected
        assert job_error_code_retryable("cancelled") is False


class TestSse:
    def test_subscriber_is_ready_at_response_start_and_cleans_up(
        self, app_factory: Any
    ) -> None:
        """Publishing synchronously from response.start cannot miss the subscriber."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        async def scenario() -> bytes:
            bus = application.state.event_bus
            body_chunks: list[bytes] = []
            disconnect = asyncio.Event()

            async def receive() -> dict[str, str]:
                await disconnect.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.start":
                    assert len(bus._subscribers) == 1
                    bus.publish(
                        {
                            "event": "activity.created",
                            "id": 1,
                            "data": {
                                "id": 1,
                                "job_id": "job-1",
                                "created_at": "2026-09-28T12:00:00",
                            },
                        }
                    )
                elif message["type"] == "http.response.body" and message.get("body"):
                    body_chunks.append(message["body"])
                    if b"id: 1\n" in message["body"]:
                        disconnect.set()

            await asyncio.wait_for(
                application(_sse_scope(last_event_id=None), receive, send), timeout=5.0
            )
            assert bus._subscribers == set()
            return b"".join(body_chunks)

        body = asyncio.run(scenario())

        assert _delivered_activity_ids(body) == [1]
        payload = _sse_data_payloads(body)[0]
        assert datetime.fromisoformat(payload["created_at"]).utcoffset() == timedelta(0)

    def test_disconnect_at_response_start_unsubscribes(self, app_factory: Any) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        async def scenario() -> None:
            disconnect = asyncio.Event()

            async def receive() -> dict[str, str]:
                await disconnect.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.start":
                    assert application.state.event_bus._subscribers
                    disconnect.set()

            await asyncio.wait_for(
                application(_sse_scope(last_event_id=None), receive, send), timeout=5.0
            )

        asyncio.run(scenario())
        assert application.state.event_bus._subscribers == set()

    def test_first_connect_without_last_event_id_replays_nothing(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """First connect (no Last-Event-ID) is live-only (R5 formalization).

        Even with a persisted backlog in the database, a fresh connection
        must not receive any replay: only events published live after the
        connection subscribed are delivered. Initial history comes from
        REST instead (GET /api/v1/jobs/{job_id}/activity).
        """
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        hwm = asyncio.run(_seed_activity_events(settings, 5))
        assert hwm == 5

        async def scenario() -> bytes:
            bus = application.state.event_bus
            body_chunks: list[bytes] = []
            disconnect = asyncio.Event()

            async def receive() -> dict[str, str]:
                await disconnect.wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.body" and message.get("body"):
                    body_chunks.append(message["body"])

            app_task = asyncio.create_task(
                application(_sse_scope(last_event_id=None), receive, send)
            )
            deadline = time.monotonic() + 5.0
            while not bus._subscribers:
                assert time.monotonic() < deadline, "endpoint did not subscribe in time"
                await asyncio.sleep(0.01)
            # Backlog exists (ids 1..5); publish one live event on top.
            bus.publish(
                {
                    "event": "activity.created",
                    "id": hwm + 1,
                    "data": {"id": hwm + 1, "message": "live-only marker"},
                }
            )

            async def wait_live() -> None:
                while b"live-only marker" not in b"".join(body_chunks):
                    if app_task.done():
                        raise AssertionError(
                            "stream ended before the live event arrived"
                        )
                    await asyncio.sleep(0.02)

            try:
                await asyncio.wait_for(wait_live(), timeout=10.0)
            finally:
                disconnect.set()
            await asyncio.wait_for(asyncio.shield(app_task), timeout=5.0)
            return b"".join(body_chunks)

        body = asyncio.run(scenario())

        # Only the live event was delivered; the persisted backlog was
        # never replayed to this first connection.
        assert b"live-only marker" in body
        assert b"seeded activity" not in body
        assert _delivered_activity_ids(body) == [hwm + 1]

    def test_replays_activity_events_with_last_event_id(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            variant_id = next(
                fmt["variant_id"]
                for fmt in analysis["formats"]
                if fmt["kind"] == "muxed"
            )
            job = create_job(client, analysis, variant_id=variant_id).json()
            wait_for_job(client, job["id"], statuses={"completed"})
            application = client.app

        body, start_message = asyncio.run(
            _collect_sse_replay(application, timeout_seconds=10.0)
        )

        assert start_message["status"] == 200
        content_type = dict(start_message["headers"])[b"content-type"]
        assert content_type.startswith(b"text/event-stream")
        assert b"event: activity.created" in body
        assert b"id: " in body
        assert b"Download started" in body
        for payload in _sse_data_payloads(body):
            if payload.get("created_at") is not None:
                parsed = datetime.fromisoformat(payload["created_at"])
                assert parsed.utcoffset() == timedelta(0)

    def test_activity_overflow_ends_stream_cleanly_and_unsubscribes(
        self, app_factory: Any, settings: Settings
    ) -> None:
        from app.services.event_bus import _MAX_QUEUE_EVENTS

        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        async def scenario() -> list[int]:
            bus = application.state.event_bus
            scope = _sse_scope(last_event_id=None)
            body_chunks: list[bytes] = []

            async def receive() -> dict[str, str]:
                # Never inject a client disconnect: the stream must end on
                # its own once the bus disconnects the subscriber.
                await asyncio.Event().wait()
                return {"type": "http.disconnect"}

            async def send(message: dict[str, Any]) -> None:
                if message["type"] == "http.response.body" and message.get("body"):
                    body_chunks.append(message["body"])

            app_task = asyncio.create_task(application(scope, receive, send))
            deadline = time.monotonic() + 5.0
            while not bus._subscribers:
                assert time.monotonic() < deadline, "endpoint did not subscribe in time"
                await asyncio.sleep(0.01)
            for seq in range(1, _MAX_QUEUE_EVENTS + 20):
                bus.publish({"event": "activity.created", "id": seq, "data": {"seq": seq}})
            # The stream must finish without any client disconnect.
            await asyncio.wait_for(app_task, timeout=10.0)

            body = b"".join(body_chunks)
            return [
                int(line.removeprefix(b"id: "))
                for part in body.split(b"\n\n")
                for line in part.splitlines()
                if line.startswith(b"id: ")
            ]

        delivered_ids = asyncio.run(scenario())

        # Buffered activities are delivered gapless and in order; the
        # disconnect sentinel then ends the stream and the generator's
        # finally block unsubscribes, leaving no subscriber on the bus.
        assert delivered_ids == list(range(1, _MAX_QUEUE_EVENTS + 1))
        assert application.state.event_bus._subscribers == set()

    def test_replays_backlog_beyond_one_page_gapless(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """A reconnect replays the full backlog even past one page (200)."""
        total = 250
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            # Lifespan only: applies migrations so the state database exists.
            application = client.app

        hwm = asyncio.run(_seed_activity_events(settings, total))
        assert hwm == total

        body, start_message = asyncio.run(
            _collect_sse_replay(
                application,
                timeout_seconds=10.0,
                until=lambda body: f"id: {hwm}\n".encode() in body,
            )
        )

        assert start_message["status"] == 200
        # Ascending, gapless, duplicate-free delivery of the whole backlog.
        assert _delivered_activity_ids(body) == list(range(1, hwm + 1))

    def test_replayed_ids_from_bus_are_deduped_and_post_hwm_arrives_once(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Bus activity covered by the replay is dropped; id > HWM arrives once."""
        total = 5
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        hwm = asyncio.run(_seed_activity_events(settings, total))
        assert hwm == total

        async def scenario() -> bytes:
            bus = application.state.event_bus
            published = {"done": False}

            def publish_once(body: bytes) -> None:
                # Fires while the replay is still streaming (its first
                # event was just sent), i.e. before the live loop runs.
                if published["done"] or b"id: 1\n" not in body:
                    return
                published["done"] = True
                # Replay-covered id: must NOT be delivered a second time.
                bus.publish(
                    {"event": "activity.created", "id": 2, "data": {"again": True}}
                )
                # Committed after the HWM was read: exactly one live delivery.
                bus.publish(
                    {
                        "event": "activity.created",
                        "id": hwm + 1,
                        "data": {"live": True},
                    }
                )
                # Transient events are never deduped.
                bus.publish(
                    {"event": "job.updated", "id": None, "data": {"status": "queued"}}
                )

            return await _drive_sse_until(
                application,
                scope=_sse_scope(last_event_id=b"0"),
                on_body=publish_once,
                done=lambda body: b"event: job.updated" in body
                and f"id: {hwm + 1}\n".encode() in body,
            )

        body = asyncio.run(scenario())

        ids = _delivered_activity_ids(body)
        # Replay covered the whole backlog exactly once, in order.
        assert ids[:total] == list(range(1, total + 1))
        assert ids.count(2) == 1, "replay-covered id must not be re-delivered live"
        assert ids.count(hwm + 1) == 1, "post-HWM live id must arrive exactly once"
        assert ids == list(range(1, total + 1)) + [hwm + 1]
        # The transient event was delivered despite Last-Event-ID being set.
        assert b"event: job.updated" in body

    def test_live_ids_published_during_backlog_replay_arrive_after_it(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Activity published mid-replay (id > HWM) is fully delivered after it."""
        total = 250  # above the replay page size
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        hwm = asyncio.run(_seed_activity_events(settings, total))
        assert hwm == total

        async def scenario() -> bytes:
            bus = application.state.event_bus
            published = {"done": False}

            def publish_once(body: bytes) -> None:
                # Fires after the very first replay event of a 250-event
                # paged backlog, so the replay is guaranteed unfinished.
                if published["done"] or b"id: 1\n" not in body:
                    return
                published["done"] = True
                for extra in range(hwm + 1, hwm + 4):
                    bus.publish(
                        {"event": "activity.created", "id": extra, "data": {"id": extra}}
                    )

            return await _drive_sse_until(
                application,
                scope=_sse_scope(last_event_id=b"0"),
                on_body=publish_once,
                done=lambda body: f"id: {hwm + 3}\n".encode() in body,
            )

        body = asyncio.run(scenario())

        # Full backlog replayed gapless, then every post-HWM live id
        # exactly once: nothing skipped, nothing duplicated.
        ids = _delivered_activity_ids(body)
        assert ids == list(range(1, hwm + 4))

    def test_replay_is_bounded_by_high_water_mark_with_rows_above_it(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Rows persisted above the HWM never appear in the paged replay."""
        total = 250  # above the replay page size (200)
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ):
            # Lifespan only: applies migrations so the state database exists.
            pass

        hwm = asyncio.run(_seed_activity_events(settings, total))
        assert hwm == total
        # Committed after the mark was read: present in the database
        # while the replay below runs, but bound to the live lane only.
        above_mark = asyncio.run(_seed_activity_events(settings, 3))
        assert above_mark == total + 3

        async def scenario() -> list[int]:
            engine = create_async_engine(
                f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
            )
            factory = async_sessionmaker(engine)
            try:
                async with factory() as session:
                    body = "".join(
                        [chunk async for chunk in _replay_backlog(session, 0, hwm)]
                    )
            finally:
                await engine.dispose()
            return _delivered_activity_ids(body.encode())

        ids = asyncio.run(scenario())

        # Exactly 1..250: ascending, gapless, duplicate-free; the rows
        # 251..253 exist in the DB yet are never emitted by the replay.
        assert ids == list(range(1, hwm + 1))

    def test_activity_id_live_after_deleting_highest_ids_arrives_once(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """A connection whose replay mark predates the delete still gets the new id.

        Without monotonic ids the new row would reuse a deleted id <= mark
        and be silently dropped by the live-lane dedupe.
        """
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        hwm = asyncio.run(_seed_activity_events(settings, 5))
        assert hwm == 5

        async def scenario() -> tuple[bytes, int]:
            bus = application.state.event_bus
            replayed = asyncio.Event()
            committed: dict[str, int] = {}

            def on_body(body: bytes) -> None:
                if f"id: {hwm}\n".encode() in body:
                    replayed.set()

            async def clear_then_commit_new() -> None:
                await asyncio.wait_for(replayed.wait(), timeout=10.0)
                payload = await _delete_activity_and_commit_new(
                    settings, delete_from_id=4, message="after clear live"
                )
                committed["id"] = payload["id"]
                # Published only after commit, like every runner/service writer.
                bus.publish(
                    {"event": "activity.created", "id": payload["id"], "data": payload}
                )

            writer = asyncio.create_task(clear_then_commit_new())
            try:
                body = await _drive_sse_until(
                    application,
                    scope=_sse_scope(last_event_id=b"0"),
                    on_body=on_body,
                    done=lambda body: b"after clear live" in body,
                )
            finally:
                if not writer.done():
                    writer.cancel()
            await writer
            return body, committed["id"]

        body, new_id = asyncio.run(scenario())

        assert new_id > hwm
        ids = _delivered_activity_ids(body)
        assert ids == list(range(1, hwm + 1)) + [new_id]
        with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
            remaining = [
                row[0]
                for row in connection.execute("SELECT id FROM activity_events ORDER BY id")
            ]
        assert remaining == [1, 2, 3, new_id]

    def test_activity_id_reconnect_cursor_above_new_max_replays_new_event(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """Last-Event-ID equal to a deleted highest id never hides the new row."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            application = client.app

        hwm = asyncio.run(_seed_activity_events(settings, 5))
        assert hwm == 5
        payload = asyncio.run(
            _delete_activity_and_commit_new(
                settings, delete_from_id=4, message="after clear replay"
            )
        )
        new_id = payload["id"]
        assert new_id > hwm

        body = asyncio.run(
            _drive_sse_until(
                application,
                scope=_sse_scope(last_event_id=str(hwm).encode()),
                done=lambda body: b"after clear replay" in body,
            )
        )

        assert _delivered_activity_ids(body) == [new_id]

    def test_list_events_after_optionally_bounds_by_max_id(
        self, app_factory: Any, settings: Settings
    ) -> None:
        """max_id narrows the query to id <= max_id; omitting it keeps old behaviour."""
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ):
            # Lifespan only: applies migrations so the state database exists.
            pass

        hwm = asyncio.run(_seed_activity_events(settings, 5))
        assert hwm == 5

        async def scenario() -> None:
            engine = create_async_engine(
                f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
            )
            factory = async_sessionmaker(engine)
            try:
                async with factory() as session:
                    # Without max_id: previous behaviour is unchanged.
                    unbounded = await activity_repo.list_events_after(session, 0)
                    assert [record.id for record in unbounded] == [1, 2, 3, 4, 5]
                    # With max_id: only last_id < id <= max_id comes back.
                    bounded = await activity_repo.list_events_after(
                        session, 0, max_id=3
                    )
                    assert [record.id for record in bounded] == [1, 2, 3]
                    windowed = await activity_repo.list_events_after(
                        session, 2, max_id=4
                    )
                    assert [record.id for record in windowed] == [3, 4]
                    exhausted = await activity_repo.list_events_after(
                        session, 3, max_id=3
                    )
                    assert exhausted == []
            finally:
                await engine.dispose()

        asyncio.run(scenario())

    def test_activity_events_are_persisted(
        self, app_factory: Any, settings: Settings
    ) -> None:
        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ) as client:
            analysis = create_analysis(client)
            job = create_job(client, analysis).json()
            wait_for_job(client, job["id"], statuses={"completed"})

        with sqlite3.connect(settings.state_dir / "downloader.db") as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM activity_events WHERE job_id = ?",
                (job["id"],),
            ).fetchone()[0]
        assert count >= 3


def _sse_scope(last_event_id: bytes | None = b"0") -> dict[str, Any]:
    headers: list[tuple[bytes, bytes]] = []
    if last_event_id is not None:
        headers.append((b"last-event-id", last_event_id))
    headers.append((b"host", b"testserver"))
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/events",
        "raw_path": b"/api/v1/events",
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("testclient", 123),
        "server": ("testserver", 80),
    }


async def _collect_sse_replay(
    application: Any,
    *,
    timeout_seconds: float,
    until: Callable[[bytes], bool] | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Drive the SSE endpoint directly and inject a client disconnect.

    TestClient buffers whole responses, which can never complete for an
    infinite SSE stream; a raw ASGI call lets us read the replayed events and
    verify the generator honors client disconnects. ``until`` decides when
    enough body has been collected (defaults to the original replay check).
    """
    loop_t0 = time.monotonic()

    def stamp(message: str) -> None:
        print(f"[{time.monotonic() - loop_t0:5.2f}s] {message}", flush=True)

    def default_until(body: bytes) -> bool:
        return (
            b"event: activity.created" in body
            and b"id: " in body
            and b"Download started" in body
        )

    body_ready = until or default_until
    scope = _sse_scope()
    start_message: dict[str, Any] = {}
    body_chunks: list[bytes] = []
    disconnect = asyncio.Event()

    async def receive() -> dict[str, str]:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            start_message.update(message)
            stamp(f"response.start status={message['status']}")
            return
        if message["type"] == "http.response.body":
            chunk = message.get("body", b"")
            if chunk:
                body_chunks.append(chunk)
            if not message.get("more_body", False):
                stamp("response complete")
                disconnect.set()

    app_task = asyncio.create_task(application(scope, receive, send))

    async def wait_for_enough_events() -> None:
        while True:
            body = b"".join(body_chunks)
            if body_ready(body):
                return
            if app_task.done():
                raise AssertionError(f"stream ended early; body so far: {body!r}")
            await asyncio.sleep(0.05)

    try:
        await asyncio.wait_for(wait_for_enough_events(), timeout=timeout_seconds)
        stamp("collected expected replay events")
    finally:
        disconnect.set()

    try:
        await asyncio.wait_for(asyncio.shield(app_task), timeout=5.0)
        stamp("endpoint honored client disconnect")
    except TimeoutError:
        app_task.cancel()
        raise AssertionError("SSE generator ignored the injected disconnect") from None

    return b"".join(body_chunks), start_message


async def _seed_activity_events(settings: Settings, total: int) -> int:
    """Insert ``total`` activity rows directly; return the new high-water mark."""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
    )
    factory = async_sessionmaker(engine)
    try:
        async with factory() as session:
            for seq in range(total):
                await activity_repo.add_activity_event(
                    session,
                    job_id=None,
                    level="info",
                    event_type="job",
                    message=f"seeded activity {seq}",
                )
            await session.commit()
            hwm = await activity_repo.max_event_id(session)
        return hwm
    finally:
        await engine.dispose()


async def _delete_activity_and_commit_new(
    settings: Settings, *, delete_from_id: int, message: str
) -> dict[str, Any]:
    """Commit a delete of ids >= ``delete_from_id``, then one new repository row.

    Returns the runner-shaped ``activity.created`` payload of the new row.
    """
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            await session.execute(
                delete(ActivityEvent).where(ActivityEvent.id >= delete_from_id)
            )
            await session.commit()
        async with factory() as session:
            record = await activity_repo.add_activity_event(
                session, job_id=None, level="info", event_type="job", message=message
            )
            await session.commit()
        return {
            "id": record.id,
            "job_id": record.job_id,
            "level": record.level,
            "event_type": record.event_type,
            "message": record.message,
            "created_at": record.created_at.isoformat(),
        }
    finally:
        await engine.dispose()


def _delivered_activity_ids(body: bytes) -> list[int]:
    return [
        int(line.removeprefix(b"id: "))
        for part in body.split(b"\n\n")
        for line in part.splitlines()
        if line.startswith(b"id: ")
    ]


def _sse_data_payloads(body: bytes) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for part in body.split(b"\n\n"):
        data = b"\n".join(
            line.removeprefix(b"data: ")
            for line in part.splitlines()
            if line.startswith(b"data: ")
        )
        if data:
            payloads.append(json.loads(data))
    return payloads


async def _drive_sse_until(
    application: Any,
    *,
    scope: dict[str, Any],
    done: Callable[[bytes], bool],
    on_body: Callable[[bytes], None] | None = None,
    timeout_seconds: float = 10.0,
) -> bytes:
    """Raw-ASGI SSE driver with a body predicate and an optional hook.

    ``on_body`` runs on every received body chunk (used to publish to the
    bus while the replay is still streaming); ``done`` ends collection by
    injecting a client disconnect once satisfied.
    """
    body_chunks: list[bytes] = []
    disconnect = asyncio.Event()

    async def receive() -> dict[str, str]:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            body_chunks.append(message["body"])
            if on_body is not None:
                on_body(b"".join(body_chunks))

    app_task = asyncio.create_task(application(scope, receive, send))

    async def wait_done() -> None:
        while True:
            body = b"".join(body_chunks)
            if done(body):
                return
            if app_task.done():
                raise AssertionError(f"stream ended early; body so far: {body!r}")
            await asyncio.sleep(0.02)

    try:
        await asyncio.wait_for(wait_done(), timeout=timeout_seconds)
    finally:
        disconnect.set()

    await asyncio.wait_for(asyncio.shield(app_task), timeout=5.0)
    return b"".join(body_chunks)


class TestEventBus:
    def test_publish_reaches_subscribers(self) -> None:
        from app.services.event_bus import EventBus

        async def scenario() -> None:
            bus = EventBus()
            subscriber = bus.subscribe()
            bus.publish({"event": "job.updated", "data": {"status": "queued"}})
            received = await subscriber.get(timeout=1.0)
            assert received is not None
            bus.unsubscribe(subscriber)
            bus.publish({"event": "ignored", "data": {}})
            assert received["event"] == "job.updated"
            assert subscriber.empty()

        asyncio.run(scenario())

    def test_transient_overflow_drops_oldest(self) -> None:
        from app.services.event_bus import _MAX_QUEUE_EVENTS, EventBus

        async def scenario() -> None:
            bus = EventBus()
            subscriber = bus.subscribe()
            total = _MAX_QUEUE_EVENTS + 2
            for seq in range(1, total + 1):
                bus.publish({"event": "job.updated", "id": None, "data": {"seq": seq}})

            assert subscriber.qsize() == _MAX_QUEUE_EVENTS
            head = await subscriber.get(timeout=1.0)
            assert head is not None
            assert head["data"]["seq"] == 3

            last = head
            while not subscriber.empty():
                last = subscriber.get_nowait()
            assert last["data"]["seq"] == total

        asyncio.run(scenario())

    def test_activity_overflow_disconnects_without_gaps(self) -> None:
        from app.services.event_bus import _MAX_QUEUE_EVENTS, EventBus

        async def scenario() -> None:
            bus = EventBus()
            subscriber = bus.subscribe()
            total = _MAX_QUEUE_EVENTS + 50
            for seq in range(1, total + 1):
                bus.publish({"event": "activity.created", "id": seq, "data": {"seq": seq}})

            assert subscriber.qsize() == _MAX_QUEUE_EVENTS

            delivered: list[int] = []
            while True:
                event = await subscriber.get(timeout=1.0)
                if event is None:
                    break
                assert event["event"] == "activity.created"
                delivered.append(event["id"])

            # Buffered activities arrive gapless and in order, then the
            # disconnect sentinel ends the stream. Ids past the buffer are
            # never delivered (no drop-while-delivery-continues).
            assert delivered == list(range(1, _MAX_QUEUE_EVENTS + 1))

            # Publishing to a disconnected subscriber is a no-op.
            bus.publish({"event": "activity.created", "id": total + 1, "data": {}})
            bus.publish({"event": "job.updated", "id": None, "data": {}})
            assert await subscriber.get(timeout=1.0) is None
            assert subscriber.empty()

        asyncio.run(scenario())

    def test_slow_transient_overflow_does_not_affect_fast_subscriber(self) -> None:
        from app.services.event_bus import _MAX_QUEUE_EVENTS, EventBus

        async def scenario() -> None:
            bus = EventBus()
            fast = bus.subscribe()
            slow = bus.subscribe()

            for seq in range(1, _MAX_QUEUE_EVENTS + 11):
                bus.publish({"event": "job.updated", "id": None, "data": {"seq": seq}})
                received = fast.get_nowait()
                assert received["data"]["seq"] == seq

            assert fast.empty()
            assert slow.qsize() == _MAX_QUEUE_EVENTS
            assert slow.get_nowait()["data"]["seq"] == 11

            last = slow.get_nowait()
            while not slow.empty():
                last = slow.get_nowait()
            assert last["data"]["seq"] == _MAX_QUEUE_EVENTS + 10

        asyncio.run(scenario())

    def test_slow_activity_overflow_does_not_affect_fast_subscriber(self) -> None:
        from app.services.event_bus import _MAX_QUEUE_EVENTS, EventBus

        async def scenario() -> None:
            bus = EventBus()
            fast = bus.subscribe()
            slow = bus.subscribe()

            total = _MAX_QUEUE_EVENTS + 10
            for seq in range(1, total + 1):
                bus.publish({"event": "activity.created", "id": seq, "data": {"seq": seq}})
                received = fast.get_nowait()
                assert received["id"] == seq

            assert fast.empty()

            delivered: list[int] = []
            while True:
                event = await slow.get(timeout=1.0)
                if event is None:
                    break
                delivered.append(event["id"])
            assert delivered == list(range(1, _MAX_QUEUE_EVENTS + 1))

        asyncio.run(scenario())

    def test_reconnect_replay_recovers_activity_events_skipped_by_overflow(
        self, app_factory: Any, settings: Settings
    ) -> None:
        from app.services.event_bus import _MAX_QUEUE_EVENTS, EventBus

        binaries = app_factory.binaries
        with app_factory(
            yt_dlp=fake_ytdlp_ok(binaries), ffmpeg=str(binaries / "ffmpeg-missing")
        ):
            # Lifespan only: applies migrations so the state database exists.
            pass

        async def scenario() -> None:
            engine = create_async_engine(
                f"sqlite+aiosqlite:///{settings.state_dir / 'downloader.db'}"
            )
            factory = async_sessionmaker(engine)
            try:
                total = _MAX_QUEUE_EVENTS + 50
                async with factory() as session:
                    for seq in range(1, total + 1):
                        await activity_repo.add_activity_event(
                            session,
                            job_id=None,
                            level="info",
                            event_type="job",
                            message=f"activity {seq}",
                        )
                    await session.commit()

                bus = EventBus()
                subscriber = bus.subscribe()
                async with factory() as session:
                    persisted = await activity_repo.list_events_after(
                        session, 0, limit=total
                    )
                for record in persisted:
                    bus.publish(
                        {
                            "event": "activity.created",
                            "id": record.id,
                            "data": {"id": record.id},
                        }
                    )

                delivered: list[int] = []
                while True:
                    event = await subscriber.get(timeout=1.0)
                    if event is None:
                        break
                    delivered.append(event["id"])
                last_delivered = delivered[-1]
                assert delivered == list(range(1, last_delivered + 1))

                # The reconnect path (Last-Event-ID -> list_events_after)
                # must return exactly the activities this connection
                # skipped, so nothing is permanently lost.
                async with factory() as session:
                    replayed = await activity_repo.list_events_after(session, last_delivered)
                assert [record.id for record in replayed] == list(
                    range(last_delivered + 1, total + 1)
                )
            finally:
                await engine.dispose()

        asyncio.run(scenario())


class TestModels:
    def test_jobs_tables_registered_on_metadata(self) -> None:
        from app import models  # noqa: F401
        from app.database import Base

        assert "download_jobs" in Base.metadata.tables
        assert "activity_events" in Base.metadata.tables
        job_table = Base.metadata.tables["download_jobs"]
        index_names = {index.name for index in job_table.indexes}
        assert "ix_download_jobs_status_created" in index_names
        assert "ix_download_jobs_owner_created" in index_names

    def test_activity_event_importable(self) -> None:
        assert ActivityEvent.__tablename__ == "activity_events"
