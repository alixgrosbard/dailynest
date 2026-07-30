"""claude_parser._title_date_contradiction — the ten wrong corrections found by
hand-reading the FIRST fleet dry run of /admin/title-date-correct (2026-07-29).

The endpoint has its own end-to-end tests. This file tests the DETECTOR, because
the detector is what the parse-time path uses: an abstention that only existed in
the admin tool would leave new mail getting these wrong forever.

Three classes, every case a real customer row (accounts named in the dry run,
titles verbatim, dates as stored):

  1. TERMINAL / RESUME — the title's date is when something ENDS or REOPENS. The
     stored date is already correct.
  2. SUPERSEDED — the title says outright that the date is the one it moved OFF.
  3. RANGES AS TWO FULL DATES — the compact "July 6-10" abstention did not cover
     "June 29th, 2026 - August 20th, 2026" or "08/31/2026-09/04/2026". Here the
     stored date is the range END, so taking the title's first date moves a camp
     session's row from its last day to its first.

Plus the over-fires the first cut of these rules caused, which are now guards in
their own right: an action title that OPENS with the verb ("Return the form due
08-08-2026", "End of year party June 12") must still correct.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

from claude_parser import _title_date_contradiction


# --- 1. terminal / resume ----------------------------------------------------

@pytest.mark.parametrize('stored,title', [
    # emily.silnicki — Dec 22 IS the day the closure starts; Jan 3 is the reopen.
    ('2026-12-22', 'Closed for Winter Break (through Jan 3)'),
    ('2026-11-25', 'Closed for Thanksgiving (through Nov 29)'),
    # beckykatzdavis
    ('2027-01-03', 'No Clinics End (Holiday Break resumes Jan 4)'),
    # same shapes, other cue words
    ('2026-08-13', 'Camp closed through August 20'),
    ('2026-08-13', 'School reopens September 8'),
    ('2026-08-13', 'Office closed until September 2'),
    ('2026-08-13', 'Aftercare returns September 9'),
    ('2026-08-13', 'Regular schedule back on September 10'),
])
def test_terminal_or_resume_date_abstains(stored, title):
    assert _title_date_contradiction(title, stored) == (None, '')


# --- 2. superseded / moved-from ---------------------------------------------

@pytest.mark.parametrize('stored,title', [
    # juliegessin — June 19 is the date the session moved OFF.
    ('2026-09-03', 'NORY UES Summer Camp (transferred from June 19)'),
    ('2026-09-03', 'NORY UES Summer Camp (moved from June 19)'),
    ('2026-09-03', 'Swim lesson (rescheduled from June 19)'),
    ('2026-09-03', 'Recital was originally June 19'),
    ('2026-09-03', 'Field trip, originally scheduled for June 19'),
    ('2026-09-03', 'Class photo (previously June 19)'),
])
def test_superseded_date_abstains(stored, title):
    assert _title_date_contradiction(title, stored) == (None, '')


def test_superseded_cue_is_scoped_to_the_date_after_the_cue():
    """juliegessin's other row: "Ari camp day - September 3 (transferred from
    June 19)" stored 2026-09-04. September 3 IS the right correction, so the
    abstention must not veto the whole title."""
    assert _title_date_contradiction(
        'Ari camp day - September 3 (transferred from June 19)',
        '2026-09-04') == ('2026-09-03', 'md_name')


# --- 3. ranges written as two full dates ------------------------------------

@pytest.mark.parametrize('stored,title', [
    # grace.b.ormond — stored date is the range END.
    ('2026-08-20', 'Riley Ormond 6 Weeks Monday, June 29th, 2026 - '
                   'Thursday, August 20th, 2026'),
    # joshmohrer
    ('2026-08-20', 'Lily Mohrer 2nd 4 Weeks Monday, July 27th, 2026 - '
                   'Thursday, August 20th, 2026'),
    ('2026-08-05', 'Hershey Park & Safari Overnight Tuesday, August 4th - '
                   'Wednesday, August 5th'),
    # francesmfontaine — slash form.
    ('2026-09-04', 'Family Camp Week 11 (08/31/2026-09/04/2026)'),
    # joined by words rather than a dash
    ('2026-08-20', 'Session runs June 29th, 2026 to August 20th, 2026'),
    ('2026-08-20', 'Session runs June 29th through August 20th'),
    # en dash and em dash
    ('2026-08-20', 'Camp June 29th, 2026 – August 20th, 2026'),
    ('2026-08-20', 'Camp June 29th, 2026 — August 20th, 2026'),
])
def test_two_date_range_abstains(stored, title):
    assert _title_date_contradiction(title, stored) == (None, '')


# --- the over-fires these rules caused, now guards --------------------------

@pytest.mark.parametrize('stored,title,expected', [
    # The bare imperative verb is not a resume cue. Both of these were swallowed
    # by the first cut of the terminal rule.
    ('2026-08-13', 'Return the health form due 08-08-2026', '2026-08-08'),
    ('2026-08-13', 'Return the permission slip by September 4', '2026-09-04'),
    ('2026-08-13', 'End of year party June 12', '2026-06-12'),
    # A single date is not a range, in any notation.
    ('2026-08-13', 'Picture day 10-14-26', '2026-10-14'),
    ('2026-08-13', 'Field trip on 9/18', '2026-09-18'),
    ('2026-08-13', 'Concert on 2026-09-04', '2026-09-04'),
    # The founder's anchor still corrects.
    ('2026-08-13', 'Plan and pack pajamas for camper for Friday July 10th',
     '2026-07-10'),
])
def test_safe_shapes_still_correct(stored, title, expected):
    assert _title_date_contradiction(title, stored)[0] == expected


# --- the abstentions that shipped 2026-07-28 are untouched ------------------

@pytest.mark.parametrize('title', [
    'Register for Conservatory: Scene into Song (July 6-10)',
    'Book fair Oct 12-16',
    'All-Sports Summer Camp ends (Ages 6-13)',
    'Week 6 Session End (Grades 4-6)',
    'Pickup on Tuesday',
    'Camp starts next week',
])
def test_prior_abstentions_still_hold(title):
    assert _title_date_contradiction(title, '2026-08-13') == (None, '')
