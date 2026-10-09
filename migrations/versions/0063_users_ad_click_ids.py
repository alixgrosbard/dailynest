"""users.utm_term, users.fbclid, users.gclid

The search keyword and the Meta / Google click ids a new account arrived
with, so a signup can be tied back to the exact ad click. Nullable
forever: organic signups and older accounts are NULL.

Mirrors the SQLite columns added inline in database._init_db on the same
commit. Revision 0063, chained off 0062.

See migrations/sql/0063_users_ad_click_ids.sql for the DDL.

Revision ID: 0063
Revises: 0062
Create Date: 2026-10-09 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0063'
down_revision: Union[str, Sequence[str], None] = '0062'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0063_users_ad_click_ids.sql')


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
    for col in ('utm_term', 'fbclid', 'gclid'):
        op.execute(f'ALTER TABLE users DROP COLUMN IF EXISTS {col}')
