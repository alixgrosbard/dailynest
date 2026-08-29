"""Never lead the inbox with 'school closed' unless a published day says so.

Wednesday letter class (2026-08-19): the inbox said school was closed.
School was not closed. First day was the next day. The voice template
turned newsletter 'No School for Students' into 'School closed today'.

(a) A published closed day MAY lead.
(b) A parser/newsletter 'school closed' that is NOT a published closure
    must not lead, and must not render as 'school is closed today' when
    first day is tomorrow.
(c) First-day-Thursday / Wednesday-letter shape: must not say school
    closed today. The first-day row still renders.

Camp 'No camp today' is a different template and stays.
Do not put customer names or calendars in this file.
"""
import datetime as _dt
import html as _html
import re

import subject_voice as sv
from digest_sender import DigestSender


NOW = _dt.datetime(2026, 8, 19, 7, 0)  # Wednesday
TODAY = '2026-08-19'
TOMORROW = '2026-08-20'
KIDS = ['Kid']


def _item(**kw):
    d = {'kind': 'event', 'text': '', 'child_name': '', 'date': TODAY,
         'item_type': ''}
    d.update(kw)
    return d


def _voice(cands, now=NOW):
    return sv.compose_subject_voice(cands, KIDS, now)


def _sender(now=NOW):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = 'parent@example.com'
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    return s


def _html_and_subject(parsed, now=NOW):
    s = _sender(now)
    html = s._generate_html_v2(parsed, 4)
    subj = s._generate_subject_v2(parsed)
    return s, html, subj


def _plain(html):
    text = re.sub(r'<[^>]+>', ' ', html or '')
    return _html.unescape(re.sub(r'\s+', ' ', text))


# --------------------------------------------------------------------------- #
# (a) published closed day MAY lead
# --------------------------------------------------------------------------- #

def test_published_closed_day_may_lead_voice():
    assert _voice([_item(
        text='Yom Kippur - school closed',
        _school_calendar=True,
        source='school_calendar',
        _school_calendar_kind='no_school',
    )]) == 'School closed today'


def test_published_closed_day_may_lead_subject():
    parsed = {
        'schedule_changes': [],
        'events': [{
            'title': 'Yom Kippur - school closed',
            'date': TODAY,
            'child': 'Kid',
            '_school_calendar': True,
            'source': 'school_calendar',
            '_school_calendar_kind': 'no_school',
            'source_subject': 'published school calendar',
        }],
        'action_items': [],
    }
    _s, html, subj = _html_and_subject(parsed)
    assert 'school closed' in (subj or '').lower()
    assert 'First Day of School' not in html  # this letter has no first-day row


# --------------------------------------------------------------------------- #
# (b) newsletter / parser guess must not lead
# --------------------------------------------------------------------------- #

def test_newsletter_school_closed_does_not_lead_voice():
    assert _voice([_item(
        kind='schedule_change',
        text='School closed Monday',
        date=TODAY,
    )]) is None


def test_no_school_event_without_calendar_does_not_lead_voice():
    # 2.0 ships closures as events, not schedule_changes.
    assert _voice([_item(text='No School', date='2026-09-08')]) is None


def test_early_dismissal_is_not_school_closed():
    # Same class as a first-day early-hours banner: the word "school" in a
    # schedule change used to become "School closed today".
    out = _voice([
        _item(kind='schedule_change',
              text='Early dismissal on first day of school, school hours 8:30am-1:40pm',
              date=TODAY),
        _item(text='First Day of School at Reed Elementary', date=TODAY),
    ])
    assert out is None or 'school closed' not in (out or '').lower()


def test_camp_no_camp_still_leads():
    assert _voice([_item(kind='schedule_change', text='No camp Friday',
                         date='2026-08-21')]) == 'No camp Friday'


def test_newsletter_closed_not_in_subject_when_first_day_tomorrow():
    parsed = {
        'schedule_changes': [{
            'change': 'Institute Days, No School for Students',
            'date': TODAY,
            'child': 'Family',
        }],
        'events': [{
            'title': 'Back-to-School Bash',
            'date': TODAY,
            'child': 'Kid',
        }, {
            'title': 'First Day of School (K-12)',
            'date': TOMORROW,
            'child': 'Kid',
        }],
        'action_items': [{
            'task': 'Return overdue library books',
            'child': 'Kid',
            'deadline': TODAY,
        }],
    }
    _s, html, subj = _html_and_subject(parsed)
    low = (subj or '').lower()
    assert 'school closed' not in low
    assert 'no school' not in low
    assert 'Back-to-School Bash' in (subj or '')
    body = _plain(html).lower()
    assert 'school closed today' not in body
    assert 'First Day of School (K-12)' in html


# --------------------------------------------------------------------------- #
# (c) Wednesday letter / first day Thursday
# --------------------------------------------------------------------------- #

def test_wednesday_letter_does_not_say_school_closed_today():
    parsed = {
        'schedule_changes': [{
            'change': 'Institute Days, No School for Students (August 17-19)',
            'date': TODAY,
            'child': 'Family',
        }],
        'events': [{
            'title': 'Back-to-School Bash',
            'date': TODAY,
            'time': '3:30 PM',
            'child': 'Kid',
        }, {
            'title': 'Locker Set-Up and PE Uniform Pick-Up',
            'date': TODAY,
            'time': '3:30 PM',
            'child': 'Kid',
        }, {
            'title': 'First Day of School (K-12)',
            'date': TOMORROW,
            'child': 'Kid',
        }],
        'action_items': [{
            'task': 'Respond to screen time extension request',
            'child': 'Kid',
        }, {
            'task': 'Return overdue library books',
            'child': 'Kid',
            'deadline': TODAY,
        }],
    }
    _s, html, subj = _html_and_subject(parsed)
    assert 'school closed' not in (subj or '').lower()
    assert 'no school' not in (subj or '').lower()
    body = _plain(html).lower()
    assert 'school closed today' not in body
    assert 'First Day of School (K-12)' in html
    assert 'Back-to-School Bash' in html


def test_oneshot_shaped_no_school_event_does_not_lead_over_first_day():
    """2.0 zeros schedule_changes; closures arrive as events."""
    parsed = {
        'schedule_changes': [],
        'events': [{
            'title': 'No School',
            'date': TODAY,
            'child': 'Family',
            'description': 'No school on 8/19.',
        }, {
            'title': 'First Day of School (K-12)',
            'date': TOMORROW,
            'child': 'Kid',
        }, {
            'title': 'Back-to-School Bash',
            'date': TODAY,
            'child': 'Kid',
        }],
        'action_items': [],
    }
    _s, html, subj = _html_and_subject(parsed)
    assert 'school closed' not in (subj or '').lower()
    assert 'no school' not in (subj or '').lower()
    assert 'Back-to-School Bash' in (subj or '')
    assert 'First Day of School (K-12)' in html
    body = _plain(html).lower()
    assert 'school closed today' not in body


def test_future_unpublished_no_school_does_not_lead_empty_today():
    now = _dt.datetime(2026, 8, 25, 7, 0)
    parsed = {
        'schedule_changes': [],
        'events': [{
            'title': 'No School',
            'date': '2026-09-08',
            'child': 'Family',
            'description': 'No school on 9/7 and 9/8.',
        }, {
            'title': 'Halftime Snack Duty',
            'date': '2026-08-26',
            'child': 'Kid',
        }],
        'action_items': [],
    }
    _s, html, subj = _html_and_subject(parsed, now=now)
    assert 'school closed' not in (subj or '').lower()
    assert 'no school' not in (subj or '').lower()
    assert 'Snack Duty' in (subj or '')
    assert 'No School' in html
    assert 'Halftime Snack Duty' in html


def test_helpers_block_unpublished_allow_published():
    assert sv.looks_like_school_closure('Institute Days, No School for Students')
    assert sv.should_block_school_closed_lead(
        'Institute Days, No School for Students', {'kind': 'schedule_change'})
    assert not sv.should_block_school_closed_lead(
        'Yom Kippur - school closed', {'_school_calendar': True})
    assert not sv.looks_like_school_closure(
        'Early dismissal on first day of school')
    assert sv.has_upcoming_first_day_of_school(
        [{'title': 'First Day of School (K-12)', 'date': TOMORROW}], TODAY)
    assert not sv.should_hide_guessed_today_school_closed(
        {'title': 'First Day of School (K-12)', 'date': TOMORROW},
        TODAY, True)
    assert sv.should_hide_guessed_today_school_closed(
        {'title': 'No School', 'date': TODAY}, TODAY, True)
    assert not sv.should_hide_guessed_today_school_closed(
        {'title': 'No School', 'date': TODAY, '_school_calendar': True},
        TODAY, True)
    assert sv.should_hide_guessed_today_school_closed(
        {'title': 'No School', 'date': '', 'change': 'No School'},
        TODAY, True)


def test_published_half_day_does_not_lead_as_school_closed():
    out = _voice([_item(
        text='Faculty professional development - no classes',
        _school_calendar=True,
        source='school_calendar',
        _school_calendar_kind='half_day',
    )])
    assert out is None or 'school closed' not in (out or '').lower()


def test_published_first_day_stamp_does_not_lead_as_school_closed():
    out = _voice([_item(
        text='First day of school',
        _school_calendar=True,
        source='school_calendar',
        _school_calendar_kind='first_last_day',
    )])
    assert out is None or 'school closed' not in (out or '').lower()


def test_undated_no_school_banner_hidden_when_first_day_tomorrow():
    parsed = {
        'schedule_changes': [{
            'change': 'No School for Students',
            'date': '',
            'child': 'Family',
        }],
        'events': [{
            'title': 'First Day of School (K-12)',
            'date': TOMORROW,
            'child': 'Kid',
        }, {
            'title': 'Back-to-School Bash',
            'date': TODAY,
            'child': 'Kid',
        }],
        'action_items': [],
    }
    _s, html, subj = _html_and_subject(parsed)
    assert 'school closed' not in (subj or '').lower()
    assert 'no school' not in (subj or '').lower()
    body = _plain(html).lower()
    assert 'no school for students' not in body
    assert 'First Day of School (K-12)' in html
    assert 'Back-to-School Bash' in html
