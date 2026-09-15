"""Add private durable context facts and application receipts.

Revision ID: 0052
Revises: 0051
"""
import os

from alembic import op


revision = '0052'
down_revision = '0051'
branch_labels = None
depends_on = None


def upgrade():
    path = os.path.join(os.path.dirname(__file__), '..', 'sql',
                        '0052_briefing_memory_context.sql')
    with open(path) as handle:
        sql = ''.join(line.split('--', 1)[0] + '\n' for line in handle)
    for statement in sql.split(';'):
        if statement.strip():
            op.execute(statement.strip())


def downgrade():
    op.execute('DROP TABLE IF EXISTS briefing_memory_receipts')
    op.execute('DROP TABLE IF EXISTS briefing_context_facts')
