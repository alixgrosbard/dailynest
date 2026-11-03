"""Track projected Gmail renewal outreach separately from Google notices.

Revision ID: 0070
Revises: 0069
"""
import os
from alembic import op

revision = '0070'
down_revision = '0069'
branch_labels = None
depends_on = None


def upgrade():
    path = os.path.join(os.path.dirname(__file__), '..', 'sql',
                        '0070_gmail_renewal_outreach.sql')
    with open(path) as source:
        sql = '\n'.join(line.split('--', 1)[0] for line in source)
    for statement in sql.split(';'):
        if statement.strip():
            op.execute(statement.strip())


def downgrade():
    op.execute('DROP TABLE IF EXISTS gmail_renewal_outreach')
