"""S1b — cross-window PDF-failed retry queue.

S1a retries a newsletter PDF fetch a few times within one scan. If it fails the
whole scan (rare, but then the email ages out of the 24h window and is never
re-fetched), the newsletter is lost forever. This queue records such emails so a
LATER scan re-fetches them — beyond the window — until the PDF succeeds or a
bounded attempt cap is hit. Never uses "skip marking processed" (that breaks the
processed_emails inner join that surfaces items).
"""
import tempfile
import shutil

from database import Database


def _db():
    d = tempfile.mkdtemp()
    return Database(db_path=d + '/t.db'), d


def test_enqueue_and_list():
    db, d = _db()
    try:
        uid = db.create_user('q@x.com', 'g-q', 'Q')
        db.enqueue_pdf_retry(uid, 'mail-1')
        db.enqueue_pdf_retry(uid, 'mail-2')
        assert set(db.list_pdf_retry(uid, max_attempts=3)) == {'mail-1', 'mail-2'}
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_enqueue_is_idempotent():
    db, d = _db()
    try:
        uid = db.create_user('q2@x.com', 'g-q2', 'Q2')
        db.enqueue_pdf_retry(uid, 'mail-1')
        db.enqueue_pdf_retry(uid, 'mail-1')   # again — must not duplicate or reset
        db.bump_pdf_retry(uid, 'mail-1')
        db.enqueue_pdf_retry(uid, 'mail-1')   # re-enqueue must not reset attempts
        assert db.list_pdf_retry(uid, max_attempts=3) == ['mail-1']
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_bump_caps_out_of_list():
    db, d = _db()
    try:
        uid = db.create_user('q3@x.com', 'g-q3', 'Q3')
        db.enqueue_pdf_retry(uid, 'mail-1')
        db.bump_pdf_retry(uid, 'mail-1')      # attempts 1
        db.bump_pdf_retry(uid, 'mail-1')      # attempts 2
        assert db.list_pdf_retry(uid, max_attempts=3) == ['mail-1']
        db.bump_pdf_retry(uid, 'mail-1')      # attempts 3 -> at cap
        assert db.list_pdf_retry(uid, max_attempts=3) == []   # excluded at cap
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_dequeue_on_success():
    db, d = _db()
    try:
        uid = db.create_user('q4@x.com', 'g-q4', 'Q4')
        db.enqueue_pdf_retry(uid, 'mail-1')
        db.dequeue_pdf_retry(uid, 'mail-1')
        assert db.list_pdf_retry(uid, max_attempts=3) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_scoped_per_user():
    db, d = _db()
    try:
        u1 = db.create_user('a@x.com', 'g-a', 'A')
        u2 = db.create_user('b@x.com', 'g-b', 'B')
        db.enqueue_pdf_retry(u1, 'mail-1')
        assert db.list_pdf_retry(u2, max_attempts=3) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---- scanner hook (_retry_failed_pdfs) --------------------------------------

class _FakeGmail:
    def __init__(self, by_id):
        self.by_id = by_id

    def _get_email_details(self, gid):
        return self.by_id.get(gid)


def _scanner(db, uid, by_id):
    from smart_scanner import SmartScanner
    s = SmartScanner.__new__(SmartScanner)
    s.db = db
    s.user_id = uid
    s.gmail = _FakeGmail(by_id)
    return s


def test_scan_enqueues_failed_and_recovers_aged_out():
    db, d = _db()
    try:
        uid = db.create_user('s@x.com', 'g-s', 'S')
        # an email that failed on a PRIOR scan is already queued + aged out
        db.enqueue_pdf_retry(uid, 'old-fail')
        # this scan's batch: one new failure, one good
        kid_emails = [
            {'id': 'new-fail', 'pdf_extraction_failed': True},
            {'id': 'good', 'pdf_extraction_failed': False},
        ]
        # the aged-out one now fetches cleanly (PDF recovered)
        gmail = {'old-fail': {'id': 'old-fail', 'pdf_extraction_failed': False,
                              'has_pdf': True, 'body': 'Reading Writing Math'}}
        s = _scanner(db, uid, gmail)
        s._retry_failed_pdfs(kid_emails)

        # new failure got queued; recovered one dequeued + added to the parse set
        assert 'new-fail' in db.list_pdf_retry(uid)
        assert 'old-fail' not in db.list_pdf_retry(uid)
        assert any(e['id'] == 'old-fail' for e in kid_emails)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_scan_bumps_still_failing_until_cap():
    db, d = _db()
    try:
        uid = db.create_user('s2@x.com', 'g-s2', 'S2')
        db.enqueue_pdf_retry(uid, 'stubborn')
        gmail = {'stubborn': {'id': 'stubborn', 'pdf_extraction_failed': True}}
        s = _scanner(db, uid, gmail)
        # three scans, each still failing -> attempts hit the cap and it drops out
        for _ in range(3):
            s._retry_failed_pdfs([])
        assert db.list_pdf_retry(uid) == []   # capped out, no longer retried
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_none_fetch_bumps_like_failure():
    """If a queued email no longer fetches (deleted on Gmail), treat it as a
    continued failure and bump — so it still ages out of the queue, never loops."""
    db, d = _db()
    try:
        uid = db.create_user('s4@x.com', 'g-s4', 'S4')
        db.enqueue_pdf_retry(uid, 'gone')
        s = _scanner(db, uid, {})        # fake gmail returns None for 'gone'
        for _ in range(3):
            s._retry_failed_pdfs([])
        assert db.list_pdf_retry(uid) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_in_batch_success_dequeues():
    db, d = _db()
    try:
        uid = db.create_user('s3@x.com', 'g-s3', 'S3')
        db.enqueue_pdf_retry(uid, 'was-failing')
        # now appears in-batch and succeeds
        kid_emails = [{'id': 'was-failing', 'pdf_extraction_failed': False}]
        s = _scanner(db, uid, {})
        s._retry_failed_pdfs(kid_emails)
        assert db.list_pdf_retry(uid) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)
