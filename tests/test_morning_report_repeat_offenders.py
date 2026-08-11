"""Tests for the repeat-offender loop-closure in morning_report.py.

Covers the fix for the 2026-07-16 founder complaint: the morning report
re-flagged the same finding night after night with no age, no escalation, and
no disposition. This file exercises:

  - fingerprint stability: same finding, different date/number tokens -> same fp
  - first sighting -> no age suffix, not a repeat offender
  - second+ sighting -> REPEAT OFFENDERS section + age suffix
  - a positive fix signal -> [FIXED since] disposition, drops out of repeats
  - the markdown fix-brief queue is gone (2026-08-10); the findings table
    behind /admin/qa/findings is the queue

Class-level grouping of these same findings lives in
tests/test_qa_class_grouping.py.
"""
import importlib
import json

import pytest


# --------------------------------------------------------------------------
# Fake db that supports the fingerprint methods. Sightings live in-memory as
# a list of (day_iso, fp) tuples; fix signals as a list of dicts.
# --------------------------------------------------------------------------
class _FpDB:
    def __init__(self, findings=None, history=None, fix_signals=None):
        self._findings = findings or []
        # history: {fp: {'first_seen','last_seen','days','text'}}
        self._history = history or {}
        self._fix_signals = fix_signals or []
        self.sighting_calls = []

    def get_recent_qa_findings(self, hours=30):
        return list(self._findings)

    def record_finding_sighting(self, fp, user_email=None, text=None,
                                digest_date=None, run_date=None):
        self.sighting_calls.append(fp)
        return True

    def get_finding_sighting_history(self, fingerprints=None, lookback_days=45):
        if fingerprints is None:
            return dict(self._history)
        want = set(fingerprints)
        return {fp: v for fp, v in self._history.items() if fp in want}

    def finding_fix_signals_since(self, lookback_days=45):
        return list(self._fix_signals)

    # build_morning_report also touches these; keep them benign.
    def gate_day_stats(self, day):
        return {'sent': 5, 'alerted': 0, 'held': 0, 'released': 0}

    def quality_events_summary(self, s, e):
        return {'held': 0, 'auto_fixed': 0, 'hidden': 0, 'flagged': 0,
                'flagged_by_type': {}, 'auto_fixed_by_type': {}}

    def _connection(self):
        raise RuntimeError("no db")


def _finding(user, msg, bucket='novel', severity='high', digest_date='Jul 10'):
    return {'user_email': user, 'message': msg, 'bucket': bucket,
            'severity': severity, 'digest_date': digest_date, 'check_id': 'x'}


# --------------------------------------------------------------------------
# Fingerprint stability
# --------------------------------------------------------------------------
def test_fingerprint_stable_across_date_tokens():
    import morning_report
    importlib.reload(morning_report)
    # Same underlying finding, phrased with different dates/day-names/times.
    a = _finding('meg@x.com', 'Paperless Post RSVP shown as Saturday July 5 3:00pm')
    b = _finding('meg@x.com', 'Paperless Post RSVP shown as Sunday July 12 4:30pm')
    fa = morning_report._finding_fingerprint(a)
    fb = morning_report._finding_fingerprint(b)
    assert fa and fa == fb


def test_fingerprint_differs_by_user_and_by_text():
    import morning_report
    importlib.reload(morning_report)
    base = _finding('meg@x.com', 'Duplicate camp line in Coming Up')
    other_user = _finding('anne@x.com', 'Duplicate camp line in Coming Up')
    other_text = _finding('meg@x.com', 'Wrong kid attribution on soccer')
    assert (morning_report._finding_fingerprint(base)
            != morning_report._finding_fingerprint(other_user))
    assert (morning_report._finding_fingerprint(base)
            != morning_report._finding_fingerprint(other_text))


# --------------------------------------------------------------------------
# First sighting: no age suffix, no repeat-offender section, no brief
# --------------------------------------------------------------------------
def test_first_sighting_has_no_age_and_no_repeat_section(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    f = _finding('meg@x.com', 'Paperless Post RSVP date wrong')
    fp = morning_report._finding_fingerprint(f)
    history = {fp: {'first_seen': '2026-07-16', 'last_seen': '2026-07-16',
                    'days': 1, 'text': 'x'}}
    db = _FpDB(findings=[f], history=history)
    ro = tmp_path / 'REPEAT_OFFENDERS.md'
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-16',
        needs_founder_path=str(tmp_path / 'nf.md'),
        repeat_offenders_path=str(ro))
    assert 'REPEAT OFFENDERS' not in text
    assert 'Paperless Post RSVP date wrong' in text
    assert '(2nd day)' not in text and 'day)' not in text
    assert not ro.exists()   # no brief on a first sighting


# --------------------------------------------------------------------------
# Second sighting: REPEAT OFFENDERS + age suffix + exactly one fix brief
# --------------------------------------------------------------------------
def test_second_sighting_becomes_repeat_offender_with_age(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    f = _finding('meg.murphy@gmail.com', 'Paperless Post RSVP date wrong')
    fp = morning_report._finding_fingerprint(f)
    history = {fp: {'first_seen': '2026-07-14', 'last_seen': '2026-07-16',
                    'days': 3, 'text': 'Paperless Post RSVP date wrong'}}
    db = _FpDB(findings=[f], history=history)
    ro = tmp_path / 'REPEAT_OFFENDERS.md'
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-16',
        needs_founder_path=str(tmp_path / 'nf.md'),
        repeat_offenders_path=str(ro))

    # Alarm section present, above FOUND LAST NIGHT.
    assert 'REPEAT OFFENDERS' in text
    assert text.index('REPEAT OFFENDERS') < text.index('FOUND LAST NIGHT')
    # Age suffix on the repeat line.
    assert '(3rd day)' in text
    # No markdown brief: the findings table is the queue (see FIXER_QUEUE_URL).
    assert not ro.exists()


def test_markdown_fix_brief_queue_is_gone(tmp_path):
    """The escalation appended to docs/qa/REPEAT_OFFENDERS.md on the web
    service's disposable disk and never reached git, so the fixer's work queue
    read empty for its entire life while 300+ findings sat open in the
    database. Deleted 2026-08-10 rather than repaired: the findings table
    already is a durable queue with per-fingerprint sighting history."""
    import morning_report
    importlib.reload(morning_report)
    assert not hasattr(morning_report, 'write_fix_briefs')
    assert not hasattr(morning_report, '_existing_brief_fingerprints')
    assert not hasattr(morning_report, 'REPEAT_OFFENDERS_PATH')
    assert morning_report.FIXER_QUEUE_URL == '/admin/qa/findings'

    f = _finding('meg.murphy@gmail.com', 'Paperless Post RSVP date wrong')
    fp = morning_report._finding_fingerprint(f)
    history = {fp: {'first_seen': '2026-07-14', 'last_seen': '2026-07-16',
                    'days': 3, 'text': 'x'}}
    db = _FpDB(findings=[f], history=history)
    ro = tmp_path / 'REPEAT_OFFENDERS.md'

    for _ in range(3):   # three nights, same unfixed finding
        morning_report.build_morning_report(
            db, None, today_iso='2026-07-16',
            needs_founder_path=str(tmp_path / 'nf.md'),
            repeat_offenders_path=str(ro))   # kwarg accepted, ignored

    assert not ro.exists()


# --------------------------------------------------------------------------
# Positive fix signal -> [FIXED since], drops out of repeat offenders
# --------------------------------------------------------------------------
def test_fixed_signal_drops_out_of_repeats_and_shows_disposition(tmp_path):
    import morning_report
    importlib.reload(morning_report)
    f = _finding('meg.murphy@gmail.com', 'Paperless Post RSVP date wrong')
    fp = morning_report._finding_fingerprint(f)
    history = {fp: {'first_seen': '2026-07-14', 'last_seen': '2026-07-16',
                    'days': 3, 'text': 'x'}}
    # Fix landed AFTER first sighting -> conservative FIXED.
    fix_signals = [{'user_email': 'meg.murphy@gmail.com', 'kind': 'admin_edit',
                    'created_at': '2026-07-15 09:00:00'}]
    db = _FpDB(findings=[f], history=history, fix_signals=fix_signals)
    ro = tmp_path / 'REPEAT_OFFENDERS.md'
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-16',
        needs_founder_path=str(tmp_path / 'nf.md'),
        repeat_offenders_path=str(ro))

    assert 'REPEAT OFFENDERS' not in text     # fixed -> not a repeat offender
    assert '[FIXED since]' in text            # disposition rendered
    assert not ro.exists()                    # no brief for a fixed finding


def test_fix_signal_before_first_sighting_does_not_count_as_fixed(tmp_path):
    """Conservative: a fix stamped BEFORE the first sighting is not evidence
    THIS finding was addressed."""
    import morning_report
    importlib.reload(morning_report)
    f = _finding('meg.murphy@gmail.com', 'Paperless Post RSVP date wrong')
    fp = morning_report._finding_fingerprint(f)
    history = {fp: {'first_seen': '2026-07-14', 'last_seen': '2026-07-16',
                    'days': 3, 'text': 'x'}}
    fix_signals = [{'user_email': 'meg.murphy@gmail.com', 'kind': 'admin_edit',
                    'created_at': '2026-07-10 09:00:00'}]   # before first_seen
    db = _FpDB(findings=[f], history=history, fix_signals=fix_signals)
    ro = tmp_path / 'REPEAT_OFFENDERS.md'
    _, _, text = morning_report.build_morning_report(
        db, None, today_iso='2026-07-16',
        needs_founder_path=str(tmp_path / 'nf.md'),
        repeat_offenders_path=str(ro))
    assert '[FIXED since]' not in text
    assert 'REPEAT OFFENDERS' in text   # still an unfixed repeat offender


# --------------------------------------------------------------------------
# Age-suffix ordinal helper
# --------------------------------------------------------------------------
@pytest.mark.parametrize('days,expected', [
    (0, ''), (1, ''), (2, ' (2nd day)'), (3, ' (3rd day)'),
    (4, ' (4th day)'), (11, ' (11th day)'), (21, ' (21st day)'),
])
def test_age_suffix_ordinals(days, expected):
    import morning_report
    importlib.reload(morning_report)
    assert morning_report._age_suffix(days) == expected


# --------------------------------------------------------------------------
# split_repeat_offenders directly
# --------------------------------------------------------------------------
def test_split_orders_repeats_oldest_first():
    import morning_report
    importlib.reload(morning_report)
    r2 = ({'user_email': 'a@x.com', 'message': 'm1'}, 'a@x.com|m1', 2, False)
    r5 = ({'user_email': 'b@x.com', 'message': 'm2'}, 'b@x.com|m2', 5, False)
    fresh1 = ({'user_email': 'c@x.com', 'message': 'm3'}, 'c@x.com|m3', 1, False)
    fixed = ({'user_email': 'd@x.com', 'message': 'm4'}, 'd@x.com|m4', 9, True)
    repeats, fresh = morning_report.split_repeat_offenders([r2, r5, fresh1, fixed])
    assert [r[2] for r in repeats] == [5, 2]      # oldest (most days) first
    assert fresh1 in fresh and fixed in fresh     # fixed never repeat-offends
