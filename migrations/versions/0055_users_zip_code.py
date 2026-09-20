"""users.zip_code

The one thing that says where a family lives, so the briefing can carry a
weather line and a parent knows what to dress the kids in before she reads
anything else (founder ask 2026-09-20).

Five US digits, typed by the parent on Digest Settings, nullable forever:
a family with no ZIP simply gets no weather line. We never derive it from
the timezone -- America/New_York covers Boston to Miami -- and never from
a school name, which is a name and not a place.

Mirrors the SQLite column added inline in database._init_db on the same
commit. Revision 0055, chained off 0054.

See migrations/sql/0055_users_zip_code.sql for the DDL.

Revision ID: 0055
Revises: 0054
Create Date: 2026-09-20 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0055'
down_revision: Union[str, Sequence[str], None] = '0054'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0055_users_zip_code.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS zip_code')
