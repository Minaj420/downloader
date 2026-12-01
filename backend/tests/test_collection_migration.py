"""Real migrations against isolated temporary SQLite databases only."""

from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import (
    CheckConstraint,
    Connection,
    DefaultClause,
    Engine,
    UniqueConstraint,
    create_engine,
    event,
    exc,
    inspect,
    text,
    update,
)
from sqlalchemy.orm import Session

from app import models  # noqa: F401
from app.database import MIGRATIONS_DIR, Base
from app.models.jobs import DownloadJob


def upgrade(database: Path, revision: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(config, revision)


def _head() -> str | None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    return ScriptDirectory.from_config(config).get_current_head()


def test_upgrade_0004_preserves_every_legacy_single_field(tmp_path: Path) -> None:
    database = tmp_path / "legacy.sqlite"
    upgrade(database, "0004")
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        for status in ("queued", "failed", "completed", "cancelled"):
            connection.execute(text("""
                INSERT INTO download_jobs (
                    id, owner_id, analysis_id, source_url, title, variant_id,
                    destination, conflict_policy, keep_app_copy, status,
                    progress_percent, downloaded_bytes, total_bytes,
                    speed_bytes_per_second, eta_seconds, staging_path, final_path,
                    error_code, error_message, error_detail, created_at,
                    updated_at, started_at, completed_at
                ) VALUES (
                    :status, 'owner', 'analysis', 'https://example.com/video',
                    'Legacy title', 'audio-original', 'app_library', 'keep_both',
                    1, :status, 87.5, 42, 100, 4, 9, 'staging', 'final',
                    'network_error', 'message', 'detail', '2026-01-01 00:00:00',
                    '2026-01-02 00:00:00', '2026-01-01 01:00:00',
                    '2026-01-02 01:00:00'
                )
            """), {"status": status})
        before = [dict(row) for row in connection.execute(
            text("SELECT * FROM download_jobs ORDER BY id")
        ).mappings()]
    # Head: the ORM reads every current column, including later additive ones.
    upgrade(database, "head")
    with Session(engine) as session:
        for old in before:
            job = session.get(DownloadJob, old["id"])
            assert job is not None
            assert job.status == old["status"] and job.variant_id == old["variant_id"]
            assert job.final_path == old["final_path"] and job.job_type == "single"
            assert job.output_profile is None
            assert job.library_copy_requested is False
            assert job.plex_music_grouped is False
    with engine.connect() as connection:
        after = [dict(row) for row in connection.execute(
            text("SELECT * FROM download_jobs ORDER BY id")
        ).mappings()]
        for old, new in zip(before, after, strict=True):
            assert {key: new[key] for key in old} == old
            assert new["job_type"] == "single"
            assert (new["total_items"], new["completed_items"], new["failed_items"]) == (1, 0, 0)
            assert new["collection_mode"] is None
            assert new["collection_profile_json"] is None
        assert connection.scalar(text("SELECT count(*) FROM job_items")) == 0
        assert connection.scalar(text("SELECT count(*) FROM library_items")) == 0
        assert connection.scalar(text("SELECT count(*) FROM media_files")) == 0
        assert all(row["collection_cancel_requested_at"] is None for row in after)
        assert all(row["output_profile"] is None for row in after)
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == _head()
    engine.dispose()


def test_0006_preserves_0005_collections_children_catalog_and_downgrades(tmp_path: Path) -> None:
    database = tmp_path / "collection-legacy.sqlite"
    upgrade(database, "0005")
    engine = create_engine(f"sqlite:///{database}")
    tables = ("download_jobs", "job_items", "library_items", "media_files", "activity_events")
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO download_jobs (id, owner_id, analysis_id, source_url, title,
                variant_id, destination, conflict_policy, keep_app_copy, status,
                progress_percent, created_at, updated_at, job_type, total_items,
                completed_items, failed_items)
            VALUES ('parent', 'owner', 'analysis', 'url', 'title', '', 'app_library',
                'keep_both', 1, 'analyzing', 50, '2026-01-01', '2026-01-01', 'collection', 2, 1, 1),
                ('single', 'owner', 'analysis', 'url', 'single', 'native', 'app_library',
                'keep_both', 1, 'completed', 100, '2026-01-01', '2026-01-01', 'single', 1, 0, 0)
        """))
        connection.execute(text("""
            INSERT INTO job_items (id, job_id, item_id, source_order, source_url, status,
                final_path, error_code, created_at, updated_at)
            VALUES ('done', 'parent', 'item1', 1, 'url', 'completed', 'kept.opus', NULL,
                    '2026-01-01', '2026-01-01'),
                ('failed', 'parent', 'item2', 2, 'url', 'failed', NULL, 'network_error',
                    '2026-01-01', '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO library_items
                (id, job_id, owner_id, source_url, title, media_type, created_at)
            VALUES ('done', 'parent', 'owner', 'url', 'kept', 'audio', '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO media_files (library_item_id, storage_type, path, size_bytes, created_at)
            VALUES ('done', 'app_library', 'kept.opus', 10, '2026-01-01')
        """))
        before = {table: [dict(row) for row in connection.execute(
            text(f"SELECT * FROM {table}")
        ).mappings()] for table in tables}
    upgrade(database, "0006")
    with engine.connect() as connection:
        after = {table: [dict(row) for row in connection.execute(
            text(f"SELECT * FROM {table}")
        ).mappings()] for table in tables}
        for row in after["download_jobs"]:
            assert row.pop("collection_cancel_requested_at") is None
        assert after == before
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.downgrade(config, "0005")
    with engine.connect() as connection:
        assert {table: [dict(row) for row in connection.execute(
            text(f"SELECT * FROM {table}")
        ).mappings()] for table in tables} == before
    engine.dispose()


def test_0007_adds_nullable_output_profile_preserving_0006_rows_and_downgrades(
    tmp_path: Path,
) -> None:
    database = tmp_path / "output-profile-legacy.sqlite"
    upgrade(database, "0006")
    engine = create_engine(f"sqlite:///{database}")
    tables = ("download_jobs", "job_items", "library_items", "media_files", "activity_events")
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO download_jobs (id, owner_id, analysis_id, source_url, title,
                variant_id, destination, conflict_policy, keep_app_copy, status,
                progress_percent, downloaded_bytes, total_bytes, speed_bytes_per_second,
                eta_seconds, staging_path, final_path, error_code, error_message,
                error_detail, created_at, updated_at, started_at, completed_at,
                job_type, total_items, completed_items, failed_items, collection_mode,
                collection_profile_json, collection_cancel_requested_at)
            VALUES ('parent', 'owner', 'analysis', 'url', 'title', '', 'app_library',
                'skip', 0, 'cancelled', 50, NULL, NULL, NULL, NULL, NULL, NULL,
                'cancelled', 'Cancelled', NULL, '2026-01-01', '2026-01-02', '2026-01-01',
                '2026-01-02', 'collection', 2, 1, 0, 'video', '{"max_height": 720}',
                '2026-01-02'),
                ('single', 'owner', 'analysis', 'url', 'single', 'audio-opus', 'app_library',
                'skip', 0, 'failed', 40, 4, 10, 2, 3, 'staging', NULL, 'network_error',
                'message', 'detail', '2026-01-01', '2026-01-02', '2026-01-01', '2026-01-02',
                'single', 1, 0, 0, NULL, NULL, NULL)
        """))
        connection.execute(text("""
            INSERT INTO job_items (id, job_id, item_id, source_order, source_id, source_url,
                title, playlist_index, status, progress_percent, final_path, error_code,
                created_at, updated_at)
            VALUES ('done', 'parent', 'item1', 1, 'src1', 'url1', 'One', 3, 'completed', 100,
                    'video/01 - One.mp4', NULL, '2026-01-01', '2026-01-01'),
                ('stopped', 'parent', 'item2', 4, NULL, 'url2', NULL, NULL, 'cancelled', 0,
                    NULL, 'cancelled', '2026-01-01', '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO library_items
                (id, job_id, owner_id, source_url, title, media_type, format, created_at)
            VALUES ('done', 'parent', 'owner', 'url1', 'One', 'video', 'mp4', '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO media_files (library_item_id, storage_type, path, size_bytes, created_at)
            VALUES ('done', 'app_library', 'video/01 - One.mp4', 10, '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO activity_events (job_id, level, event_type, message, created_at)
            VALUES ('parent', 'info', 'job', 'Queued', '2026-01-01'),
                ('single', 'error', 'job', 'Failed: x', '2026-01-02')
        """))
        before = {table: [dict(row) for row in connection.execute(
            text(f"SELECT * FROM {table}")
        ).mappings()] for table in tables}
    upgrade(database, "0007")
    with engine.connect() as connection:
        after = {table: [dict(row) for row in connection.execute(
            text(f"SELECT * FROM {table}")
        ).mappings()] for table in tables}
        for row in after["download_jobs"]:
            assert row.pop("output_profile") is None
        assert after == before
        column = next(c for c in inspect(connection).get_columns("download_jobs")
                      if c["name"] == "output_profile")
        assert column["nullable"] and column["default"] is None
        assert str(column["type"]) == "VARCHAR(16)"
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0007"
    with Session(engine) as session:
        # Column-scoped: the full current ORM row includes later revisions' columns.
        rows = session.query(DownloadJob.id, DownloadJob.output_profile)
        assert {job_id: profile for job_id, profile in rows} == {
            "parent": None, "single": None,
        }
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.downgrade(config, "0006")
    with engine.connect() as connection:
        assert {table: [dict(row) for row in connection.execute(
            text(f"SELECT * FROM {table}")
        ).mappings()] for table in tables} == before
        assert "output_profile" not in {
            c["name"] for c in inspect(connection).get_columns("download_jobs")
        }
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0006"
    engine.dispose()


_DOMAIN_TABLES = ("download_jobs", "job_items", "library_items", "media_files", "activity_events")


def _snapshot(connection: Connection) -> dict[str, list[dict[str, Any]]]:
    return {table: [dict(row) for row in connection.execute(
        text(f"SELECT * FROM {table} ORDER BY rowid")
    ).mappings()] for table in _DOMAIN_TABLES}


def _schema(database: Path) -> dict[str, Any]:
    engine = create_engine(f"sqlite:///{database}")
    inspector = inspect(engine)
    schema = {table: {
        "columns": [(c["name"], str(c["type"]), c["nullable"], c["default"])
                    for c in inspector.get_columns(table)],
        "pk": inspector.get_pk_constraint(table)["constrained_columns"],
        "fks": inspector.get_foreign_keys(table),
        "indexes": sorted((i["name"] or "", tuple(i["column_names"]), bool(i["unique"]))
                          for i in inspector.get_indexes(table)),
        "uniques": sorted((u["name"] or "", tuple(u["column_names"]))
                          for u in inspector.get_unique_constraints(table)),
        "checks": sorted((c["name"] or "", c["sqltext"])
                         for c in inspector.get_check_constraints(table)),
    } for table in inspector.get_table_names()}
    engine.dispose()
    return schema


def _alembic_config(database: Path) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    return config


def _seed_0008(database: Path) -> None:
    """Populated 0008 single + collection parent with linked child/Library/Activity rows."""
    upgrade(database, "0008")
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO download_jobs (id, owner_id, analysis_id, source_url, title,
                variant_id, destination, conflict_policy, keep_app_copy, status,
                progress_percent, downloaded_bytes, total_bytes, speed_bytes_per_second,
                eta_seconds, staging_path, final_path, error_code, error_message,
                error_detail, created_at, updated_at, started_at, completed_at,
                job_type, total_items, completed_items, failed_items, collection_mode,
                collection_profile_json, collection_cancel_requested_at, output_profile)
            VALUES ('parent', 'owner', 'analysis', 'url', 'title', '', 'plex_videos',
                'skip', 1, 'failed', 50, NULL, NULL, NULL, NULL, NULL, NULL,
                'partial', 'Partial', NULL, '2026-01-01', '2026-01-02', '2026-01-01',
                '2026-01-02', 'collection', 2, 1, 1, 'video', '{"max_height": 720}',
                NULL, 'mp4'),
                ('single', 'owner', 'analysis', 'url', 'single', 'audio-opus', 'plex_music',
                'keep_both', 1, 'completed', 100, 10, 10, NULL, NULL, NULL, 'One.opus',
                NULL, NULL, NULL, '2026-01-01', '2026-01-02', '2026-01-01', '2026-01-02',
                'single', 1, 0, 0, NULL, NULL, NULL, NULL)
        """))
        connection.execute(text("""
            INSERT INTO job_items (id, job_id, item_id, source_order, source_url, status,
                progress_percent, final_path, error_code, created_at, updated_at)
            VALUES ('done', 'parent', 'item1', 1, 'url1', 'completed', 100,
                    '01 - One.mp4', NULL, '2026-01-01', '2026-01-01'),
                ('failed', 'parent', 'item2', 2, 'url2', 'failed', 0, NULL,
                    'network_error', '2026-01-01', '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO library_items
                (id, job_id, owner_id, source_url, title, media_type, format, created_at)
            VALUES ('done', 'parent', 'owner', 'url1', 'One', 'video', 'mp4', '2026-01-01'),
                ('single', 'single', 'owner', 'url', 'single', 'audio', 'opus', '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO media_files (library_item_id, storage_type, path, size_bytes, created_at)
            VALUES ('done', 'plex_videos', '01 - One.mp4', 10, '2026-01-01'),
                ('single', 'plex_music', 'One.opus', 10, '2026-01-01')
        """))
        connection.execute(text("""
            INSERT INTO activity_events (job_id, level, event_type, message, created_at)
            VALUES ('parent', 'warning', 'job', 'Partial', '2026-01-01'),
                ('single', 'info', 'job', 'Completed', '2026-01-02')
        """))
    engine.dispose()


def test_0009_adds_library_copy_requested_preserving_rows_and_downgrades(
    tmp_path: Path,
) -> None:
    database = tmp_path / "library-copy-legacy.sqlite"
    _seed_0008(database)
    engine = create_engine(f"sqlite:///{database}")
    with engine.connect() as connection:
        before = _snapshot(connection)
    schema_0008 = _schema(database)

    upgrade(database, "0009")
    clean = tmp_path / "clean-0009.sqlite"
    upgrade(clean, "0009")
    assert _schema(database) == _schema(clean)
    with engine.connect() as connection:
        after = _snapshot(connection)
        for row in after["download_jobs"]:
            assert row.pop("library_copy_requested") == 0
        assert after == before
        column = next(c for c in inspect(connection).get_columns("download_jobs")
                      if c["name"] == "library_copy_requested")
        assert column["nullable"] is False and column["default"] == "0"
        assert str(column["type"]) == "BOOLEAN"
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0009"
    # Raw INSERT that omits the column (old writer shape) gets the server default.
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO download_jobs (id, owner_id, analysis_id, source_url, title,
                variant_id, destination, conflict_policy, keep_app_copy, status,
                progress_percent, created_at, updated_at)
            VALUES ('raw', 'owner', 'analysis', 'url', 'raw', 'native', 'app_library',
                'keep_both', 0, 'queued', 0, '2026-01-03', '2026-01-03')
        """))
        assert connection.scalar(text(
            "SELECT library_copy_requested FROM download_jobs WHERE id = 'raw'"
        )) == 0
    # Column-scoped ORM reads/writes: the full current ORM row includes later
    # revisions' columns (0010). The ORM Python default is covered at 0010.
    with Session(engine) as session:
        rows = session.query(DownloadJob.id, DownloadJob.library_copy_requested)
        assert {job_id: flag for job_id, flag in rows} == {
            "parent": False, "single": False, "raw": False,
        }
        session.execute(update(DownloadJob).where(DownloadJob.id == "parent").values(
            library_copy_requested=True,
        ))
        session.commit()
    engine.dispose()
    # Fresh engine/ORM read: True persists; a Retry-like in-place reset of other
    # columns does not overwrite it.
    engine = create_engine(f"sqlite:///{database}")
    with Session(engine) as session:
        session.execute(update(DownloadJob).where(DownloadJob.id == "parent").values(
            status="queued", progress_percent=0.0, completed_items=0, failed_items=0,
            error_code=None, error_message=None,
        ))
        session.commit()
    with Session(engine) as session:
        rows = session.query(DownloadJob.id, DownloadJob.library_copy_requested)
        assert {job_id: flag for job_id, flag in rows} == {
            "parent": True, "single": False, "raw": False,
        }
    with engine.connect() as connection:
        expected = _snapshot(connection)
    for row in expected["download_jobs"]:
        row.pop("library_copy_requested")
    engine.dispose()

    command.downgrade(_alembic_config(database), "0008")
    engine = create_engine(f"sqlite:///{database}")
    with engine.connect() as connection:
        downgraded = _snapshot(connection)
        assert downgraded == expected
        preexisting = {row["id"] for row in before["download_jobs"]}
        for table in ("job_items", "library_items", "media_files", "activity_events"):
            assert downgraded[table] == before[table]
        assert [row for row in downgraded["download_jobs"]
                if row["id"] in preexisting and row["id"] != "parent"] == [
            row for row in before["download_jobs"] if row["id"] != "parent"
        ]
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0008"
    engine.dispose()
    assert _schema(database) == schema_0008


_BEGIN_0009 = "UPDATE download_jobs SET keep_app_copy = keep_app_copy WHERE 1 = 0"


def _set_trigger(database: Path, *, enabled: bool, label: str = "0009") -> None:
    inject = f"inject_{label}_failure"
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        if enabled:
            # Fires on Alembic's version stamp, i.e. after the revision's ALTER
            # ran but before the version update/commit completed.
            connection.execute(text(f"""
                CREATE TRIGGER {inject} BEFORE UPDATE ON alembic_version
                BEGIN SELECT RAISE(ABORT, 'injected {label} failure'); END
            """))
        else:
            connection.execute(text(f"DROP TRIGGER {inject}"))
    engine.dispose()


def _state(database: Path) -> tuple[str | None, dict[str, Any], dict[str, list[dict[str, Any]]]]:
    engine = create_engine(f"sqlite:///{database}")
    with engine.connect() as connection:
        version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        rows = _snapshot(connection)
    engine.dispose()
    return version, _schema(database), rows


def _run_failing(
    database: Path, *, target: str, up: bool, label: str = "0009", column: str | None = None,
) -> None:
    statements: list[tuple[str, bool]] = []

    def record(conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        in_transaction = bool(conn.connection.dbapi_connection.in_transaction)
        statements.append((" ".join(statement.split()), in_transaction))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        with pytest.raises(exc.IntegrityError, match=f"injected {label} failure"):
            if up:
                command.upgrade(_alembic_config(database), target)
            else:
                command.downgrade(_alembic_config(database), target)
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    executed = [sql for sql, _ in statements]
    begin_index = executed.index(_BEGIN_0009)
    alter_index = next(index for index, sql in enumerate(executed)
                       if sql.startswith("ALTER TABLE download_jobs"))
    stamp_index = next(index for index, sql in enumerate(executed)
                       if sql.startswith("UPDATE alembic_version"))
    assert begin_index < alter_index < stamp_index
    if column is not None:
        assert column in executed[alter_index]
        verb = "ADD COLUMN" if up else "DROP COLUMN"
        assert executed[alter_index].startswith(f"ALTER TABLE download_jobs {verb}")
    # No table rebuild: the only DDL is one native ALTER on download_jobs.
    assert not any(sql.startswith(("CREATE TABLE", "DROP TABLE")) for sql in executed)
    # The zero-row UPDATE opened the real driver transaction before the ALTER.
    assert statements[alter_index][1] and statements[stamp_index][1]


def test_0009_version_stamp_failure_rolls_back_both_directions(tmp_path: Path) -> None:
    database = tmp_path / "library-copy-failure.sqlite"
    _seed_0008(database)

    # Upgrade: ALTER ran, version stamp fails -> still 0008, no column, rows intact.
    _set_trigger(database, enabled=True)
    before_up = _state(database)
    assert before_up[0] == "0008"
    _run_failing(database, target="0009", up=True)
    assert _state(database) == before_up
    assert "library_copy_requested" not in {
        c[0] for c in before_up[1]["download_jobs"]["columns"]
    }
    _set_trigger(database, enabled=False)

    upgrade(database, "0009")
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        connection.execute(text(
            "UPDATE download_jobs SET library_copy_requested = 1 WHERE id = 'parent'"
        ))
    engine.dispose()

    # Downgrade: DROP COLUMN ran, version stamp fails -> still 0009, column and
    # the stored True preference intact, linked rows unchanged.
    _set_trigger(database, enabled=True)
    before_down = _state(database)
    assert before_down[0] == "0009"
    _run_failing(database, target="0008", up=False)
    after_down = _state(database)
    assert after_down == before_down
    assert {row["id"]: row["library_copy_requested"]
            for row in after_down[2]["download_jobs"]} == {"parent": 1, "single": 0}
    engine = create_engine(f"sqlite:///{database}")
    with Session(engine) as session:
        flags = session.query(DownloadJob.id, DownloadJob.library_copy_requested)
        assert {job_id: flag for job_id, flag in flags} == {"parent": True, "single": False}
    engine.dispose()
    _set_trigger(database, enabled=False)

    # Recovery: the real downgrade then succeeds and keeps every linked row.
    command.downgrade(_alembic_config(database), "0008")
    version, schema, rows = _state(database)
    assert version == "0008" and schema == before_up[1]
    for row in before_down[2]["download_jobs"]:
        row.pop("library_copy_requested")
    assert rows == before_down[2] == before_up[2]


def test_0010_adds_plex_music_grouped_preserving_rows_and_downgrades(
    tmp_path: Path,
) -> None:
    database = tmp_path / "plex-grouped-legacy.sqlite"
    _seed_0008(database)
    upgrade(database, "0009")
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        # A stored 0009 opt-in must survive 0010 untouched.
        connection.execute(text(
            "UPDATE download_jobs SET library_copy_requested = 1 WHERE id = 'parent'"
        ))
    with engine.connect() as connection:
        before = _snapshot(connection)
    schema_0009 = _schema(database)

    upgrade(database, "0010")
    clean = tmp_path / "clean-0010.sqlite"
    upgrade(clean, "0010")
    assert _schema(database) == _schema(clean)
    with engine.connect() as connection:
        after = _snapshot(connection)
        for row in after["download_jobs"]:
            assert row.pop("plex_music_grouped") == 0
        assert after == before
        column = next(c for c in inspect(connection).get_columns("download_jobs")
                      if c["name"] == "plex_music_grouped")
        assert column["nullable"] is False and column["default"] == "0"
        assert str(column["type"]) == "BOOLEAN"
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0010"
    # Raw INSERT that omits the column (old writer shape) gets the server default.
    with engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO download_jobs (id, owner_id, analysis_id, source_url, title,
                variant_id, destination, conflict_policy, keep_app_copy, status,
                progress_percent, created_at, updated_at)
            VALUES ('raw', 'owner', 'analysis', 'url', 'raw', 'native', 'app_library',
                'keep_both', 0, 'queued', 0, '2026-01-03', '2026-01-03')
        """))
        assert connection.scalar(text(
            "SELECT plex_music_grouped FROM download_jobs WHERE id = 'raw'"
        )) == 0
    assert _head() == "0010"
    with Session(engine) as session:
        assert {job.id: job.plex_music_grouped for job in session.query(DownloadJob)} == {
            "parent": False, "single": False, "raw": False,
        }
        template = session.get(DownloadJob, "raw")
        assert template is not None
        # ORM creation without either flag gets the Python default False.
        session.add(DownloadJob(
            id="orm", owner_id="owner", analysis_id="analysis", source_url="url",
            title="orm", variant_id="native", destination="app_library",
            conflict_policy="keep_both", keep_app_copy=False, status="queued",
            progress_percent=0.0, created_at=template.created_at,
            updated_at=template.updated_at,
        ))
        parent = session.get(DownloadJob, "parent")
        assert parent is not None
        parent.plex_music_grouped = True
        session.commit()
    engine.dispose()
    # Fresh engine/ORM read: True persists; a Retry-like in-place reset of other
    # columns does not overwrite either flag.
    engine = create_engine(f"sqlite:///{database}")
    with Session(engine) as session:
        session.execute(update(DownloadJob).where(DownloadJob.id == "parent").values(
            status="queued", progress_percent=0.0, completed_items=0, failed_items=0,
            error_code=None, error_message=None,
        ))
        session.commit()
    with Session(engine) as session:
        assert {
            job.id: (job.plex_music_grouped, job.library_copy_requested)
            for job in session.query(DownloadJob)
        } == {
            "parent": (True, True), "single": (False, False),
            "raw": (False, False), "orm": (False, False),
        }
    with engine.connect() as connection:
        expected = _snapshot(connection)
    for row in expected["download_jobs"]:
        row.pop("plex_music_grouped")
    engine.dispose()

    command.downgrade(_alembic_config(database), "0009")
    engine = create_engine(f"sqlite:///{database}")
    with engine.connect() as connection:
        downgraded = _snapshot(connection)
        assert downgraded == expected
        for table in ("job_items", "library_items", "media_files", "activity_events"):
            assert downgraded[table] == before[table]
        preexisting = {row["id"] for row in before["download_jobs"]}
        assert [row for row in downgraded["download_jobs"]
                if row["id"] in preexisting and row["id"] != "parent"] == [
            row for row in before["download_jobs"] if row["id"] != "parent"
        ]
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0009"
    engine.dispose()
    assert _schema(database) == schema_0009


def test_0010_version_stamp_failure_rolls_back_both_directions(tmp_path: Path) -> None:
    database = tmp_path / "plex-grouped-failure.sqlite"
    _seed_0008(database)
    upgrade(database, "0009")
    engine = create_engine(f"sqlite:///{database}")
    with engine.begin() as connection:
        connection.execute(text(
            "UPDATE download_jobs SET library_copy_requested = 1 WHERE id = 'parent'"
        ))
    engine.dispose()

    # Upgrade: ALTER ran, version stamp fails -> still 0009, no column, all rows intact.
    _set_trigger(database, enabled=True, label="0010")
    before_up = _state(database)
    assert before_up[0] == "0009"
    assert {row["id"]: row["library_copy_requested"]
            for row in before_up[2]["download_jobs"]} == {"parent": 1, "single": 0}
    _run_failing(database, target="0010", up=True, label="0010", column="plex_music_grouped")
    assert _state(database) == before_up
    assert "plex_music_grouped" not in {
        c[0] for c in before_up[1]["download_jobs"]["columns"]
    }
    _set_trigger(database, enabled=False, label="0010")

    # Recovery: without the injection the normal upgrade succeeds.
    upgrade(database, "0010")
    version, schema, rows = _state(database)
    clean = tmp_path / "clean-0010-failure.sqlite"
    upgrade(clean, "0010")
    assert version == "0010" and schema == _schema(clean)
    for row in rows["download_jobs"]:
        assert row.pop("plex_music_grouped") == 0
    assert rows == before_up[2]
    engine = create_engine(f"sqlite:///{database}")
    with Session(engine) as session:
        assert {job.id: (job.plex_music_grouped, job.library_copy_requested)
                for job in session.query(DownloadJob)} == {
            "parent": (False, True), "single": (False, False),
        }
    with engine.begin() as connection:
        connection.execute(text(
            "UPDATE download_jobs SET plex_music_grouped = 1 WHERE id = 'parent'"
        ))
    engine.dispose()

    # Downgrade: DROP COLUMN ran, version stamp fails -> still 0010, column, stored
    # True plex_music_grouped and 0009 library_copy_requested intact, linked rows unchanged.
    _set_trigger(database, enabled=True, label="0010")
    before_down = _state(database)
    assert before_down[0] == "0010"
    _run_failing(database, target="0009", up=False, label="0010", column="plex_music_grouped")
    after_down = _state(database)
    assert after_down == before_down
    assert {row["id"]: (row["plex_music_grouped"], row["library_copy_requested"])
            for row in after_down[2]["download_jobs"]} == {
        "parent": (1, 1), "single": (0, 0),
    }
    engine = create_engine(f"sqlite:///{database}")
    with Session(engine) as session:
        assert {job.id: (job.plex_music_grouped, job.library_copy_requested)
                for job in session.query(DownloadJob)} == {
            "parent": (True, True), "single": (False, False),
        }
    engine.dispose()
    _set_trigger(database, enabled=False, label="0010")

    # Recovery: the real downgrade then succeeds and keeps every other row/value.
    command.downgrade(_alembic_config(database), "0009")
    version, schema, rows = _state(database)
    assert version == "0009" and schema == before_up[1]
    for row in before_down[2]["download_jobs"]:
        row.pop("plex_music_grouped")
    assert rows == before_down[2] == before_up[2]


@pytest.mark.parametrize("table_name", ["download_jobs", "job_items"])
def test_clean_migration_matches_orm_schema(tmp_path: Path, table_name: str) -> None:
    database = tmp_path / "clean.sqlite"
    upgrade(database, "head")
    engine = create_engine(f"sqlite:///{database}")
    inspector = inspect(engine)
    table = Base.metadata.tables[table_name]
    columns = {column["name"]: column for column in inspector.get_columns(table_name)}
    assert set(columns) == set(table.columns.keys())
    for column in table.columns:
        actual = columns[column.name]
        assert actual["nullable"] == column.nullable
        assert str(actual["type"]) == str(column.type)
        expected = (
            str(column.server_default.arg)
            if isinstance(column.server_default, DefaultClause) else None
        )
        default = actual["default"]
        assert (default.strip("'()") if default is not None else None) == expected
    assert {
        (index["name"], tuple(index["column_names"]), bool(index["unique"]))
        for index in inspector.get_indexes(table_name)
    } == {
        (index.name, tuple(column.name for column in index.columns), bool(index.unique))
        for index in table.indexes
    }
    assert {
        (constraint["name"], tuple(constraint["column_names"]))
        for constraint in inspector.get_unique_constraints(table_name)
    } == {
        (constraint.name, tuple(column.name for column in constraint.columns))
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert {
        (constraint["name"], constraint["sqltext"])
        for constraint in inspector.get_check_constraints(table_name)
    } == {
        (constraint.name, str(constraint.sqltext))
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }
    assert inspector.get_pk_constraint(table_name)["constrained_columns"] == [
        column.name for column in table.primary_key.columns
    ]
    actual_fks = inspector.get_foreign_keys(table_name)
    assert len(actual_fks) == len(table.foreign_key_constraints)
    if table_name == "job_items":
        assert actual_fks[0]["constrained_columns"] == ["job_id"]
        assert actual_fks[0]["referred_table"] == "download_jobs"
        assert actual_fks[0]["referred_columns"] == ["id"]
        assert actual_fks[0]["options"]["ondelete"] == "CASCADE"
    engine.dispose()
