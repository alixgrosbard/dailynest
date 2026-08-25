"""DASH_RANGE_TO_WORD (unset = ON) — a spaced dash between two dates or
times reads as 'to', never as a comma list.

Laura's live letter 2026-08-24 shipped 'Fall season runs September 12,
November 1, 2026' — the source said 'September 12 – November 1' and the
house dash swap (no em/en-dashes in customer copy) turned the range into
a comma list that reads as two separate dates. Same class:
'9:45 AM – 11:15 AM' shipping as '9:45 AM, 11:15 AM'.

The swap's prose behavior is untouched: 'constraints — do not bring
siblings' still becomes a comma, unspaced ranges ('3–5 PM') are still
left alone, and the digit—digit em-dash range still becomes a hyphen.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import _soften_dashes
import digest_autofix


def test_laura_date_range_reads_to(monkeypatch):
    monkeypatch.delenv('DASH_RANGE_TO_WORD', raising=False)
    assert (_soften_dashes('Fall season runs September 12 \u2013 November 1, 2026')
            == 'Fall season runs September 12 to November 1, 2026')


def test_time_range_reads_to(monkeypatch):
    monkeypatch.delenv('DASH_RANGE_TO_WORD', raising=False)
    assert _soften_dashes('9:45 AM \u2013 11:15 AM') == '9:45 AM to 11:15 AM'
    assert _soften_dashes('Drop-off 8:30 \u2014 9:00 AM') == 'Drop-off 8:30 to 9:00 AM'


def test_ordinal_and_double_hyphen_ranges(monkeypatch):
    monkeypatch.delenv('DASH_RANGE_TO_WORD', raising=False)
    assert (_soften_dashes('Camp runs June 12th \u2013 Aug. 28')
            == 'Camp runs June 12th to Aug. 28')
    assert _soften_dashes('Week of Aug 24 -- 28') == 'Week of Aug 24 to 28'


def test_prose_dashes_still_become_commas(monkeypatch):
    monkeypatch.delenv('DASH_RANGE_TO_WORD', raising=False)
    assert (_soften_dashes('class size constraints \u2014 do not bring siblings')
            == 'class size constraints, do not bring siblings')
    # Left side is a word ending in 'am', not a time token.
    assert (_soften_dashes('PROGRAM \u2014 5 things to know')
            == 'PROGRAM, 5 things to know')
    # Right side opens with a month name but no day: not a range.
    assert (_soften_dashes('Dates 24 \u2014 may change soon')
            == 'Dates 24, may change soon')


def test_unspaced_ranges_are_untouched(monkeypatch):
    monkeypatch.delenv('DASH_RANGE_TO_WORD', raising=False)
    assert _soften_dashes('Picnic 2:30\u20136:30 p.m. on the lawn') \
        == 'Picnic 2:30\u20136:30 p.m. on the lawn'
    assert _soften_dashes('Session 3\u20145 PM') == 'Session 3-5 PM'


def test_kill_switch_restores_the_comma(monkeypatch):
    monkeypatch.setenv('DASH_RANGE_TO_WORD', '0')
    assert (_soften_dashes('September 12 \u2013 November 1, 2026')
            == 'September 12, November 1, 2026')


def test_autofix_mirror_carries_the_same_rule(monkeypatch):
    monkeypatch.delenv('DASH_RANGE_TO_WORD', raising=False)
    assert (digest_autofix._soften_dashes_text('September 12 \u2014 November 1')
            == 'September 12 to November 1')
    # The autofix fixer still leaves en-dashes alone entirely.
    assert (digest_autofix._soften_dashes_text('September 12 \u2013 November 1')
            == 'September 12 \u2013 November 1')
