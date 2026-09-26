"""Keep school calendar controls scoped to their school and audience.

Revision ID: 0046_school_calendar_event_scope
Revises: 0046
"""
import os

from alembic import op

revision = '0046_school_calendar_event_scope'
down_revision = '0046'
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0046_school_calendar_event_scope.sql')


def _statements():
    with open(_SQL_PATH) as handle:
        return [statement.strip() for statement in handle.read().split(';')
                if statement.strip()]


def upgrade():
    for statement in _statements():
        op.execute(statement)


def downgrade():
    raise RuntimeError(
        'School calendar scope downgrade requires a coordinated data and '
        'application rollback; the old unscoped index cannot preserve '
        'distinct school controls.')
