"""remember a fetched school day on that day

Clearing the origin mark must not hide a day this account already
fetched. The record sits on the day, not on the calendar address.

Revision ID: 0069
Revises: 0068
Create Date: 2026-10-18 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0069'
down_revision: Union[str, Sequence[str], None] = '0068'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0069_own_fetch.sql')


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
    """Add the per-day fetch record and fill it only for days marked fetched.

    The column is empty on older rows, not 0. A calendar address does
    not fill it. A blank older day stays off the letter until this
    account fetches or adds that day.
    """
    for stmt in _statements():
        op.execute(stmt)
    from school_calendar import OWN_FETCH_FROM_ORIGIN_SQL
    op.execute(OWN_FETCH_FROM_ORIGIN_SQL)


def downgrade() -> None:
    """The record can stay. Older letters are not rebuilt."""
    pass
