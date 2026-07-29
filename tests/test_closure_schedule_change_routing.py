"""Closure class — a NO-SCHOOL day must reach the parent as a schedule_change
(type "closure"), not as an ordinary event.

MEASURED FAILURE (founder Sept-2025 corpus, run 2026-07-29): the closure class
scored 0% full extraction. One email demanded FOUR no-school dates (09-23,
09-24, 10-02, 10-13) and produced NONE as schedule_changes; two other closure
emails produced their dates as ordinary events only. Root cause: rule 7's own
worked example routes "Memorial Day, School Closed" to EVENTS, and no prompt
rule assigned closures/holidays/PD days to schedule_changes.

Everything here rides ONE default-OFF env flag, CLOSURE_SCHEDULE_CHANGE_ROUTING:
  (1) parser prompt — rule 7c + the repaired rule-7 example
  (2) digest render — a stored schedule_change the near-term box will NOT carry
      still renders as an ordinary row (instead of vanishing), and a closure
      EVENT twin on the same date is deduped against the schedule_change.

The model's own behavior can't be unit-tested, so what is pinned here is:
prompt CONTENT + byte-identity when the flag is off; the extraction SHAPE
surviving the parser's post-processing; and the RENDER shape (box vs Coming Up).
"""
import datetime
import json
import os
import sys
import types

import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from claude_parser import (
    ClaudeParser,
    _CLOSURE_ROUTING_RULE_7C,
    _RULE_7_EXAMPLE_TAIL_CLOSURE,
    _RULE_7_EXAMPLE_TAIL_DEFAULT,
)
from digest_sender import DigestSender

NY = pytz.timezone('America/New_York')

FLAG = 'CLOSURE_SCHEDULE_CHANGE_ROUTING'

# The real corpus case: one email, four no-school dates. Month/day preserved
# from the founder's Sept-2025 email; the year is moved forward so the dates are
# future-valid against the suite's clock (the parser drops past dates, which
# would mask the routing question this file exists to answer).
CLOSURE_EMAIL = {
    'id': 'm-closures',
    'sender': 'Lower School Office <office@brownstone.org>',
    'subject': 'Important dates: fall calendar reminders',
    'body': (
        'A few calendar reminders for the weeks ahead:\n'
        '* Tuesday, September 23 - No School\n'
        '* Wednesday, September 24 - No School\n'
        '* Thursday, October 2 - No School (Yom Kippur)\n'
        '* Monday, October 13 - No School (Professional Development Day)\n'
        '* Friday, October 17 - Picture Day\n'
    ),
    'date': 'Tue, 01 Sep 2026 09:00:00 -0400',
}

FOUR_DATES = ['2026-09-23', '2026-09-24', '2026-10-02', '2026-10-13']

# What the model returns once rule 7c is in the prompt: four closures, one per
# date, plus the ordinary event (picture day) that must NOT be routed.
MODEL_RESPONSE = {
    'events': [
        {'title': 'Picture Day', 'date': '2026-10-17', 'child': 'Family',
         'activity_type': 'school', 'source_email_num': 1},
    ],
    'action_items': [],
    'items_to_bring': [],
    'schedule_changes': [
        {'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
         'child': 'Family', 'source_email_num': 1},
        {'change': 'No school', 'date': '2026-09-24', 'type': 'closure',
         'child': 'Family', 'source_email_num': 1},
        {'change': 'No school: Yom Kippur', 'date': '2026-10-02',
         'type': 'closure', 'child': 'Family', 'source_email_num': 1},
        {'change': 'No school: professional development day',
         'date': '2026-10-13', 'type': 'closure', 'child': 'Family',
         'source_email_num': 1},
    ],
}


# ---------------------------------------------------------------------------
# prompt assembly
# ---------------------------------------------------------------------------

class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _capture_prompt():
    captured = {}

    class _FakeMessages:
        def create(self, **kwargs):
            captured.setdefault('prompts', []).append(
                kwargs['messages'][0]['content'])
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Jack'}, {'name': 'Lucie'}],
        user_email='alixgrosbard@gmail.com',
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    parser._parse_batch([dict(CLOSURE_EMAIL)])
    return captured['prompts'][0]


def _set_flag(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG, raising=False)
    else:
        monkeypatch.setenv(FLAG, value)


def test_flag_off_prompt_is_the_shipped_text(monkeypatch):
    """OFF = byte-identical to what customers get today."""
    _set_flag(monkeypatch, None)
    prompt = _capture_prompt()
    assert _RULE_7_EXAMPLE_TAIL_DEFAULT in prompt
    assert _RULE_7_EXAMPLE_TAIL_CLOSURE not in prompt
    assert '7c. NO-SCHOOL DAYS' not in prompt


def test_flag_on_is_exactly_the_off_prompt_plus_the_two_edits(monkeypatch):
    """The ONLY differences are (a) rule 7's example tail swapping and (b) rule
    7c appended. Nothing else in a 400-line prompt moves."""
    _set_flag(monkeypatch, None)
    off = _capture_prompt()
    _set_flag(monkeypatch, '1')
    on = _capture_prompt()
    assert off != on
    rebuilt = off.replace(_RULE_7_EXAMPLE_TAIL_DEFAULT,
                          _RULE_7_EXAMPLE_TAIL_CLOSURE + _CLOSURE_ROUTING_RULE_7C)
    assert rebuilt == on


def test_rule_7_example_no_longer_calls_a_closure_an_event(monkeypatch):
    """The root cause: the worked example listed 'Memorial Day, School Closed'
    among SIX EVENTS."""
    _set_flag(monkeypatch, '1')
    prompt = _capture_prompt()
    assert 'You MUST extract ALL SIX events as separate items' not in prompt
    assert 'FIVE of them are events' in prompt
    # the bullet itself is still there (rule 7 is still "extract everything")
    assert 'Memorial Day, School Closed' in prompt
    assert 'belongs in "schedule_changes" with type "closure"' in prompt


def test_rule_7c_covers_the_corpus_vocabulary(monkeypatch):
    _set_flag(monkeypatch, '1')
    low = _capture_prompt().lower()
    for phrase in ('no school', 'school closed', 'no classes',
                   'professional development', 'pd day', 'staff development',
                   'teacher work day', 'conference day', 'recess',
                   'yom kippur', 'winter break'):
        assert phrase in low, f'rule 7c must name {phrase!r}'


def test_rule_7c_demands_one_entry_per_date(monkeypatch):
    """The four-date anchor: a multi-date calendar email emits one
    schedule_change PER DATE, never one entry for the list."""
    _set_flag(monkeypatch, '1')
    prompt = _capture_prompt()
    assert 'ONE ENTRY PER DATE' in prompt
    assert 'FOUR schedule_changes entries' in prompt
    for frag in ('Sep 23', 'Sep 24', 'Oct 2', 'Oct 13'):
        assert frag in prompt
    assert 'DO NOT ALSO EMIT AN EVENT' in prompt


def test_rule_7c_leaves_half_day_and_early_dismissal_alone(monkeypatch):
    """Existing half-day / early-dismissal / delay behavior is explicitly
    unchanged — 7c only ADDS full no-school days to the same surface."""
    _set_flag(monkeypatch, '1')
    prompt = _capture_prompt()
    assert 'HALF DAYS / EARLY DISMISSALS / DELAYED OPENINGS are unchanged' in prompt
    for t in ('"half_day"', '"early_dismissal"', '"delay"'):
        assert t in prompt


def test_rule_7c_names_the_over_capture_cases(monkeypatch):
    """Spirit day / picture day stay ORDINARY EVENTS."""
    _set_flag(monkeypatch, '1')
    prompt = _capture_prompt()
    assert 'NOT CLOSURES' in prompt
    low = prompt.lower()
    for phrase in ('spirit day', 'picture day', 'field trips', 'assemblies'):
        assert phrase in low


def test_flag_reads_env_at_call_time(monkeypatch):
    _set_flag(monkeypatch, None)
    assert claude_parser._closure_schedule_change_routing_enabled() is False
    _set_flag(monkeypatch, 'garbage')
    assert claude_parser._closure_schedule_change_routing_enabled() is False
    _set_flag(monkeypatch, 'on')
    assert claude_parser._closure_schedule_change_routing_enabled() is True


# ---------------------------------------------------------------------------
# extraction shape — the four corpus dates survive the parser end to end
# ---------------------------------------------------------------------------

def _parse_closure_email():
    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            if 'EMAILS TO ANALYZE' not in prompt:
                # narrative/summary pass — not under test
                return _FakeResp()
            return _FakeResp(MODEL_RESPONSE)

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Jack'}],
        user_email='alixgrosbard@gmail.com',
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    return parser.parse_emails([dict(CLOSURE_EMAIL)])


def test_four_closure_dates_survive_as_schedule_changes(monkeypatch):
    _set_flag(monkeypatch, '1')
    out = _parse_closure_email()
    changes = out.get('schedule_changes') or []
    assert sorted((c.get('date') or '')[:10] for c in changes) == FOUR_DATES
    assert all((c.get('type') or '') == 'closure' for c in changes)


def test_closures_do_not_also_land_in_events(monkeypatch):
    _set_flag(monkeypatch, '1')
    out = _parse_closure_email()
    event_dates = {(e.get('date') or '')[:10] for e in (out.get('events') or [])}
    assert not (event_dates & set(FOUR_DATES))


def test_ordinary_event_still_routes_to_events(monkeypatch):
    """No over-capture: picture day is not a closure."""
    _set_flag(monkeypatch, '1')
    out = _parse_closure_email()
    titles = [(e.get('title') or '') for e in (out.get('events') or [])]
    assert any('Picture Day' in t for t in titles)
    assert not any('picture' in (c.get('change') or '').lower()
                   for c in (out.get('schedule_changes') or []))


# ---------------------------------------------------------------------------
# render shape — box vs Coming Up
# ---------------------------------------------------------------------------

def _sender(now=datetime.datetime(2026, 9, 22, 7, 0)):
    s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    s._v2_local_now_cache = NY.localize(now)
    return s


def _parsed(schedule_changes=None, events=None, coming_up=None):
    return {
        'schedule_changes': list(schedule_changes or []),
        'events': list(events or []),
        'action_items': [],
        'items_to_bring': [],
        'coming_up': list(coming_up or []),
    }


def _stored_closure(date_iso, change='No school'):
    """A schedule_change as main.py persisted it into pending_events and
    re-loaded it into coming_up (start_time / child_name column names)."""
    return {'title': change, 'start_time': date_iso, 'child_name': 'Family',
            'memory_type': 'schedule_change', 'source_email_id': 'm-closures'}


def test_imminent_closure_lands_in_the_schedule_change_block(monkeypatch):
    """Sep 23 closure, digest sent Sep 22: red-flag block, not Coming Up."""
    _set_flag(monkeypatch, '1')
    s = _sender()
    sc = [{'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
           'child': 'Family'}]
    changes, _actions, this_week, coming_up = s._v2_bucket_items(
        _parsed(schedule_changes=sc, coming_up=[_stored_closure('2026-09-23')]))
    assert [c['date'] for c in changes] == ['2026-09-23']
    html = s._v2_render_schedule_changes_block(changes)
    assert 'No school' in html
    # and it does NOT double-render as an ordinary row
    titles = [(e.get('title') or '') for e in (this_week + coming_up)]
    assert not any('No school' in t for t in titles)


def test_far_future_closure_still_reaches_the_parent(monkeypatch):
    """Oct 13 closure seen on Sep 22: the box's near-term gate drops it, so the
    STORED row must render as an ordinary row instead of vanishing. Without the
    flag half, routing closures off the events array would silently lose them."""
    _set_flag(monkeypatch, '1')
    s = _sender()
    sc = [{'change': 'No school: professional development day',
           'date': '2026-10-13', 'type': 'closure', 'child': 'Family'}]
    changes, _actions, this_week, coming_up = s._v2_bucket_items(
        _parsed(schedule_changes=sc,
                coming_up=[_stored_closure(
                    '2026-10-13', 'No school: professional development day')]))
    assert changes == []          # correctly not an "alert" 3 weeks out
    titles = [(e.get('title') or '') for e in (this_week + coming_up)]
    assert any('professional development' in t.lower() for t in titles), (
        'a far-future closure must still be visible somewhere')


def test_flag_off_keeps_todays_stored_schedule_change_behavior(monkeypatch):
    """Pin: with the flag OFF, a stored schedule_change row is still skipped in
    the event list exactly as it is today."""
    _set_flag(monkeypatch, None)
    s = _sender()
    _changes, _actions, this_week, coming_up = s._v2_bucket_items(
        _parsed(coming_up=[_stored_closure('2026-10-13')]))
    assert this_week == [] and coming_up == []


def test_closure_event_twin_is_deduped_against_the_schedule_change(monkeypatch):
    """The exhaustive newsletter pass mints EVENTS only, so it restates the
    closure. 'No school' normalizes to one token, which the word-overlap dedup
    can never match — the closure-shaped test covers it."""
    _set_flag(monkeypatch, '1')
    s = _sender()
    sc = [{'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
           'child': 'Family'}]
    twin = {'title': 'No School', 'date': '2026-09-23', 'child': 'Family'}
    changes, _actions, this_week, coming_up = s._v2_bucket_items(
        _parsed(schedule_changes=sc, events=[twin]))
    assert len(changes) == 1
    titles = [(e.get('title') or '') for e in (this_week + coming_up)]
    assert not any('No School' in t for t in titles)


def test_non_closure_event_on_the_same_day_is_not_swallowed(monkeypatch):
    """A closure must not eat an unrelated event that happens to share its
    date — the dedup needs BOTH sides closure-shaped."""
    _set_flag(monkeypatch, '1')
    s = _sender()
    sc = [{'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
           'child': 'Family'}]
    other = {'title': 'Soccer practice at Riverside', 'date': '2026-09-23',
             'child': 'Jack'}
    _changes, _actions, this_week, coming_up = s._v2_bucket_items(
        _parsed(schedule_changes=sc, events=[other]))
    titles = [(e.get('title') or '') for e in (this_week + coming_up)]
    assert any('Soccer practice' in t for t in titles)


def test_stored_closure_reaches_the_box_on_the_day_it_matters(monkeypatch):
    """The closure was extracted three weeks ago, so TODAY'S parse has nothing.
    Only the stored pending_events row remains. It must still get the red-flag
    treatment on the day it lands — that is the whole point of the class."""
    _set_flag(monkeypatch, '1')
    s = _sender(datetime.datetime(2026, 10, 12, 7, 0))
    changes, _actions, this_week, coming_up = s._v2_bucket_items(
        _parsed(coming_up=[_stored_closure(
            '2026-10-13', 'No school: professional development day')]))
    assert [c['date'] for c in changes] == ['2026-10-13']
    assert 'professional development' in s._v2_render_schedule_changes_block(
        changes).lower()
    titles = [(e.get('title') or '') for e in (this_week + coming_up)]
    assert not any('professional development' in t.lower() for t in titles)


def test_consecutive_no_school_days_are_not_collapsed(monkeypatch):
    """Two-day closures (Rosh Hashanah, a Thu+Fri conference pair) are two
    distinct days off. The near-date fuzzy dedup treated the second as a
    hallucinated neighbour of the first and dropped it — the parent then plans
    childcare for one day instead of two."""
    _set_flag(monkeypatch, '1')
    s = _sender(datetime.datetime(2026, 9, 1, 7, 0))
    sc = [{'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
           'child': 'Family'},
          {'change': 'No school', 'date': '2026-09-24', 'type': 'closure',
           'child': 'Family'}]
    _changes, _a, this_week, coming_up = s._v2_bucket_items(
        _parsed(schedule_changes=sc,
                coming_up=[_stored_closure('2026-09-23'),
                           _stored_closure('2026-09-24')]))
    dates = [(e.get('date') or e.get('start_time') or '')[:10]
             for e in (this_week + coming_up)]
    assert '2026-09-23' in dates and '2026-09-24' in dates


def test_far_future_closure_does_not_double_render(monkeypatch):
    """One closure, one row. The stored copy renders; the model's event twin (if
    another pass mints one) is deduped against it."""
    _set_flag(monkeypatch, '1')
    s = _sender(datetime.datetime(2026, 9, 1, 7, 0))
    sc = [{'change': 'No school', 'date': '2026-09-23', 'type': 'closure',
           'child': 'Family'}]
    twin = {'title': 'No School', 'date': '2026-09-23', 'child': 'Family'}
    _changes, _a, this_week, coming_up = s._v2_bucket_items(
        _parsed(schedule_changes=sc, events=[twin],
                coming_up=[_stored_closure('2026-09-23')]))
    rows = [e for e in (this_week + coming_up)
            if 'no school' in (e.get('title') or '').lower()]
    assert len(rows) == 1


def test_early_dismissal_behavior_unchanged(monkeypatch):
    """Pin the existing half-day / early-dismissal path: near-term change in the
    box, its same-day event twin deduped — identical with the flag on and off."""
    sc = [{'change': 'Early dismissal at 12:00pm for all grades',
           'date': '2026-09-23', 'type': 'early_dismissal', 'child': 'Family'}]
    twin = {'title': 'Early dismissal at 12:00pm for all grades',
            'date': '2026-09-23', 'child': 'Family'}
    results = []
    for flag in (None, '1'):
        _set_flag(monkeypatch, flag)
        s = _sender()
        changes, _a, this_week, coming_up = s._v2_bucket_items(
            _parsed(schedule_changes=sc, events=[twin]))
        html = s._v2_render_schedule_changes_block(changes)
        results.append((len(changes), 'Early dismissal' in html,
                        len(this_week) + len(coming_up)))
    assert results[0] == results[1] == (1, True, 0)
