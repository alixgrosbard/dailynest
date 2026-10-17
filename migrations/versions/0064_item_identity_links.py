"""item_identity_links

One permanent ID per item: when a letter proves two stored rows are the same
real-world item, the extra row is linked to the row that stays. Mirrors the
SQLite table added inline in database._init_db on the same commit.
Revision 0064, chained off 0063.

See migrations/sql/0064_item_identity_links.sql for the DDL.

Revision ID: 0064
Revises: 0063
Create Date: 2026-10-10 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0064'
down_revision: Union[str, Sequence[str], None] = '0063'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0064_item_identity_links.sql')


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
    op.execute('DROP TABLE IF EXISTS item_identity_links')
