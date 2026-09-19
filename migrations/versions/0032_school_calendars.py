"""school_calendars + school_calendar_events

School-scoped shared calendar spine for Digest 2.0 (2026-08-15).
One row per school, shared across every family at that school.

Landed in database.py's SQLite _init_db in the same change; this
migration mirrors it into Postgres so schema-drift stays green.

Revision ID: 0032
Revises: 0031
Create Date: 2026-08-15 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0032'
down_revision: Union[str, Sequence[str], None] = '0031'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0032_school_calendars.sql')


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
    op.execute('DROP TABLE IF EXISTS school_calendar_events')
    op.execute('DROP TABLE IF EXISTS school_calendars')
