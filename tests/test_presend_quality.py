"""Tests for the pre-send quality system substrate (presend-quality §1):
the quality-events log, the week-over-week 'digest health' section, and the
per-user auto-fix flag. (The deterministic fixers are in test_digest_autofix;
the gate alert-redesign is in test_digest_safety_gate.)"""

import datetime as _dt
from datetime import date, timedelta

import pytest

import digest_autofix
import digest_qa


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'q.db'))
    from database import Database
    return Database()


def _window(db_):
    # Rows are stamped with SQLite CURRENT_TIMESTAMP (UTC) and
    # quality_events_summary filters on UTC days, so the test window must be
    # computed in UTC too. Using date.today() (LOCAL) drifts off the stored
    # rows in the evening ET and silently misses a just-inserted record.
    utc_today = _dt.datetime.utcnow().date()
    return ((utc_today - timedelta(days=1)).isoformat(),
            (utc_today + timedelta(days=1)).isoformat())


class TestQualityEventsLog:
    def test_log_and_summary_roundtrip(self, db):
        db.log_quality_event(user_id='u1', kind='auto_fixed', detail='em_dash')
        db.log_quality_event(user_id='u1', kind='auto_fixed', detail='em_dash')
        db.log_quality_event(user_id='u1', kind='auto_fixed', detail='truncation')
        db.log_quality_event(user_id='u2', kind='flagged', detail='em_dash',
                             severity='major')
        db.log_quality_event(user_id='u2', kind='held', detail='unfolded_source')
        s, e = _window(db)
        summ = db.quality_events_summary(s, e)
        assert summ['auto_fixed'] == 3
        assert summ['flagged'] == 1
        assert summ['held'] == 1
        assert summ['auto_fixed_by_type'] == {'em_dash': 2, 'truncation': 1}
        assert summ['flagged_by_type'] == {'em_dash': 1}

    def test_empty_kind_is_a_noop(self, db):
        db.log_quality_event(user_id='u1', kind='')
        s, e = _window(db)
        summ = db.quality_events_summary(s, e)
        assert summ['auto_fixed'] == 0 and summ['flagged'] == 0

    def test_summary_window_excludes_out_of_range(self, db):
        db.log_quality_event(user_id='u1', kind='flagged', detail='em_dash')
        # a window entirely in the past sees nothing
        far = (date.today() - timedelta(days=40)).isoformat()
        far2 = (date.today() - timedelta(days=39)).isoformat()
        assert db.quality_events_summary(far, far2)['flagged'] == 0


class TestHealthSection:
    def test_renders_counts_for_this_week(self, db):
        db.log_quality_event(user_id='u1', kind='auto_fixed', detail='em_dash')
        db.log_quality_event(user_id='u2', kind='flagged', detail='bare_title',
                             severity='major')
        # events are stored in UTC; drive the section's window with the UTC day.
        out = digest_qa.digest_health_section(
            db, _dt.datetime.utcnow().date().isoformat())
        assert 'DIGEST HEALTH' in out
        assert 'Auto-fixed: 1' in out
        assert 'Flagged (sent anyway): 1' in out
        assert 'bare_title 1' in out          # by-type breakdown

    def test_failsoft_on_bad_db(self):
        class _Boom:
            def quality_events_summary(self, *a):
                raise RuntimeError('boom')
        assert digest_qa.digest_health_section(_Boom()) == ''


class TestAutofixFlag:
    def test_default_off(self, monkeypatch):
        monkeypatch.delenv('PRESEND_AUTOFIX_ENABLED', raising=False)
        assert digest_autofix.enabled('a@b.com') is False

    def test_on_only_for_allowlisted_email(self, monkeypatch):
        monkeypatch.setenv('PRESEND_AUTOFIX_ENABLED', '1')
        monkeypatch.setenv('PRESEND_AUTOFIX_ALLOWLIST', 'founder@x.com, jp@x.com')
        assert digest_autofix.enabled('founder@x.com') is True
        assert digest_autofix.enabled('JP@x.com') is True        # case-insensitive
        assert digest_autofix.enabled('stranger@x.com') is False

    def test_enabled_but_empty_allowlist_is_off(self, monkeypatch):
        monkeypatch.setenv('PRESEND_AUTOFIX_ENABLED', '1')
        monkeypatch.delenv('PRESEND_AUTOFIX_ALLOWLIST', raising=False)
        assert digest_autofix.enabled('anyone@x.com') is False

    def test_wildcard_enables_everyone(self, monkeypatch):
        monkeypatch.setenv('PRESEND_AUTOFIX_ENABLED', '1')
        monkeypatch.setenv('PRESEND_AUTOFIX_ALLOWLIST', '*')
        assert digest_autofix.enabled('anyone@x.com') is True
        assert digest_autofix.enabled('someone.else@y.com') is True

    def test_wildcard_off_when_kill_switch_off(self, monkeypatch):
        # the wildcard is still gated by the global PRESEND_AUTOFIX_ENABLED switch.
        monkeypatch.delenv('PRESEND_AUTOFIX_ENABLED', raising=False)
        monkeypatch.setenv('PRESEND_AUTOFIX_ALLOWLIST', '*')
        assert digest_autofix.enabled('anyone@x.com') is False

    def test_wildcard_with_surrounding_whitespace(self, monkeypatch):
        # a stray space around the '*' must still be treated as the wildcard.
        monkeypatch.setenv('PRESEND_AUTOFIX_ENABLED', '1')
        monkeypatch.setenv('PRESEND_AUTOFIX_ALLOWLIST', '  *  ')
        assert digest_autofix.enabled('anyone@x.com') is True
