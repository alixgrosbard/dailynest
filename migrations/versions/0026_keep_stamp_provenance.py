"""keep_stamp_provenance

Forged keep-stamp guard (2026-08-07). Adds user_unhidden_source to
pending_events + action_items: WHO wrote the user_unhidden_at keep stamp --
'user' (a parent tapped Add in the digest's Hidden footer) or 'machine' (an
admin sweep / remediation write). NULL = stamped before the column existed and
is read as 'user', so history is never re-judged.

The defect it closes: bulk admin un-hide sweeps stamp the same column a real
parent's click does, so after the write the two are indistinguishable forever.
Two such operations forged 1,049 events + 697 actions across 47 accounts in
three seconds on 2026-08-03, and one reader of that column
(get_user_unhidden_topics) is the born-hide recovered-veto -- a permanent
instruction never to bury anything resembling those titles again.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift.

See migrations/sql/0026_keep_stamp_provenance.sql for the DDL.

Numbered 0026, not 0025: `main` already carries
0025_census_bodies_and_manifest_op_rows. Two revisions sharing an id makes
ScriptDirectory.from_config warn "Revision 0025 is present more than once"
and return two heads, so `alembic upgrade head` cannot resolve and the whole
chain is unusable -- this column would never land on Postgres. Nothing
outside this file and its .sql pins the number.

Revision ID: 0026
Revises: 0025 (0025_census_bodies_and_manifest_op_rows)
Create Date: 2026-08-07 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0026'
down_revision: Union[str, Sequence[str], None] = '0025'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0026_keep_stamp_provenance.sql')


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
        'ALTER TABLE pending_events DROP COLUMN IF EXISTS "user_unhidden_source"')
    op.execute(
        'ALTER TABLE action_items DROP COLUMN IF EXISTS "user_unhidden_source"')
