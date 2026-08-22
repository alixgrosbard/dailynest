"""oneshot_cutover_grades.grader_version

Sticky-miss guard (2026-08-22). Dedicated column so a truncated detail
JSON cannot make the 2-day skip fail open and re-grade a family every
day. Landed in database.py's SQLite _init_db in the same change; this
migration mirrors it into Postgres so schema-drift stays green.

See migrations/sql/0037_oneshot_grade_version.sql for the DDL.

Revision ID: 0037
Revises: 0036
Create Date: 2026-08-22 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0037'
down_revision: Union[str, Sequence[str], None] = '0036'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0037_oneshot_grade_version.sql')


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
    op.execute(
        'ALTER TABLE oneshot_cutover_grades '
        'DROP COLUMN IF EXISTS "grader_version"')
