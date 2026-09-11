"""Retain encrypted originals only for saved native-email items."""
import os
from alembic import op

revision = '0048'
down_revision = '0047'
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0048_native_email_sources.sql')


def upgrade():
    with open(_SQL_PATH) as handle:
        sql = ''.join(line.split('--', 1)[0] + '\n' for line in handle)
    for statement in sql.split(';'):
        if statement.strip():
            op.execute(statement.strip())


def downgrade():
    raise RuntimeError('Cannot discard retained native email originals during downgrade')
