"""initial_schema

Creates all 67 DailyNest tables in Postgres, translated from the live
SQLite schema as of 2026-07-16. See migrations/sql/0001_initial_schema.sql
for the full DDL and the translation-rules header comment, and
docs/handoffs/POSTGRES_MIGRATION_PLAN.md §2 for the gotcha catalog those
rules follow.

Revision ID: 0001
Revises:
Create Date: 2026-07-17 11:22:26.308122

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql', '0001_initial_schema.sql')


def _statements():
    """Split the DDL file into individual statements, stripping `--`
    line comments first so a semicolon inside a comment (there's one in
    the event_entities table's doc comment) can't be mistaken for a
    statement terminator."""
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
    """Downgrade schema.

    Table-by-table DROP rather than DROP SCHEMA CASCADE — this is a shared
    Postgres instance in the target deploy (Render managed Postgres), not a
    throwaway schema, so downgrade should only remove what this revision
    created, not anything else that might share the schema.
    """
    tables = []
    for stmt in _statements():
        if stmt.upper().startswith('CREATE TABLE'):
            name = stmt.split()[2]
            tables.append(name)
    for name in reversed(tables):
        op.execute(f'DROP TABLE IF EXISTS "{name}" CASCADE')
