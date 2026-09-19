"""judge_verdict_cache + judge_shadow_results

Mirrors into Postgres the two tables the 2026-07-30 judge cost levers added
to database.py:_init_db — the exact-input verdict cache
(JUDGE_VERDICT_CACHE_ENABLED) and the Haiku shadow comparison log
(JUDGE_HAIKU_SHADOW_ENABLED). Both features are default-OFF; the tables
existing changes nothing on their own. See
migrations/sql/0012_judge_verdict_cache_and_shadow.sql for the DDL.

Revision ID: 0012
Revises: 0011
Create Date: 2026-07-30

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0012'
down_revision: Union[str, Sequence[str], None] = '0011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0012_judge_verdict_cache_and_shadow.sql')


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
    op.execute('DROP TABLE IF EXISTS judge_shadow_results')
    op.execute('DROP TABLE IF EXISTS judge_verdict_cache')
