"""lifecycle_sends

CRM money-protection (2026-08-13). Durable send log for Emails 7–9, 14–15,
21–24 plus users.reconnect_episode_id / payment_dunning_* columns.

Unique on (user_id, campaign, step, episode_id) so a re-run of the hourly
job cannot duplicate a send.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift
(tests/test_schema_drift.py enforces exactly this).

See migrations/sql/0029_lifecycle_sends.sql for the DDL.

Revision ID: 0029
Revises: 0028
Create Date: 2026-08-13 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0029'
down_revision: Union[str, Sequence[str], None] = '0028'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0029_lifecycle_sends.sql')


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
    op.execute('DROP INDEX IF EXISTS idx_lifecycle_sends_user')
    op.execute('DROP INDEX IF EXISTS idx_lifecycle_sends_idempotency')
    op.execute('DROP TABLE IF EXISTS lifecycle_sends')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "reconnect_episode_id"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "payment_dunning_episode_id"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "payment_dunning_started_at"')
