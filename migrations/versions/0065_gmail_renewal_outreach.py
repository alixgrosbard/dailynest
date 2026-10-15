"""Track projected Gmail renewal outreach separately from Google notices.

Revision ID: 0065
Revises: 0064
"""
import os
from alembic import op

revision = '0065'
down_revision = '0064'
branch_labels = None
depends_on = None


def upgrade():
    path = os.path.join(os.path.dirname(__file__), '..', 'sql',
                        '0065_gmail_renewal_outreach.sql')
    with open(path) as source:
        sql = '\n'.join(line.split('--', 1)[0] for line in source)
    for statement in sql.split(';'):
        if statement.strip():
            op.execute(statement.strip())


def downgrade():
    op.execute('DROP TABLE IF EXISTS gmail_renewal_outreach')
