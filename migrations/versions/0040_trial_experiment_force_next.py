"""trial_card_required: force-next quota so N new subjects skip the card

Founder 2026-08-22: the next 5 signups skip the card, then the 50/50
hash resumes. Remaining count lives in trial_experiment_meta so gunicorn
workers share it and a restart does not refill. Landed in database.py's
SQLite _init_db in the same change; this migration mirrors it into Postgres.

See migrations/sql/0040_trial_experiment_force_next.sql for the DDL.

Revision ID: 0040
Revises: 0039
Create Date: 2026-08-22 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0040'
down_revision: Union[str, Sequence[str], None] = '0039'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0040_trial_experiment_force_next.sql')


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
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    op.execute(
        'ALTER TABLE trial_experiment_log DROP COLUMN IF EXISTS "forced_no_card"')
    op.execute('DROP TABLE IF EXISTS trial_experiment_meta')
