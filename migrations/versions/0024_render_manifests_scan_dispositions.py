"""render_manifests + scan_dispositions

B1 phases 0-1 (2026-08-04). scan_dispositions is the append-only drop-side
disposition ledger (SCAN_DISPOSITIONS_ENABLED, consented accounts only);
render_manifests is the per-send row manifest + conservation record
(RENDER_MANIFEST_ENABLED). Both flags default OFF, so these tables ship
dark and empty.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift
(tests/test_schema_drift.py enforces exactly this).

See migrations/sql/0024_render_manifests_scan_dispositions.sql for the DDL.

Revision ID: 0024
Revises: 0023
Create Date: 2026-08-04 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0024'
down_revision: Union[str, Sequence[str], None] = '0023'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0024_render_manifests_scan_dispositions.sql')


def _statements():
    with open(_SQL_PATH) as f:
        lines = f.readlines()
    stripped = []
    for line in lines:
        idx = line.find('--')
        stripped.append(line[:idx] + '\n' if idx != -1 else line)
    sql = ''.join(stripped)
    return [s.strip() for s in sql.split(';') if s.strip()]


def upgrade() -> None:
    """Upgrade schema."""
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute('DROP TABLE IF EXISTS render_manifests')
    op.execute('DROP TABLE IF EXISTS scan_dispositions')
