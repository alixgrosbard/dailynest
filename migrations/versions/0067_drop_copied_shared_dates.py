"""drop copied shared school days

A screenshot of one parent's calendar, and a shared list of school
days, stay off every other account. A calendar that account fetched
for itself is kept.

Revision ID: 0067
Revises: 0066
Create Date: 2026-10-18 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


revision: str = '0067'
down_revision: Union[str, Sequence[str], None] = '0066'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Delete copied days. Offline SQL has no live rows to clean."""
    if getattr(op.get_context(), 'as_sql', False):
        return
    from school_calendar import purge_copied_shared_dates_postgres
    purge_copied_shared_dates_postgres(op.get_bind())


def downgrade() -> None:
    """A deleted copy is not put back."""
    pass
