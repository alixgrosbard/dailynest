"""Keep encrypted forwarded originals and explicitly known source mailboxes."""
from alembic import op

revision = '0047'
down_revision = '0046'
branch_labels = None
depends_on = None


def upgrade():
    # Frozen SQL: later application helper edits cannot change this migration.
    op.execute("""CREATE TABLE submitted_sources (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_id TEXT NOT NULL,
        submitting_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_kind TEXT NOT NULL CHECK (source_kind = 'forwarded_email'),
        encrypted_content TEXT NOT NULL,
        created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, source_id)
    )""")
    op.execute('CREATE INDEX idx_submitted_sources_submitter ON submitted_sources(submitting_user_id)')
    op.execute('ALTER TABLE pending_events ADD COLUMN source_mailbox_user_id TEXT')
    op.execute('ALTER TABLE action_items ADD COLUMN source_mailbox_user_id TEXT')


def downgrade():
    # Original forwarded content cannot be recreated after dropping this table.
    raise RuntimeError('Cannot discard retained item sources during downgrade')
