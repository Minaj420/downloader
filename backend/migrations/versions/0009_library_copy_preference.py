"""Persist the extra App Library copy request on download_jobs.

Revision ID: 0009
Revises: 0008

PRODUCT_SPEC §11 (M7-LibraryCopyPreference) schema-only prerequisite. Adds the
non-nullable ``download_jobs.library_copy_requested`` boolean with SQLite
server default ``0``: every existing single job and collection parent reads
false; no other column, row, child table (``job_items``), catalog row or
Activity row is touched.

No table rebuild: upgrade is a native ``ALTER TABLE ... ADD COLUMN`` (allowed
for NOT NULL with a constant default) and downgrade is a native ``ALTER TABLE
... DROP COLUMN`` (SQLite >= 3.35; the column has no index, constraint or key).
``download_jobs`` is never dropped/recreated, so ``job_items`` and Library rows
referencing it are never exposed to a parent-table rebuild. If the runtime
SQLite lacked DROP COLUMN, the statement fails and the revision rolls back.

Atomicity follows 0008: pysqlite (legacy transaction control) emits ``BEGIN``
only before DML, so a fixed zero-row ``UPDATE download_jobs`` runs first and
online mode verifies an open transaction (fail closed). The ALTER and
Alembic's version update then commit or roll back together. No PRAGMA,
commit or rollback is issued here. Offline (``--sql``) output is wrapped in
one ``BEGIN``/``COMMIT`` by ``env.py``; roll back after any error.

Downgrade discards stored ``library_copy_requested`` values (they have no
reader before this revision); all other data is preserved.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "download_jobs"
_COLUMN = "library_copy_requested"


def _begin_real_transaction() -> None:
    """Open the driver transaction before any DDL; verify it online."""
    op.execute(f"UPDATE {_TABLE} SET keep_app_copy = keep_app_copy WHERE 1 = 0")
    if context.is_offline_mode():
        return
    dbapi_connection = op.get_bind().connection.dbapi_connection
    if getattr(dbapi_connection, "in_transaction", None) is not True:
        raise RuntimeError("0009 download_jobs migration requires an open database transaction")


def upgrade() -> None:
    _begin_real_transaction()
    op.add_column(
        _TABLE,
        sa.Column(_COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    _begin_real_transaction()
    op.drop_column(_TABLE, _COLUMN)
