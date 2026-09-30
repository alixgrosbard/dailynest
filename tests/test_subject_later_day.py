"""A subject must not make a later day look like today.

Felicia, delivered 2026-09-30 (Resend HTML): the subject was
"Edgemont Elementary: Fall Break · Sep 30" and the break is Oct 12.
The "· Sep 30" is the letter's own date. The break's day has to be in
the subject too.
"""
from datetime import datetime

from digest_sender import DigestSender


def _sender(when):
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._v2_local_now_cache = when
    return sender


def test_subject_names_the_break_day_when_it_is_not_today():
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Edgemont Elementary: Fall Break',
            'date': '2026-10-12', 'end_date': '2026-10-16',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    assert _sender(datetime(2026, 9, 30, 7, 0))._generate_subject(parsed) == (
        'DailyNest: Edgemont Elementary: Fall Break, Oct 12')


def test_subject_leaves_today_unnamed():
    parsed = {
        '_one_brain_two_layer': True,
        'events': [{
            'title': 'Gymnastics', 'date': '2026-09-30',
            '_editorial_layer': 'must_know',
        }],
        'action_items': [],
    }
    assert _sender(datetime(2026, 9, 30, 7, 0))._generate_subject(parsed) == (
        'DailyNest: Gymnastics')
