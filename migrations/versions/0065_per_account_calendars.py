"""per-account school calendars

A stored school calendar, its days, and its change notes belong to one
account. Families who can already see a calendar keep their own copy.
A grading answer is reused only for the account it was saved for, and
subject lines are cleared off the shared marketing list.

Revision ID: 0065
Revises: 0064
Create Date: 2026-10-17 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0065'
down_revision: Union[str, Sequence[str], None] = '0064'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0065_per_account_calendars.sql')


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
    """Upgrade schema, then copy each shared calendar onto its families.

    Offline SQL render has no live database, so it prints the column
    changes and leaves the copy for a real upgrade.
    """
    for stmt in _statements():
        op.execute(stmt)
    if getattr(op.get_context(), 'as_sql', False):
        return
    from school_calendar_ownership import migrate_postgres
    migrate_postgres(op.get_bind())


def downgrade() -> None:
    """Ownership is not reversible without merging families back together."""
    pass
