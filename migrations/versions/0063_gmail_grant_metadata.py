"""Store grant lifetime and consent completion separately.

Revision ID: 0063
Revises: 0062
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = '0063'
down_revision: Union[str, Sequence[str], None] = '0062'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0063_gmail_grant_metadata.sql')


def _statements():
    with open(_SQL_PATH) as f:
        lines = f.readlines()
    sql = ''.join(line[:line.find('--')] + '\n' if '--' in line else line
                  for line in lines)
    return [statement.strip() for statement in sql.split(';') if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute('ALTER TABLE user_tokens DROP COLUMN IF EXISTS gmail_consent_completed_at')
    op.execute('ALTER TABLE user_tokens DROP COLUMN IF EXISTS gmail_grant_status')
    op.execute('ALTER TABLE user_tokens DROP COLUMN IF EXISTS gmail_grant_expires_in_seconds')
