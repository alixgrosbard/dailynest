"""uploaded_sources + school_calendars.source_url

Two schema-drift gaps found restoring the Postgres twin after PR #433
accidentally deleted it (deleted 2026-09-15, restored 2026-09-19). Both
landed in database.py's SQLite _init_db in the six days the twin was gone,
each with no Alembic migration ever written:

- uploaded_sources (commit `baa60a30`, 2026-09-18, "Retain confirmed
  upload sources for later viewing"): a whole new table, same shape as
  submitted_sources (0048) and native_email_sources (0049).
- school_calendars.source_url (commit `d58b542d`, 2026-09-18, "Add
  independent school calendar source URLs"): one new nullable column on
  an existing table.

Revision 0054, chained off 0053.

See migrations/sql/0054_uploaded_sources_and_school_calendar_source_url.sql
for the DDL.

Revision ID: 0054
Revises: 0053
Create Date: 2026-09-19 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0054'
down_revision: Union[str, Sequence[str], None] = '0053'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql',
    '0054_uploaded_sources_and_school_calendar_source_url.sql')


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
    op.execute('ALTER TABLE school_calendars DROP COLUMN IF EXISTS source_url')
    op.execute('DROP TABLE IF EXISTS uploaded_sources')
