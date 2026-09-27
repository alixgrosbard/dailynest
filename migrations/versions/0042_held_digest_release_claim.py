"""held_digest_release_claim

Revision ID: 0042
Revises: 0041
Create Date: 2026-09-01 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0042'
down_revision: Union[str, Sequence[str], None] = '0041'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql',
    '0042_held_digest_release_claim.sql')


def _statements():
    with open(_SQL_PATH) as handle:
        lines = handle.readlines()
    stripped = []
    for line in lines:
        idx = line.find('--')
        stripped.append(line[:idx] + '\n' if idx != -1 else line)
    sql = ''.join(stripped)
    return [statement.strip() for statement in sql.split(';')
            if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute(
        'ALTER TABLE held_digests DROP COLUMN IF EXISTS release_claimed_at')
