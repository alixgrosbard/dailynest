"""family_ledger

THE RELATIONSHIP LEDGER (2026-08-03, roadmap item 2 — the centerpiece).
Append-only evidence rows proving "this family actually uses this org";
membership is EXISTS(unrevoked enrollment-grade row), so one receipt
outweighs fifty newsletters with no threshold, no decay, no aggregator.

Landed in database.py's SQLite _init_db in the same build; this migration
mirrors it into the Postgres side so the two backends don't drift — caught
by tests/test_schema_drift.py, which is exactly what flagged its absence.

See migrations/sql/0020_family_ledger.sql for the DDL.

Revision ID: 0020
Revises: 0017
Create Date: 2026-08-03 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0020'
down_revision: Union[str, Sequence[str], None] = '0019'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0020_family_ledger.sql')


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
    op.execute('DROP TABLE IF EXISTS family_ledger')
