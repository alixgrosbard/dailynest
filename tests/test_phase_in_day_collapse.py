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
    as 6 in grid order — pinned below, flag OFF and ON alike).

SCOPE OF THIS FLAG — SAME-DAY ONLY (architect ruling): it detects same-email
DAY-GRID SERIES (>=3 rows, >=2 days, similar stems) and collapses a series'
same-day generic/specific twins group-aware, folding the generic note into
the specific timed row. The cross-day over-merge is deliberately NOT this
flag's job: the global Strategy-1 date guard (DEDUP_CROSS_DATE_GUARD, built
separately) owns that class for ALL shapes, not just detected series. The
flag-ON specimen pin below therefore still shows deleted days — it will
move when that guard lands, and should be updated then.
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
    """Today's date-blind arm both keeps same-day redundancy classes alive
    AND deletes real days: 13 grid-order events collapse to 6. This pin is
    the measured 'why the owning pass missed' receipt — if it starts
    failing, the underlying dedup changed and the series arm must be
    re-verified."""
    monkeypatch.delenv(FLAG, raising=False)
    out = _dedupe(_specimen_events())
    assert len(out) == 6
    # Among the survivors: the other-group lunch row — while the family's
    # timed Sep 10/15/16 rows died.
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
# flag ON — same-day group-aware collapse
# ---------------------------------------------------------------------------

def test_flag_on_same_day_twin_folds_into_the_timed_row(monkeypatch):
    """The defect pair, isolated: 4 rows over 2 days (the specimen's Sep
    10/11 subset — these cross-day pairs stay under the overlap floor, so
    only the same-day arm acts). One row per day, generic note folded."""
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': 'Pre-K Transition — Group A (8:45–10:00am)',
         'date': '2026-09-10 08:45', 'gmail_id': 'g'},
        {'title': 'Pre-K Transition – Group A & B (shortened day, no lunch)',
         'date': '2026-09-10', 'gmail_id': 'g'},
        {'title': 'Pre-K Transition — Group A (10:30–11:45am)',
         'date': '2026-09-11 10:30', 'gmail_id': 'g'},
        {'title': 'Pre-K Transition – Group A & B (shortened day, no lunch)',
         'date': '2026-09-11', 'gmail_id': 'g'},
    ]
    out = _dedupe([dict(e) for e in evs])
    assert _dates(out) == ['2026-09-10', '2026-09-11']
    for e in out:
        assert 'Group A (' in e['title'], 'the timed row must survive'
        assert 'shortened day, no lunch' in (e.get('description') or '')


def test_flag_on_whole_group_folds_into_the_specific_row(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': 'Camp Ramp-Up — Whole Group (drop-off details inside)',
         'date': '2026-09-10', 'gmail_id': 'g'},
        {'title': 'Camp Ramp-Up — Group 2 (9:00–11:30am)',
         'date': '2026-09-10 09:00', 'gmail_id': 'g'},
        # NOTE: the third (cross-day) row's times are deliberately distinct
        # from the second's — same-email cross-day near-twins are the
        # pre-existing Strategy-1 over-merge class, deferred to
        # DEDUP_CROSS_DATE_GUARD (see module docstring).
        {'title': 'Camp Ramp-Up — Group 2 (10:15am–2:30pm)',
         'date': '2026-09-12 10:15', 'gmail_id': 'g'},
    ]
    out = _dedupe([dict(e) for e in evs])
    sep10 = [e for e in out if (e['date'] or '').startswith('2026-09-10')]
    assert len(sep10) == 1
    assert 'Group 2 (9:00–11:30am)' in sep10[0]['title']
    assert 'drop-off details inside' in (sep10[0].get('description') or '')


def test_flag_on_disjoint_groups_same_day_both_survive(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    evs = [
        {'title': 'Library Day — Group A (8:45am)', 'date': '2026-09-10',
         'gmail_id': 'g'},
        {'title': 'Library Day — Group B (10:15am)', 'date': '2026-09-10',
         'gmail_id': 'g'},
        # cross-day times distinct on purpose — see module docstring
        {'title': 'Library Day — Group A (1:30pm)', 'date': '2026-09-12',
         'gmail_id': 'g'},
    ]
    out = _dedupe([dict(e) for e in evs])
    assert len(out) == 3


def test_flag_on_specimen_pin_cross_day_class_still_open(monkeypatch):
    """HONEST pin: on the full 13-row specimen the flag folds the same-day
    twins it reaches, but the pre-existing cross-day over-merge still
    deletes real days (13 -> 6). One-row-per-day across the WHOLE grid is
    blocked on DEDUP_CROSS_DATE_GUARD — update this pin when it lands."""
    monkeypatch.setenv(FLAG, '1')
    out = _dedupe(_specimen_events())
    assert len(out) == 6
    # The same-day fold DID act where its pair met: Sep 11's surviving row
    # is the timed Group A row carrying the generic note.
    sep11 = [e for e in out if (e['date'] or '').startswith('2026-09-11')]
    assert len(sep11) == 1
    assert '10:30' in sep11[0]['title']
    assert 'shortened day, no lunch' in (sep11[0].get('description') or '')


def test_flag_on_non_series_behavior_unchanged(monkeypatch):
    """Fewer than 3 same-email rows / a cross-email pair: the series arm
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
