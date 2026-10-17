"""Shadow-mode storage contract (Phase 2): a 'shadow' learned-marketing row is
VISIBLE (audit) but NEVER consumed (only 'active' suppresses), and activate
promotes it WITHOUT clobbering its accrued stats."""
import os, tempfile
import pytest
from tests.neutral_db import session as neutral_session
from tests.neutral_db import ensure_user as neutral_ensure_user


@pytest.fixture()
def db():
    os.environ['DATABASE_PATH'] = tempfile.mktemp(suffix='.db')
    from database import Database
    return Database()


def test_shadow_row_is_not_consumed_but_is_listed(db):
    db.upsert_learned_marketing_sender(
        'roundup.org', status='shadow', score=7, reason='structure-only',
        family_events=8, user_count=1, user_id='user-1')
    # NOT active -> never suppresses a scan/render.
    assert 'roundup.org' not in db.get_active_marketing_domains('user-1')
    assert 'roundup.org' not in db.get_cleared_marketing_domains('user-1')
    # ...but visible in the audit list for review.
    assert any(r['domain'] == 'roundup.org' and r['status'] == 'shadow'
               for r in db.list_learned_marketing_senders())


def test_activate_promotes_shadow_and_preserves_stats(db):
    db.upsert_learned_marketing_sender(
        'roundup.org', status='shadow', score=7, reason='structure-only',
        family_events=8, user_count=3, user_id='user-1')
    n = db.activate_marketing_sender('roundup.org', reason='reviewed ok', user_id='user-1')
    assert n == 1
    assert 'roundup.org' in db.get_active_marketing_domains('user-1')
    assert 'roundup.org' not in db.get_active_marketing_domains('user-2')
    row = next(r for r in db.list_learned_marketing_senders()
               if r['domain'] == 'roundup.org')
    assert row['status'] == 'active'
    assert row['score'] == 7            # stats preserved, not zeroed
    assert row['family_events'] == 8
    assert 'activated' in (row['reason'] or '')


def test_activate_unknown_domain_is_noop(db):
    # Never invents an active row from nothing — must be surfaced (shadow) first.
    assert db.activate_marketing_sender('never-seen.org', user_id='user-1') == 0
    assert 'never-seen.org' not in db.get_active_marketing_domains('user-1')


def test_activate_never_resurrects_a_cleared_sender(db):
    # C2 fix: 'cleared' is sticky/exonerated. A stray activate link (or typo)
    # must NOT flip a deliberately-kept sender (PJ Library / Piedmont) back to
    # blocked. It stays cleared and activate is a no-op.
    db.clear_marketing_sender('piedmonteducationfoundation.ccsend.com',
                              reason='founder keeps school foundation',
                              user_id='user-1')
    n = db.activate_marketing_sender(
        'piedmonteducationfoundation.ccsend.com', user_id='user-1')
    assert n == 0
    assert 'piedmonteducationfoundation.ccsend.com' not in db.get_active_marketing_domains('user-1')
    assert 'piedmonteducationfoundation.ccsend.com' in db.get_cleared_marketing_domains('user-1')


def test_dismiss_count_is_distinct_users_not_rows(db):
    # C1 fix: two dismisses from the SAME user is ONE corroborating user, not two,
    # so it can't masquerade as multi-user consensus and auto-enforce.
    import uuid
    from marketing_learner import aggregate_sender_stats
    uid = str(uuid.uuid4())
    with neutral_session(db) as c:
        neutral_ensure_user(c, uid)   # Postgres enforces the users foreign key
        # the sender must appear in pending_events to get a stats slot at all
        for i in range(4):
            c.execute(
                """INSERT INTO pending_events
                   (event_id, user_id, title, child_name, source_sender,
                    source_email_id, start_time, created_at)
                   VALUES (?,?,?,?,?,?,?, datetime('now'))""",
                (str(uuid.uuid4()), uid, f'Event {i}', 'Family',
                 '"Blast" <hi@blastnews.org>', f'EM{i}', '2026-07-01'))
        for i in range(2):  # SAME user dismisses twice
            c.execute(
                """INSERT INTO dismiss_signals (user_id, item_kind, item_id, sender_domain)
                   VALUES (?, 'event', ?, 'blastnews.org')""",
                (uid, str(uuid.uuid4())))
        c.commit()
    stats = {s['domain']: s for s in aggregate_sender_stats(db)}
    assert stats['blastnews.org']['dismiss_count'] == 1  # distinct users, not 2 rows
