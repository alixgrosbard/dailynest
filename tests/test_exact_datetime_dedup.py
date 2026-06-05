"""Same kid + same date + same time = the same event (2026-06-05, founder).

A back-and-forth scheduling thread (e.g. an orthodontist's "available times" ->
"coming Weds" -> confirmation) produces several rows for ONE appointment, each with
a different title -- one good ("Orthodontic Appointment with Dr. Goldman"), one
vague ("Appointment at Upper East Side office"). Same kid can't be in two places at
the same minute, so these collapse to one, keeping the RICHEST title. Distinct
events (different time, or different kid) are never merged.
"""
from digest_sender import DigestSender


def _s():
    return DigestSender.__new__(DigestSender)


def _e(title, child, dt):
    return {'title': title, 'child': child, 'date': dt}


def test_three_same_time_collapse_to_richest_title():
    s = _s()
    evs = [
        _e('Orthodontic Appointment with Dr. Goldman (Retainer Adjustment)', 'Addie', '2026-06-06 13:00'),
        _e('Retainer tightening appointment (Addie)', 'Addie', '2026-06-06 13:00'),
        _e('Appointment at Upper East Side office', 'Addie', '2026-06-06 13:00'),
    ]
    out = s._v2_dedup_exact_datetime(evs)
    assert len(out) == 1
    assert 'Dr. Goldman' in out[0]['title']           # richest title kept


def test_different_times_not_merged():
    s = _s()
    evs = [_e('Orthodontic appointment', 'Addie', '2026-06-06 13:00'),
           _e('Haircut', 'Addie', '2026-06-06 16:15')]
    assert len(s._v2_dedup_exact_datetime(evs)) == 2


def test_different_kids_not_merged():
    s = _s()
    evs = [_e('Appointment', 'Addie', '2026-06-06 13:00'),
           _e('Appointment', 'Benny', '2026-06-06 13:00')]
    assert len(s._v2_dedup_exact_datetime(evs)) == 2


def test_all_day_same_date_merge_keeps_richest():
    s = _s()
    evs = [_e('Appointment with Dr. Goldman (coming weds)', 'Addie', '2026-09-09'),
           _e('Appointment with Dr. D', 'Addie', '2026-09-09')]
    out = s._v2_dedup_exact_datetime(evs)
    assert len(out) == 1
    assert 'Dr. Goldman' in out[0]['title']


def test_dateless_events_never_merged():
    s = _s()
    evs = [_e('Appointment', 'Addie', ''), _e('Appointment', 'Addie', '')]
    assert len(s._v2_dedup_exact_datetime(evs)) == 2
