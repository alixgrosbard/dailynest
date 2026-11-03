"""business_report_tables

Schema parity with SQLite ahead of the Postgres cutover: three Business
Report tables (business_report_quality_reviews, business_report_quality_leases,
business_repair_classes) and eight qa_findings worklist columns that SQLite
creates at runtime from the Business Report modules and no migration ever
covered, so a Postgres built from Alembic alone could not take a backfill.
Revision 0058, chained off 0057.

See migrations/sql/0058_business_report_tables.sql for the DDL.

Revision ID: 0058
Revises: 0057
Create Date: 2026-10-01 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '0058'
down_revision: Union[str, Sequence[str], None] = '0057'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(
    os.path.dirname(__file__), '..', 'sql', '0058_business_report_tables.sql')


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
    op.execute('DROP INDEX IF EXISTS idx_business_finding_class')
    op.execute('DROP INDEX IF EXISTS idx_business_finding_key')
    for column in ('delivered_at', 'class_key', 'evidence_json', 'category',
                   'user_id', 'receipt_id', 'finding_key', 'origin'):
        op.execute(f'ALTER TABLE qa_findings DROP COLUMN IF EXISTS {column}')
    op.execute('DROP TABLE IF EXISTS business_repair_classes')
    op.execute('DROP TABLE IF EXISTS business_report_quality_leases')
    op.execute('DROP TABLE IF EXISTS business_report_quality_reviews')
