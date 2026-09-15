"""Add owner-scoped parent Hide audit for context facts.

Revision ID: 0053
Revises: 0052
"""
import os

from alembic import op


revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None


def upgrade():
    path = os.path.join(os.path.dirname(__file__), "..", "sql",
                        "0053_briefing_context_parent_decisions.sql")
    with open(path) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    for statement in sql.split(";"):
        if statement.strip():
            op.execute(statement.strip())


def downgrade():
    raise RuntimeError(
        "Cannot safely downgrade context parent decisions: doing so would "
        "discard parent Hide choices. Roll back code separately."
    )
