"""DEDUP_CROSS_DATE_GUARD — Strategy-1 cross-day silent delete (2026-07-30).

MEASURED FAILURE: a kindergarten phase-in day grid (13 rows, one per
group/day, all from ONE email) reached the digest as 6 rows. _dedupe_events
Strategy 1 merges any two rows sharing a gmail_id with similar titles and
never looks at their dates; normalize() strips the group/section/room tokens
that told the rows apart, so the grid collapsed and the keeper heuristic
walked the survivor forward through the series, deleting real days.

THE GUARD (default OFF): same email + similar titles + both dates present +
dates differ + BOTH dates grounded in the email's own text
(date_provenance.date_in_source, pure/deterministic, no per-user gate) ->
abstain from merging. The grounding condition keeps Strategy 1's deliberate
job intact: it collapses hallucinated-date twins ("this Sunday" fabrications),
and strip_guessed_dates only covers the provenance cohort — an unconditional
date-differ abstain would resurface WRONG-dated duplicate rows for everyone
else. Parse-layer sibling of DISTINCT_DAY_MERGE_ABSTAIN (render layer).

OFF = byte-identical, pinned at the production entry point (parse_emails).
"""
import datetime
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from claude_parser import ClaudeParser

FLAG = 'DEDUP_CROSS_DATE_GUARD'


def _dedupe(events, emails=None):
    p = ClaudeParser.__new__(ClaudeParser)
    p.timezone = 'America/New_York'
    return p._dedupe_events(events, emails)


def _future(offset_days):
    return (datetime.date.today()
            + datetime.timedelta(days=offset_days)).isoformat()


def _phase_in_grid(n=13):
    """n same-email rows differing only by group letter + date — the exact
    shape normalize() folds together (it strips 'group', so every title
    normalizes to 'kindergarten phase in <letter>' and word overlap >= the
    2-word floor)."""
    return [
        {'title': f'Kindergarten Phase-In - Group {chr(65 + i)}',
         'date': _future(10 + i),
         'gmail_id': 'm-phasein',
         'child': 'Family'}
        for i in range(n)
    ]


def _grid_email(dates, gid='m-phasein'):
    """The source email, with every grid date explicitly present in the body
    (ISO form — one of date_provenance._explicit_date_present's patterns) so
    each date is GROUNDED."""
    return {
        'id': gid,
        'sender': 'Lower School Office <office@brownstone.org>',
        'subject': 'Kindergarten phase-in schedule',
        'body': 'Phase-in schedule:\n' + '\n'.join(
            f'Group {chr(65 + i)}: {d}' for i, d in enumerate(dates)),
        'date': datetime.date.today().isoformat(),
    }


# ---------------------------------------------------------------------------
# flag semantics — default OFF feature flag, read at call time
# ---------------------------------------------------------------------------

def test_flag_default_off_read_at_call_time(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    assert claude_parser._dedup_cross_date_guard_enabled() is False
    monkeypatch.setenv(FLAG, '1')
    assert claude_parser._dedup_cross_date_guard_enabled() is True
    monkeypatch.setenv(FLAG, 'on')
    assert claude_parser._dedup_cross_date_guard_enabled() is True
    monkeypatch.setenv(FLAG, '0')
    assert claude_parser._dedup_cross_date_guard_enabled() is False
    monkeypatch.setenv(FLAG, 'garbage')
    assert claude_parser._dedup_cross_date_guard_enabled() is False


# ---------------------------------------------------------------------------
# the anchor: the phase-in day grid
# ---------------------------------------------------------------------------

def test_guard_on_every_grounded_distinct_date_row_survives(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    grid = _phase_in_grid()
    email = _grid_email([e['date'] for e in grid])
    out = _dedupe(grid, [email])
    assert sorted(e['date'] for e in out) == [e['date'] for e in grid]
    assert len(out) == 13


def test_guard_off_unset_reproduces_todays_collapse(monkeypatch):
    """Default OFF = byte-identical: the keeper walks the survivor through
    the whole series (this shape collapses all the way to one row)."""
    monkeypatch.delenv(FLAG, raising=False)
    grid = _phase_in_grid()
    email = _grid_email([e['date'] for e in grid])
    out = _dedupe(grid, [email])
    assert len(out) == 1


def test_guard_off_explicit_zero_same_collapse(monkeypatch):
    """The rollback path: =0 after a flip restores exactly the unset shape."""
    monkeypatch.setenv(FLAG, '0')
    grid = _phase_in_grid()
    email = _grid_email([e['date'] for e in grid])
    assert len(_dedupe(grid, [email])) == 1


# ---------------------------------------------------------------------------
# the hallucination shape — the guard must NOT weaken Strategy 1's real job
# ---------------------------------------------------------------------------

def test_one_grounded_one_ungrounded_date_still_merges(monkeypatch):
    """Same email, similar titles, two dates: one explicit in the body, one
    fabricated (25 days out, never mentioned). Strategy 1's hallucinated-twin
    collapse must survive the guard being ON."""
    monkeypatch.setenv(FLAG, '1')
    real, fake = _future(5), _future(25)
    email = {
        'id': 'm-halluc',
        'subject': 'Fall Festival',
        'body': f'The Fall Festival is on {real}. See you there!',
        'date': datetime.date.today().isoformat(),
    }
    evs = [
        {'title': 'Fall Festival', 'date': real, 'gmail_id': 'm-halluc'},
        {'title': 'Fall Festival Celebration', 'date': fake,
         'gmail_id': 'm-halluc'},
    ]
    assert len(_dedupe(evs, [email])) == 1


def test_no_source_email_available_keeps_the_merge(monkeypatch):
    """Grounding can't be proven without the source text -> today's merge
    behavior is kept even with the guard ON (fail-open to merge)."""
    monkeypatch.setenv(FLAG, '1')
    grid = _phase_in_grid(3)
    assert len(_dedupe(grid)) == 1          # no emails param at all
    assert len(_dedupe(_phase_in_grid(3), [])) == 1   # empty email list


def test_same_email_same_date_near_duplicate_still_merges(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    d = _future(9)
    email = {
        'id': 'm1', 'subject': 'Spring Concert',
        'body': f'Spring Concert on {d} in the gym.',
        'date': datetime.date.today().isoformat(),
    }
    evs = [
        {'title': 'Spring Concert', 'date': d, 'gmail_id': 'm1'},
        {'title': 'Spring Concert in the Gym', 'date': d, 'gmail_id': 'm1'},
    ]
    out = _dedupe(evs, [email])
    assert len(out) == 1
    assert out[0]['title'] == 'Spring Concert in the Gym'


def test_missing_date_rows_unaffected_either_way(monkeypatch):
    """One row dateless + one dated, same email: the guard requires BOTH
    dates present, so this merges with the guard ON and OFF."""
    d = _future(12)
    email = {'id': 'm2', 'subject': 'Fall Festival',
             'body': f'Fall Festival on {d}.',
             'date': datetime.date.today().isoformat()}
    evs = [
        {'title': 'Fall Festival', 'date': '', 'gmail_id': 'm2'},
        {'title': 'Fall Festival Celebration', 'date': d, 'gmail_id': 'm2'},
    ]
    for env in ('1', None):
        if env is None:
            monkeypatch.delenv(FLAG, raising=False)
        else:
            monkeypatch.setenv(FLAG, env)
        assert len(_dedupe([dict(e) for e in evs], [email])) == 1


def test_both_dates_missing_still_merges(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': 'Book Fair', 'date': '', 'gmail_id': 'm3'},
        {'title': 'Book Fair Volunteers', 'date': None, 'gmail_id': 'm3'},
    ]
    assert len(_dedupe(evs, [{'id': 'm3', 'body': 'Book fair!'}])) == 1


def test_cross_email_rows_untouched(monkeypatch):
    """Different gmail_ids never hit Strategy 1; the guard changes nothing
    for them in either state."""
    dates = [_future(10), _future(11)]
    evs = [
        {'title': 'Kindergarten Phase-In - Group A', 'date': dates[0],
         'gmail_id': 'a'},
        {'title': 'Kindergarten Phase-In - Group B', 'date': dates[1],
         'gmail_id': 'b'},
    ]
    for env in ('1', None):
        if env is None:
            monkeypatch.delenv(FLAG, raising=False)
        else:
            monkeypatch.setenv(FLAG, env)
        assert len(_dedupe([dict(e) for e in evs])) == 2


# ---------------------------------------------------------------------------
# production entry point — parse_emails end to end (fake client)
# ---------------------------------------------------------------------------

class _FakeResp:
    stop_reason = 'end_turn'

    def __init__(self, payload=None):
        text = json.dumps(payload if payload is not None else {
            'events': [], 'action_items': [],
            'schedule_changes': [], 'items_to_bring': []})
        self.content = [types.SimpleNamespace(text=text)]


def _model_response(dates):
    return {
        'events': [
            {'title': f'Kindergarten Phase-In - Group {g}', 'date': d,
             'child': 'Family', 'activity_type': 'school',
             'source_email_num': 1}
            for g, d in zip('ABCD', dates)
        ],
        'action_items': [],
        'items_to_bring': [],
        'schedule_changes': [],
    }


def _parse_phase_in_email(dates):
    email = _grid_email(dates)
    email['date'] = 'Tue, 01 Sep 2026 09:00:00 -0400'
    served = {'main': False}

    class _FakeMessages:
        def create(self, **kwargs):
            prompt = kwargs['messages'][0]['content']
            if 'EMAILS TO ANALYZE' in prompt and not served['main']:
                served['main'] = True
                return _FakeResp(_model_response(dates))
            return _FakeResp()

    parser = ClaudeParser(
        user_name='Alix',
        known_children=[{'name': 'Jack'}],
        user_email='alixgrosbard@gmail.com',
        timezone='America/New_York',
    )
    parser.client = types.SimpleNamespace(messages=_FakeMessages())
    return parser.parse_emails([email])


def test_parse_emails_guard_on_keeps_the_whole_grid(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    dates = [_future(10 + i) for i in range(4)]
    out = _parse_phase_in_email(dates)
    got = sorted((e.get('date') or '')[:10] for e in out.get('events') or [])
    assert got == dates


def test_parse_emails_default_off_collapses_the_grid(monkeypatch):
    """Byte-identity pin at the production entry point: with the flag unset,
    today's Strategy-1 collapse is exactly reproduced."""
    monkeypatch.delenv(FLAG, raising=False)
    dates = [_future(10 + i) for i in range(4)]
    out = _parse_phase_in_email(dates)
    assert len(out.get('events') or []) == 1
