"""ONESHOT_TITLED_DATE_STALE (unset = ON) — undate a row dated past its
own title's date.

Laura's live letter (2026-08-24): "Register for Puzzle Palooza on
August 26" rendered under Fri, Sep 4 — the task would surface nine days
after the party. The row keeps its words (the title still says the real
day) and loses the invented date. Never hidden, never dropped.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest

PALOOZA = ('Register for Puzzle Palooza on August 26 '
           '($35/team or $12/individual)')


def _parsed():
    return {
        'events': [],
        'action_items': [
            {'task': PALOOZA, 'deadline': '2026-09-04'},
        ],
    }


def test_lauras_palooza_row_is_undated_not_hidden(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    parsed = _parsed()
    findings = oneshot_digest.titled_date_stale_findings(parsed)
    assert len(findings) == 1
    f = findings[0]
    assert f['title'] == PALOOZA
    assert f['action'] == 'undate'
    assert f['cls'] == 'titled_date_stale'
    acted = oneshot_digest.apply_check_actions(parsed, findings)
    assert acted.get('undate') == 1
    row = parsed['action_items'][0]
    assert row.get('deadline') is None
    assert row.get('_check_undated')
    assert not oneshot_digest._row_marked_hidden(row)


def test_dated_on_or_just_after_the_titled_day_is_normal(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    for iso in ('2026-08-20', '2026-08-26', '2026-08-27'):
        parsed = {'events': [], 'action_items': [
            {'task': PALOOZA, 'deadline': iso}]}
        assert oneshot_digest.titled_date_stale_findings(parsed) == [], iso


def test_multi_date_title_compares_against_the_latest(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    # Laura's Girl Scouts row: "Events on August 30 and November 8".
    # Dated November 8 = the latest stated date, so nothing fires.
    parsed = {'events': [
        {'title': 'Girl Scouts: events on August 30 and November 8',
         'date': '2026-11-08'}], 'action_items': []}
    assert oneshot_digest.titled_date_stale_findings(parsed) == []
    # Dated past BOTH stated dates -> stale.
    parsed2 = {'events': [
        {'title': 'Girl Scouts: events on August 30 and November 8',
         'date': '2026-11-20'}], 'action_items': []}
    out = oneshot_digest.titled_date_stale_findings(parsed2)
    assert len(out) == 1 and out[0]['action'] == 'undate'


def test_span_titles_are_skipped(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    parsed = {'events': [
        {'title': 'Camp K week of August 31', 'date': '2026-09-03'},
        {'title': 'Fall session runs September 12', 'date': '2026-10-01'},
        {'title': 'Swim lessons starting June 1', 'date': '2026-06-15'},
    ], 'action_items': []}
    assert oneshot_digest.titled_date_stale_findings(parsed) == []


def test_slash_dates_and_dateless_titles_do_not_participate(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    parsed = {'events': [
        {'title': 'ASE August Camp - 8/24 session', 'date': '2026-08-28'},
        {'title': 'Picture day', 'date': '2026-08-28'},
    ], 'action_items': []}
    assert oneshot_digest.titled_date_stale_findings(parsed) == []


def test_year_boundary_is_fail_safe(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    # "December 15" on a January date reads as next December with the
    # assigned year — never flagged, by design.
    parsed = {'events': [
        {'title': 'Winter recital on December 15', 'date': '2027-01-10'},
    ], 'action_items': []}
    assert oneshot_digest.titled_date_stale_findings(parsed) == []


def test_store_floor_rows_are_skipped(monkeypatch):
    monkeypatch.delenv('ONESHOT_TITLED_DATE_STALE', raising=False)
    parsed = _parsed()
    parsed['action_items'][0]['_from_store'] = True
    assert oneshot_digest.titled_date_stale_findings(parsed) == []


def test_kill_switch_off_is_a_no_op(monkeypatch):
    monkeypatch.setenv('ONESHOT_TITLED_DATE_STALE', '0')
    assert oneshot_digest.titled_date_stale_findings(_parsed()) == []
