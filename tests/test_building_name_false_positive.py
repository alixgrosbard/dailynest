"""Area 1 (2026-06-04): a division word used as a DESTINATION ("Middle School
Office") is a place, not a division event — title_school_level must return None
so it isn't grade-filtered off a lower-school family. But real division events
that merely happen in a venue (gym/auditorium/library) must STILL filter."""

from grade_utils import title_school_level, apply_grade_mismatch_guard


def test_destination_phrases_return_none():
    for t in ('Middle School Office', 'High School Front Desk',
              'Upper School Main Office', 'Middle School Reception',
              "Lower School Nurse's Office", 'High School Office hours'):
        assert title_school_level(t) is None, t


def test_real_division_events_still_filter():
    # Guardrail (critic): venue words alone must NOT suppress the level —
    # these host genuine division events and must still be grade-filterable.
    assert title_school_level('Middle School Band Concert in the Auditorium') == 'middle'
    assert title_school_level('High School Gym') == 'high'
    assert title_school_level('Upper School Library') == 'high'
    assert title_school_level('Prom 2026') == 'high'
    assert title_school_level('Class of 2026 Commencement') == 'high'
    assert title_school_level('Varsity Tryouts') == 'high'
    assert title_school_level('MS Students Arrive') == 'middle'
    assert title_school_level('HS Arch Day') == 'high'


def test_destination_with_independent_signal_still_high():
    # Office phrase present, but 'prom' is an independent HS-event signal.
    assert title_school_level('High School Office Prom Tickets') == 'high'


def test_middle_school_office_kept_for_lower_grader_endtoend():
    items = [{'title': 'Drop off summer reads at the Middle School Office',
              'child': 'Family'}]
    kept, filtered = apply_grade_mismatch_guard(
        items, ['1'], item_kind='event', kid_grades={'Jack': '1'})
    assert len(kept) == 1 and not filtered
