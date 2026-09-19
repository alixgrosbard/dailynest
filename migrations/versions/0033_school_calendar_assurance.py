"""school_calendar_announcements + school_calendar_changes

Gap D (2026-08-15 addendum): once-per-user-per-school announcement
stamp so the digest assurance line cannot repeat, plus a change
history so refresh records added/removed/moved instead of
blind-upserting over the prior value.

Landed in database.py's SQLite _init_db in the same change; this
migration mirrors it into Postgres.

Revision ID: 0033
Revises: 0032
Create Date: 2026-08-15 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0033'
down_revision: Union[str, Sequence[str], None] = '0032'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0033_school_calendar_assurance.sql')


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
    op.execute('DROP TABLE IF EXISTS school_calendar_changes')
    op.execute('DROP TABLE IF EXISTS school_calendar_announcements')
