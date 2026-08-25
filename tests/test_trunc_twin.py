"""TRUNC_TWIN_FIX (unset = ON) — a truncated subject never reads "A & A".

Betty's live subject 2026-08-24: "Today: Wildlands: Zip 'n' Trek &
Zip 'n' Trek + 25 more". The real title was "Wildlands: Zip 'n' Trek &
Zip 'n' Trek Junior" (two different zip courses) and the subject budget
cut exactly the word that made the second half different, leaving what
looks like a glitchy duplicate. When a truncation leaves the text after
the last " & "/" and " joiner duplicating text before it, retreat to
the left half. Genuinely different pairs are kept; untruncated titles
are never touched.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from title_utils import preheader_clean

BETTY = "Wildlands: Zip 'n' Trek & Zip 'n' Trek Junior"
# Betty's live budget: _SUBJECT_LEAD_MAX 60 - len("Today: ") - len(" + 25 more")
BETTY_BUDGET = 60 - len('Today: ') - len(' + 25 more')


def test_bettys_subject_retreats_to_one_course(monkeypatch):
    monkeypatch.delenv('TRUNC_TWIN_FIX', raising=False)
    assert preheader_clean(BETTY, BETTY_BUDGET) == "Wildlands: Zip 'n' Trek"


def test_kill_switch_restores_the_old_bytes(monkeypatch):
    monkeypatch.setenv('TRUNC_TWIN_FIX', '0')
    assert preheader_clean(BETTY, BETTY_BUDGET) == \
        "Wildlands: Zip 'n' Trek & Zip 'n' Trek"


def test_untruncated_title_is_never_touched(monkeypatch):
    monkeypatch.delenv('TRUNC_TWIN_FIX', raising=False)
    assert preheader_clean(BETTY, 120) == BETTY
    # Even a genuine full repeat is left alone when it fits.
    assert preheader_clean('Swim & Swim', 60) == 'Swim & Swim'


def test_genuinely_different_pair_is_kept(monkeypatch):
    monkeypatch.delenv('TRUNC_TWIN_FIX', raising=False)
    # "Picnic & Potluck Dinner at the Park Pavilion" cut inside the right
    # half: "Potluck..." is not a repeat of "Picnic", so the pair stays.
    out = preheader_clean('Family Picnic & Potluck Dinner at the Pavilion', 24)
    assert out == 'Family Picnic & Potluck'


def test_and_joiner_is_covered(monkeypatch):
    monkeypatch.delenv('TRUNC_TWIN_FIX', raising=False)
    t = 'Book Fair and Book Fair Preview Night'
    # Cut lands after the repeated "Book Fair", before "Preview".
    assert preheader_clean(t, 23) == 'Book Fair'


def test_no_joiner_is_a_no_op(monkeypatch):
    monkeypatch.delenv('TRUNC_TWIN_FIX', raising=False)
    assert preheader_clean('Back to School Night for Kindergarten Families',
                           28) == 'Back to School Night'
