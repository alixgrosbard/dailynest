"""household_sources + household_source_facts

Per-household source map for Digest 2.0 (2026-08-31). Inventory of
inbox, shared calendars, school calendars, and program sources, plus
the latest gathered facts. Landed in database.py's SQLite _init_db in
the same change; this migration mirrors it into Postgres so
schema-drift stays green. Dual-write is still dark.

See migrations/sql/0042_household_source_map.sql for the DDL.

Revision ID: 0042
Revises: 0041
Create Date: 2026-08-31 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0042'
down_revision: Union[str, Sequence[str], None] = '0041'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0042_household_source_map.sql')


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
    op.execute('DROP TABLE IF EXISTS household_source_facts')
    op.execute('DROP TABLE IF EXISTS household_sources')
