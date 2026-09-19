"""sms_beta_announce_and_digest_subject

Closes two pre-existing SQLite/Postgres column divergences the hub's
column-level drift guard found (tests/test_schema_drift.py,
_KNOWN_COLUMN_DIVERGENCES): users.sms_beta_announce_sent_at and
digest_history.subject, both inline ALTER TABLE ADD COLUMN additions in
database.py that never got mirrored here. See
migrations/sql/0004_sms_beta_announce_and_digest_subject.sql for the DDL.

Delete the two corresponding entries from _KNOWN_COLUMN_DIVERGENCES in
the same commit as this migration — that's the intended lifecycle per
that dict's own docstring, and test_known_column_divergences_are_still_real
will fail if an entry is left behind after its migration lands.

Revision ID: 0004
Revises: 0003
Create Date: 2026-07-20 08:12:16.244216

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0004_sms_beta_announce_and_digest_subject.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS sms_beta_announce_sent_at')
    op.execute('ALTER TABLE digest_history DROP COLUMN IF EXISTS subject')
