"""Deterministic, recoverable drop of registration/booking MARKETING events that
today ride the camp hard-keep or the bias-to-keep LLM. Spot-check: rachel's
"Registration Opens at 5:00pm" (mis-tagged activity_type=camp) and the Brooklyn
Children's Museum marketing blast (meg). Standing bars: must NOT drop a real
enrollment window, and drops are recoverable via the Hidden box."""
from family_filters import deterministic_verdict
from attribution_rules import is_marketing_domain_strict


def _ev(title, activity_type='', sender=''):
    return {'title': title, 'activity_type': activity_type, 'source_sender': sender}


def test_registration_opens_at_clock_drops_even_when_tagged_camp():
    # The live defect: camp activity_type hard-keeps this promo before any judge.
    assert deterministic_verdict(_ev('Registration Opens at 5:00pm', 'camp'), 'event') == 'drop'


def test_booking_marketing_titles_drop():
    for t in ('Now Booking Flexible Summer Camp', 'Enroll Now', 'Book Your Spot Today',
              'Spots Filling Fast', 'Reserve Your Spot'):
        assert deterministic_verdict(_ev(t, 'camp'), 'event') == 'drop', t


def test_real_fall_enrollment_window_is_kept():
    # No clock-time / booking framing -> must NOT drop (real enrollment window).
    for t in ('EC After School Fall 2026-2027 Registration Opens',
              'Fall Registration', 'Class Registration Deadline June 12'):
        assert deterministic_verdict(_ev(t, 'school'), 'event') != 'drop', t


def test_real_events_unaffected():
    for t in ("Emma's Birthday Party, Sat 2pm", 'Spring Concert', 'Picture Day',
              'Moving Up Day'):
        assert deterministic_verdict(_ev(t, 'camp'), 'event') != 'drop', t


def test_museum_marketing_sender_is_marketing():
    assert is_marketing_domain_strict('"Brooklyn Children\'s Museum" <hello@brooklynkids.org>')


def test_real_school_sender_not_marketing():
    assert not is_marketing_domain_strict('PS 267 NEWS <notify@membershiptoolkit.com>')
