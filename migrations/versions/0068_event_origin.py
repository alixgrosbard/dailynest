"""remember which school days an account fetched

A web address on a calendar does not prove every day under it was
fetched. Each day records whether this account fetched it, uploaded
it, or received a copy.

Revision ID: 0068
Revises: 0067
Create Date: 2026-10-18 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0068'
down_revision: Union[str, Sequence[str], None] = '0067'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0068_event_origin.sql')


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
    """Add the per-day record, then drop copied days again."""
    for stmt in _statements():
        op.execute(stmt)
    if getattr(op.get_context(), 'as_sql', False):
        return
    from school_calendar import purge_copied_shared_dates_postgres
    purge_copied_shared_dates_postgres(op.get_bind())


def downgrade() -> None:
    """A deleted copy is not put back. The column can stay."""
    pass
