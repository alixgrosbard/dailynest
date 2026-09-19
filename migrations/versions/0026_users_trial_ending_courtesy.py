"""users_trial_ending_courtesy

Splits the card_on_file COURTESY notice off the two WARNING stamps added in
0014 (2026-08-07, the eleven-account entitlement incident).

The two 0014 columns are now read as EVIDENCE by the entitlement warning
interlock, which may only stop a customer's digest if we can show we warned
her first. The card_on_file variant is not a warning — its copy says "your
digest keeps arriving exactly as it has been" — so a customer promised
continuity, whose subscription later went away, read as properly warned and
was cut off silently. Column presence cannot tell "we told you it will stop"
from "we told you it won't"; separate columns can.

entitlement_warning_evidence reads ONLY the two 0014 columns. Do not widen it
to include this one.

Landed in database.py's SQLite _init_db in the same change; this migration
mirrors it into the Postgres side so the two backends don't drift
(tests/test_schema_drift.py enforces exactly this).

See migrations/sql/0026_users_trial_ending_courtesy.sql for the DDL.

Revision ID: 0026
Revises: 0025
Create Date: 2026-08-07 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0026'
down_revision: Union[str, Sequence[str], None] = '0025'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0026_users_trial_ending_courtesy.sql')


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
    op.execute('ALTER TABLE users DROP COLUMN IF EXISTS "trial_ending_courtesy_sent_at"')
