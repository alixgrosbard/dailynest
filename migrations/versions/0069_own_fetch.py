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
    """Add the per-day fetch record and fill it for days already marked fetched."""
    op.execute(
        'ALTER TABLE school_calendar_events '
        'ADD COLUMN IF NOT EXISTS own_fetch INTEGER NOT NULL DEFAULT 0')
    op.execute(
        """UPDATE school_calendar_events
              SET own_fetch = 1
            WHERE LOWER(TRIM(COALESCE(event_origin, ''))) = 'fetched'
              AND COALESCE(own_fetch, 0) = 0""")


def downgrade() -> None:
    """The record can stay. Older letters are not rebuilt."""
    pass
