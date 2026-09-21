"""digest_parents_drop_recipient_fk

Drops the FK on digest_parents.recipient_id -> digest_recipients.id.
delete_recipient never cleans up the digest_parents row
ensure_recipient_parent created, which is silently harmless under
SQLite's unenforced FK but raises a real ForeignKeyViolation under
Postgres. Second instance of the §2.20 class (first was
held_digests.user_id). See
migrations/sql/0006_digest_parents_drop_recipient_fk.sql for the full
rationale.

Revision ID: 0006
Revises: 0005
Create Date: 2026-07-21 01:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0006_digest_parents_drop_recipient_fk.sql')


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
        'ALTER TABLE digest_parents ADD CONSTRAINT '
        'digest_parents_recipient_id_fkey FOREIGN KEY (recipient_id) '
        'REFERENCES digest_recipients(id)'
    )
