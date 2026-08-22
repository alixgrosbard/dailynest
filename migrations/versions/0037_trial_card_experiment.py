"""trial_card_required experiment: arm column + funnel log

The card-before-trial 50/50 test (2026-08-21). Landed in database.py's
SQLite _init_db in the same change; this migration mirrors it into
Postgres so schema-drift stays green. Dual-write is still dark.

See migrations/sql/0037_trial_card_experiment.sql for the DDL.

Revision ID: 0037
Revises: 0036
Create Date: 2026-08-21 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0037'
down_revision: Union[str, Sequence[str], None] = '0036'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0037_trial_card_experiment.sql')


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
    op.execute('DROP TABLE IF EXISTS trial_experiment_log')
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "trial_card_arm"')
