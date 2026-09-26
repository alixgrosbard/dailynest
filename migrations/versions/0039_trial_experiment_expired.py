"""trial_card_required: expired_at for stay-rate after the free month

Subjects who start a trial and then vanish (no card, no cancel webhook)
were invisible. expired_at is that stamp. Landed in database.py's SQLite
_init_db in the same change; this migration mirrors it into Postgres.

See migrations/sql/0039_trial_experiment_expired.sql for the DDL.

Revision ID: 0039
Revises: 0038
Create Date: 2026-08-22 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0039'
down_revision: Union[str, Sequence[str], None] = '0038'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0039_trial_experiment_expired.sql')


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
        'ALTER TABLE trial_experiment_log DROP COLUMN IF EXISTS "expired_at"')
