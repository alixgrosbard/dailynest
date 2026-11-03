"""The standard's date rules applied where the one-brain letter is drawn,
so every surface (sections, opening box, plain text) agrees."""

import pytest
from datetime import datetime

from digest_sender import DigestSender


@pytest.fixture(autouse=True)
def _old_letter_layout(monkeypatch):
    """This file pins the pre-2026-09-29 letter: to-dos nested under their
    events and no five-item cap. The bottom-list layout has its own tests
    in tests/test_letter_extra_work.py."""
    monkeypatch.setenv('TODO_LAYOUT_V2', '0')
    monkeypatch.setenv('TODO_CAP', '0')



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


def test_a_noon_letter_leaves_out_this_mornings_events():
    # Founder 2026-10-05: "A noon or evening digest can't have items from
    # earlier in the day." Not an evening letter; the 12:00 landing hour
    # alone decides. All-day today rows and today's to-dos stay.
    sender = _sender(hour=12, minute=5)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'Drop-off coffee', 'date': '2026-09-25', 'time': '8:45 AM'},
            {'title': 'Dress-down day', 'date': '2026-09-25'},
            {'title': 'Soccer', 'date': '2026-09-25', 'time': '4:00 PM'},
            {'title': 'Lunch bunch', 'date': '2026-09-25', 'time': '11:55 AM'},
        ],
        'action_items': [{'task': 'Pay the installment',
                          'deadline': '2026-09-25'}],
    })
    got = [t for _h, t in _titles(sections)]
    assert 'Drop-off coffee' not in got
    assert {'Dress-down day', 'Soccer', 'Lunch bunch', 'Pay the installment'} <= set(got)


def test_a_seven_am_letter_landing_late_keeps_its_own_seven_am_row():
    # The letter lands at 7:20. With no database to name the slot the
    # check uses the grader's wider allowance (45 minutes), so the 7:00
    # row stays and the 6:30 one goes; with the slot it is 15 minutes
    # against the slot, same answer (test below).
    sender = _sender(hour=7, minute=20)
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'Early drop-off', 'date': '2026-09-25', 'time': '7:00 AM'},
            {'title': 'Before-care', 'date': '2026-09-25', 'time': '6:30 AM'},
        ],
    })
    got = [t for _h, t in _titles(sections)]
    assert 'Early drop-off' in got and 'Before-care' not in got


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


class _FakeDB:
    def __init__(self):
        self.events = []

    def get_user_children(self, _uid):
        return [{'name': 'Jack', 'school': 'Ethical Culture Fieldston School'},
                {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School'}]

    def get_user(self, _uid):
        return {'timezone': 'America/New_York', 'digest_time': '07:00'}

    def log_quality_event(self, **kw):
        self.events.append(kw)


def test_the_send_time_check_repairs_and_records_every_letter():
    from tests.test_letter_standard import _letter, _row, _section
    db = _FakeDB()
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=db, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 9, 26, 7, 0)
    html = _letter(_section('Today'),
                   _row('ECFS Homecoming', 'Sat, Sep 26', '11:30 AM', rid='a'),
                   _row('Ethical Culture Fieldston School: Homecoming canceled',
                        'Sat, Sep 26', rid='b'))
    new_html, subject = sender._apply_letter_standard(
        html, 'DailyNest: ECFS Homecoming · Sep 26')
    assert 'ECFS Homecoming<' not in new_html
    assert 'Homecoming canceled' in new_html
    assert subject == ('DailyNest: Ethical Culture Fieldston School: '
                       'Homecoming canceled · Sep 26')
    (event,) = db.events
    assert event['kind'] == 'letter_standard_presend'
    assert event['severity'] == 'pass'


def test_the_send_time_check_never_breaks_a_send():
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 9, 26, 7, 0)
    assert sender._apply_letter_standard('<html>', 'x') == ('<html>', 'x')


def test_with_the_familys_slot_known_the_send_check_uses_it(monkeypatch):
    # Astra's review (2026-10-04), finding 2: the send-time check and the
    # nightly grader now share one reference clock: the family's slot. A
    # 7:00 family whose letter lands at 7:40 is still reading the 7am
    # letter, so 7:00 and 7:20 stay and only the 6:30 before-care goes.
    class _DB:
        def get_user(self, uid):
            return {'id': uid, 'digest_time': '07:00', 'timezone': 'America/New_York'}
    sender = _sender(hour=7, minute=40)
    sender.db = _DB()
    sections = sender._one_brain_chronological_sections({
        '_one_brain_two_layer': True,
        'events': [
            {'title': 'Early drop-off', 'date': '2026-09-25', 'time': '7:00 AM'},
            {'title': 'Coffee with the class parents', 'date': '2026-09-25', 'time': '7:20 AM'},
            {'title': 'Before-care', 'date': '2026-09-25', 'time': '6:30 AM'},
        ],
    })
    got = [t for _h, t in _titles(sections)]
    assert 'Early drop-off' in got and 'Coffee with the class parents' in got
    assert 'Before-care' not in got
