"""Keep child and full occurrence in the event control identity."""
from alembic import op

revision = '0049'
down_revision = '0048'
branch_labels = None
depends_on = None


def upgrade():
    op.execute('DROP INDEX IF EXISTS idx_pending_events_dedup')
    op.execute("""CREATE UNIQUE INDEX idx_pending_events_dedup ON pending_events
        (user_id, trim(replace(coalesce(start_time, ''), 'T', ' ')),
         lower(trim(coalesce(child_name, ''))),
         lower(replace(replace(replace(title, '''', ''), '"', ''), '  ', ' '))) WHERE school_calendar_key IS NULL""")


def downgrade():
    # Distinct children and times can now coexist. Restoring the old unique
    # index would either fail or require deleting legitimate parent items.
    raise RuntimeError('Cannot collapse distinct parent control identities')
