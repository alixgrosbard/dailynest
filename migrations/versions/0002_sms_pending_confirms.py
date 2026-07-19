"""sms_pending_confirms

Adds the sms_pending_confirms table, which landed in database.py (commit
6718462, SMS inbound Phase 1, dark) after migration 0001 was already
written and applied — a real instance of the schema-drift class this
migration project's own tooling now guards against (see
tests/test_schema_drift.py and docs/handoffs/POSTGRES_MIGRATION_PLAN.md §6).

See migrations/sql/0002_sms_pending_confirms.sql for the DDL.

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-18 17:37:33.271455

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql', '0002_sms_pending_confirms.sql')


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
    op.execute('DROP TABLE IF EXISTS "sms_pending_confirms" CASCADE')
