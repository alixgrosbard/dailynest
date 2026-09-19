"""census_bodies + render_manifests.op_row_count / tray_json

B1 phase 2a (2026-08-07). census_bodies stores the parser-ready body of each
CAPTURED email for the consented accounts, behind CENSUS_BODY_CAPTURE_ENABLED
(default OFF), so a future grader judges extraction against the bytes the
parser actually read. render_manifests gains op_row_count (the renderer's own
body-true row count, so op_row_count != manifest_row_count becomes a standing
assertion that an unmarked operational row producer exists) and tray_json (the
hidden-items footer's items, stored OUTSIDE the conservation ledger because
the footer ships one collapsed line and the items are not in the html).

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift
(tests/test_schema_drift.py enforces exactly this).

See migrations/sql/0025_census_bodies_and_manifest_op_rows.sql for the DDL.

Revision ID: 0025
Revises: 0024
Create Date: 2026-08-07 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0025'
down_revision: Union[str, Sequence[str], None] = '0024'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0025_census_bodies_and_manifest_op_rows.sql')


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
    op.execute('ALTER TABLE render_manifests DROP COLUMN IF EXISTS tray_json')
    op.execute(
        'ALTER TABLE render_manifests DROP COLUMN IF EXISTS op_row_count')
    op.execute('DROP TABLE IF EXISTS census_bodies')
