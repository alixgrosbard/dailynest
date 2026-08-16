"""Adaptive Coming Up window (COMING_UP_ADAPTIVE_WINDOW, 2026-08-16).

Short list if long, look further if quiet. Digest 2.0 renders only.
- Flag OFF: byte-identical — 2.0 stays on the fixed 60-day window and the
  adaptive controller is never invoked; 1.0 is untouched either way.
- Flag ON: bucket Coming Up at 30 days nearest-first; walk out to 60 then
  90 only while the email is quiet (< 40KB and < 8 Coming Up rows); long
  at 30 never adds days 31-90; a clipping 30-day render runs the existing
  farthest-first trim ladder (<=14d rows only as a last resort,
  today/tomorrow never); the safety gate is told the cutoff actually used.

Everything runs offline: no Gmail, no Anthropic, injected parsed dicts.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from digest_sender import (
    DigestSender,
    ADAPTIVE_COMING_UP_TIERS,
    ADAPTIVE_QUIET_MAX_BYTES,
    ADAPTIVE_QUIET_MAX_ROWS,
    DIGEST_RENDER_HORIZON_DAYS,
)
import oneshot_digest


FLAG = 'COMING_UP_ADAPTIVE_WINDOW'

# The render clock is pinned to Fri 2026-08-14 07:00 America/New_York
# (same anchor as tests/test_oneshot_layout.py / the frozen 7am fixture).
TODAY = '2026-08-14'


@pytest.fixture(autouse=True)
def _clean_flag():
    os.environ.pop(FLAG, None)
    yield
    os.environ.pop(FLAG, None)


def _sender(tmp, oneshot=True, dbname='adaptive.db'):
    db = Database(db_path=os.path.join(tmp, dbname))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-adaptive', 'Alix')
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._use_v2_layout = True
    s._oneshot_read_only = bool(oneshot)
    s._render_variant = 'new'
    s._force_todo_surface = True
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 8, 14, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 8, 14, 7, 0)
    return s, db, uid


def _ev(title, date, desc='', child='Jack'):
    return {
        'title': title,
        'date': date,
        'time': '',
        'child': child,
        'location': '',
        'description': desc,
        'source_sender': 'PS 87 <news@ps87.org>',
        'source_subject': title,
        'gmail_id': f'msg-{abs(hash(title)) % 10 ** 8}',
    }


def _parsed(events):
    return {
        'summary': 'A briefing.',
        'events': events,
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


# Dates relative to TODAY (Fri 2026-08-14; week ends Sun 2026-08-16):
D_TODAY = '2026-08-14'
D_WEEK = '2026-08-15'
D_10 = '2026-08-24'    # 10d out — inside 14
D_25 = '2026-09-08'    # 25d out — inside 30
D_45 = '2026-09-28'    # 45d out — tier 60
D_80 = '2026-11-02'    # 80d out — tier 90
D_100 = '2026-11-22'   # 100d out — beyond the far max


# ------------------------------------------------------------- flag OFF

def test_flag_off_keeps_sixty_day_window_and_never_reruns():
    """OFF = today's behavior, byte-identical: the 2.0 render buckets at a
    fixed 60 days (a 45d row renders, an 80d row does not) and the adaptive
    controller is never even called."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Fall soccer starts', D_45),
                  _ev('Winter recital', D_80)]
        with patch.object(DigestSender, '_v2_adaptive_coming_up_rerender',
                          side_effect=AssertionError('must not be called')):
            html = s._generate_html_v2(_parsed(events), 2)
        assert 'Fall soccer starts' in html
        assert 'Winter recital' not in html
        assert s._v2_effective_horizon_days == 60
        assert s._v2_gate_horizon_days() == 60
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_flag_on_is_scoped_to_oneshot_renders_only():
    """1.0 (non-2.0) customers are untouched even with the flag ON: the
    30-day constant applies and the controller never runs."""
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d, oneshot=False)
        assert s._coming_up_adaptive_on() is False
        events = [_ev('Bake sale', D_25), _ev('Fall soccer starts', D_45)]
        with patch.object(DigestSender, '_v2_adaptive_coming_up_rerender',
                          side_effect=AssertionError('must not be called')):
            html = s._generate_html_v2(_parsed(events), 2)
        assert 'Bake sale' in html
        assert 'Fall soccer starts' not in html   # 1.0 30-day horizon
        assert s._v2_effective_horizon_days == DIGEST_RENDER_HORIZON_DAYS
        assert s._v2_gate_horizon_days() == 30
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ------------------------------------------------------------- flag ON

def test_quiet_briefing_walks_out_to_ninety_and_never_invents():
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Picture day', D_25),
                  _ev('Fall soccer starts', D_45),
                  _ev('Winter recital', D_80),
                  _ev('Spring gala', D_100)]
        html = s._generate_html_v2(_parsed(events), 3)
        # today + this week always stay
        assert 'Camp last day' in html
        # the walk-out reached 90: 45d and 80d rows render
        assert 'Picture day' in html
        assert 'Fall soccer starts' in html
        assert 'Winter recital' in html
        # beyond the far max stays out — a quiet day is a quiet day
        assert 'Spring gala' not in html
        assert s._v2_effective_horizon_days == 90
        assert s._v2_gate_horizon_days() == 90
        assert len(html.encode('utf-8')) < ADAPTIVE_QUIET_MAX_BYTES + 25000
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_walkout_stops_at_sixty_once_no_longer_quiet():
    """Quiet at 30 -> widen to 60. The 60-day render carries >= 8 Coming Up
    rows, so the 90 tier is never taken and the 80d row stays out."""
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Bake sale', D_25),
                  _ev('Picture day', '2026-09-10')]
        # 9 distinct rows in the 31-60d band — the 60-day render is "long".
        for i, day in enumerate(('2026-09-20', '2026-09-21', '2026-09-22',
                                 '2026-09-23', '2026-09-24', '2026-09-25',
                                 '2026-09-26', '2026-09-27', '2026-09-28')):
            events.append(_ev(f'Fall program session {i + 1}', day))
        events.append(_ev('Winter recital', D_80))
        html = s._generate_html_v2(_parsed(events), 3)
        assert 'Bake sale' in html
        assert 'Fall program session 1' in html    # the 60 tier was taken
        assert 'Winter recital' not in html        # the 90 tier was not
        assert s._v2_effective_horizon_days == 60
        assert s._v2_gate_horizon_days() == 60
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_long_briefing_stays_at_thirty_days():
    """>= 8 Coming Up rows inside 30 days: do not add days 31-90. Today and
    this week are intact."""
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Family funday', D_WEEK)]
        for i, day in enumerate(('2026-08-18', '2026-08-20', '2026-08-24',
                                 '2026-08-27', '2026-08-31', '2026-09-03',
                                 '2026-09-06', '2026-09-09', '2026-09-12')):
            events.append(_ev(f'September prep item {i + 1}', day))
        events.append(_ev('Fall soccer starts', D_45))
        events.append(_ev('Winter recital', D_80))
        html = s._generate_html_v2(_parsed(events), 4)
        assert 'Camp last day' in html
        assert 'Family funday' in html
        assert 'September prep item 1' in html
        assert 'September prep item 9' in html
        assert 'Fall soccer starts' not in html
        assert 'Winter recital' not in html
        assert s._v2_effective_horizon_days == 30
        assert s._v2_gate_horizon_days() == 30
    finally:
        shutil.rmtree(d, ignore_errors=True)


# 30 distinct activity stems — titles must not share tokens or the render's
# dedup pass folds them and the byte math under test evaporates.
_STEMS = ('Robotics', 'Pottery', 'Chess', 'Swim', 'Ballet', 'Karate',
          'Violin', 'Choir', 'Soccer', 'Tennis', 'Skating', 'Drama',
          'Coding', 'Painting', 'Archery', 'Fencing', 'Rowing', 'Diving',
          'Cycling', 'Yoga', 'Judo', 'Sailing', 'Climbing', 'Baking',
          'Gymnastics', 'Debate', 'Orchestra', 'Lacrosse', 'Sculpture',
          'Astronomy')

_DESC = 'Bring water and a snack for the first meeting of the season.'


def test_clip_at_thirty_trims_farthest_first_and_never_drops_le14d():
    """A 30-day render over the final byte budget runs the EXISTING ladder:
    farthest-first behind an honest signpost. Rows due within 14 days and
    today's rows all survive."""
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY, desc=_DESC)]
        near_titles, far_titles = [], []
        # 10 rows due within 14 days (Aug 17-26)
        for i in range(10):
            day = f'2026-08-{17 + i:02d}'
            t = f'{_STEMS[i]} session begins'
            near_titles.append(t)
            events.append(_ev(t, day, desc=_DESC))
        # 14 rows in the 15-30d band (Aug 30 - Sep 12) — the trim fodder
        for i in range(14):
            n = 30 + i
            day = (f'2026-08-{n:02d}' if n <= 31
                   else f'2026-09-{n - 31:02d}')
            t = f'{_STEMS[10 + i]} session begins'
            far_titles.append(t)
            events.append(_ev(t, day, desc=_DESC))
        parsed = _parsed(events)
        # Probe the un-trimmed size with the controller stubbed to identity,
        # proving the fixture really is over budget (otherwise this test
        # tests nothing).
        probe, _db2, _uid2 = _sender(d, dbname='probe.db')
        with patch.object(DigestSender, '_v2_adaptive_coming_up_rerender',
                          new=lambda self, h, *a, **k: h):
            probe_html = probe._generate_html_v2(parsed, 5)
        assert len(probe_html.encode('utf-8')) > probe.FINAL_BYTE_BUDGET
        html = s._generate_html_v2(parsed, 5)
        size = len(html.encode('utf-8'))
        # Never dropped: today + every <=14d row.
        assert 'Camp last day' in html
        for t in near_titles:
            assert t in html, t
        # Trimmed farthest-first, behind the honest signpost.
        trimmed = [t for t in far_titles if t not in html]
        assert trimmed, 'expected the over-budget render to trim far rows'
        assert 'more coming up' in html
        # Farthest-first: the LAST-dated far row is always in the trim.
        assert far_titles[-1] in trimmed
        # ...and the trim is the far tail, not a random slice: everything
        # dated after the earliest trimmed row is trimmed too.
        first_trimmed_idx = min(far_titles.index(t) for t in trimmed)
        assert all(t in trimmed for t in far_titles[first_trimmed_idx:])
        assert size <= s.FINAL_BYTE_BUDGET
        assert s._v2_effective_horizon_days == 30
        assert s._v2_gate_horizon_days() == 30
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_widened_render_that_would_clip_is_discarded():
    """A quiet 30-day render whose 60-day widening would blow the final
    byte budget ships the 30-day render (widening can never cause a clip)
    and the gate is told 30."""
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        # Far Coming Up rows render as cheap one-liners, so a real 60-day
        # flood cannot reach the production budget from a quiet base —
        # shrink the budget on THIS instance (instance attr shadows the
        # class constant) to sit between the measured 30d (~10.3KB) and
        # 60d (~12.7KB) renders. The guard MECHANICS are under test here;
        # the production constant is owned by digest_qa_checks.
        s.FINAL_BYTE_BUDGET = 11000
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Bake sale', D_25)]
        # 28 distinct rows in the 31-60d band: quiet at 30d, over the
        # (shrunk) budget at 60d.
        import datetime as _dt
        start = _dt.date(2026, 9, 15)
        for i, stem in enumerate(_STEMS[:28]):
            day = (start + _dt.timedelta(days=i)).isoformat()
            events.append(_ev(f'{stem} fall program orientation', day,
                              desc=_DESC))
        html = s._generate_html_v2(_parsed(events), 3)
        assert 'Bake sale' in html
        assert 'Robotics fall program orientation' not in html
        assert s._v2_effective_horizon_days == 30
        assert s._v2_gate_horizon_days() == 30
        assert len(html.encode('utf-8')) <= s.FINAL_BYTE_BUDGET
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ----------------------------------------------- safety gate plumbing

def test_gate_horizon_defaults_to_thirty_when_nothing_rendered():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        assert s._v2_gate_horizon_days() == DIGEST_RENDER_HORIZON_DAYS
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_constants_match_the_card():
    assert ADAPTIVE_COMING_UP_TIERS == (30, 60, 90)
    assert ADAPTIVE_QUIET_MAX_BYTES == 40 * 1024
    assert ADAPTIVE_QUIET_MAX_ROWS == 8


def test_flag_is_registered_in_known_flags():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as f:
        src = f.read()
    assert "('COMING_UP_ADAPTIVE_WINDOW', 'bool', None)" in src


# ----------------------------------------------- Remember widening (2.0)

class _FakeDB:
    """Fake db whose get_week_ahead_events records the horizon it was
    asked for."""

    def __init__(self, events):
        self._events = events
        self.horizon_seen = 'unset'

    def get_week_ahead_events(self, user_id, as_of=None, horizon_days=None):
        self.horizon_seen = horizon_days
        return list(self._events)

    def get_dismissed_titles(self, user_id, limit=None):
        return []

    def get_open_action_items(self, user_id, as_of=None):
        return []

    def get_user_digest_history(self, user_id, limit=None):
        return []


class _LegacyFakeDB(_FakeDB):
    """A db (or test fake) that predates the horizon_days parameter."""

    def get_week_ahead_events(self, user_id, as_of=None):
        self.horizon_seen = 'legacy-call'
        return list(self._events)


def test_remember_horizon_helper_tracks_flag():
    assert oneshot_digest.remember_event_horizon_days() == 60
    os.environ[FLAG] = '1'
    assert oneshot_digest.remember_event_horizon_days() == 90
    assert oneshot_digest.ADAPTIVE_REMEMBER_HORIZON_DAYS == 90
    # The base constant is untouched — flag-off contract.
    assert oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS == 60


def test_remember_block_stays_at_sixty_when_flag_off():
    db = _FakeDB([{'title': 'Winter recital', 'start_time': D_80,
                   'child_name': 'Jack'}])
    block = oneshot_digest.build_remember_block(
        db, 'u1', 'p@example.com', TODAY, as_of=TODAY)
    assert 'Winter recital' not in block
    assert db.horizon_seen is None          # plain call, default window


def test_remember_block_reaches_ninety_when_flag_on():
    os.environ[FLAG] = '1'
    db = _FakeDB([{'title': 'Winter recital', 'start_time': D_80,
                   'child_name': 'Jack'},
                  {'title': 'Spring gala', 'start_time': D_100,
                   'child_name': 'Jack'}])
    block = oneshot_digest.build_remember_block(
        db, 'u1', 'p@example.com', TODAY, as_of=TODAY)
    assert 'Winter recital' in block        # 80d candidate now rides in
    assert 'Spring gala' not in block       # 100d stays out even at 90
    assert db.horizon_seen == 90


def test_remember_block_fails_open_on_a_legacy_db():
    """A db without the horizon_days parameter must not crash the brief
    when the flag is on — it falls back to the default window."""
    os.environ[FLAG] = '1'
    db = _LegacyFakeDB([{'title': 'Fall soccer starts', 'start_time': D_45,
                         'child_name': 'Jack'}])
    block = oneshot_digest.build_remember_block(
        db, 'u1', 'p@example.com', TODAY, as_of=TODAY)
    assert 'Fall soccer starts' in block
    assert db.horizon_seen == 'legacy-call'


# ----------------------------------------------- DB window widening

def test_get_week_ahead_events_horizon_days_widens_the_sqlite_window():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'window.db'))
        uid = db.create_user('p@example.com', 'g-window', 'Pat')
        db.add_pending_event('ev-45', 'Fall soccer starts', D_45,
                             user_id=uid)
        db.add_pending_event('ev-80', 'Winter recital', D_80, user_id=uid)
        default_titles = {e['title'] for e in
                          db.get_week_ahead_events(uid, as_of=TODAY)}
        wide_titles = {e['title'] for e in
                       db.get_week_ahead_events(uid, as_of=TODAY,
                                                horizon_days=90)}
        assert 'Fall soccer starts' in default_titles
        assert 'Winter recital' not in default_titles   # legacy 60d window
        assert 'Winter recital' in wide_titles           # 90d window
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_postgres_twin_signature_parity():
    """A backend cutover with only the SQLite side updated would TypeError
    on the first adaptive Remember read."""
    import inspect
    import database
    import database_pg
    lite = inspect.signature(
        database.Database.get_week_ahead_events).parameters
    pg = inspect.signature(
        database_pg.PostgresDatabase.get_week_ahead_events).parameters
    assert 'horizon_days' in lite and 'horizon_days' in pg
    assert (lite['horizon_days'].default is None
            and pg['horizon_days'].default is None)
