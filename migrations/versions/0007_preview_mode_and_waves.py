"""preview_mode_and_waves

Mirrors into Postgres the three users columns preview mode + founding-member
waves added inline in database.py's _init_db() on 2026-07-25:
preview_until, preview_started_at, wave_start_date. See
migrations/sql/0007_preview_mode_and_waves.sql for the DDL and the
per-column rationale.

Additive + nullable, so no backfill and no downtime.

Revision ID: 0007
Revises: 0006
Create Date: 2026-07-25

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0007_preview_mode_and_waves.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS preview_until')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS preview_started_at')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS wave_start_date')
