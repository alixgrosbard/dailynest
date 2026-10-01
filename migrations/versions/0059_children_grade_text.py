"""children_grade_text

children.grade INTEGER -> TEXT. SQLite's INTEGER affinity lets the column
hold "1st" / "Pre-K" next to plain integers and the app writes both;
Postgres INTEGER rejected the text rows. Revision 0059, chained off 0058.

See migrations/sql/0059_children_grade_text.sql for the DDL.

Revision ID: 0059
Revises: 0058
Create Date: 2026-10-01 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0059'
down_revision: Union[str, Sequence[str], None] = '0058'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0059_children_grade_text.sql')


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
    """Downgrade schema.

    Only digit-shaped values (optionally negative) fit back into INTEGER;
    text grades like '1st' / 'Pre-K' become NULL rather than failing.
    """
    op.execute(
        "ALTER TABLE children ALTER COLUMN grade TYPE INTEGER USING "
        "CASE WHEN grade ~ '^-?[0-9]+$' THEN grade::INTEGER ELSE NULL END")
