"""door_kid_source

Clue-door provenance on digest rows (2026-08-13). Adds door_kid_source,
date_resolved, and date_span_ok to pending_events + action_items.

door_kid_source is a NEW column. Do not reuse attribution_evidence
(0027's lesson: two writers sharing a column destroyed the distinction).
Do not name it kid_resolution_source — that name is taken by
kid_profiles.last_resolution_source (Alembic 0009).

NULL = written before the column existed.

Landed in database.py's SQLite _init_db in the same change; this
migration mirrors it into Postgres.

See migrations/sql/0031_door_kid_source.sql for the DDL.

Revision ID: 0031
Revises: 0030 (0030_onboarding_completed_at)
Create Date: 2026-08-13 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0031'
down_revision: Union[str, Sequence[str], None] = '0030'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0031_door_kid_source.sql')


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
        for col in ('door_kid_source', 'date_resolved', 'date_span_ok'):
            op.execute(f'ALTER TABLE {table} DROP COLUMN IF EXISTS "{col}"')
