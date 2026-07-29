"""digest_recipient_optout_provenance

Recipient self-serve unsubscribe (2026-07-29). Adds unsubscribed_at +
unsubscribe_source to digest_recipients: WHEN a recipient row went inactive
and WHO turned it off ('self' via the tokenized link, 'admin' via
/admin/recipient/unsubscribe).

The source is load-bearing. The account holder is notified on a SELF removal
only; firing that email for a support-initiated removal would tell a holder
someone acted when they did not. These landed in database.py's SQLite _init_db
in the same change; this migration mirrors them into the Postgres side so the
two backends don't drift (the same schema-drift class 0002 was created to
close).

See migrations/sql/0010_digest_recipient_optout_provenance.sql for the DDL.

Revision ID: 0010
Revises: 0009
Create Date: 2026-07-29 00:00:00.000000

"""
import os
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SQL_PATH = os.path.join(os.path.dirname(__file__), '..', 'sql',
                         '0010_digest_recipient_optout_provenance.sql')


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
    for col in ('unsubscribe_source', 'unsubscribed_at'):
        op.execute(f'ALTER TABLE digest_recipients DROP COLUMN IF EXISTS "{col}"')
