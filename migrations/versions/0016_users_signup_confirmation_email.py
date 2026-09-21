"""users_signup_confirmation_email

Post-payment confirmation email (2026-07-31). Adds one send-once stamp to
users: signup_confirmation_email_sent_at, claimed atomically before the send
so a refreshed /billing/success or a re-driven Stripe webhook cannot produce a
second purchase confirmation.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift. Caught by
tests/test_schema_drift.py, which is exactly the guard that class of drift
exists to catch.

See migrations/sql/0016_users_signup_confirmation_email.sql for the DDL.

Revision ID: 0016
Revises: 0015
Create Date: 2026-07-31 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0016'
down_revision: Union[str, Sequence[str], None] = '0015'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0016_users_signup_confirmation_email.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "signup_confirmation_email_sent_at"')
