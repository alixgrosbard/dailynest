"""A one-brain detail line never restates the row's own date and time.

Founder 2026-09-09, on Emily Arsenault's first letter: "You repeat date and
time in some of the other events. You don't need the date/time in the
context if you already have it in the event header." The row prints the
date above the title and the clock time beside it, so a bullet that only
says "Thursday, September 10 at 6:00 PM" is noise. Anything else -- a
different day, a different time, a place, an instruction -- stays as
written. Kill switch ONE_BRAIN_WHEN_ECHO_STRIP, unset = ON.
"""
import os
import sys
from datetime import datetime

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from description_hygiene import strip_when_echo  # noqa: E402

D, T = '2026-09-10', '6:00 PM'          # a Thursday


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.delenv('ONE_BRAIN_WHEN_ECHO_STRIP', raising=False)


@pytest.mark.parametrize('text, expected', [
    ('Thursday, September 10 at 6:00 PM. Bring cleats and water.',
     'Bring cleats and water.'),
    ('Thu, Sep 10 at 6 PM: bring cleats.', 'Bring cleats.'),
    ('On 9/10 at 6pm.', ''),
    ('Sept 10th.', ''),
    ('Held Thursday evening at 6:00 PM in the gym.', 'Held Thursday evening at 6:00 PM in the gym.'),
])
def test_pure_echo_goes_and_the_rest_stays(text, expected):
    assert strip_when_echo(text, D, T) == expected


@pytest.mark.parametrize('text', [
    'Friday, September 11 at 6:00 PM.',        # a different day is a fact
    '6:00-7:30 PM at Bethel.',                 # a place is a fact
    'Thursday at 7:00 PM.',                    # a different clock time
    'Thursday, September 10, 2026 from 6:00 to 7:30 PM.',  # an end time is new
    'Pack meeting at Bethel Lutheran; wear the uniform.',
    'Session 2 of 6.',
    'Doors open at 5:30 PM.',
])
def test_anything_informative_is_untouched(text):
    assert strip_when_echo(text, D, T) == text


def test_no_header_means_nothing_to_echo():
    assert strip_when_echo('Thursday at 6:00 PM.', '', '') == 'Thursday at 6:00 PM.'
    assert strip_when_echo('', D, T) == ''


def test_kill_switch_keeps_the_old_bytes(monkeypatch):
    monkeypatch.setenv('ONE_BRAIN_WHEN_ECHO_STRIP', '0')
    text = 'Thursday, September 10 at 6:00 PM.'
    assert strip_when_echo(text, D, T) == text


def test_the_rendered_row_drops_the_echo(monkeypatch):
    from digest_sender import DigestSender
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = 'emily@example.com'
    sender._v2_local_now_cache = datetime(2026, 9, 9, 7, 0)
    row = {'title': 'Pack 38 Open House at Bethel', 'date': D, 'time': T,
           'child': 'August', 'location': 'Bethel Lutheran',
           'description': 'Thursday, September 10 at 6:00 PM. Bring a friend.'}
    html = sender._v2_one_brain_row(row, 'event')
    assert 'Bring a friend.' in html
    assert 'Thursday, September 10' not in html
    assert 'Bethel Lutheran' in html
    monkeypatch.setenv('ONE_BRAIN_WHEN_ECHO_STRIP', '0')
    assert 'Thursday, September 10 at 6:00 PM.' in sender._v2_one_brain_row(row, 'event')


def test_the_writer_is_told_not_to_repeat_the_header():
    src = open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), 'oneshot_digest.py'), encoding='utf-8').read()
    assert 'never restates the date or time' in src
