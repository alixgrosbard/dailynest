"""briefing memory context and source-admission tables

Revision 0056 mirrors the durable Letter Ledger tables created by
database.py's SQLite schema.

See migrations/sql/0056_briefing_memory_tables.sql for the DDL.

Revision ID: 0056
Revises: 0055
Create Date: 2026-09-20 00:00:00.000000
"""
import os
from typing import Sequence, Union

from alembic import op


revision: str = '0056'
down_revision: Union[str, Sequence[str], None] = '0055'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql',
    '0056_briefing_memory_tables.sql')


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
    for stmt in _statements():
        op.execute(stmt)


def downgrade() -> None:
    op.execute('DROP INDEX IF EXISTS idx_briefing_memory_admissions_user')
    op.execute('DROP TABLE IF EXISTS briefing_memory_source_admissions')
    op.execute('DROP INDEX IF EXISTS idx_briefing_context_parent_active')
    op.execute('DROP INDEX IF EXISTS idx_briefing_context_parent_item')
    op.execute('DROP TABLE IF EXISTS briefing_context_parent_decisions')
    op.execute('DROP INDEX IF EXISTS idx_briefing_memory_receipts_build')
    op.execute('DROP TABLE IF EXISTS briefing_memory_receipts')
    op.execute('DROP INDEX IF EXISTS idx_briefing_context_user')
    op.execute('DROP TABLE IF EXISTS briefing_context_facts')
