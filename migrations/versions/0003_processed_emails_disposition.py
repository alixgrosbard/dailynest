"""processed_emails_disposition

C1 source disposition ledger (Amendment C1). Adds disposition,
disposition_reason, disposition_at to processed_emails. These landed in
database.py's SQLite _init_db (commit 601cced) as part of the C1 ledger;
this migration mirrors them into the Postgres side so the two backends
don't drift (the same schema-drift class 0002 was created to close).

Column-level parity is not yet enforced by tests/test_schema_drift.py
(which diffs TABLE existence only), so this mirror is by convention +
the dual-backend disposition tests, not an automated column diff.

See migrations/sql/0003_processed_emails_disposition.sql for the DDL.

Revision ID: 0003
Revises: 0002
Create Date: 2026-07-19 00:52:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql', '0003_processed_emails_disposition.sql')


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
    for col in ('disposition_at', 'disposition_reason', 'disposition'):
        op.execute(f'ALTER TABLE processed_emails DROP COLUMN IF EXISTS "{col}"')
