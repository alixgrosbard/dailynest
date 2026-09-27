"""users.zip_code_source

Was a family's zip_code TYPED by the parent, or is it our best GUESS (an
admin placed it for her)? A guessed ZIP reads as "that's our best guess,
change it if it's wrong" on Digest Settings and the dashboard, while a
typed one reads as "your ZIP" -- and the two must be distinguishable
before the settings page can say which one this family has.

Nullable forever: a NULL source is legacy and reads as 'typed', because
every ZIP that predates this column was typed by the family (the admin
route to set one for her did not exist yet).

Mirrors the SQLite column added inline in database._init_db on the same
commit. Revision 0056, chained off 0055.

See migrations/sql/0056_users_zip_code_source.sql for the DDL.

Revision ID: 0056
Revises: 0055
Create Date: 2026-09-27 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0056'
down_revision: Union[str, Sequence[str], None] = '0055'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0056_users_zip_code_source.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS zip_code_source')
