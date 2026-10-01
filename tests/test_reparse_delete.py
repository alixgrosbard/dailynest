"""delete_reparse_targets — clear an email's UN-PROTECTED parser outputs so a
re-parse can replace them (2026-06-07). The re-scan-drift dedup would otherwise
keep the OLD wrong-dated row and drop the corrected one, so the backfill must
delete first. Protects what the user has acted on: confirmed / calendar-added
events, and done / dismissed items.
"""
import tempfile, shutil
from database import Database
from tests.neutral_db import session as neutral_session


def _db():
    d = tempfile.mkdtemp()
    return Database(db_path=d + '/t.db'), d


def test_deletes_unprotected_keeps_protected():
    db, d = _db()
    try:
        uid = db.create_user('rp@x.com', 'g-rp', 'RP')
        gid = 'mail-1'
        # 4 events on the same email: plain, confirmed, calendar-added, dismissed
        db.add_pending_event(event_id='e-plain', title='Camp bus #11', start_time='2026-06-08',
                             user_id=uid, source_email_id=gid, activity_type='camp')
        db.add_pending_event(event_id='e-conf', title='Confirmed thing', start_time='2026-06-10',
                             user_id=uid, source_email_id=gid)
        db.add_pending_event(event_id='e-cal', title='On calendar', start_time='2026-06-11',
                             user_id=uid, source_email_id=gid)
        db.add_pending_event(event_id='e-dis', title='Dismissed thing', start_time='2026-06-12',
                             user_id=uid, source_email_id=gid)
        with neutral_session(db) as c:
            cur = c.cursor()
            cur.execute("UPDATE pending_events SET confirmed=1 WHERE event_id='e-conf'")
            cur.execute("UPDATE pending_events SET calendar_event_id='cal123' WHERE event_id='e-cal'")
            cur.execute("UPDATE pending_events SET dismissed_at=datetime('now') WHERE event_id='e-dis'")
            c.commit()
        # an action item on the same email (un-done) + one done
        db.add_action_item(item_id='a-plain', task='Pack towels', user_id=uid, source_email_id=gid)
        db.add_action_item(item_id='a-done', task='Already did', user_id=uid, source_email_id=gid)
        with neutral_session(db) as c:
            c.execute("UPDATE action_items SET done=1 WHERE item_id='a-done'"); c.commit()

        ev_del, ac_del = db.delete_reparse_targets(uid, gid)
        assert ev_del == 1 and ac_del == 1     # only the plain, un-acted rows

        with neutral_session(db) as c:
            ids = {r[0] for r in c.execute(
                "SELECT event_id FROM pending_events WHERE user_id=?", (uid,)).fetchall()}
        assert ids == {'e-conf', 'e-cal', 'e-dis'}   # protected survive; plain gone
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_other_emails_untouched():
    db, d = _db()
    try:
        uid = db.create_user('rp2@x.com', 'g-rp2', 'RP2')
        db.add_pending_event(event_id='keep', title='Other email event', start_time='2026-06-09',
                             user_id=uid, source_email_id='other-mail')
        db.delete_reparse_targets(uid, 'mail-1')   # different email
        with neutral_session(db) as c:
            n = c.execute("SELECT COUNT(*) FROM pending_events WHERE user_id=?", (uid,)).fetchone()[0]
        assert n == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)
