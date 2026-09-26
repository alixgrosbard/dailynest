"""texting_beta_requests

Mirrors into Postgres the texting_beta_requests table database.py's
record_texting_beta_request creates inline (CREATE TABLE IF NOT EXISTS,
lazily on first call, not part of _init_db()'s normal migration block).
See migrations/sql/0008_texting_beta_requests.sql for the DDL and
rationale.

Revision ID: 0008
Revises: 0007
Create Date: 2026-07-26

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0008_texting_beta_requests.sql')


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
    op.execute('DROP TABLE IF EXISTS texting_beta_requests')
