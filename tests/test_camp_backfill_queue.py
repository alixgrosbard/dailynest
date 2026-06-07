"""Resumable fleet camp backfill — a DB-backed work queue.

The fleet camp re-parse (1,289 emails) can't run as one long job: deploys restart
the worker and kill it. This queue persists per-item progress so each chunk is
small (survives the restart window) and a kill just resumes from the remaining
'pending' rows. Bounded retries so a poison item can't loop forever.
"""
import tempfile
import shutil

from database import Database


def _db():
    d = tempfile.mkdtemp()
    return Database(db_path=d + '/t.db'), d


def test_enqueue_and_counts():
    db, d = _db()
    try:
        uid = db.create_user('q@x.com', 'g-q', 'Q')
        db.enqueue_camp_backfill(uid, 'm1')
        db.enqueue_camp_backfill(uid, 'm2')
        db.enqueue_camp_backfill(uid, 'm1')   # idempotent
        c = db.camp_backfill_counts()
        assert c['pending'] == 2 and c['done'] == 0 and c['total'] == 2
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_claim_returns_pending_and_marks_done_removes_it():
    db, d = _db()
    try:
        uid = db.create_user('q2@x.com', 'g-q2', 'Q2')
        db.enqueue_camp_backfill(uid, 'm1')
        db.enqueue_camp_backfill(uid, 'm2')
        batch = db.claim_camp_backfill_batch(limit=1)
        assert len(batch) == 1
        u, g = batch[0]
        db.mark_camp_backfill(u, g, 'done')
        # next claim returns the OTHER one, not the done one
        batch2 = db.claim_camp_backfill_batch(limit=5)
        gids = {x[1] for x in batch2}
        assert g not in gids and len(gids) == 1
        assert db.camp_backfill_counts()['done'] == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_interrupted_item_is_retried_then_capped():
    """An item claimed but never marked (killed mid-chunk) is retried — but
    claim bumps attempts, so a perpetually-failing item drops out after the cap
    instead of looping forever."""
    db, d = _db()
    try:
        uid = db.create_user('q3@x.com', 'g-q3', 'Q3')
        db.enqueue_camp_backfill(uid, 'm1')
        # claim repeatedly without marking done (simulating kills)
        seen = 0
        for _ in range(10):
            b = db.claim_camp_backfill_batch(limit=5)
            if b:
                seen += 1
        # claimed at most MAX_ATTEMPTS times, then excluded
        assert 1 <= seen <= 3
        assert db.claim_camp_backfill_batch(limit=5) == []   # capped out
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_mark_error_excludes_from_pending():
    db, d = _db()
    try:
        uid = db.create_user('q4@x.com', 'g-q4', 'Q4')
        db.enqueue_camp_backfill(uid, 'm1')
        db.claim_camp_backfill_batch(limit=5)
        db.mark_camp_backfill(uid, 'm1', 'error')
        assert db.claim_camp_backfill_batch(limit=5) == []
        assert db.camp_backfill_counts()['error'] == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_reset_clears_queue():
    db, d = _db()
    try:
        uid = db.create_user('q5@x.com', 'g-q5', 'Q5')
        db.enqueue_camp_backfill(uid, 'm1')
        db.reset_camp_backfill()
        assert db.camp_backfill_counts()['total'] == 0
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_camp_emails_with_meta_for_junk_filter():
    db, d = _db()
    try:
        uid = db.create_user('q6@x.com', 'g-q6', 'Q6')
        db.add_pending_event(event_id='e1', title='First day', start_time='2026-07-01',
                             user_id=uid, source_email_id='m-evt',
                             source_sender='office@ramapocamp.com', activity_type='camp')
        db.mark_email_processed('m-reg', 'CampSpot Order Confirmation',
                                'orders@thecampspot.com', uid)
        meta = {row[0]: (row[1], row[2]) for row in db.list_camp_emails_with_meta(uid)}
        assert 'm-evt' in meta and 'm-reg' in meta
        assert meta['m-reg'][0] == 'orders@thecampspot.com'
        assert 'Order Confirmation' in meta['m-reg'][1]
    finally:
        shutil.rmtree(d, ignore_errors=True)
