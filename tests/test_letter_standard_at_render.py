"""The standard's date rules applied where the one-brain letter is drawn,
so every surface (sections, opening box, plain text) agrees."""

from datetime import datetime

from digest_sender import DigestSender


def _sender(hour=7, minute=0, evening_slot=None, monkeypatch=None):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 9, 25, hour, minute)
    if evening_slot is not None:
        sender._evening_letter_active_cache = True
        sender._evening_letter_slot_hour = evening_slot
        sender._evening_letter_slot_minute = 0
    else:
        sender._evening_letter_active_cache = False
    return sender


def _titles(sections):
    return [(h, str(i.get('title') or i.get('task'))) for h, rows in sections
            for _k, i in rows]


def test_an_evening_letter_leaves_out_what_already_happened_today():
    # Simon Sharpe, Thursday Sept 25, 7pm ET (Resend HTML): 8:45am coffee,
    # 4:45pm Shabbat, 5pm swim all still listed under "Today".
    sender = _sender(hour=18, evening_slot=19)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'ECFS: Pre-K meet-and-greet coffee', 'date': '2026-09-25',
             'time': '8:45 AM'},
            {'title': 'Imagine Swimming: Sam weekly lesson', 'date': '2026-09-25',
             'time': '5:00 PM'},
            {'title': 'Downtown Family Sukkot Service', 'date': '2026-09-25',
             'time': '7:30 PM'},
            {'title': 'Sacred Heart: dress-down day', 'date': '2026-09-25'},
            {'title': 'Bagels in the Hut', 'date': '2026-09-26', 'time': '10:00 AM'},
        ],
        'action_items': [{'task': 'Pay Dynamo Girls installment',
                          'deadline': '2026-09-25'}],
    })
    assert sorted(_titles(sections)) == sorted([
        ('Tonight', 'Pay Dynamo Girls installment'),
        ('Tonight', 'Downtown Family Sukkot Service'),
        ('Tomorrow', 'Bagels in the Hut'),
    ])


def test_a_morning_letter_keeps_todays_events_and_drops_yesterdays():
    sender = _sender(hour=7)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'Picture day', 'date': '2026-09-24'},
            {'title': 'Book fair', 'date': '2026-09-23', 'end_date': '2026-09-26'},
            {'title': 'Assembly', 'date': '2026-09-25', 'time': '8:45 AM'},
        ],
        'action_items': [
            {'task': 'Return form', 'deadline': '2026-09-23'},
            {'task': 'Old RSVP', 'deadline': '2026-09-10'},
        ],
    })
    got = [t for _h, t in _titles(sections)]
    assert 'Picture day' not in got and 'Old RSVP' not in got
    assert {'Book fair', 'Assembly', 'Return form'} <= set(got)


def test_a_cancellation_with_no_day_leaves():
    sender = _sender(hour=7)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [{'title': 'ECFS: Homecoming canceled', 'date': ''},
                   {'title': 'Soccer', 'date': '2026-09-26'}],
        'action_items': [],
    })
    assert [t for _h, t in _titles(sections)] == ['Soccer']


def test_it_never_empties_the_letter(monkeypatch):
    sender = _sender(hour=7)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [{'title': 'Picture day', 'date': '2026-09-24'}],
        'action_items': [],
    })
    assert [t for _h, t in _titles(sections)] == ['Picture day']


def test_the_switch_restores_the_old_letter(monkeypatch):
    monkeypatch.setenv('LETTER_STANDARD_ENFORCE', '0')
    sender = _sender(hour=7)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [{'title': 'Picture day', 'date': '2026-09-24'},
                   {'title': 'Soccer', 'date': '2026-09-26'}],
        'action_items': [],
    })
    assert [t for _h, t in _titles(sections)] == ['Picture day', 'Soccer']


def test_the_published_day_and_the_schools_email_render_once():
    # Emily Arsenault, Sept 25-27 (Resend HTML).
    sender = _sender(hour=7)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'Keewaydin: MEA break - no school', 'date': '2026-10-15',
             'source_email_id': 'g1', 'description': 'No school Thu-Fri.'},
            {'title': 'MEA break (no school)', 'date': '2026-10-15',
             '_school_calendar': True},
            {'title': 'Hebrew School', 'date': '2026-10-15', 'time': '4:00 PM'},
            {'title': 'Flag Football at the high school', 'date': '2026-10-15',
             'time': '4:00 PM'},
        ],
        'action_items': [],
    })
    got = [t for _h, t in _titles(sections)]
    assert got.count('Keewaydin: MEA break - no school') == 1
    assert 'MEA break (no school)' not in got
    assert {'Hebrew School', 'Flag Football at the high school'} <= set(got)
