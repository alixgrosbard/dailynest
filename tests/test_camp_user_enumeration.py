"""Fleet camp backfill — enumerate camp users + their camp emails.

For the all-users/all-camps backwards scan: find every user who has at least one
camp email in pending_events (by camp activity_type or a camp-ish sender/subject),
and the distinct camp source_email_ids per user. Drives the fleet re-parse.
"""
import tempfile
import shutil

from database import Database


def _db():
    d = tempfile.mkdtemp()
    return Database(db_path=d + '/t.db'), d


def test_list_camp_users_and_email_ids():
    db, d = _db()
    try:
        u_camp = db.create_user('camp@x.com', 'g-camp', 'Camp')
        u_plain = db.create_user('plain@x.com', 'g-plain', 'Plain')

        # camp user: one camp email by activity_type, one by sender, + a non-camp
        db.add_pending_event(event_id='c1', title='First day', start_time='2026-07-01',
                             user_id=u_camp, source_email_id='m-camp1', activity_type='camp')
        db.add_pending_event(event_id='c2', title='Bus', start_time='2026-07-02',
                             user_id=u_camp, source_email_id='m-camp2',
                             source_sender='office@ramapocamp.com', activity_type='other')
        db.add_pending_event(event_id='c3', title='Dentist', start_time='2026-07-03',
                             user_id=u_camp, source_email_id='m-dentist', activity_type='medical')
        # plain user: no camp emails
        db.add_pending_event(event_id='p1', title='Soccer', start_time='2026-07-01',
                             user_id=u_plain, source_email_id='m-soccer', activity_type='sports')

        users = db.list_camp_users()
        emails = {u[1] for u in users}
        assert emails == {'camp@x.com'}                 # only the camp user
        row = next(u for u in users if u[1] == 'camp@x.com')
        assert row[0] == u_camp and row[2] == 2          # 2 distinct camp emails

        gids = set(db.list_camp_email_ids(u_camp))
        assert gids == {'m-camp1', 'm-camp2'}            # camp emails only, not dentist
        assert db.list_camp_email_ids(u_plain) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_subject_camp_match():
    db, d = _db()
    try:
        uid = db.create_user('s@x.com', 'g-s', 'S')
        db.add_pending_event(event_id='s1', title='Packing', start_time='2026-07-01',
                             user_id=uid, source_email_id='m1',
                             source_subject='Summer Camp Guide', activity_type='other')
        assert db.list_camp_email_ids(uid) == ['m1']
        assert {u[1] for u in db.list_camp_users()} == {'s@x.com'}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_zero_event_camp_emails_are_included():
    """The key fix: a camp email that produced NO event (only in
    processed_emails) — e.g. a 'CampSpot Order Confirmation' — must still be
    selected for re-parse. The old pending_events-only selection skipped it."""
    db, d = _db()
    try:
        uid = db.create_user('z@x.com', 'g-z', 'Z')
        # produced an event -> in pending_events
        db.add_pending_event(event_id='e1', title='First day', start_time='2026-07-01',
                             user_id=uid, source_email_id='m-evt', activity_type='camp')
        # produced NOTHING -> only in processed_emails (camp sender + subject)
        db.mark_email_processed('m-reg', 'CampSpot Order Confirmation',
                                'orders@thecampspot.com', uid)
        # a non-camp scanned email -> excluded
        db.mark_email_processed('m-dentist', 'Cleaning reminder',
                                'office@dentalcare.com', uid)

        gids = set(db.list_camp_email_ids(uid))
        assert 'm-evt' in gids          # event-producing camp email (old behavior)
        assert 'm-reg' in gids          # zero-event camp email (the fix)
        assert 'm-dentist' not in gids  # non-camp stays out

        # and a user with ONLY a zero-event camp email still shows up fleet-wide
        u2 = db.create_user('z2@x.com', 'g-z2', 'Z2')
        db.mark_email_processed('m2-reg', 'Future Stars registration',
                                'orders@thecampspot.com', u2)
        emails = {u[1] for u in db.list_camp_users()}
        assert 'z2@x.com' in emails
    finally:
        shutil.rmtree(d, ignore_errors=True)
