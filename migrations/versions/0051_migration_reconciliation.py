"""Reconcile the two historical 0046 payloads for already-stamped databases.

The repair is deliberately forward-only.  It establishes both payloads for
databases whose ``alembic_version`` already says 0046 through 0050, then
rebuilds the final child/time-aware non-calendar identity.  A downgrade cannot
honestly preserve the distinctions this repair protects.
"""
import os
import re

from alembic import op


revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

_SQL_DIR = os.path.join(os.path.dirname(__file__), "..", "sql")


def _statements(path):
    with open(path) as handle:
        sql = "".join(line.split("--", 1)[0] + "\n" for line in handle)
    return [statement.strip() for statement in sql.split(";") if statement.strip()]


def _execute(statement):
    """Replay the two SQLite-compatible checkpoint ALTERs safely on Postgres."""
    if re.match(
        r"ALTER\s+TABLE\s+digest_jobs\s+ADD\s+COLUMN\s+",
        statement,
        re.IGNORECASE,
    ) and "ADD COLUMN IF NOT EXISTS" not in statement.upper():
        statement = re.sub(
            r"(ALTER\s+TABLE\s+digest_jobs\s+ADD\s+COLUMN)\s+",
            r"\1 IF NOT EXISTS ",
            statement,
            count=1,
            flags=re.IGNORECASE,
        )
    op.execute(statement)


def upgrade():
    # Both original 0046 payloads remain the single source of their declared
    # tables, columns, and final indexes.  Replaying them here repairs either
    # branch without copying their DDL into this forward migration.
    op.execute("DROP INDEX IF EXISTS idx_pending_events_school_calendar")
    for filename in (
        "0046_briefing_checkpoints.sql",
        "0046_school_calendar_event_scope.sql",
    ):
        for statement in _statements(os.path.join(_SQL_DIR, filename)):
            _execute(statement)


def downgrade():
    raise RuntimeError(
        "Cannot downgrade migration reconciliation: doing so would discard "
        "briefing checkpoints or collapse distinct child/time/school controls"
    )
