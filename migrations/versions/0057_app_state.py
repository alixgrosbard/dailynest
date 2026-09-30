"""app_state

One key, one small text value: run-now tokens and once-a-day claims that
used to be dot-files beside dailynest.db on the Render disk. Moving them
into the database is step 2 of docs/postgres/DISK_FILES_INVENTORY.md, the
plan for letting the web service drop its persistent disk (and so deploy
without stopping the old box first).

Mirrors the SQLite table created inline in database._init_db on the same
commit. Revision 0057, chained off 0056.

See migrations/sql/0057_app_state.sql for the DDL.

Revision ID: 0057
Revises: 0056
Create Date: 2026-09-30 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0057'
down_revision: Union[str, Sequence[str], None] = '0056'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0057_app_state.sql')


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
    op.execute('DROP TABLE IF EXISTS app_state')
