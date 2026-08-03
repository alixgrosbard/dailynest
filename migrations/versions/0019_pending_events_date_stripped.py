"""pending_events_date_stripped

UNDATED_EVENT_PERSIST (2026-08-03). A guard-stripped event ("date to confirm")
was RENDERED once and never PERSISTED, because main.py's persist loop skipped
any event with an empty date. No pending_events row meant no event_id, no
Hidden-footer entry, no un-hide, and no way back into a later digest — the
source email is already in processed_emails and is never re-parsed. Adds
pending_events.date_stripped: 1 iff the row was persisted with an EMPTY
start_time because a guard stripped a date it could not trust.

The column is the discriminator that separates this class from the OTHER
empty-start_time population (demote_event_dateless), which must stay out of
the week-ahead set.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift. Caught by
tests/test_schema_drift.py.

See migrations/sql/0019_pending_events_date_stripped.sql for the DDL.

Revision ID: 0019
Revises: 0017
Create Date: 2026-08-03 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0019'
down_revision: Union[str, Sequence[str], None] = '0018'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0019_pending_events_date_stripped.sql')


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
    op.execute(
        'ALTER TABLE pending_events DROP COLUMN IF EXISTS "date_stripped"')
