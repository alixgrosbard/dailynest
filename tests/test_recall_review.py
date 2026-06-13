"""PROACTIVE RECALL — drop-review + coverage + recover.

Two complementary nets ensuring we pick up the right emails (esp. missed
camp emails):

  A. DROP REVIEW   — read our own capture_log, flag dropped emails that LOOK
                     school/camp/activity (classifier false-negatives), and
                     optionally RECOVER them (clear processed_emails so the
                     next scan re-ingests).
  B. COVERAGE CHECK — for each child's registered camp/school, did ANY matching
                     mail come through? Reuses digest_qa_checks.check_camp_coverage.
                     Also the inverse: senders we see a lot but always drop.

These are pure functions where possible (offline-testable) + a thin db glue.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import recall_review


# --------------------------------------------------------------------------
# A. flag_drop — the pure false-negative classifier
# --------------------------------------------------------------------------

class TestFlagDrop:
    def test_camp_dot_com_sender_flagged(self):
        # A dropped email from a camp .com sender is a likely false negative.
        why = recall_review.flag_drop(
            sender='office@ramapocamp.com',
            subject='Welcome to the summer',
            camp_forms=set(), kid_names=set())
        assert why  # truthy reason string
        assert 'camp' in why.lower() or 'sender' in why.lower()

    def test_registered_camp_token_in_subject_flagged(self):
        why = recall_review.flag_drop(
            sender='news@somevendor.com',
            subject='Spring Lake Day Camp packing list',
            camp_forms={'springlakedaycamp'}, kid_names=set())
        assert why
        assert 'registered' in why.lower()

    def test_school_edu_sender_flagged(self):
        why = recall_review.flag_drop(
            sender='principal@lincoln.edu',
            subject='Field day reminder',
            camp_forms=set(), kid_names=set())
        assert why

    def test_kid_first_name_in_subject_flagged(self):
        why = recall_review.flag_drop(
            sender='coach@randomdomain.com',
            subject="Lyla's soccer practice moved",
            camp_forms=set(), kid_names={'lyla'})
        assert why
        assert 'lyla' in why.lower() or 'name' in why.lower()

    def test_plain_marketing_not_flagged(self):
        why = recall_review.flag_drop(
            sender='deals@retailer.com',
            subject='50% off sitewide this weekend only',
            camp_forms=set(), kid_names={'lyla'})
        assert not why

    def test_short_kid_name_not_substring_falsely(self):
        # A 2-char kid name must not match random substrings (e.g. "Bo" in "Book").
        why = recall_review.flag_drop(
            sender='deals@retailer.com',
            subject='Book your weekend getaway',
            camp_forms=set(), kid_names={'bo'})
        assert not why


# --------------------------------------------------------------------------
# A. review_drops — reads capture_log, returns flagged misses
# --------------------------------------------------------------------------

class _MemDB:
    """In-memory-ish wrapper over a real Database pointed at a temp sqlite file.
    Built per-test by the fixture below."""


def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'recall_test.db')
    # reimport-safe: Database reads DATABASE_PATH at construction
    from database import Database
    return Database()


def _mk_user(db, email='parent@example.com'):
    uid = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES (?, ?, ?, 1)",
            (uid, email, 'g-' + uid))
        conn.commit()
    return uid


def _mk_child(db, uid, name, camp=None, school=None):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO children (id, user_id, name, camp, school) "
            "VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), uid, name, camp, school))
        conn.commit()


def _log_drop(db, uid, gmail_id, sender, subject, tier='marketing', reason='promo'):
    db.log_capture(str(uuid.uuid4()), uid, gmail_id, sender, subject,
                   'dropped', tier=tier, reason=reason)


def _mk_processed(db, uid, gmail_id, sender, subject):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO processed_emails (email_id, user_id, sender, subject) "
            "VALUES (?, ?, ?, ?)",
            (gmail_id, uid, sender, subject))
        conn.commit()


class TestReviewDrops:
    def test_dropped_camp_email_is_flagged(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _mk_child(db, uid, 'Lyla', camp='Ramapo Country Day Camp')
        _log_drop(db, uid, 'g1', 'office@ramapocamp.com', 'Summer schedule')
        _log_drop(db, uid, 'g2', 'deals@retailer.com', '50% off everything')

        flags = recall_review.review_drops(db, uid, days=30)
        ids = {f['gmail_id'] for f in flags}
        assert 'g1' in ids        # camp .com sender flagged
        assert 'g2' not in ids    # plain marketing not flagged

    def test_registered_camp_token_match(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _mk_child(db, uid, 'Max', camp='Spring Lake Day Camp')
        _log_drop(db, uid, 'g3', 'noreply@constantcontact.com',
                  'Spring Lake Day Camp — forms due Friday')
        flags = recall_review.review_drops(db, uid, days=30)
        assert any(f['gmail_id'] == 'g3' for f in flags)

    def test_llm_confirm_can_veto_a_flag(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _mk_child(db, uid, 'Lyla', camp='Ramapo Country Day Camp')
        _log_drop(db, uid, 'g1', 'office@ramapocamp.com', 'Summer schedule')

        def _no(sender, subject):
            return False  # AI says "not about a kid"

        flags = recall_review.review_drops(db, uid, days=30, llm_call=_no)
        assert flags == []

    def test_llm_confirm_keeps_a_yes(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _mk_child(db, uid, 'Lyla', camp='Ramapo Country Day Camp')
        _log_drop(db, uid, 'g1', 'office@ramapocamp.com', 'Summer schedule')

        flags = recall_review.review_drops(db, uid, days=30,
                                           llm_call=lambda s, j: True)
        assert any(f['gmail_id'] == 'g1' for f in flags)


# --------------------------------------------------------------------------
# RECOVER — clear processed_emails so the next scan re-ingests
# --------------------------------------------------------------------------

class TestRecover:
    def test_recover_clears_processed_state(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _mk_processed(db, uid, 'g1', 'office@ramapocamp.com', 'Summer schedule')
        _mk_processed(db, uid, 'g2', 'deals@retailer.com', 'sale')

        n = db.forget_processed_email_ids(uid, ['g1'])
        assert n == 1
        with db._connection() as conn:
            rows = conn.execute(
                "SELECT email_id FROM processed_emails WHERE user_id=?",
                (uid,)).fetchall()
        remaining = {r[0] for r in rows}
        assert 'g1' not in remaining
        assert 'g2' in remaining   # untouched

    def test_recover_no_ids_is_noop(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        assert db.forget_processed_email_ids(uid, []) == 0


# --------------------------------------------------------------------------
# B. coverage_report — camp/school we may be missing + always-dropped senders
# --------------------------------------------------------------------------

class TestCoverageReport:
    def test_camp_on_file_no_mail_flags_gap(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'cov@example.com')
        _mk_child(db, uid, 'Lyla', camp='Ramapo Country Day Camp')
        # No ingested events/processed mail about Ramapo at all.
        rep = recall_review.coverage_report(db, uid, days=60)
        gaps = rep['camp_coverage_gaps']
        assert any('ramapo' in (g.get('message', '') + g.get('camp', '')).lower()
                   for g in gaps)

    def test_camp_with_ingested_mail_no_gap(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'cov2@example.com')
        _mk_child(db, uid, 'Lyla', camp='Ramapo Country Day Camp')
        # An ingested event about Ramapo, attributed to Lyla.
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO pending_events "
                "(event_id, user_id, title, start_time, child_name, "
                " source_sender, source_subject) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), uid, 'Ramapo first day of camp',
                 '2026-06-20T09:00:00', 'Lyla',
                 'office@ramapocamp.com', 'First day'))
            conn.commit()
        rep = recall_review.coverage_report(db, uid, days=60)
        assert rep['camp_coverage_gaps'] == []

    def test_always_dropped_sender_flagged(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'drop@example.com')
        # Same sender dropped many times, never captured.
        for i in range(5):
            _log_drop(db, uid, f'd{i}', 'updates@schoolnews.org',
                      f'Newsletter {i}', tier='marketing')
        rep = recall_review.coverage_report(db, uid, days=60)
        senders = {s['sender'] for s in rep['always_dropped_senders']}
        assert 'updates@schoolnews.org' in senders

    def test_sender_with_a_capture_not_always_dropped(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'mix@example.com')
        for i in range(4):
            _log_drop(db, uid, f'd{i}', 'mixed@vendor.com', f'n{i}')
        db.log_capture(str(uuid.uuid4()), uid, 'c1', 'mixed@vendor.com',
                       'good one', 'captured', tier='keyword')
        rep = recall_review.coverage_report(db, uid, days=60)
        senders = {s['sender'] for s in rep['always_dropped_senders']}
        assert 'mixed@vendor.com' not in senders

    # --- DETECTED-camp coverage (the switch off the empty children.camp field) -
    def test_detected_camp_with_dropped_mail_flags_gap(self, tmp_path):
        # The 99% case: NO camp on file, but we DETECTED a camp from the inbox,
        # and its recent mail is being DROPPED. coverage_report must flag it.
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'det@example.com')  # no children at all
        db.upsert_detected_camp(uid, 'mail.campminder.com',
                                camp_name='Ramapo Country Day Camp',
                                confidence=0.9)
        for i in range(2):
            _log_drop(db, uid, f'd{i}', 'office@mail.campminder.com',
                      f'Camp update {i}')
        rep = recall_review.coverage_report(db, uid, days=60)
        det = rep['detected_camp_gaps']
        assert any('campminder.com' in g.get('domain', '') for g in det)
        assert any(g.get('dropped', 0) >= 1 for g in det)

    def test_detected_camp_all_captured_no_gap(self, tmp_path):
        # Detected camp whose mail is being CAPTURED -> no gap.
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'det2@example.com')
        db.upsert_detected_camp(uid, 'mail.campminder.com',
                                camp_name='Ramapo', confidence=0.9)
        db.log_capture(str(uuid.uuid4()), uid, 'c1', 'office@mail.campminder.com',
                       'Welcome', 'captured', tier='camp_detected')
        rep = recall_review.coverage_report(db, uid, days=60)
        assert rep['detected_camp_gaps'] == []

    def test_registered_camp_still_works_alongside_detected(self, tmp_path):
        # Registered camp gap still surfaces (detection is PRIMARY, registered
        # stays as an additional source).
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'both@example.com')
        _mk_child(db, uid, 'Lyla', camp='Ramapo Country Day Camp')
        rep = recall_review.coverage_report(db, uid, days=60)
        gaps = rep['camp_coverage_gaps']
        assert any('ramapo' in (g.get('message', '') + g.get('camp', '')).lower()
                   for g in gaps)


# --------------------------------------------------------------------------
# C. recall_rescan — wider window re-scan; reports newly-capturable mail
# --------------------------------------------------------------------------

class _FakeScanner:
    """Returns a fixed kid-related email list for a given hours_back, and
    records the window it was asked to scan."""
    def __init__(self, kid_emails):
        self._kid_emails = kid_emails
        self.last_hours_back = None

    def scan(self, hours_back=24):
        self.last_hours_back = hours_back
        return list(self._kid_emails)


class TestRecallRescan:
    def test_wider_window_reports_only_unprocessed(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'rescan@example.com')
        # g_old already processed (dedup); g_new not yet processed.
        _mk_processed(db, uid, 'g_old', 'office@ramapocamp.com', 'old one')
        scanner = _FakeScanner([
            {'id': 'g_old', 'sender': 'office@ramapocamp.com', 'subject': 'old one'},
            {'id': 'g_new', 'sender': 'office@ramapocamp.com', 'subject': 'first day'},
        ])
        rep = recall_review.recall_rescan(scanner, db, uid, days=35)
        assert scanner.last_hours_back == 35 * 24      # wider window
        ids = {e['gmail_id'] for e in rep['newly_capturable']}
        assert 'g_new' in ids          # forgotten/new mail surfaces
        assert 'g_old' not in ids      # already-processed not re-surfaced

    def test_clamps_days_to_safe_range(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db, 'clamp@example.com')
        scanner = _FakeScanner([])
        recall_review.recall_rescan(scanner, db, uid, days=9999)
        assert scanner.last_hours_back <= 90 * 24      # capped at 90 days
