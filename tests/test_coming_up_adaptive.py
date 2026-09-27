"""Adaptive Coming Up (ADAPTIVE_COMING_UP_ENABLED, 2026-08-16).

Built to the REVISED plan (PR #41,
docs/plans/2026-08-16-adaptive-coming-up-plan.md) — the originally-signed
30-day base was CUT in review:
- Flag OFF: byte-identical — 2.0 stays on the fixed 60-day window and the
  adaptive controller is never invoked; 1.0 is untouched either way.
- Flag ON (founder-first): typical briefing = today's 2.0 (horizon 60,
  NEVER 30 — Mason's Multi-Sport at day 31 is the anchor); quiet (raw HTML
  under 40,000 bytes, bytes only) walks the render to 90 as a strict
  SUPERSET of the 60-day render; a whale (over HARD_FIT_CEILING) runs
  tier 1 only of the existing never-clip ladder.
- Unflagged (plan PR (a)): the safety gate is told the cutoff the render
  actually used, and a deliberately trimmed pile never unfolded_source-holds.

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
    ADAPTIVE_QUIET_HORIZON_DAYS,
    ADAPTIVE_QUIET_MAX_BYTES,
    DIGEST_RENDER_HORIZON_DAYS,
)
import digest_safety_gate
import oneshot_digest


FLAG = 'ADAPTIVE_COMING_UP_ENABLED'
NARROW_ENV = 'ADAPTIVE_COMING_UP_ACCOUNTS'
FOUNDER = 'alixgrosbard@gmail.com'

# The render clock is pinned to Fri 2026-08-14 07:00 America/New_York
# (same anchor as tests/test_oneshot_layout.py / the frozen 7am fixture).
TODAY = '2026-08-14'


@pytest.fixture(autouse=True)
def _clean_env():
    for k in (FLAG, NARROW_ENV):
        os.environ.pop(k, None)
    yield
    for k in (FLAG, NARROW_ENV):
        os.environ.pop(k, None)


def _sender(tmp, oneshot=True, dbname='adaptive.db'):
    db = Database(db_path=os.path.join(tmp, dbname))
    uid = db.create_user(FOUNDER, 'g-adaptive', 'Alix')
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
D_31 = '2026-09-14'    # day 31 — the Mason anchor (dies under a 30-day cap)
D_45 = '2026-09-28'    # 45d out — inside 60
D_75 = '2026-10-28'    # 75d out — the quiet-walk band
D_100 = '2026-11-22'   # 100d out — beyond the far max


# 30 distinct activity stems — titles must not share tokens or the render's
# dedup pass folds them and the byte math under test evaporates.
_STEMS = ('Robotics', 'Pottery', 'Chess', 'Swim', 'Ballet', 'Karate',
          'Violin', 'Choir', 'Soccer', 'Tennis', 'Skating', 'Drama',
          'Coding', 'Painting', 'Archery', 'Fencing', 'Rowing', 'Diving',
          'Cycling', 'Yoga', 'Judo', 'Sailing', 'Climbing', 'Baking',
          'Gymnastics', 'Debate', 'Orchestra', 'Lacrosse', 'Sculpture',
          'Astronomy')

_DESC = 'Bring water and a snack for the first meeting of the season.'


# ------------------------------------------------------------- flag OFF

def test_flag_off_keeps_sixty_day_window_and_never_reruns():
    """OFF = today's behavior, byte-identical: the 2.0 render buckets at a
    fixed 60 days (a 45d row renders, a 75d row does not) and the adaptive
    controller is never even called."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Fall soccer starts', D_45),
                  _ev('Winter recital', D_75)]
        with patch.object(DigestSender, '_v2_adaptive_coming_up_rerender',
                          side_effect=AssertionError('must not be called')):
            html = s._generate_html_v2(_parsed(events), 2)
        assert 'Fall soccer starts' in html
        assert 'Winter recital' not in html
        assert s._render_horizon_days == 60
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
        assert s._render_horizon_days == DIGEST_RENDER_HORIZON_DAYS
        assert s._v2_gate_horizon_days() == 30
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_founder_first_allowlist_and_narrowing_env():
    assert oneshot_digest.adaptive_coming_up_enabled_for(FOUNDER) is False
    os.environ[FLAG] = '1'
    assert oneshot_digest.adaptive_coming_up_enabled_for(FOUNDER) is True
    assert oneshot_digest.adaptive_coming_up_enabled_for(
        'someone.else@gmail.com') is False
    # The env may only NARROW the frozenset — it can exclude the founder
    # but never admit an address outside the allowlist.
    os.environ[NARROW_ENV] = 'someone.else@gmail.com'
    assert oneshot_digest.adaptive_coming_up_enabled_for(FOUNDER) is False
    assert oneshot_digest.adaptive_coming_up_enabled_for(
        'someone.else@gmail.com') is False


# ------------------------------------------------------------- flag ON

def test_mason_multi_sport_stays_at_day_31():
    """The accepted INVERT of the originally-signed 30-day cap, not an
    accident: 8 post-week rows inside 30 days is a normal September, not
    'long' — and a 30-day cap would delete Mason's Multi-Sport at day 31,
    the exact defect 2.0 was raised to 60 to fix. Flag ON keeps it."""
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY)]
        for i, day in enumerate(('2026-08-18', '2026-08-20', '2026-08-24',
                                 '2026-08-27', '2026-08-31', '2026-09-03',
                                 '2026-09-06', '2026-09-09')):
            events.append(_ev(f'{_STEMS[i]} session begins', day))
        events.append(_ev("Mason's Multi-Sport practice", D_31))
        html = s._generate_html_v2(_parsed(events), 4)
        # (the apostrophe HTML-escapes, so match past it)
        assert 'Multi-Sport practice' in html
        assert 'Camp last day' in html
        assert f'{_STEMS[0]} session begins' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_quiet_briefing_walks_to_ninety_and_never_invents():
    os.environ[FLAG] = '1'
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Picture day', D_25),
                  _ev('Fall soccer starts', D_45),
                  _ev('Winter recital', D_75),
                  _ev('Spring gala', D_100)]
        html = s._generate_html_v2(_parsed(events), 3)
        # today + this week always stay; the 60-day set is untouched
        assert 'Camp last day' in html
        assert 'Picture day' in html
        assert 'Fall soccer starts' in html
        # the quiet walk reached 90: the 75d row rides in
        assert 'Winter recital' in html
        # beyond the far max stays out — a quiet day is a quiet day
        assert 'Spring gala' not in html
        assert s._render_horizon_days == ADAPTIVE_QUIET_HORIZON_DAYS
        assert s._v2_gate_horizon_days() == 90
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_quiet_walk_with_empty_far_band_is_byte_identical():
    """Nothing at 61-90 = a genuine quiet day. The walk re-render adds
    nothing, so the ON email is byte-identical to the OFF email — no
    invented rows, ever."""
    d = tempfile.mkdtemp()
    try:
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Picture day', D_25),
                  _ev('Fall soccer starts', D_45)]
        # Same sender for both renders — signed row URLs embed the user id.
        s, _db1, _uid1 = _sender(d)
        html_off = s._generate_html_v2(_parsed(events), 3)
        off_horizon = s._render_horizon_days
        os.environ[FLAG] = '1'
        html_on = s._generate_html_v2(_parsed(events), 3)
        assert html_on == html_off
        # ...but the gate is told the walk genuinely considered 90 days.
        assert off_horizon == 60
        assert s._render_horizon_days == 90
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_ninety_walk_is_a_superset_of_the_sixty_render():
    """Plan hide-invariant #1: walking to 90 must never cost a row the
    60-day briefing already had."""
    d = tempfile.mkdtemp()
    try:
        events = [_ev('Camp last day', D_TODAY),
                  _ev('Family funday', D_WEEK),
                  _ev('Robotics open house', D_10),
                  _ev('Picture day', D_25),
                  _ev("Mason's Multi-Sport practice", D_31),
                  _ev('Fall soccer starts', D_45),
                  _ev('Winter recital', D_75)]
        titles_0_60 = ['Camp last day', 'Family funday', 'Robotics open house',
                       'Picture day', 'Multi-Sport practice',
                       'Fall soccer starts']
        # Same sender for both renders — signed row URLs embed the user id,
        # so cross-instance byte/title comparisons would diff on tokens.
        s, _db1, _uid1 = _sender(d)
        html_off = s._generate_html_v2(_parsed(events), 3)
        os.environ[FLAG] = '1'
        html_on = s._generate_html_v2(_parsed(events), 3)
        for t in titles_0_60:
            assert t in html_off, t
            assert t in html_on, t     # superset: nothing lost by walking
        assert 'Winter recital' not in html_off
        assert 'Winter recital' in html_on
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _typical_events():
    """~65KB of unique rows: over the 40,000 quiet bar, under
    HARD_FIT_CEILING — the typical-busy shape that must render exactly
    like today's 2.0."""
    import datetime as _dt
    events = [_ev('Camp last day', D_TODAY, desc=_DESC)]
    base = _dt.date(2026, 8, 17)
    for i, stem in enumerate(_STEMS[:24]):
        day = (base + _dt.timedelta(days=i)).isoformat()
        events.append(_ev(f'{stem} session begins', day, desc=_DESC))
    return events


def test_typical_briefing_is_byte_identical_to_today():
    """Plan product rule #1: typical inbox, flag ON = today's 2.0. No walk
    (over the quiet bar), no trim (under the ceiling), same bytes."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        parsed = _parsed(_typical_events())
        html_off_1 = s._generate_html_v2(parsed, 5)
        html_off_2 = s._generate_html_v2(parsed, 5)
        assert html_off_1 == html_off_2     # determinism guard
        size = len(html_off_1.encode('utf-8'))
        assert ADAPTIVE_QUIET_MAX_BYTES < size <= s.HARD_FIT_CEILING
        os.environ[FLAG] = '1'
        html_on = s._generate_html_v2(parsed, 5)
        assert html_on == html_off_1
        assert s._render_horizon_days == 60
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_whale_runs_tier_one_only_and_protects_the_never_drop_set():
    """Plan product rule #3: over HARD_FIT_CEILING, trim farthest-first
    Looking-Ahead rows beyond today+14d behind the honest signpost — and
    ONLY those. Today, this week, ≤14d rows, the 16-day medical row
    (nearest far candidate, trimmed last) and the school-calendar day all
    survive; tiers 2-5 never run."""
    os.environ[FLAG] = '1'
    # Since the one kid-tag rule and the fit pass (2026-09-21) each row
    # renders ~300 bytes lighter, so the old fixture stopped being a whale
    # and this test could no longer reach the trim it is about. A fuller
    # detail line puts it back over the ceiling; the rows are unchanged.
    _WHALE_DESC = (_DESC + ' Coaches will walk families through the season '
                   'calendar, the uniform order, carpool sign-ups, the snack '
                   'rota and the medical form, and answer questions after. '
                   'Please arrive ten minutes early so check-in does not '
                   'hold up the start, and park on the far side of the lot.')
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events = [_ev('Camp last day', D_TODAY, desc=_WHALE_DESC),
                  _ev('Family funday', D_WEEK, desc=_WHALE_DESC)]
        near_titles = []
        # 10 rows due within 14 days (Aug 17-26)
        for i in range(10):
            day = f'2026-08-{17 + i:02d}'
            t = f'{_STEMS[i]} session begins'
            near_titles.append(t)
            events.append(_ev(t, day, desc=_WHALE_DESC))
        # The far band (>14d, inside 60): a 16-day medical row first, then
        # 18 generic rows Aug 31 - Sep 17.
        far_by_date = {'2026-08-30': 'Cardiology follow-up visit'}
        events.append(_ev('Cardiology follow-up visit', '2026-08-30',
                          desc=_WHALE_DESC))
        import datetime as _dt
        base = _dt.date(2026, 8, 31)
        for i, stem in enumerate(_STEMS[10:28]):
            day = (base + _dt.timedelta(days=i)).isoformat()
            far_by_date[day] = f'{stem} program orientation'
            events.append(_ev(f'{stem} program orientation', day,
                              desc=_WHALE_DESC))
        # A published school-calendar structure day on Sep 16 — exempt
        # from the trim even though it is nearly the farthest row.
        s._v2_school_calendar_protected_dates = lambda: {'2026-09-16'}
        parsed = _parsed(events)
        # Prove the fixture really is a whale (controller stubbed off).
        probe, _db2, _uid2 = _sender(d, dbname='probe.db')
        with patch.object(DigestSender, '_v2_adaptive_coming_up_rerender',
                          new=lambda self, h, *a, **k: h):
            probe_html = probe._generate_html_v2(parsed, 5)
        assert len(probe_html.encode('utf-8')) > probe.HARD_FIT_CEILING
        html = s._generate_html_v2(parsed, 5)
        size = len(html.encode('utf-8'))
        assert size <= s.HARD_FIT_CEILING
        # Never dropped: today, this week, every <=14d row.
        assert 'Camp last day' in html
        assert 'Family funday' in html
        for t in near_titles:
            assert t in html, t
        # The 16-day medical row is the LAST far candidate to trim — with
        # farther rows available it survives.
        assert 'Cardiology follow-up visit' in html
        # The school-calendar day survives; the farthest unprotected row
        # is trimmed, behind the honest signpost.
        assert far_by_date['2026-09-16'] in html
        assert far_by_date['2026-09-17'] not in html
        assert 'more coming up' in html
        # Tier 3 (this-week trim) never ran.
        assert 'more this week' not in html
        # The trim recorded its dates for the gate, all beyond today+14.
        trimmed = s._v2_final_trim_dates
        assert trimmed and all(t > '2026-08-28' for t in trimmed)
        assert '2026-09-17' in trimmed
        assert s._render_horizon_days == 60
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ----------------------------------------------- safety gate (plan PR a)

def _pile(date, n=6, src='src-packet-1'):
    return [{'title': f'Welcome packet item {i}', 'date': date,
             'gmail_id': src, 'source_sender': 'School <x@school.org>',
             'source_subject': 'Welcome packet'} for i in range(n)]


def test_gate_horizon_defaults_to_thirty_when_nothing_rendered():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        assert s._v2_gate_horizon_days() == DIGEST_RENDER_HORIZON_DAYS
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_unfolded_source_uses_the_stamped_cutoff():
    """With the real 2.0 cutoff (today+60) stamped: a zero-rendered day-75
    pile is exempt (beyond horizon, expected); a zero-rendered day-45 pile
    is NOT exempt — it is the real hold the old today+30 stamp wrongly
    excused."""
    html = '<html><body>nothing rendered</body></html>'
    cutoff_60 = '2026-10-13'
    findings_75 = digest_safety_gate.check_unfolded_source(
        html, {'events': _pile(D_75)}, render_horizon_date=cutoff_60)
    assert findings_75 == []
    findings_45 = digest_safety_gate.check_unfolded_source(
        html, {'events': _pile(D_45)}, render_horizon_date=cutoff_60)
    assert findings_45 and findings_45[0].check_id == 'unfolded_source'


def test_deliberately_trimmed_pile_does_not_hold():
    """Plan hide-invariant #2: a day-45 pile the adaptive trim removed on
    purpose (signposted, recoverable) must not park the whole send."""
    html = '<html><body>+6 more coming up.</body></html>'
    cutoff_60 = '2026-10-13'
    pd = {'events': _pile(D_45)}
    # Without the trim record this is a hold (pinned above) — with it, not.
    findings = digest_safety_gate.check_unfolded_source(
        html, pd, render_horizon_date=cutoff_60,
        final_trim_dates={D_45})
    assert findings == []


def test_evaluate_and_act_accepts_final_trim_dates():
    import inspect
    params = inspect.signature(digest_safety_gate.evaluate_and_act).parameters
    assert 'final_trim_dates' in params
    assert params['final_trim_dates'].default is None


# ----------------------------------------------- Remember (thin store only)

class _FakeDB:
    """Fake db whose get_week_ahead_events records the horizon it was
    asked for on its most recent call."""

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


def _store_ev(title, date):
    return {'title': title, 'start_time': date, 'child_name': 'Jack'}


def test_remember_constants_unchanged():
    assert oneshot_digest.REMEMBER_EVENT_HORIZON_DAYS == 60
    assert oneshot_digest.ADAPTIVE_REMEMBER_HORIZON_DAYS == 90
    assert oneshot_digest.ADAPTIVE_THIN_STORE_EVENTS == 10


def test_remember_stays_sixty_when_flag_off():
    db = _FakeDB([_store_ev('Winter recital', D_75)])
    block = oneshot_digest.build_remember_block(
        db, 'u1', FOUNDER, TODAY, as_of=TODAY)
    assert 'Winter recital' not in block
    assert db.horizon_seen is None          # plain call, default window


def test_remember_widens_to_ninety_only_on_a_thin_store():
    os.environ[FLAG] = '1'
    db = _FakeDB([_store_ev('Fall soccer starts', D_45),
                  _store_ev('Winter recital', D_75),
                  _store_ev('Spring gala', D_100)])
    block = oneshot_digest.build_remember_block(
        db, 'u1', FOUNDER, TODAY, as_of=TODAY)
    assert db.horizon_seen == 90            # thin store -> widened re-fetch
    assert 'Fall soccer starts' in block
    assert 'Winter recital' in block        # 75d candidate rides in
    assert 'Spring gala' not in block       # 100d stays out even at 90


def test_remember_fetch_stays_default_on_a_busy_store():
    """>= ADAPTIVE_THIN_STORE_EVENTS stored events within 60 days: no
    widened re-fetch, no extra prompt tokens, 75d stays out."""
    os.environ[FLAG] = '1'
    events = [_store_ev(f'{s} session begins', f'2026-09-{10 + i:02d}')
              for i, s in enumerate(_STEMS[:10])]
    events.append(_store_ev('Winter recital', D_75))
    db = _FakeDB(events)
    block = oneshot_digest.build_remember_block(
        db, 'u1', FOUNDER, TODAY, as_of=TODAY)
    assert db.horizon_seen is None          # the widened call never happened
    assert 'Winter recital' not in block


def test_remember_empty_far_band_is_byte_identical_at_both_widths():
    """A thin store with nothing at 61-90: the widened fetch changes no
    prompt byte."""
    events = [_store_ev('Fall soccer starts', D_45)]
    db_off = _FakeDB(list(events))
    block_off = oneshot_digest.build_remember_block(
        db_off, 'u1', FOUNDER, TODAY, as_of=TODAY)
    os.environ[FLAG] = '1'
    db_on = _FakeDB(list(events))
    block_on = oneshot_digest.build_remember_block(
        db_on, 'u1', FOUNDER, TODAY, as_of=TODAY)
    assert db_on.horizon_seen == 90
    assert block_on == block_off


def test_remember_fails_open_on_a_legacy_db():
    """A db without the horizon_days parameter must not crash the brief
    when the flag is on — the default window (and the 60-day filter)
    apply."""
    os.environ[FLAG] = '1'
    db = _LegacyFakeDB([_store_ev('Fall soccer starts', D_45),
                        _store_ev('Winter recital', D_75)])
    block = oneshot_digest.build_remember_block(
        db, 'u1', FOUNDER, TODAY, as_of=TODAY)
    assert 'Fall soccer starts' in block
    assert 'Winter recital' not in block    # filter stayed at 60
    assert db.horizon_seen == 'legacy-call'


def test_conserve_horizon_is_not_widened():
    """Plan: do NOT widen conserve. The enrolled/phase-in exception stays
    on the fixed 60-day constant."""
    import inspect
    src = inspect.getsource(oneshot_digest.conserve_open_items)
    assert 'REMEMBER_EVENT_HORIZON_DAYS' in src
    assert 'ADAPTIVE_REMEMBER_HORIZON_DAYS' not in src


# ----------------------------------------------- registry + DB window

def test_constants_match_the_plan():
    assert ADAPTIVE_QUIET_MAX_BYTES == 40000
    assert ADAPTIVE_QUIET_HORIZON_DAYS == 90


def test_flag_is_registered_in_known_flags():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'web_server.py'), encoding='utf-8') as f:
        src = f.read()
    assert "('ADAPTIVE_COMING_UP_ENABLED', 'bool', None)" in src


def test_get_week_ahead_events_default_window_is_unchanged():
    """The DB default stays ~61 days; horizon_days=90 widens on request."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'window.db'))
        uid = db.create_user('p@example.com', 'g-window', 'Pat')
        db.add_pending_event('ev-45', 'Fall soccer starts', D_45,
                             user_id=uid)
        db.add_pending_event('ev-75', 'Winter recital', D_75, user_id=uid)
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
    on the first thin-store Remember read."""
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
