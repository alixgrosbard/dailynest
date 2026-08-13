"""users.onboarding_completed_at

CRM onboarding lifecycle (2026-08-13). Clock for Emails 2–5.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into Postgres so schema-drift stays green.

Revision ID: 0030
Revises: 0029
Create Date: 2026-08-13 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0030'
down_revision: Union[str, Sequence[str], None] = '0029'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0030_onboarding_completed_at.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "onboarding_completed_at"')
