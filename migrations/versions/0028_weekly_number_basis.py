"""weekly_number_basis

Adds basis + extra_items_downgraded to weekly_number_snapshots (2026-08-10,
with the resend grading basis behind WEEKLY_NUMBER_RESEND_GRADER_ENABLED).

The weekly number can now be produced two ways: sim_september (old mail
replayed through today's pipeline, graded against that same pipeline's reading
of it) or resend_grader (the family's real mail graded against the digest they
actually received). A stored number that does not say which basis produced it
gets compared against the wrong week eventually.

extra_items_downgraded is the second half of the same problem. The resend
basis rewrites an EXTRA_ITEM finding to UNVERIFIABLE_PRE_WINDOW whenever our
own evidence was incomplete, which on a real account is nearly always, so its
precision is a CEILING on correctness and not a hallucination rate. Every
weekly report renders LAST week's precision off these columns, and a ceiling
rendered bare is a number quoted as something it is not.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift
(tests/test_schema_drift.py enforces exactly this).

See migrations/sql/0028_weekly_number_basis.sql for the DDL.

Revision ID: 0028
Revises: 0027
Create Date: 2026-08-10 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0028'
down_revision: Union[str, Sequence[str], None] = '0027'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0028_weekly_number_basis.sql')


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
    op.execute('ALTER TABLE weekly_number_snapshots '
               'DROP COLUMN IF EXISTS "basis"')
    op.execute('ALTER TABLE weekly_number_snapshots '
               'DROP COLUMN IF EXISTS "extra_items_downgraded"')
