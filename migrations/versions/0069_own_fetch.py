"""remember a fetched school day on that day

Clearing the origin mark must not hide a day this account already
fetched. The record sits on the day, not on the calendar address.

Revision ID: 0069
Revises: 0068
Create Date: 2026-10-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0069'
down_revision: Union[str, Sequence[str], None] = '0068'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the per-day fetch record and fill it for days already fetched.

    The column is empty on older rows, not 0. 0 means this code saved
    the day as not fetched. An older blank day on a calendar this
    account already fetched gets the record. A copied day does not.
    """
    op.execute(
        'ALTER TABLE school_calendar_events '
        'ADD COLUMN IF NOT EXISTS own_fetch INTEGER')
    from school_calendar import (
        HISTORICAL_OWN_FETCH_SQL, OWN_FETCH_FROM_ORIGIN_SQL)
    op.execute(OWN_FETCH_FROM_ORIGIN_SQL)
    op.execute(HISTORICAL_OWN_FETCH_SQL)


def downgrade() -> None:
    """The record can stay. Older letters are not rebuilt."""
    pass
