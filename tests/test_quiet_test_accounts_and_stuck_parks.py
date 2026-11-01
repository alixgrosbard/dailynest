"""Founder 2026-11-01, after jfasbender went 13 days with no letter and no
alarm: add an alarm for a family with no letter, but "make sure the alarm
doesnt send me too many alarms ... you keep emailing me about
alix@luckieluckie which was a test account I made."

1. A parked letter stops hiding a missed send once it is parked days out
   (her hold was a source-contract review hold parked a year ahead).
2. The founder's own test accounts never page her, from the missed-letter
   watchdog or the could-not-prepare-a-briefing email.
"""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))

import pytest

import first_letter_freeze as flf
import founder_quiet_accounts as fqa
import missed_digest_watchdog as mdw
import oneshot_digest
from test_missed_digest_watchdog import (
    _Capture,
    _local_today_at,
    _mk_household,
    _utc,
)


@pytest.fixture(autouse=True)
def _no_stripe(monkeypatch):
    monkeypatch.setattr(mdw, '_billing_canceled', lambda uid: False)
    monkeypatch.delenv('LATE_LETTER_GUARD', raising=False)


def _reason(**meta):
    return flf.REASON_PREFIX + '|' + json.dumps(meta)


def _park(db, uid, email, reason):
    db.create_held_digest(
        user_id=uid, user_email=email, reasons=reason, html='<html>x</html>',
        subject='s', text_body='t', recipients=json.dumps([email]))


class TestParkedTooFarOut:
    NOW = datetime(2026, 11, 1, 13, 0, tzinfo=timezone.utc)

    def test_tomorrows_slot_is_an_honest_park(self):
        r = _reason(release_at=(self.NOW + timedelta(hours=20)).isoformat())
        assert not flf.parked_too_far_out(r, now=self.NOW)

    def test_a_year_out_is_stuck(self):
        r = _reason(release_at=(self.NOW + timedelta(days=365)).isoformat())
        assert flf.parked_too_far_out(r, now=self.NOW)

    def test_a_source_contract_hold_is_stuck_whatever_its_time(self):
        r = _reason(release_at=(self.NOW + timedelta(hours=1)).isoformat(),
                    source_contract_hold=True)
        assert flf.parked_too_far_out(r, now=self.NOW)

    def test_no_release_time_is_left_to_the_overdue_rule(self):
        assert not flf.parked_too_far_out(_reason(), now=self.NOW)


class TestWatchdogSeesAStuckPark:
    def test_jfasbender_shape_alerts(self, temp_db):
        uid, _ = _mk_household(temp_db, 'stuck@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        _park(temp_db, uid, 'stuck@example.com', _reason(
            release_at=_utc(now + timedelta(days=365)).isoformat(),
            source_contract_hold=True))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert [m['email'] for m in out['missed']] == ['stuck@example.com']

    def test_far_park_without_the_mark_alerts_too(self, temp_db):
        uid, _ = _mk_household(temp_db, 'far@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        _park(temp_db, uid, 'far@example.com', _reason(
            release_at=_utc(now + timedelta(days=3)).isoformat()))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert len(out['missed']) == 1

    def test_an_honest_park_stays_quiet(self, temp_db):
        uid, _ = _mk_household(temp_db, 'honest@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        _park(temp_db, uid, 'honest@example.com', _reason(
            release_at=_utc(now + timedelta(hours=2)).isoformat()))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []
        assert out['skipped'].get('letter_parked_for_later_slot') == 1

    def test_guard_off_keeps_the_old_rule(self, monkeypatch, temp_db):
        monkeypatch.setenv('LATE_LETTER_GUARD', '0')
        uid, _ = _mk_household(temp_db, 'legacy@example.com')
        now = _local_today_at('America/New_York', 8, 0)
        _park(temp_db, uid, 'legacy@example.com', _reason(
            release_at=_utc(now + timedelta(days=365)).isoformat(),
            source_contract_hold=True))
        out = mdw.check_missed_digests(temp_db, now_utc=_utc(now),
                                       send_alert_fn=_Capture(), enabled=True)
        assert out['missed'] == []


class TestFounderTestAccounts:
    def test_luckieluckie_is_quiet_and_real_families_are_not(self):
        assert fqa.is_quiet('alix@luckieluckie.org')
        assert fqa.is_quiet(' Alix@LuckieLuckie.org ')
        assert not fqa.is_quiet('alixgrosbard@gmail.com')
        assert not fqa.is_quiet('jfasbender@gmail.com')
        assert not fqa.is_quiet('')

    def test_watchdog_skips_the_test_account(self, temp_db):
        _mk_household(temp_db, 'alix@luckieluckie.org')
        _mk_household(temp_db, 'real@example.com')
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=cap, enabled=True)
        assert [m['email'] for m in out['missed']] == ['real@example.com']
        assert out['skipped'].get('founder_test_account') == 1
        assert len(cap.calls) == 1

    def test_watchdog_sends_nothing_when_only_the_test_account_missed(
            self, temp_db):
        _mk_household(temp_db, 'alix@luckieluckie.org')
        cap = _Capture()
        out = mdw.check_missed_digests(
            temp_db, now_utc=_utc(_local_today_at('America/New_York', 8, 0)),
            send_alert_fn=cap, enabled=True)
        assert out['missed'] == [] and cap.calls == []

    def test_could_not_prepare_email_is_muted_and_pager_not_told(
            self, monkeypatch):
        told = []
        import letter_outage_pager
        monkeypatch.setattr(letter_outage_pager, 'note_failclosed',
                            lambda **kw: told.append(kw) or {'email': True})
        sent = []
        import notifications
        monkeypatch.setattr(notifications, 'send_alert_email',
                            lambda *a, **k: sent.append(a) or {})
        assert oneshot_digest.maybe_alert_failclosed(
            'DailyNest 2.0 failed for alix@luckieluckie.org', 'boom') is False
        assert told == [] and sent == []

    def test_a_real_family_still_reaches_the_pager(self, monkeypatch):
        told = []
        import letter_outage_pager
        monkeypatch.setattr(letter_outage_pager, 'note_failclosed',
                            lambda **kw: told.append(kw) or {'email': False})
        oneshot_digest.maybe_alert_failclosed(
            'DailyNest 2.0 failed for real@example.com', 'boom')
        assert len(told) == 1
