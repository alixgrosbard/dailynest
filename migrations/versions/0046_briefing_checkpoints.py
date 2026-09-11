"""Durable briefing builds and checkpoints.

Revision ID: 0046
Revises: 0045
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = "0046"
down_revision: Union[str, Sequence[str], None] = "0045"
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), "..", "sql",
                         "0046_briefing_checkpoints.sql")


def _statements():
    with open(_SQL_PATH) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute("ALTER TABLE digest_jobs DROP COLUMN IF EXISTS checkpoint_lease_token")
    op.execute("ALTER TABLE digest_jobs DROP COLUMN IF EXISTS checkpoint_build_id")
    op.execute("DROP TABLE IF EXISTS briefing_checkpoints")
    op.execute("DROP INDEX IF EXISTS idx_briefing_builds_lease")
    op.execute("DROP TABLE IF EXISTS briefing_builds")
