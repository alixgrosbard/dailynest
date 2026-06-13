"""CAMP-SEASON LOOKBACK — one-time wider-window rescan to recover the last
couple weeks of initial camp-guide emails the daily 24h scan never saw.

The founder's question: "do we need a lookback to make sure we got the last 2
weeks of initial camp emails? Most camps sent parent-guides with important
dates the last couple weeks." Yes — the daily scan is only 24h, so a camp guide
that arrived weeks ago was never ingested, camp detection never saw it, and its
first-day/forms-due dates were never extracted.

These tests cover the pure orchestration (camp_lookback.py): the DRY-RUN
accounting (what's in the window, what's NEW vs already-processed, which NEW
mail looks like camp), the EXECUTE wiring (scan -> detect -> the camp dates land
in pending_events), the exactly-once claim, the day clamp, and that DRY-RUN
persists nothing. Gmail + Anthropic are injected as fakes so the orchestration
is exercised offline.
"""
import os
import sys
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import camp_lookback


# --------------------------------------------------------------------------
# fixtures / helpers (mirror tests/test_recall_review.py conventions)
# --------------------------------------------------------------------------

def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'camp_lookback_test.db')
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


def _mk_processed(db, uid, gmail_id, sender, subject):
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO processed_emails (email_id, user_id, sender, subject) "
            "VALUES (?, ?, ?, ?)",
            (gmail_id, uid, sender, subject))
        conn.commit()


class _FakeScanner:
    """Stands in for SmartScanner. _fetch_email_metadata returns a fixed
    window (no persistence — like the real metadata fetch) and records the
    hours_back it was asked for."""
    def __init__(self, window):
        self._window = window
        self.last_hours_back = None

    def _fetch_email_metadata(self, hours_back):
        self.last_hours_back = hours_back
        return list(self._window)


# --------------------------------------------------------------------------
# DRY-RUN accounting — what's in the window, what's NEW, what looks like camp
# --------------------------------------------------------------------------

class TestDryRun:
    def test_reports_window_and_new_count(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        # g_old already processed (a daily scan saw it); g_new never seen.
        _mk_processed(db, uid, 'g_old', 'office@ramapocamp.com', 'old')
        scanner = _FakeScanner([
            {'id': 'g_old', 'sender': 'office@ramapocamp.com', 'subject': 'old'},
            {'id': 'g_new', 'sender': 'office@ramapocamp.com',
             'subject': 'Welcome to camp — parent guide & first day'},
        ])
        rep = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=False)
        assert rep['window_days'] == 21
        assert scanner.last_hours_back == 21 * 24
        assert rep['emails_in_window'] == 2
        assert rep['new_would_ingest'] == 1
        assert rep['executed'] is False

    def test_flags_camp_looking_new_mail(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        scanner = _FakeScanner([
            {'id': 'c1', 'sender': 'office@ramapocamp.com',
             'subject': 'Parent guide: first day of camp June 23'},
            {'id': 'm1', 'sender': 'deals@retailer.com',
             'subject': '50% off sitewide this weekend'},
        ])
        rep = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=False)
        camp_ids = {c['gmail_id'] for c in rep['candidate_camp_emails']}
        assert 'c1' in camp_ids        # camp .com sender, camp wording
        assert 'm1' not in camp_ids    # plain marketing not a camp candidate

    def test_dry_run_persists_nothing(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        scanner = _FakeScanner([
            {'id': 'c1', 'sender': 'office@ramapocamp.com',
             'subject': 'Welcome to camp — first day of camp'},
        ])
        # Spy detect_runner / scan_runner that would mutate if called.
        called = {'scan': 0, 'detect': 0}

        def _scan_runner(_uid, hours_back):
            called['scan'] += 1
            return {'events_persisted': 5}

        def _detect_runner(_uid):
            called['detect'] += 1
            return 3

        rep = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=False,
            scan_runner=_scan_runner, detect_runner=_detect_runner)
        # Nothing ran the ingest / detect side-effects on a dry run.
        assert called == {'scan': 0, 'detect': 0}
        assert rep['events_persisted'] == 0
        # No detected_camps, no pending_events written.
        with db._connection() as conn:
            n_camps = conn.execute(
                "SELECT COUNT(*) FROM detected_camps WHERE user_id=?",
                (uid,)).fetchone()[0]
            n_ev = conn.execute(
                "SELECT COUNT(*) FROM pending_events WHERE user_id=?",
                (uid,)).fetchone()[0]
        assert n_camps == 0
        assert n_ev == 0
        # The claim was NOT consumed by a dry run (so execute can still run).
        assert db.claim_code_test_send(
            f'camp-lookback:{uid}:v1', 'parent@example.com') is True


# --------------------------------------------------------------------------
# EXECUTE wiring — a 10-day-old camp guide gets ingested, detected, dated
# --------------------------------------------------------------------------

class TestExecute:
    def test_execute_runs_scan_then_detect(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        scanner = _FakeScanner([
            {'id': 'c1', 'sender': 'office@ramapocamp.com',
             'subject': 'Welcome to camp — first day of camp June 23'},
        ])
        order = []

        def _scan_runner(_uid, hours_back):
            order.append(('scan', hours_back))
            # Simulate the real initial-scan ingesting the new camp guide +
            # extracting its dates into pending_events.
            with db._connection() as conn:
                conn.execute(
                    "INSERT INTO pending_events "
                    "(event_id, user_id, title, start_time, source_sender, "
                    " source_subject) VALUES (?, ?, ?, ?, ?, ?)",
                    (str(uuid.uuid4()), _uid, 'First day of camp',
                     '2026-06-23T09:00:00', 'office@ramapocamp.com',
                     'Welcome to camp'))
                conn.commit()
            return {'emails_scanned': 1, 'events_persisted': 1,
                    'action_items_persisted': 0}

        def _detect_runner(_uid):
            order.append(('detect', None))
            db.upsert_detected_camp(_uid, 'ramapocamp.com',
                                    camp_name='Ramapo Camp', confidence=0.9)
            return 1

        rep = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=True,
            scan_runner=_scan_runner, detect_runner=_detect_runner)

        # Scan happened BEFORE detect (detect needs the richer history).
        assert [o[0] for o in order] == ['scan', 'detect']
        assert order[0][1] == 21 * 24       # the wider window was passed
        assert rep['executed'] is True
        assert rep['events_persisted'] == 1
        assert rep['camps_detected'] == 1
        # The camp guide's date landed in pending_events.
        with db._connection() as conn:
            ev = conn.execute(
                "SELECT title, start_time FROM pending_events WHERE user_id=?",
                (uid,)).fetchone()
            cn = conn.execute(
                "SELECT COUNT(*) FROM detected_camps WHERE user_id=?",
                (uid,)).fetchone()[0]
        assert ev is not None and ev[0] == 'First day of camp'
        assert cn == 1

    def test_already_processed_mail_not_recounted_as_new(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _mk_processed(db, uid, 'g_old', 'office@ramapocamp.com', 'seen')
        scanner = _FakeScanner([
            {'id': 'g_old', 'sender': 'office@ramapocamp.com', 'subject': 'seen'},
        ])
        rep = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=False)
        assert rep['new_would_ingest'] == 0


# --------------------------------------------------------------------------
# exactly-once claim
# --------------------------------------------------------------------------

class TestClaim:
    def test_execute_claims_exactly_once(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        scanner = _FakeScanner([])
        runs = {'n': 0}

        def _scan_runner(_uid, hours_back):
            runs['n'] += 1
            return {'events_persisted': 0}

        r1 = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=True,
            scan_runner=_scan_runner, detect_runner=lambda u: 0)
        r2 = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=21, execute=True,
            scan_runner=_scan_runner, detect_runner=lambda u: 0)
        assert r1['executed'] is True
        assert r2['executed'] is False        # claim already consumed
        assert r2.get('skipped_reason') == 'already_done'
        assert runs['n'] == 1                  # scan ran exactly once


# --------------------------------------------------------------------------
# day clamp
# --------------------------------------------------------------------------

class TestClamp:
    def test_clamps_to_max(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        scanner = _FakeScanner([])
        rep = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=9999, execute=False)
        assert rep['window_days'] == camp_lookback.MAX_LOOKBACK_DAYS
        assert scanner.last_hours_back == camp_lookback.MAX_LOOKBACK_DAYS * 24

    def test_default_and_floor(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        scanner = _FakeScanner([])
        rep_default = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=None, execute=False)
        assert rep_default['window_days'] == camp_lookback.DEFAULT_LOOKBACK_DAYS
        rep_floor = camp_lookback.lookback_for_user(
            db, uid, scanner=scanner, days=0, execute=False)
        assert rep_floor['window_days'] >= 1


# --------------------------------------------------------------------------
# pure camp-candidate classifier
# --------------------------------------------------------------------------

class TestLooksLikeCamp:
    def test_camp_sender(self):
        assert camp_lookback._looks_like_camp(
            'office@ramapocamp.com', 'summer schedule')

    def test_camp_wording_generic_sender(self):
        assert camp_lookback._looks_like_camp(
            'noreply@constantcontact.com',
            'Parent handbook: first day of camp & packing list')

    def test_plain_marketing_not_camp(self):
        assert not camp_lookback._looks_like_camp(
            'deals@retailer.com', '50% off sitewide this weekend')
