"""per-account grading answers, marketing domains, and checkpoints

Each grading answer, learned marketing domain, and briefing checkpoint
belongs to one account. Rows that name nobody are deleted, not copied.

Revision ID: 0066
Revises: 0065
Create Date: 2026-10-17 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0066'
down_revision: Union[str, Sequence[str], None] = '0065'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0066_per_account_shared_rows.sql')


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
    """Drop rows that name no account, and key the rest per account.

    This does not copy calendars or marketing rows onto other accounts.
    """
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    """Ownership is not reversible without merging families back together."""
    pass
