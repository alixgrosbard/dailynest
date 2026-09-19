"""users_trial_ending_emails

Trial-ending warning emails (2026-07-31). Adds two send-once stamps to users:
trial_ending_email_sent_at (the 4-days-out warning) and
trial_ending_final_email_sent_at (the 1-day-out nudge, no-card customers only).

Two columns rather than one because they are two independent sends. A customer
who adds a card between them must receive the first and not the second, and a
single stamp could not express that state.

Landed in database.py's SQLite _init_db in the same change (commit 3c69e82);
this migration mirrors it into the Postgres side so the two backends don't
drift. Caught by tests/test_schema_drift.py, which is exactly the guard that
class of drift exists to catch.

See migrations/sql/0014_users_trial_ending_emails.sql for the DDL.

Revision ID: 0014
Revises: 0013
Create Date: 2026-07-31 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0014'
down_revision: Union[str, Sequence[str], None] = '0013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0014_users_trial_ending_emails.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "trial_ending_final_email_sent_at"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "trial_ending_email_sent_at"')
