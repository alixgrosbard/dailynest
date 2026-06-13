"""INBOX-BASED CAMP DETECTION — detect each family's camp(s) from their actual
email, not the (near-empty) children.camp settings field.

Founder's insight: "99% of people didn't register their kids' camps, but ALL
users have kids going to camp." So everything keyed off children.camp is
near-dead. camp_detection.detect_camps_for_user reads the user's OWN scanner
history (processed_emails + capture_log) and finds the senders that are CAMPS
the family is ENROLLED in (not one-off marketing blasts), so we can:
  1. guarantee future mail from that sender is captured (scanner force-include);
  2. drive recall/coverage off detection, not the empty field.

These tests are pure-function where possible (detect_camps_for_user takes a db +
an optional llm_call, both injectable), plus DB persistence + scanner-integration
glue against a temp SQLite file.
"""
import os
import sys
import uuid
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import camp_detection


# --------------------------------------------------------------------------
# A fake "db" exposing only what detect_camps_for_user reads. Each email is a
# (gmail_id, sender, subject) row; the function should fold subjects per sender.
# --------------------------------------------------------------------------
class FakeMailDB:
    """Minimal db stand-in: returns scanner-seen mail (captured OR dropped) for
    a user, in the shape detect_camps_for_user expects."""
    def __init__(self, rows):
        # rows: list of dicts {gmail_id, sender, subject}
        self._rows = rows

    def get_scanner_seen_mail(self, user_id, limit=2000):
        return list(self._rows)


def _row(sender, subject, gid=None):
    return {'gmail_id': gid or str(uuid.uuid4()), 'sender': sender, 'subject': subject}


# --------------------------------------------------------------------------
# 1. DETECTION — a real enrolled camp gets detected with high confidence
# --------------------------------------------------------------------------
class TestDetectEnrolledCamp:
    def test_campminder_welcome_forms_bus_detected_high_conf(self):
        rows = [
            _row('Ramapo Country Day Camp <office@mail.campminder.com>',
                 'Welcome to Ramapo! Getting ready for the summer'),
            _row('Ramapo Country Day Camp <office@mail.campminder.com>',
                 'Your camper health forms are due June 1'),
            _row('Ramapo Country Day Camp <office@mail.campminder.com>',
                 'Bus & transportation schedule for Session 1'),
        ]
        out = camp_detection.detect_camps_for_user(FakeMailDB(rows), 'u1')
        assert len(out) == 1
        c = out[0]
        assert c.domain == 'mail.campminder.com'
        assert 'ramapo' in (c.camp_name or '').lower()
        assert c.confidence >= 0.7
        assert c.email_count == 3
        # the enrollment signals it fired on are surfaced for inspection
        assert c.signals

    def test_camp_in_domain_with_two_camp_mails_detected(self):
        # No platform root, but the domain literally contains 'camp' and there
        # are >=2 distinct mails with camp signals -> detected.
        rows = [
            _row('info@campwalden-ny.com', 'Packing list for week 1'),
            _row('info@campwalden-ny.com', 'First day of camp logistics'),
        ]
        out = camp_detection.detect_camps_for_user(FakeMailDB(rows), 'u1')
        assert len(out) == 1
        assert out[0].domain == 'campwalden-ny.com'

    def test_single_strong_enrollment_signal_detects(self):
        # ONE mail but it carries a strong enrollment signal ("your camper",
        # health forms) from a camp-platform sender -> detected.
        rows = [
            _row('camp@ultracamp.com',
                 'Your camper is enrolled — complete the required health forms'),
        ]
        out = camp_detection.detect_camps_for_user(FakeMailDB(rows), 'u1')
        assert len(out) == 1
        assert out[0].domain == 'ultracamp.com'


# --------------------------------------------------------------------------
# 2. FALSE-POSITIVE GUARD — a one-off marketing blast must NOT register a camp
# --------------------------------------------------------------------------
class TestFalsePositiveGuard:
    def test_single_summer_camp_sale_not_detected(self):
        # A single promotional "20% off summer camp" blast from a marketing
        # sender has NO enrollment-grade evidence -> not a camp.
        rows = [
            _row('deals@bigboxretailer.com',
                 'Summer camp sale! 20% off all camp gear sitewide'),
        ]
        out = camp_detection.detect_camps_for_user(FakeMailDB(rows), 'u1')
        assert out == []

    def test_single_camp_mention_no_enrollment_evidence_not_detected(self):
        # One generic mail mentioning "camp" from a non-camp domain, no strong
        # enrollment signal and only ONE mail -> below threshold.
        rows = [
            _row('newsletter@somevendor.com',
                 'Check out summer camp options near you'),
        ]
        out = camp_detection.detect_camps_for_user(FakeMailDB(rows), 'u1')
        assert out == []

    def test_two_promo_blasts_same_marketing_sender_not_detected(self):
        # Two mails, but both are pure marketing (sale/% off) with no
        # enrollment-grade content -> still not a camp the family is enrolled in.
        rows = [
            _row('deals@campgearstore.com', 'Summer camp sale - 20% off sitewide'),
            _row('deals@campgearstore.com', 'BOGO on all camp supplies this week'),
        ]
        out = camp_detection.detect_camps_for_user(FakeMailDB(rows), 'u1')
        assert out == []


# --------------------------------------------------------------------------
# 3. OPTIONAL AI CONFIRM — fail-open
# --------------------------------------------------------------------------
class TestAIConfirm:
    def _enrolled_rows(self):
        return [
            _row('office@mail.campminder.com', 'Welcome to camp! Health forms due'),
            _row('office@mail.campminder.com', 'Bus schedule for your camper'),
        ]

    def test_ai_confirm_yes_keeps_candidate(self):
        out = camp_detection.detect_camps_for_user(
            FakeMailDB(self._enrolled_rows()), 'u1',
            llm_call=lambda dom, names, subs: True)
        assert len(out) == 1

    def test_ai_confirm_no_drops_candidate(self):
        out = camp_detection.detect_camps_for_user(
            FakeMailDB(self._enrolled_rows()), 'u1',
            llm_call=lambda dom, names, subs: False)
        assert out == []

    def test_ai_confirm_raises_fails_open(self):
        # If the confirm raises, we KEEP the heuristic candidate (fail-open).
        def _boom(dom, names, subs):
            raise RuntimeError('api down')
        out = camp_detection.detect_camps_for_user(
            FakeMailDB(self._enrolled_rows()), 'u1', llm_call=_boom)
        assert len(out) == 1


# --------------------------------------------------------------------------
# 4. PERSISTENCE — detected_camps table CRUD (upsert by user+domain, dismissable)
# --------------------------------------------------------------------------
class TestPersistence:
    def test_upsert_and_list(self, temp_db):
        db = temp_db
        db.upsert_detected_camp('u1', 'mail.campminder.com',
                                camp_name='Ramapo Country Day Camp',
                                confidence=0.9, email_count=3,
                                signals='welcome,forms,bus')
        rows = db.get_detected_camps('u1')
        assert len(rows) == 1
        assert rows[0]['domain'] == 'mail.campminder.com'
        assert rows[0]['camp_name'] == 'Ramapo Country Day Camp'
        assert abs(rows[0]['confidence'] - 0.9) < 1e-6

    def test_upsert_is_idempotent_by_user_domain(self, temp_db):
        db = temp_db
        db.upsert_detected_camp('u1', 'mail.campminder.com',
                                camp_name='Ramapo', confidence=0.7, email_count=2)
        db.upsert_detected_camp('u1', 'mail.campminder.com',
                                camp_name='Ramapo Country Day Camp',
                                confidence=0.95, email_count=5)
        rows = db.get_detected_camps('u1')
        assert len(rows) == 1  # upserted, not duplicated
        assert rows[0]['email_count'] == 5
        assert rows[0]['camp_name'] == 'Ramapo Country Day Camp'

    def test_dismiss_excludes_from_active_list(self, temp_db):
        db = temp_db
        db.upsert_detected_camp('u1', 'mail.campminder.com',
                                camp_name='Ramapo', confidence=0.9)
        db.dismiss_detected_camp('u1', 'mail.campminder.com')
        # Default get excludes dismissed (so it never drives force-include again).
        assert db.get_detected_camps('u1') == []
        # but the row is NOT deleted (audit trail) — include_dismissed sees it.
        all_rows = db.get_detected_camps('u1', include_dismissed=True)
        assert len(all_rows) == 1
        assert all_rows[0]['dismissed_at'] is not None

    def test_get_detected_camp_domains_helper(self, temp_db):
        db = temp_db
        db.upsert_detected_camp('u1', 'mail.campminder.com', confidence=0.9)
        db.upsert_detected_camp('u1', 'campwalden-ny.com', confidence=0.8)
        db.dismiss_detected_camp('u1', 'campwalden-ny.com')
        doms = db.get_detected_camp_domains('u1')
        assert doms == {'mail.campminder.com'}  # dismissed excluded


# --------------------------------------------------------------------------
# 5. detect_and_persist — runs detection, writes rows (used by sweep/digest run)
# --------------------------------------------------------------------------
class TestDetectAndPersist:
    def test_detect_and_persist_writes_detected_camps(self, temp_db):
        db = temp_db
        # Seed the user's processed_emails so get_scanner_seen_mail returns them.
        for i in range(3):
            db.mark_email_processed(
                f'g{i}', subject=['Welcome to Ramapo camp! Health forms due',
                                  'Bus schedule for your camper',
                                  'First day of camp packing list'][i],
                sender='office@mail.campminder.com', user_id='u1')
        n = camp_detection.detect_and_persist_for_user(db, 'u1')
        assert n == 1
        rows = db.get_detected_camps('u1')
        assert len(rows) == 1
        assert rows[0]['domain'] == 'mail.campminder.com'


# --------------------------------------------------------------------------
# 6. SCANNER INTEGRATION — a previously-droppable email from a DETECTED domain
#    is now force-captured (the prod recall fix).
# --------------------------------------------------------------------------
class TestCampDetectionGate:
    """The env gate is the single fleet kill switch as of 2026-06-13:
    default-ON, only the explicit off-values disable it."""

    def test_unset_is_enabled(self, monkeypatch):
        from smart_scanner import _camp_detection_enabled
        monkeypatch.delenv('CAMP_DETECTION_ENABLED', raising=False)
        assert _camp_detection_enabled() is True

    def test_empty_string_is_enabled(self, monkeypatch):
        from smart_scanner import _camp_detection_enabled
        monkeypatch.setenv('CAMP_DETECTION_ENABLED', '')
        assert _camp_detection_enabled() is True

    def test_truthy_values_enabled(self, monkeypatch):
        from smart_scanner import _camp_detection_enabled
        for v in ('1', 'true', 'yes', 'on', 'TRUE', 'whatever'):
            monkeypatch.setenv('CAMP_DETECTION_ENABLED', v)
            assert _camp_detection_enabled() is True, v

    def test_kill_switch_values_disabled(self, monkeypatch):
        from smart_scanner import _camp_detection_enabled
        for v in ('0', 'false', 'no', 'off', 'OFF', ' Off '):
            monkeypatch.setenv('CAMP_DETECTION_ENABLED', v)
            assert _camp_detection_enabled() is False, v


class TestScannerForceIncludeFromDetected:
    _MIN_CTX = {'school_compressed_forms': [], 'safe_kid_name_pattern': None,
                'common_kid_name_pattern': None, 'school_strings_raw': [],
                'activities': []}

    def _scanner(self, db):
        from smart_scanner import SmartScanner
        gmail = MagicMock()
        gmail.service = MagicMock()
        with patch('smart_scanner.anthropic') as m:
            m.Anthropic.return_value = MagicMock()
            s = SmartScanner(gmail_client=gmail, user_id='u1', db=db)
            s.client = MagicMock()
        return s

    def test_detected_domain_email_force_captured_any_user(self, temp_db, monkeypatch):
        from smart_scanner import SmartScanner
        db = temp_db
        # A plain, non-camp-looking sender — would normally NOT be force-included
        # (no 'camp' in domain, no camp logistics words). But we've DETECTED it.
        db.upsert_detected_camp('u1', 'sldc.com',
                                camp_name='Spring Lake Day Camp', confidence=0.7)
        monkeypatch.setenv('CAMP_DETECTION_ENABLED', '1')

        s = self._scanner(db)
        email = {'id': 'm1', 'sender': 'Brooke <brooke@sldc.com>',
                 'subject': 'A cheerful hello from all of us',
                 'snippet': 'so glad you joined us', 'labelIds': ['CATEGORY_PROMOTIONS']}
        # RAMPED 2026-06-13: detection is fleet-wide behind the env flag, so a
        # NON-founder user gets the detected-domain force-include too (was
        # founder-allowlist-only before).
        with patch.object(SmartScanner, '_load_user_context', return_value=self._MIN_CTX), \
             patch.object(SmartScanner, '_self_email_normalized',
                          return_value='somebody.else@gmail.com'):
            auto_include_ids, needs_classification = s._keyword_pre_filter([email])
        assert 'm1' in auto_include_ids
        assert email not in needs_classification

    def test_no_op_when_no_detected_rows(self, temp_db, monkeypatch):
        from smart_scanner import SmartScanner
        db = temp_db
        # Env on + fleet-wide, but this user simply has NO detected_camps rows
        # yet (the bootstrap state: each user populates on their next scan).
        # Behavior must be byte-identical to detection-off: the plain sender is
        # not force-captured by the detected tier.
        monkeypatch.setenv('CAMP_DETECTION_ENABLED', '1')

        s = self._scanner(db)
        email = {'id': 'm1', 'sender': 'Brooke <brooke@sldc.com>',
                 'subject': 'A cheerful hello from all of us',
                 'snippet': 'so glad you joined us', 'labelIds': ['CATEGORY_PROMOTIONS']}
        with patch.object(SmartScanner, '_load_user_context', return_value=self._MIN_CTX), \
             patch.object(SmartScanner, '_self_email_normalized',
                          return_value='somebody.else@gmail.com'):
            auto_include_ids, needs_classification = s._keyword_pre_filter([email])
        assert 'm1' not in auto_include_ids

    def test_no_op_when_kill_switch_off(self, temp_db, monkeypatch):
        from smart_scanner import SmartScanner
        db = temp_db
        db.upsert_detected_camp('u1', 'sldc.com', confidence=0.7)
        # RAMPED: env is now the KILL switch. CAMP_DETECTION_ENABLED=0 disables
        # the whole fleet, even for a user that HAS a detected camp.
        monkeypatch.setenv('CAMP_DETECTION_ENABLED', '0')

        s = self._scanner(db)
        email = {'id': 'm1', 'sender': 'Brooke <brooke@sldc.com>',
                 'subject': 'A cheerful hello from all of us',
                 'snippet': 'so glad you joined us', 'labelIds': ['CATEGORY_PROMOTIONS']}
        with patch.object(SmartScanner, '_load_user_context', return_value=self._MIN_CTX), \
             patch.object(SmartScanner, '_self_email_normalized',
                          return_value='alixgrosbard@gmail.com'):
            auto_include_ids, needs_classification = s._keyword_pre_filter([email])
        # Kill switch off -> detected domains never loaded -> this plain sender is
        # NOT force-captured by the detected tier.
        assert 'm1' not in auto_include_ids

    def test_default_on_when_env_unset(self, temp_db, monkeypatch):
        from smart_scanner import SmartScanner
        db = temp_db
        db.upsert_detected_camp('u1', 'sldc.com', confidence=0.7)
        # RAMPED: env UNSET means default-ON (fleet-wide). The detected domain is
        # force-included for a non-founder user with no env var set at all.
        monkeypatch.delenv('CAMP_DETECTION_ENABLED', raising=False)

        s = self._scanner(db)
        email = {'id': 'm1', 'sender': 'Brooke <brooke@sldc.com>',
                 'subject': 'A cheerful hello from all of us',
                 'snippet': 'so glad you joined us', 'labelIds': ['CATEGORY_PROMOTIONS']}
        with patch.object(SmartScanner, '_load_user_context', return_value=self._MIN_CTX), \
             patch.object(SmartScanner, '_self_email_normalized',
                          return_value='somebody.else@gmail.com'):
            auto_include_ids, needs_classification = s._keyword_pre_filter([email])
        assert 'm1' in auto_include_ids


# --------------------------------------------------------------------------
# 7. EXTRACTION LINK — detected camp domain satisfies the camp-match path so
#    the camp readers fire/attribute for the 99% with no children.camp.
# --------------------------------------------------------------------------
class TestExtractionMatchPath:
    def test_detected_domain_matches_family_when_no_kid(self):
        import claude_parser
        # No children registered, no kid name in the email, plain non-camp
        # domain -> normally no match. With the detected domain passed, it
        # resolves to Family (so the reader fires + attributes).
        kid, matched = claude_parser._camp_match_kids(
            [], sender='Brooke <brooke@sldc.com>',
            subject='See you Monday', body='welcome',
            detected_camp_domains={'sldc.com'})
        assert matched is True
        assert kid == 'Family'

    def test_registered_kid_name_still_wins_over_detected_family(self):
        import claude_parser
        # A kid named in the content still attributes to that kid, not Family,
        # even when the domain is detected.
        kid, matched = claude_parser._camp_match_kids(
            [{'name': 'Lyla'}], sender='brooke@sldc.com',
            subject='Lyla had a great first day', body='',
            detected_camp_domains={'sldc.com'})
        assert matched is True
        assert kid == 'Lyla'

    def test_no_detected_domain_no_match(self):
        import claude_parser
        kid, matched = claude_parser._camp_match_kids(
            [], sender='brooke@sldc.com', subject='hello', body='hi',
            detected_camp_domains=None)
        assert matched is False
        assert kid is None
