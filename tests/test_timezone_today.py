"""V11 (audit 2026-05-29): the digest's 'today' must be the PARENT's local
day, not the server's UTC day. On Render the process clock is UTC; a
west-of-UTC parent on an evening digest (e.g. 7 PM PDT = 02:00 UTC the next
day) would otherwise have same-day events filtered out as 'past' because UTC
has already rolled over to tomorrow.
"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest


# --------------------------------------------------------------------------
# time_utils.today_iso — the shared tz-aware "today" helper
# --------------------------------------------------------------------------

def test_today_iso_pacific_evening_is_previous_local_day():
    from time_utils import today_iso
    now = datetime(2026, 5, 30, 2, 0, 0, tzinfo=timezone.utc)  # 19:00 PDT, May 29
    assert today_iso('America/Los_Angeles', now=now) == '2026-05-29'


def test_today_iso_eastern_evening_is_previous_local_day():
    from time_utils import today_iso
    now = datetime(2026, 5, 30, 2, 0, 0, tzinfo=timezone.utc)  # 22:00 EDT, May 29
    assert today_iso('America/New_York', now=now) == '2026-05-29'


def test_today_iso_morning_is_same_local_day():
    from time_utils import today_iso
    now = datetime(2026, 5, 30, 14, 0, 0, tzinfo=timezone.utc)  # 07:00 PDT / 10:00 EDT
    assert today_iso('America/Los_Angeles', now=now) == '2026-05-30'


def test_today_iso_none_tz_falls_back_to_naive_utc():
    """No tz -> legacy behavior (server-local/naive), preserving back-compat."""
    from time_utils import today_iso
    now = datetime(2026, 5, 30, 2, 0, 0)  # naive
    assert today_iso(None, now=now) == '2026-05-30'


def test_today_iso_bad_tz_falls_back_safely():
    from time_utils import today_iso
    now = datetime(2026, 5, 30, 2, 0, 0)
    # An unknown tz name must not raise — falls back to the injected now.
    assert today_iso('Not/AZone', now=now) == '2026-05-30'


# --------------------------------------------------------------------------
# Parser behavior: the actual V11 bug + fix
# --------------------------------------------------------------------------

def _fake_datetime(fixed_utc):
    class _FakeDT:
        @staticmethod
        def now(tz=None):
            # tz given -> aware UTC instant (today_iso converts it); else naive (legacy)
            return fixed_utc if tz is not None else fixed_utc.replace(tzinfo=None)
        strptime = staticmethod(datetime.strptime)
    return _FakeDT


def test_parser_keeps_same_day_event_for_pacific_evening_user(monkeypatch):
    import time_utils
    import claude_parser
    # 02:00 UTC May 30 == 19:00 PDT May 29
    monkeypatch.setattr(time_utils, 'datetime',
                        _fake_datetime(datetime(2026, 5, 30, 2, 0, 0, tzinfo=timezone.utc)))

    def _batch(_b):
        return {'events': [{'title': 'Spring concert', 'date': '2026-05-29',
                            'source_email_num': 1}],
                'action_items': [], 'schedule_changes': [], 'items_to_bring': []}

    p_la = claude_parser.ClaudeParser(model='claude-sonnet-4-6',
                                      timezone='America/Los_Angeles')
    monkeypatch.setattr(p_la, '_parse_batch', _batch)
    out_la = p_la.parse_emails([{'id': 'm1', 'subject': 'c', 'sender': 'x', 'body': 'short'}])
    assert any(e['title'] == 'Spring concert' for e in out_la['events']), \
        'A same-day (Pacific) event must survive the past-date filter'

    # Contrast: a UTC/no-tz parser DROPS the same event — demonstrates the bug.
    p_utc = claude_parser.ClaudeParser(model='claude-sonnet-4-6', timezone=None)
    monkeypatch.setattr(p_utc, '_parse_batch', _batch)
    out_utc = p_utc.parse_emails([{'id': 'm1', 'subject': 'c', 'sender': 'x', 'body': 'short'}])
    assert not any(e['title'] == 'Spring concert' for e in out_utc['events']), \
        'Without tz, the UTC "today" wrongly drops the same-day event (the V11 bug)'
