"""Confirmed briefing schedule changes and send-instance claims.

Revision ID: 0045
Revises: 0044
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = '0045'
down_revision: Union[str, Sequence[str], None] = '0044'
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0045_briefing_schedule_changes.sql')


def _statements():
    with open(_SQL_PATH) as handle:
        sql = ''.join(line.split('--', 1)[0] + '\n' for line in handle)
    return [statement.strip() for statement in sql.split(';')
            if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute('DROP TABLE IF EXISTS briefing_change_claims')
    op.execute('DROP INDEX IF EXISTS idx_briefing_schedule_changes_user_event')
    op.execute('DROP TABLE IF EXISTS briefing_schedule_changes')
