"""dedup_resurrected_from

Aug 14 hidden-row tombstone fix (2026-07-30). Adds resurrected_from to
pending_events + action_items: the hidden_reason a machine-hidden row carried
when a fresh dedup hit resurrected it under DEDUP_RESURRECT_MACHINE_HIDES
(NULL = never resurrected). Audit trail only.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift.

See migrations/sql/0013_dedup_resurrected_from.sql for the DDL.

Revision ID: 0013
Revises: 0012
Create Date: 2026-07-30 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0013'
down_revision: Union[str, Sequence[str], None] = '0012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0013_dedup_resurrected_from.sql')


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
    op.execute(
        'ALTER TABLE pending_events DROP COLUMN IF EXISTS "resurrected_from"')
    op.execute(
        'ALTER TABLE action_items DROP COLUMN IF EXISTS "resurrected_from"')
