"""remember which school days an account fetched

A web address on a calendar does not prove every day under it was
fetched. Each day records whether this account fetched it, uploaded
it, or received a copy.

Revision ID: 0068
Revises: 0067
Create Date: 2026-10-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0068'
down_revision: Union[str, Sequence[str], None] = '0067'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add the per-day record, then drop copied days again."""
    op.execute(
        'ALTER TABLE school_calendar_events '
        'ADD COLUMN IF NOT EXISTS event_origin TEXT')
    if getattr(op.get_context(), 'as_sql', False):
        return
    from school_calendar import purge_copied_shared_dates_postgres
    purge_copied_shared_dates_postgres(op.get_bind())


def downgrade() -> None:
    """A deleted copy is not put back. The column can stay."""
    pass
