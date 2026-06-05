"""Event consolidation (2026-06-05). Step 4 (wiring): consolidate_event_lists.

Operates on the real parsed_data event lists ('events', 'coming_up'), tolerant of
the live field names (source_sender, child_name). Multi-row same-event groups
collapse to ONE survivor row in place; nothing else is touched. Folded duplicates
are removed from their list (their content lives on in the survivor description).
"""
from event_consolidation import consolidate_event_lists


RAMAPO = 'info@ramapo.campminder.com'


def _ev(title, child='Family', date='2026-06-29', sender=RAMAPO, desc='',
        act='camp', created='2026-06-04 00:00:00'):
    return {'title': title, 'child_name': child, 'start_time': date,
            'source_sender': sender, 'description': desc, 'activity_type': act,
            'created_at': created}


def test_russell_drift_collapses_to_one_at_earliest_date():
    pd = {'events': [], 'coming_up': [
        _ev("Russell's 7th Birthday Party", child='Family', date='2026-06-04',
            sender='invites@paperlesspost.com', act='', created='2026-06-04 04:15:59'),
        _ev("Russell's 7th Birthday Party Reminder", child='Family', date='2026-06-06',
            sender='invites@paperlesspost.com', act='', created='2026-06-04 15:59:06'),
        _ev("Russell's 7th Birthday Party Reminder", child='Family', date='2026-06-07',
            sender='invites@paperlesspost.com', act='', created='2026-06-04 20:12:55'),
    ]}
    consolidate_event_lists(pd)
    assert len(pd['coming_up']) == 1
    assert pd['coming_up'][0]['start_time'][:10] == '2026-06-04'


def test_ramapo_first_day_pile_collapses_within_coming_up():
    pd = {'events': [], 'coming_up': [
        _ev('Ramapo Country Day Camp', child='Family', desc='Camp starts June 29.'),
        _ev('Jack and Lucie - Ramapo Summer Camp', child='Jack'),
        _ev('Lucie - Ramapo Camp starts', child='Lucie'),
    ]}
    consolidate_event_lists(pd)
    assert len(pd['coming_up']) == 1
    surv = pd['coming_up'][0]
    assert surv['child_name'] == 'Family'
    assert surv['start_time'][:10] == '2026-06-29'


def test_theme_days_survive_consolidation():
    pd = {'events': [], 'coming_up': [
        _ev('Water Day', child='Jack', date='2026-07-01'),
        _ev('Wacky Hat Day', child='Jack', date='2026-07-08'),
    ]}
    consolidate_event_lists(pd)
    assert len(pd['coming_up']) == 2


def test_unrelated_events_untouched():
    pd = {'events': [
        _ev('Early Dismissal', child='Family', date='2026-06-10',
            sender='office@school.org', act=''),
    ], 'coming_up': [
        _ev('Soccer practice', child='Jack', date='2026-06-12',
            sender='coach@league.org', act=''),
    ]}
    consolidate_event_lists(pd)
    assert len(pd['events']) == 1
    assert len(pd['coming_up']) == 1


def test_cross_list_date_vs_start_time_merges():
    # Real prod shape (the Ramapo bug): the freshly-parsed 'events' row stores the
    # date in `date` (no start_time); the DB 'coming_up' row uses `start_time` (no
    # date). Same camp + same day must STILL merge across the two lists.
    pd = {'events': [
        {'title': 'Camp bus 13', 'child': 'Jack', 'date': '2026-06-29',
         'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>',
         'activity_type': 'camp', 'description': 'Bus 13: pick-up 8:00 AM at 79th St.'},
    ], 'coming_up': [
        {'title': 'Lucie -- Ramapo Camp starts', 'child_name': 'Lucie',
         'start_time': '2026-06-29',
         'source_sender': 'Ramapo Camp Office <office@ramapocamp.com>',
         'activity_type': 'camp',
         'description': 'Ramapo Country Day Camp summer session for Jack and Lucie.'},
    ]}
    removed = consolidate_event_lists(pd)
    assert removed == 1
    assert len(pd['events']) + len(pd['coming_up']) == 1
    surv = (pd['events'] + pd['coming_up'])[0]
    assert surv['child'] == 'Family'
    # survivor carries the date in BOTH fields so either render path reads it
    assert (surv.get('date') or '')[:10] == '2026-06-29'
    assert (surv.get('start_time') or '')[:10] == '2026-06-29'
    assert any('Bus 13' in l for l in (surv.get('_folded_lines') or []))


def test_shipcamps_same_day_pickups_merge():
    # Samantha (2026-06-05): the same ShipCamps pickup rendered twice on the same
    # day ("ShipCamps Pickup of Camp Bags" + "ShipCamps Camp Vega luggage pickup").
    # Same camp sender (shipcamps.com) + same date -> one row.
    pd = {'events': [
        {'title': 'ShipCamps Pickup of Camp Bags', 'child_name': 'Addie',
         'date': '2026-06-05', 'source_sender': 'ShipCamps <hello@shipcamps.com>',
         'description': 'Pickup window 9am-6pm.'},
        {'title': 'ShipCamps Camp Vega luggage pickup', 'child_name': 'Addie',
         'date': '2026-06-05', 'source_sender': 'ShipCamps <hello@shipcamps.com>',
         'description': 'Tracking IDs ...'},
    ], 'coming_up': []}
    removed = consolidate_event_lists(pd)
    assert removed == 1
    assert len(pd['events']) == 1


def test_returns_count_of_rows_removed():
    pd = {'coming_up': [
        _ev("Russell's Party", date='2026-06-04', sender='invites@paperlesspost.com',
            act='', created='2026-06-04 04:00:00'),
        _ev("Russell's Party", date='2026-06-06', sender='invites@paperlesspost.com',
            act='', created='2026-06-04 09:00:00'),
    ]}
    removed = consolidate_event_lists(pd)
    assert removed == 1
    assert len(pd['coming_up']) == 1
