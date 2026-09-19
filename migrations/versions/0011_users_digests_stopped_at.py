"""users_digests_stopped_at

Holder unsubscribe ladder unblocked (2026-07-30). Adds digests_stopped_at to
users: WHEN the account holder pressed "stop my daily digests" (NULL = not
stopped). Separate from is_active on purpose — is_active=0 means "account
deactivated" and the remember-cookie session restore refuses those, which is
what made the ladder's "Start digests again" a dead button.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift (the same
schema-drift class 0002 was created to close).

See migrations/sql/0011_users_digests_stopped_at.sql for the DDL.

Revision ID: 0011
Revises: 0010
Create Date: 2026-07-30 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0011'
down_revision: Union[str, Sequence[str], None] = '0010'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0011_users_digests_stopped_at.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "digests_stopped_at"')
