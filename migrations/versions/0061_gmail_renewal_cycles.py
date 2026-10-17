"""Track verified Gmail renewal notices and completed consent.

Revision ID: 0061
Revises: 0060
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = '0061'
down_revision: Union[str, Sequence[str], None] = '0060'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0061_gmail_renewal_cycles.sql')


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
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    op.execute('DROP INDEX IF EXISTS idx_gmail_renewal_cycles_due')
    op.execute('DROP TABLE IF EXISTS gmail_renewal_cycles')
