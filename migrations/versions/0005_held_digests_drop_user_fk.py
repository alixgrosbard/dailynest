"""held_digests_drop_user_fk

Drops the (decorative-in-SQLite, actively-broken-in-Postgres) FK on
held_digests.user_id -> users.id. Three call sites (record_pause_alert,
record_contract_alert, record_contract_alert_suppressed) write the literal
sentinel 'system' as user_id for fleet-wide throttle markers with no
corresponding users row — a permanent pattern, not a one-time historical
orphan. See migrations/sql/0005_held_digests_drop_user_fk.sql for the full
rationale.

Revision ID: 0005
Revises: 0004
Create Date: 2026-07-21 00:15:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0005_held_digests_drop_user_fk.sql')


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
    op.execute(
        'ALTER TABLE held_digests ADD CONSTRAINT held_digests_user_id_fkey '
        'FOREIGN KEY (user_id) REFERENCES users(id)'
    )
