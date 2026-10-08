"""unsubscribe_scopes

A household partner's own-copy stop (users.digest_copy_stopped_at) and the
address-level suppression table for people with no account. Revision 0062,
chained off 0061 (Gmail renewal cycles).

See migrations/sql/0062_unsubscribe_scopes.sql for the DDL.

Revision ID: 0062
Revises: 0061
Create Date: 2026-10-07 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0062'
down_revision: Union[str, Sequence[str], None] = '0061'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0062_unsubscribe_scopes.sql')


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
    op.execute('DROP TABLE IF EXISTS email_suppressions')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "digest_copy_stopped_at"')
