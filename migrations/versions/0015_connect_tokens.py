"""connect_tokens

The mailed "connect your Gmail" link (2026-07-31, email-first signup
foundation). One row per link sent, storing only the sha256 of the token so a
DB dump or backup can never yield a working link. Consumed at ATTACH time (the
OAuth callback), not on the GET, because mail clients prefetch links. Prior
tokens are revoked when a new one is minted. TTL 7 days.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift. Caught by
tests/test_schema_drift.py, which is exactly the guard that class of drift
exists to catch.

See migrations/sql/0015_connect_tokens.sql for the DDL.

Revision ID: 0015
Revises: 0014
Create Date: 2026-07-31 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0015'
down_revision: Union[str, Sequence[str], None] = '0014'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0015_connect_tokens.sql')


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
    op.execute('DROP TABLE IF EXISTS connect_tokens')
