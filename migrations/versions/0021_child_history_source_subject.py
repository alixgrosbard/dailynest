"""child_history_source_subject

The provenance-writer fix (2026-08-03): child_history gains source_subject so
the nightly pending_events backfill can carry full provenance forward instead
of minting rows with NULL sender/subject (the 57 no-provenance rows). Written
going forward by save_history_items in both backends; read by find_orphans
and applied under the BACKFILL_PROVENANCE_CARRY flag (default OFF).

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift. Caught by
tests/test_schema_drift.py.

See migrations/sql/0021_child_history_source_subject.sql for the DDL.

Revision ID: 0021
Revises: 0017
Create Date: 2026-08-03 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0021'
down_revision: Union[str, Sequence[str], None] = '0020'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0021_child_history_source_subject.sql')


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
    op.execute('ALTER TABLE child_history DROP COLUMN IF EXISTS "source_subject"')
