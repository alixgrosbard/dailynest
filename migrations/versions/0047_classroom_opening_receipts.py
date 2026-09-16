"""Keep once-only classroom opening receipts beyond digest history cleanup.

Revision ID: 0047
Revises: 0046
"""
import os

from alembic import op

revision = '0047'
down_revision = '0046_school_calendar_event_scope'
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0047_classroom_opening_receipts.sql')


def upgrade():
    with open(_SQL_PATH) as handle:
        for statement in handle.read().split(';'):
            if statement.strip():
                op.execute(statement.strip())


def downgrade():
    op.execute('DROP TABLE IF EXISTS classroom_opening_receipts')
