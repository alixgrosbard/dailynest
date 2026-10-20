"""Complete source capture for a letter build: immutable, per-account
encrypted sources and one input inventory per build (source_capture.py).

Revision ID: 0070
Revises: 0069
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = "0070"
down_revision: Union[str, Sequence[str], None] = "0069"
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), "..", "sql",
                         "0070_source_capture.sql")


def _statements():
    with open(_SQL_PATH) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_source_inventories_user_started")
    op.execute("DROP TABLE IF EXISTS source_inventories")
    op.execute("DROP INDEX IF EXISTS idx_source_captures_captured")
    op.execute("DROP TABLE IF EXISTS source_captures")
