"""oneshot_cutover grades + halt state

Digest 2.0 fleet cutover (2026-08-19). Per-person promote / park, grade
ledger, and the one-row halt switch. Landed in database.py's SQLite
_init_db in the same change; this migration mirrors it into Postgres
so schema-drift stays green. Dual-write is still dark.

See migrations/sql/0036_oneshot_cutover.sql for the DDL.

Revision ID: 0036
Revises: 0035
Create Date: 2026-08-19 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0036'
down_revision: Union[str, Sequence[str], None] = '0035'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0036_oneshot_cutover.sql')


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
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    op.execute('DROP TABLE IF EXISTS oneshot_cutover_state')
    op.execute('DROP TABLE IF EXISTS oneshot_cutover_grades')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "oneshot_grade"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "oneshot_graded_at"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "oneshot_blocked_reason"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "oneshot_blocked_at"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "oneshot_live_at"')
