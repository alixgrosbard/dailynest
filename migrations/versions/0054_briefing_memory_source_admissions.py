"""Add durable current-engine context source admissions.

Revision ID: 0054
Revises: 0053
"""
import os

from alembic import op


revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None


def upgrade():
    path = os.path.join(os.path.dirname(__file__), "..", "sql",
                        "0054_briefing_memory_source_admissions.sql")
    with open(path) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    for statement in sql.split(";"):
        if statement.strip():
            op.execute(statement.strip())


def downgrade():
    raise RuntimeError(
        "Cannot safely downgrade source admissions: doing so would discard "
        "durable canonical context identities. Roll back code separately."
    )
