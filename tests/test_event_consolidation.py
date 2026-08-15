"""Event consolidation (2026-06-05). Step 1: reschedule-aware date resolution.

Same event re-scanned with drifting dates -> keep the EARLIEST (first-seen is
closest to the source; later re-scans drift). BUT a genuine reschedule email
(explicit 'rescheduled / new date / moved to ...') wins with its later date —
founder's caveat: 'what if an email comes later and says the date changed?'.
"""
from event_consolidation import resolve_event_date, looks_like_reschedule


def _r(date, created, subject=''):
    return {'start_time': date, 'created_at': created, 'source_subject': subject}


def test_drift_keeps_earliest():
    # Russell: one invite re-scanned 3x, parser date drifts later each time, no
    # change language -> earliest (6/4) wins.
    rows = [
        _r('2026-06-04', '2026-06-04 04:15:59', "Russell's 7th Birthday Party Reminder"),
        _r('2026-06-06', '2026-06-04 15:59:06', "Russell's 7th Birthday Party Reminder"),
        _r('2026-06-07', '2026-06-04 20:12:55', "Russell's 7th Birthday Party Reminder"),
    ]
    assert resolve_event_date(rows) == '2026-06-04'


def test_genuine_reschedule_takes_later_date():
    # A later email explicitly says the date changed -> trust the new date.
    rows = [
        _r('2026-06-04', '2026-06-01 09:00:00', "Sasha's Birthday Party"),
        _r('2026-06-12', '2026-06-05 09:00:00', "Rescheduled: Sasha's party is now June 12"),
    ]
    assert resolve_event_date(rows) == '2026-06-12'


def test_latest_reschedule_wins_over_earlier_reschedule():
    rows = [
        _r('2026-06-04', '2026-06-01 09:00:00', 'Party'),
        _r('2026-06-12', '2026-06-05 09:00:00', 'New date: moved to June 12'),
        _r('2026-06-15', '2026-06-08 09:00:00', 'Date changed again, now June 15'),
    ]
    assert resolve_event_date(rows) == '2026-06-15'


def test_single_row_returns_its_date():
    assert resolve_event_date([_r('2026-06-29', '2026-06-04 00:00:00', 'Camp')]) == '2026-06-29'


def test_reschedule_detector_precision():
    for yes in ('Rescheduled to June 10', 'New date: June 5', 'Date changed',
                'Party moved to Saturday', 'Postponed to next week', 'Updated date'):
        assert looks_like_reschedule(yes), yes
    for no in ('Birthday Party Reminder', 'Re: Thursday pick-up', 'Reminder', 'Welcome packet'):
        assert not looks_like_reschedule(no), no


def test_prek_phase_in_days_do_not_consolidate_across_dates():
    """Non-camp _same_event has no date gate. Lucie's ramp must not
    collapse into the first morning."""
    from event_consolidation import consolidate_event_lists
    parsed = {
        'events': [
            {'title': 'ECFS: Pre-K Transition, Group A (shortened day, no lunch)',
             'date': '2026-09-10', 'child': 'Lucie'},
            {'title': 'ECFS: Pre-K Transition, Group A (shortened day, no lunch)',
             'date': '2026-09-11', 'child': 'Lucie'},
            {'title': 'ECFS: Pre-K Transition, Whole Group',
             'date': '2026-09-14', 'child': 'Lucie'},
            {'title': 'ECFS: Pre-K Regular Schedule Begins',
             'date': '2026-09-22', 'child': 'Lucie'},
        ],
        'coming_up': [],
    }
    consolidate_event_lists(parsed, known_children=[{'name': 'Lucie'}])
    dates = sorted((e.get('date') or '')[:10] for e in parsed['events'])
    assert dates == ['2026-09-10', '2026-09-11', '2026-09-14', '2026-09-22']
