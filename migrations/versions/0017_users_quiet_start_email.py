"""users_quiet_start_email

The quiet-start email (2026-08-01), sent INSTEAD of a first briefing that has
nothing in it. Adds one send-once stamp to users: quiet_start_email_sent_at,
claimed atomically before the send so the several ways a first digest can be
re-driven (scheduler, catch-up, a manual admin send) cannot produce a second
copy. The quiet-start path writes no digest_history row, so this stamp is the
only thing that makes it once-ever.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift. Caught by
tests/test_schema_drift.py.

See migrations/sql/0017_users_quiet_start_email.sql for the DDL.

Revision ID: 0017
Revises: 0016
Create Date: 2026-08-01 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0017'
down_revision: Union[str, Sequence[str], None] = '0016'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0017_users_quiet_start_email.sql')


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
    """Upgrade schema."""
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "quiet_start_email_sent_at"')
