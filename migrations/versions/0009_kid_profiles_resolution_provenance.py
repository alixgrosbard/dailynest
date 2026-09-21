"""kid_profiles_resolution_provenance

September class audit GAP 1a. Adds last_resolution_source +
last_resolution_detail to kid_profiles: HOW the kid on the most recent
profile write was determined ('kid_named', or one of the
attribution_rules resolution sources when the email never named the kid).
These landed in database.py's SQLite _init_db in the same change; this
migration mirrors them into the Postgres side so the two backends don't
drift (the same schema-drift class 0002 was created to close).

Audit-only columns: nothing reads them to make a decision. They exist so a
wrong write is traceable and revocable.

See migrations/sql/0009_kid_profiles_resolution_provenance.sql for the DDL.

Revision ID: 0009
Revises: 0008
Create Date: 2026-07-29 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0009_kid_profiles_resolution_provenance.sql')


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
    for col in ('last_resolution_detail', 'last_resolution_source'):
        op.execute(f'ALTER TABLE kid_profiles DROP COLUMN IF EXISTS "{col}"')
