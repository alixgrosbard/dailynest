"""fix_check_tables

Schema parity with SQLite ahead of the Postgres cutover: the three tables
the overnight fix check (fix_check.py) creates at runtime on SQLite.
Revision 0060, chained off 0059.

See migrations/sql/0060_fix_check_tables.sql for the DDL.

Revision ID: 0060
Revises: 0059
Create Date: 2026-10-01 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0060'
down_revision: Union[str, Sequence[str], None] = '0059'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0060_fix_check_tables.sql')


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
    op.execute('DROP INDEX IF EXISTS idx_fix_check_results_day')
    op.execute('DROP TABLE IF EXISTS fix_check_leases')
    op.execute('DROP TABLE IF EXISTS fix_check_results')
    op.execute('DROP TABLE IF EXISTS fix_check_checklists')
