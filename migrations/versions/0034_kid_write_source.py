"""kid_write_source

Who last wrote this row's kid pill (2026-08-16). Adds kid_write_source
('user' | 'machine' | NULL) to pending_events + action_items so the
door-kid restamp sweep can skip rows a parent fixed herself.

NULL = written before the column existed = eligible for the cleanup.
This is the opposite of 0027's unhide column, which reads NULL as user
on purpose.

Landed in database.py's SQLite _init_db in the same change; this
migration mirrors it into Postgres.

See migrations/sql/0034_kid_write_source.sql for the DDL.

Revision ID: 0034
Revises: 0033 (0033_school_calendar_assurance)
Create Date: 2026-08-16 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0034'
down_revision: Union[str, Sequence[str], None] = '0033'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0034_kid_write_source.sql')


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
    for table in ('pending_events', 'action_items'):
        op.execute(f'ALTER TABLE {table} DROP COLUMN IF EXISTS "kid_write_source"')
