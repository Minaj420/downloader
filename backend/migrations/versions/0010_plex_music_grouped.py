"""Persist the Plex Music grouped-collection choice on download_jobs.

Revision ID: 0010
Revises: 0009

ARCHITECTURE §31 M7-PlexLayout "Grouped option" (increment 2), schema-only.
Adds the non-nullable ``download_jobs.plex_music_grouped`` boolean with SQLite
server default ``0``: every existing single job and collection parent reads
false; no other column, row, child table (``job_items``), catalog row or
Activity row is touched. The column is internal; it is not exposed in any
request, DTO or SSE payload and no runner reads it yet.

Same shape as 0009: native ``ALTER TABLE ... ADD COLUMN`` upgrade (NOT NULL
with a constant default) and native ``ALTER TABLE ... DROP COLUMN`` downgrade
(SQLite >= 3.35; no index, constraint or key on the column). ``download_jobs``
is never rebuilt. A fixed zero-row ``UPDATE`` opens the real driver
transaction first (fail closed online), so the ALTER and Alembic's version
update commit or roll back together. No PRAGMA, commit or rollback here.

Downgrade discards stored ``plex_music_grouped`` values; all other data is
preserved.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "download_jobs"
_COLUMN = "plex_music_grouped"


def _begin_real_transaction() -> None:
    """Open the driver transaction before any DDL; verify it online."""
    op.execute(f"UPDATE {_TABLE} SET keep_app_copy = keep_app_copy WHERE 1 = 0")
    if context.is_offline_mode():
        return
    dbapi_connection = op.get_bind().connection.dbapi_connection
    if getattr(dbapi_connection, "in_transaction", None) is not True:
        raise RuntimeError("0010 download_jobs migration requires an open database transaction")


def upgrade() -> None:
    _begin_real_transaction()
    op.add_column(
        _TABLE,
        sa.Column(_COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    _begin_real_transaction()
    op.drop_column(_TABLE, _COLUMN)
