"""Stored picture transcriptions, reused across days per mailbox.

Revision ID: 0051
Revises: 0050
"""
import os
from typing import Sequence, Union

from alembic import op

revision: str = "0051"
down_revision: Union[str, Sequence[str], None] = "0050"
branch_labels = None
depends_on = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), "..", "sql",
                         "0051_attachment_transcripts.sql")


def _statements():
    with open(_SQL_PATH) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def upgrade() -> None:
    for statement in _statements():
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_attachment_transcripts_last_used")
    op.execute("DROP TABLE IF EXISTS attachment_transcripts")
