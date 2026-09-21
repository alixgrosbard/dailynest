"""claude_calls_provider_cost

Accounting accuracy (AI-cost plan Step G, 2026-09-15). Adds provider,
requested_model, outcome, duration_ms, cache_read_tokens,
cache_write_tokens, reasoning_tokens, billed_usd, job_id, attempt,
source_kind, error_class to claude_calls, plus an index on
(provider, called_at). These landed in database.py's SQLite _init_db in
the same change as this migration, mirroring the C1-disposition pattern
(migration 0003) so the two backends don't drift.

Revision 0053, chained off 0052. Three open PRs originally each claimed
0051 off 0050; the agreed chain is 0051 = the migration-chain repair
(PR #423), 0052 = attachment_transcripts (PR #421), 0053 = this file.
That fixes the merge order: #423 -> #420 -> #421 -> (#425, #424) -> #426
-> #427, or the combined integration PR that contains all of them.
Merging this PR before 0052 exists leaves the chain with a missing
parent; tests/test_schema_drift.py::test_no_duplicate_alembic_revision_ids
catches a duplicate id and the chain-repair test in #423 checks heads.

Column-level parity is enforced by tests/test_schema_drift.py::
test_every_sqlite_column_has_an_alembic_migration, which parses this
migration's .sql file directly (no live Postgres needed).

See migrations/sql/0053_claude_calls_provider_cost.sql for the DDL.

Revision ID: 0053
Revises: 0052
Create Date: 2026-09-15 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0053'
down_revision: Union[str, Sequence[str], None] = '0052'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql', '0053_claude_calls_provider_cost.sql')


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
    """Upgrade schema."""
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    """Downgrade schema."""
    op.execute('DROP INDEX IF EXISTS idx_claude_calls_provider')
    for col in ('error_class', 'source_kind', 'attempt', 'job_id',
                'billed_usd', 'reasoning_tokens', 'cache_write_tokens',
                'cache_read_tokens', 'duration_ms', 'outcome',
                'requested_model', 'provider'):
        op.execute(f'ALTER TABLE claude_calls DROP COLUMN IF EXISTS "{col}"')
