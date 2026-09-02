"""A generic preset applies to the family it was seeded for, with no
inbox or timezone proof. Eisenhower (Hopkins, MN) was put on file for Nora on
2026-09-01; the proof gate added later that night would have taken it back
off her letter the next morning. Waverly Park is a two-word distinctive name
and is not generic."""
import school_calendar as sc


def test_pinned_family_gets_the_generic_preset_without_proof():
    ctx = {'timezone': '', 'sender_domains': set(), 'email': 'norafmurphy@gmail.com'}
    assert sc.preset_for_school('Eisenhower', user_ctx=ctx) is sc.PRESETS['hopkins-eisenhower-2026-27']


def test_other_family_still_needs_proof():
    ctx = {'timezone': 'America/New_York', 'sender_domains': set(), 'email': 'someone@example.com'}
    assert sc.preset_for_school('Eisenhower', user_ctx=ctx) is None


def test_waverly_park_is_not_generic():
    assert sc.preset_is_generic(sc.PRESETS['fwisd-waverly-park-2026-27']) is False
    assert sc.preset_for_school('Waverly Park', user_ctx=None) is sc.PRESETS['fwisd-waverly-park-2026-27']
