"""Scanner -> capture_log wiring + prune + recall-net end-to-end.

The recall drop-review net (recall_review.review_drops) reads capture_log.
Before this wiring the scanner never called db.log_capture(), so Net A was
dark in prod. These tests pin:

  1. Each deterministic cascade exit logs the right verdict + tier label.
  2. The AI tier (needs_classification) logs captured/dropped per the AI result.
  3. A logging failure NEVER breaks classification (fail-open).
  4. No double-logging (one verdict per email per scan).
  5. The CAPTURE_LOG_ENABLED kill switch suppresses all writes.
  6. Pruning keeps <= the per-user window.
  7. End-to-end: scanner over a dropped camp .com sender -> capture_log gets
     the dropped row -> recall_review.review_drops flags it.
"""
import os
import sys
import uuid
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from smart_scanner import SmartScanner
import smart_scanner as ss_mod


# --------------------------------------------------------------------------
# fixtures
# --------------------------------------------------------------------------

@pytest.fixture
def mock_gmail():
    gmail = MagicMock()
    gmail.service = MagicMock()
    return gmail


def _fresh_db(tmp_path):
    os.environ['DATABASE_PATH'] = str(tmp_path / 'capture_wiring.db')
    from database import Database
    return Database()


def _mk_user(db, email='parent@example.com'):
    uid = str(uuid.uuid4())
    with db._connection() as conn:
        conn.execute(
            "INSERT INTO users (id, email, google_id, is_active) "
            "VALUES (?, ?, ?, 1)", (uid, email, 'g-' + uid))
        conn.commit()
    return uid


@pytest.fixture
def scanner_with_db(mock_gmail, tmp_path):
    """SmartScanner wired to a real temp DB + a user, Anthropic patched."""
    db = _fresh_db(tmp_path)
    uid = _mk_user(db)
    with patch("smart_scanner.anthropic") as mock_anthropic_module:
        mock_client = MagicMock()
        mock_anthropic_module.Anthropic.return_value = mock_client
        s = SmartScanner(gmail_client=mock_gmail, user_id=uid, db=db)
        s.client = mock_client
        yield s, db, uid


def _email(eid, sender, subject='', snippet='', labels=None):
    e = {'id': eid, 'sender': sender, 'subject': subject, 'snippet': snippet}
    if labels is not None:
        e['labelIds'] = labels
    return e


def _capture_enabled():
    # Ensure default-ON env for these tests (no explicit kill switch).
    os.environ.pop('CAPTURE_LOG_ENABLED', None)


# --------------------------------------------------------------------------
# 1. cascade exits log the right verdict + tier (parametrized)
# --------------------------------------------------------------------------

class TestCascadeVerdicts:
    """Run _keyword_pre_filter then flush, and assert the row recorded for the
    single email has the expected verdict + tier label."""

    def _run(self, scanner, db, uid, email):
        _capture_enabled()
        auto, remaining = scanner._keyword_pre_filter([email])
        # scan() finalizes the AI tier + flushes; for the deterministic tiers
        # nothing remains, so flush directly with no AI captures.
        scanner._flush_capture_log(kid_related_ids=set())
        return db.get_capture_log_for_user(uid)

    def test_tier0_user_block(self, scanner_with_db):
        s, db, uid = scanner_with_db
        db.block_domain(uid, 'blocked.com')
        rows = self._run(s, db, uid, _email('e0', 'x@blocked.com', 'hi'))
        assert len(rows) == 1
        assert rows[0]['verdict'] == 'dropped'
        assert rows[0]['tier'] == 'user_block'

    def test_tier2_vendor_denylist(self, scanner_with_db):
        s, db, uid = scanner_with_db
        denylisted = sorted(s.EXCLUDE_SENDER_DOMAINS)[0]
        rows = self._run(s, db, uid, _email('e2', f'noreply@{denylisted}', 'hi'))
        assert rows[0]['verdict'] == 'dropped'
        assert rows[0]['tier'] == 'vendor_denylist'

    def test_camp_recall_capture(self, scanner_with_db):
        s, db, uid = scanner_with_db
        rows = self._run(s, db, uid,
                         _email('ec', 'office@ramapocamp.com',
                                'Camp summer schedule'))
        assert rows[0]['verdict'] == 'captured'
        assert rows[0]['tier'] == 'camp_recall'

    def test_tier4_keyword_capture(self, scanner_with_db):
        s, db, uid = scanner_with_db
        rows = self._run(s, db, uid,
                         _email('e4', 'teacher@randomschool123.org',
                                'Permission slip for field trip'))
        assert rows[0]['verdict'] == 'captured'
        assert rows[0]['tier'] == 'keyword'

    def test_category_promotions_reaches_ai_not_pre_dropped(self, scanner_with_db):
        """The retired Tier 6 promo hard-suppress used to drop a
        CATEGORY_PROMOTIONS email pre-AI (verdict dropped, tier promotions).
        It's gone as of 2026-07-27: the email now reaches the AI classifier and
        its capture-log verdict is finalized against the AI's decision. Here the
        AI rejects it, so the terminal tier is ai_not_kid_related, not
        promotions."""
        s, db, uid = scanner_with_db
        _capture_enabled()
        e = _email('e6', 'deals@boutique.com', 'Hello there',
                   labels=['CATEGORY_PROMOTIONS'])
        auto, remaining = s._keyword_pre_filter([e])
        assert remaining and remaining[0]['id'] == 'e6'
        assert 'e6' not in auto
        s._flush_capture_log(kid_related_ids=set())
        rows = db.get_capture_log_for_user(uid)
        assert rows[0]['verdict'] == 'dropped'
        assert rows[0]['tier'] == 'ai_not_kid_related'

    def test_ai_kid_related_capture(self, scanner_with_db):
        s, db, uid = scanner_with_db
        _capture_enabled()
        e = _email('eai', 'unknown@example.com', 'Something ambiguous')
        auto, remaining = s._keyword_pre_filter([e])
        assert remaining and remaining[0]['id'] == 'eai'
        s._flush_capture_log(kid_related_ids={'eai'})
        rows = db.get_capture_log_for_user(uid)
        assert rows[0]['verdict'] == 'captured'
        assert rows[0]['tier'] == 'ai_kid_related'

    def test_ai_not_kid_related_drop(self, scanner_with_db):
        s, db, uid = scanner_with_db
        _capture_enabled()
        e = _email('eai2', 'unknown@example.com', 'Something ambiguous')
        s._keyword_pre_filter([e])
        s._flush_capture_log(kid_related_ids=set())
        rows = db.get_capture_log_for_user(uid)
        assert rows[0]['verdict'] == 'dropped'
        assert rows[0]['tier'] == 'ai_not_kid_related'


# --------------------------------------------------------------------------
# 2. fail-open: a logging failure must NOT break classification
# --------------------------------------------------------------------------

class TestFailOpen:
    def test_log_capture_raises_does_not_break_classify(self, scanner_with_db):
        s, db, uid = scanner_with_db
        _capture_enabled()
        db.log_capture = MagicMock(side_effect=RuntimeError("boom"))
        db.log_captures_batch = MagicMock(side_effect=RuntimeError("boom"))
        e = _email('efail', 'teacher@school.org',
                   'Permission slip field trip')
        auto, remaining = s._keyword_pre_filter([e])
        # classification still works
        assert auto == ['efail']
        # flush must swallow the error
        s._flush_capture_log(kid_related_ids=set())  # should not raise


# --------------------------------------------------------------------------
# 3. no double-log
# --------------------------------------------------------------------------

class TestNoDoubleLog:
    def test_one_row_per_email_per_scan(self, scanner_with_db):
        s, db, uid = scanner_with_db
        _capture_enabled()
        emails = [
            _email('a', 'office@ramapocamp.com', 'Camp schedule'),
            _email('b', 'teacher@school.org', 'permission slip'),
            _email('c', 'unknown@x.com', 'ambiguous'),
        ]
        s._keyword_pre_filter(emails)
        s._flush_capture_log(kid_related_ids={'c'})
        rows = db.get_capture_log_for_user(uid)
        gmail_ids = [r['gmail_id'] for r in rows]
        assert sorted(gmail_ids) == ['a', 'b', 'c']
        assert len(gmail_ids) == len(set(gmail_ids)) == 3


# --------------------------------------------------------------------------
# 4. kill switch
# --------------------------------------------------------------------------

class TestKillSwitch:
    def test_disabled_writes_nothing(self, scanner_with_db):
        s, db, uid = scanner_with_db
        os.environ['CAPTURE_LOG_ENABLED'] = '0'
        try:
            s._keyword_pre_filter([_email('k', 'office@ramapocamp.com',
                                          'Camp schedule')])
            s._flush_capture_log(kid_related_ids=set())
            assert db.get_capture_log_for_user(uid) == []
        finally:
            os.environ.pop('CAPTURE_LOG_ENABLED', None)


# --------------------------------------------------------------------------
# 5. prune keeps <= window
# --------------------------------------------------------------------------

class TestPrune:
    def test_prune_keeps_window(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        keep = db.CAPTURE_LOG_KEEP_PER_USER
        for i in range(keep + 25):
            db.log_capture(
                log_id=str(uuid.uuid4()), user_id=uid,
                gmail_id=f'g{i}', sender='s@s.com', subject=f'e{i}',
                verdict='dropped', tier='vendor_denylist', reason='x')
        rows = db.get_capture_log_for_user(uid, limit=10000)
        assert len(rows) <= keep

    def test_batch_insert_prunes(self, tmp_path):
        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        keep = db.CAPTURE_LOG_KEEP_PER_USER
        rows_to_insert = [
            (str(uuid.uuid4()), uid, f'g{i}', 's@s.com', f'e{i}',
             'dropped', 'vendor_denylist', 'x')
            for i in range(keep + 30)
        ]
        db.log_captures_batch(rows_to_insert)
        rows = db.get_capture_log_for_user(uid, limit=10000)
        assert len(rows) <= keep


# --------------------------------------------------------------------------
# 6. end-to-end: scanner -> capture_log -> recall_review.review_drops flags
# --------------------------------------------------------------------------

class TestEndToEnd:
    def test_dropped_camp_dotcom_surfaces_in_review_drops(self, mock_gmail,
                                                          tmp_path):
        """A camp .com sender that the AI declines (a false negative) must land
        in capture_log as 'dropped' and be flagged by recall_review.review_drops.

        We use a camp whose .com domain does NOT literally contain 'camp' and a
        subject with no camp-logistics word, so the scanner's camp-recall
        force-include doesn't fire and the email reaches the (stubbed) AI tier,
        which drops it. The recall net then re-flags it via the REGISTERED-camp
        token, exactly the silent-miss this wiring is meant to surface."""
        import recall_review

        db = _fresh_db(tmp_path)
        uid = _mk_user(db)
        _capture_enabled()

        # Register the child's camp so flag_drop's registered-camp branch fires.
        with db._connection() as conn:
            conn.execute(
                "INSERT INTO children (id, user_id, name, camp) "
                "VALUES (?, ?, ?, ?)",
                (str(uuid.uuid4()), uid, 'Lyla', 'Woodland Adventures'))
            conn.commit()

        with patch("smart_scanner.anthropic") as mock_anthropic_module:
            mock_client = MagicMock()
            mock_anthropic_module.Anthropic.return_value = mock_client
            s = SmartScanner(gmail_client=mock_gmail, user_id=uid, db=db)
            s.client = mock_client

            camp_email = _email(
                'camp1', 'newsletter@woodlandadventures.com',
                'Welcome to Woodland Adventures this summer')

            # Stub network + AI so scan() runs end-to-end with no calls.
            s._fetch_email_metadata = MagicMock(return_value=[camp_email])
            s._exclude_own_emails = MagicMock(return_value=[camp_email])
            s._classify_emails = MagicMock(return_value=[])  # AI: not kid
            s._fetch_full_emails = MagicMock(return_value=[])

            result = s.scan(hours_back=24)
            assert result == []  # nothing captured

        # capture_log got the dropped row at the AI tier.
        dropped = db.get_capture_log_for_user(uid, verdict='dropped')
        match = [r for r in dropped if r['gmail_id'] == 'camp1']
        assert match
        assert match[0]['tier'] == 'ai_not_kid_related'

        # The recall drop-review net now LIGHTS UP on it.
        flagged = recall_review.review_drops(db, uid, days=30)
        assert any(f['gmail_id'] == 'camp1' for f in flagged)
