"""Keep encrypted forwarded originals and explicitly known source mailboxes."""
import os

from alembic import op

revision = '0047'
down_revision = '0046'
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0047_submitted_sources.sql')


def _statements():
    with open(_SQL_PATH) as handle:
        sql = ''.join(line.split('--', 1)[0] + '\n' for line in handle)
    return [statement.strip() for statement in sql.split(';')
            if statement.strip()]


def upgrade():
    for statement in _statements():
        op.execute(statement)


def downgrade():
    # Original forwarded content cannot be recreated after dropping this table.
    raise RuntimeError('Cannot discard retained item sources during downgrade')
