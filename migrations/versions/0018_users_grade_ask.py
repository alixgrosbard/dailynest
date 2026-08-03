"""users_grade_ask

Missing-grades collection flow (2026-08-03, roadmap item 3). Adds two
per-user stamps to users: grade_ask_sent_at (one-shot for the one-tap
grade-ask email — claimed atomically before the send so a parent is never
asked twice) and grade_prompt_dismissed_at (permanent dismiss for the
GRADE_PROMPT_CARD_ENABLED dashboard card).

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift. Caught
by tests/test_schema_drift.py, which is exactly the guard that class of
drift exists to catch.

See migrations/sql/0018_users_grade_ask.sql for the DDL.

Revision ID: 0018
Revises: 0017
Create Date: 2026-08-03 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0018'
down_revision: Union[str, Sequence[str], None] = '0017'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0018_users_grade_ask.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "grade_ask_sent_at"')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "grade_prompt_dismissed_at"')
