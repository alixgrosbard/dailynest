"""Durable, occurrence-scoped parent corrections.

Revision ID: 0044
Revises: 0043
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = '0044'
down_revision: Union[str, Sequence[str], None] = '0043'
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0044_parent_item_decisions.sql')


def _statements():
    with open(_SQL_PATH) as handle:
        sql = ''.join(line.split('--', 1)[0] + '\n' for line in handle)
    return [statement.strip() for statement in sql.split(';')
            if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute('DROP TABLE IF EXISTS briefing_item_state')
    op.execute('DROP TABLE IF EXISTS parent_decision_targets')
    op.execute('DROP TABLE IF EXISTS parent_item_decisions')
    for table in ('pending_events', 'action_items'):
        op.execute(f'ALTER TABLE {table} DROP COLUMN IF EXISTS series_key_evidence')
        op.execute(f'ALTER TABLE {table} DROP COLUMN IF EXISTS source_series_key')
