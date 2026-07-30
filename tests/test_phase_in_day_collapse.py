"""Phase-in DAY-GRID collapse (claude_parser._dedupe_events series arm, flag
PHASE_IN_DAY_COLLAPSE — September fall-readiness, phase-in defect 2).

WHY THE OWNING PASS MISSED (measured, this file pins it): _dedupe_events'
same-email arm (Strategy 1) is DATE-BLIND 60% word overlap. On the founder's
Pre-K specimen titles it fails both ways:
  * the same-day generic/specific pair ("Group A (8:45–10:00am)" vs
    "Group A & B (shortened day, no lunch)") shares only {pre,k,transition}
    — clock-time tokens dilute overlap below the floor, so NO collapse;
  * DIFFERENT days' rows share the series stem plus time fragments and clear
    the floor, so real days get silently DELETED (13 specimen events come out
    as 6 in grid order — pinned below as the flag-OFF behavior).

Flag ON: same-email DAY-GRID SERIES (>=3 rows, >=2 days, similar stems) are
stamped; inside a series distinct days never merge and same-day twins collapse
only group-aware (the covering row folds into the specific timed row, its
note preserved). Disjoint groups both survive.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
from claude_parser import ClaudeParser
from tests.phasein_fixture import MODEL_RESPONSE, SPECIMEN_EMAIL

FLAG = 'PHASE_IN_DAY_COLLAPSE'


def _dedupe(events):
    p = ClaudeParser.__new__(ClaudeParser)
    p.timezone = 'America/New_York'
    return p._dedupe_events(events)


def _specimen_events():
    evs = []
    for e in MODEL_RESPONSE['events']:
        e = dict(e)
        e['gmail_id'] = SPECIMEN_EMAIL['id']
        evs.append(e)
    return evs


def _dates(events):
    return sorted((e.get('date') or '')[:10] for e in events)


# ---------------------------------------------------------------------------
# flag OFF — byte-identical to today (which IS the defect, pinned honestly)
# ---------------------------------------------------------------------------

def test_flag_off_pins_todays_behavior_on_the_specimen(monkeypatch):
    """Today's date-blind arm keeps the same-day duplicates' days wrong AND
    deletes real days: 13 grid-order events collapse to 6. This pin is the
    measured 'why the owning pass missed' receipt — if it starts failing,
    the underlying dedup changed and the series arm must be re-verified."""
    monkeypatch.delenv(FLAG, raising=False)
    out = _dedupe(_specimen_events())
    assert len(out) == 6
    # Among the survivors: a generic other-group-inclusive row and the
    # B-only lunch row — while the family's timed Sep 10/15/16 rows died.
    titles = [e['title'] for e in out]
    assert any('Group B only' in t for t in titles)
    assert '2026-09-16' not in _dates(out)


def test_flag_reads_env_at_call_time(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    assert claude_parser._phase_in_day_collapse_enabled() is False
    monkeypatch.setenv(FLAG, 'garbage')
    assert claude_parser._phase_in_day_collapse_enabled() is False
    monkeypatch.setenv(FLAG, 'on')
    assert claude_parser._phase_in_day_collapse_enabled() is True


# ---------------------------------------------------------------------------
# flag ON — one row per day, nothing real deleted
# ---------------------------------------------------------------------------

def test_flag_on_specimen_yields_one_row_per_day(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    out = _dedupe(_specimen_events())
    # 13 in; Sep 10 + Sep 11 generic twins fold => 11 rows. (The Sep 15
    # B-only row is DISJOINT from the Group A row, so this flag alone keeps
    # both — scoping it away is PHASE_IN_GROUP_SCOPE's job, independently.)
    dates = _dates(out)
    assert dates == ['2026-09-09', '2026-09-10', '2026-09-11', '2026-09-14',
                     '2026-09-15', '2026-09-15', '2026-09-16', '2026-09-17',
                     '2026-09-18', '2026-09-21', '2026-09-22']


def test_flag_on_specific_timed_row_survives_with_note_folded(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    out = _dedupe(_specimen_events())
    by_day = {}
    for e in out:
        by_day.setdefault((e.get('date') or '')[:10], []).append(e)
    sep10 = [e for e in by_day['2026-09-10']
             if 'Group A (8:45' in e['title']]
    assert len(sep10) == 1, 'the timed Group A row must be the survivor'
    assert 'shortened day, no lunch' in (sep10[0].get('description') or '')
    sep11 = by_day['2026-09-11']
    assert len(sep11) == 1 and '10:30' in sep11[0]['title']
    assert 'shortened day, no lunch' in (sep11[0].get('description') or '')


def test_flag_on_good_rows_survive_untouched(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    out = _dedupe(_specimen_events())
    titles = [e['title'] for e in out]
    for keeper in ('Pre-K Orientation for Parents',
                   'Pre-K Transition — Whole Group (8:45–11:00am)',
                   'Pre-K Transition — Group A (8:45–12:00pm)',
                   'Pre-K Transition — Group A (8:45am–1:00pm, lunch day)',
                   'Pre-K Transition — Whole Group (8:45am–1:00pm, lunch for all)',
                   'Pre-K Transition – Lunch for everyone',
                   'School closed — Yom Kippur',
                   'Pre-K Regular Schedule Begins (8:45am–2:50pm)'):
        assert keeper in titles, f'{keeper!r} must survive verbatim'


def test_flag_on_disjoint_groups_same_day_both_survive(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': 'Library Day — Group A', 'date': '2026-09-10', 'gmail_id': 'g'},
        {'title': 'Library Day — Group B', 'date': '2026-09-10', 'gmail_id': 'g'},
        {'title': 'Library Day — Group A', 'date': '2026-09-12', 'gmail_id': 'g'},
    ]
    out = _dedupe([dict(e) for e in evs])
    assert len(out) == 3


def test_flag_on_non_series_behavior_unchanged(monkeypatch):
    """Fewer than 3 same-email rows / a single email pair: the series arm
    never engages, the existing strategies still apply."""
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': 'Spring Concert', 'date': '2026-09-12', 'gmail_id': 'a'},
        {'title': 'Spring Concert', 'date': '2026-09-12', 'gmail_id': 'b'},
    ]
    assert len(_dedupe([dict(e) for e in evs])) == 1


def test_flag_on_existing_split_guards_still_hold(monkeypatch):
    """The audit #8/#9 pins from test_dedupe_events_split must hold with the
    flag ON too."""
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': "Mia's Birthday Party", 'date': '2026-09-07', 'gmail_id': 'a'},
        {'title': "Jack's Birthday Party", 'date': '2026-09-07', 'gmail_id': 'b'},
    ]
    assert len(_dedupe([dict(e) for e in evs])) == 2
