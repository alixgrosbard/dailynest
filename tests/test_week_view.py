"""The Sunday letter opens with the whole week at a glance (2026-09-06).

Founder, reviewing Astra's "Make the briefing parents can rely on" plan:
"I like the Sunday week view - let's test for me first." Flag
SUNDAY_WEEK_VIEW, default OFF, founder-only. OFF and every non-Sunday
letter are byte-identical; the block reads only the letter's own visible
rows and never invents a row, a day or a time.
"""
import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import week_view as wv
from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'
SUNDAY = datetime(2026, 9, 6, 7, 0)      # a Sunday
MONDAY = datetime(2026, 9, 7, 7, 0)


def _sender(email=FOUNDER):
    sender = DigestSender(
        gmail_client=None, base_url='https://dailynest.io',
        database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = email
    return sender


def _letter():
    return {
        '_one_brain_two_layer': True,
        'summary': '', 'schedule_changes': [], 'items_to_bring': [],
        'coming_up': [],
        'events': [
            {'title': 'Soccer practice', 'date': '2026-09-08',
             'time': '4:00 PM', 'child': 'Jack'},
            {'title': 'Picture day', 'date': '2026-09-08',
             'time': '9:00 AM', 'child': 'Lucie'},
            {'title': 'Curriculum night', 'date': '2026-09-10 18:30',
             'child': 'Family'},
            {'title': 'Harvest festival', 'date': '2026-10-03',
             'child': 'Jack'},                      # outside the week
            {'title': 'Dismissed thing', 'date': '2026-09-09',
             'child': 'Jack', 'dismissed_at': '2026-09-05'},
            {'title': 'Sunday itself', 'date': '2026-09-06',
             'child': 'Jack'},                      # today, not in the week
        ],
        'action_items': [
            {'task': 'Sign the field trip form', 'deadline': '2026-09-11',
             'child': 'Lucie'},
            {'task': 'Undated to-do', 'deadline': None, 'child': ''},
        ],
    }


# ---- the pure builder ---------------------------------------------------

def test_week_is_the_seven_days_after_today():
    days = wv.week_days(date(2026, 9, 6))
    assert [d.isoformat() for d in days] == [
        '2026-09-07', '2026-09-08', '2026-09-09', '2026-09-10',
        '2026-09-11', '2026-09-12', '2026-09-13']


def test_rows_land_on_their_day_sorted_by_clock_and_outside_rows_stay_out():
    rows = [(k, i) for k in ('event', 'action')
            for i in _letter()['events' if k == 'event' else 'action_items']
            if not i.get('dismissed_at')]
    days = wv.build_week(rows, date(2026, 9, 6))
    by = {d['date'].isoformat(): d for d in days}
    tue = by['2026-09-08']['items']
    assert [e['title'] for e in tue] == ['Picture day', 'Soccer practice']
    assert tue[0]['time'] == '9 am' and tue[1]['time'] == '4 pm'
    assert tue[0]['kids'] == ['Lucie']
    thu = by['2026-09-10']['items']
    assert thu[0]['title'] == 'Curriculum night'
    assert thu[0]['time'] == '6:30 pm'
    assert thu[0]['kids'] == []            # Family is not a kid pill
    fri = by['2026-09-11']['items']
    assert fri[0]['kind'] == 'action' and fri[0]['title'] == 'Sign the field trip form'
    titles = {e['title'] for d in days for e in d['items']}
    assert 'Harvest festival' not in titles
    assert 'Sunday itself' not in titles
    assert 'Undated to-do' not in titles
    assert by['2026-09-12']['items'] == []


def test_empty_week_renders_nothing():
    days = wv.build_week([], date(2026, 9, 6))
    assert wv.render_week_html(days) == ''
    assert wv.render_week_text(days) == []


def test_garbage_rows_never_raise():
    rows = [('event', {'title': 'x', 'date': 'sometime'}),
            ('event', 'not a dict'), ('action', {'task': '', 'deadline': None}),
            ('event', {'title': 'ok', 'date': '2026-09-09', 'time': 'noonish'})]
    days = wv.build_week(rows, date(2026, 9, 6))
    assert [e['title'] for d in days for e in d['items']] == ['ok']
    assert days[2]['items'][0]['time'] == ''


# ---- the switch -----------------------------------------------------------

def test_flag_off_is_off_for_everyone(monkeypatch):
    monkeypatch.delenv('SUNDAY_WEEK_VIEW', raising=False)
    assert wv.week_view_enabled_for(FOUNDER) is False
    assert wv.week_view_active(FOUNDER, SUNDAY) is False


def test_flag_on_is_founder_only_and_env_list_can_only_narrow(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.delenv('SUNDAY_WEEK_VIEW_ACCOUNTS', raising=False)
    assert wv.week_view_enabled_for(FOUNDER) is True
    assert wv.week_view_enabled_for('someone@example.com') is False
    monkeypatch.setenv('SUNDAY_WEEK_VIEW_ACCOUNTS', 'someone@example.com')
    assert wv.week_view_enabled_for('someone@example.com') is False
    assert wv.week_view_enabled_for(FOUNDER) is False


def test_only_sunday_in_the_family_clock(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    assert wv.week_view_active(FOUNDER, SUNDAY) is True
    assert wv.week_view_active(FOUNDER, MONDAY) is False


# ---- the letter -------------------------------------------------------------

def test_off_letter_is_byte_identical_and_has_no_block(monkeypatch):
    monkeypatch.delenv('SUNDAY_WEEK_VIEW', raising=False)
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    html = sender._generate_html_v2(_letter(), 3)
    assert wv.WEEK_VIEW_MARKER not in html
    assert 'The week ahead' not in html
    text = sender._generate_text_one_brain(_letter())
    assert 'THE WEEK AHEAD' not in text


def test_sunday_founder_letter_opens_with_the_week(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    monkeypatch.setenv('SUNDAY_PLANNING', '0')
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    html = sender._generate_html_v2(_letter(), 3)
    assert wv.WEEK_VIEW_MARKER in html
    assert html.index(wv.WEEK_VIEW_MARKER) < html.index('Soccer practice')
    assert 'Sep 7 to 13' in html
    assert 'Nothing on the calendar' in html          # Saturday is empty
    assert 'Dismissed thing' not in html
    # The regular sections are still there, unchanged below the block:
    # today's own row and the far-off festival are not in the week block
    # but still render in Today / Later.
    assert 'Sunday itself' in html
    assert 'Harvest festival' in html
    text = sender._generate_text_one_brain(_letter())
    assert 'THE WEEK AHEAD' in text
    assert 'Due: Sign the field trip form (Lucie)' in text


def test_monday_and_other_families_get_the_plain_letter(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    sender = _sender()
    sender._v2_local_now_cache = MONDAY
    assert wv.WEEK_VIEW_MARKER not in sender._generate_html_v2(_letter(), 3)
    other = _sender('someone@example.com')
    other._v2_local_now_cache = SUNDAY
    assert wv.WEEK_VIEW_MARKER not in other._generate_html_v2(_letter(), 3)


def test_preview_force_renders_on_any_day_without_the_flag(monkeypatch):
    monkeypatch.delenv('SUNDAY_WEEK_VIEW', raising=False)
    sender = _sender('someone@example.com')
    sender._v2_local_now_cache = MONDAY
    parsed = _letter()
    parsed['_force_week_view'] = True
    assert wv.WEEK_VIEW_MARKER in sender._generate_html_v2(parsed, 3)


def test_a_zero_clock_is_no_time_stated_and_sorts_with_the_all_day_rows():
    """A school-closed day stored as midnight must not print '12 am'.

    `stored_clock` already reads a zero clock as "no time stated", and a
    store row's `start_time` carries one often enough that the preview
    would otherwise open the day with an invented midnight."""
    rows = wv.store_rows_for_preview(
        [{'title': 'No school', 'start_time': '2026-09-09 00:00:00'},
         {'title': 'Dentist', 'start_time': '2026-09-09 08:15'}], [])
    rows.append(('event', {'title': 'Spoken midnight',
                           'date': '2026-09-09', 'time': '12:00 AM'}))
    day = wv.build_week(rows, date(2026, 9, 6))[2]
    assert [(e['title'], e['time']) for e in day['items']] == [
        ('Dentist', '8:15 am'), ('No school', ''), ('Spoken midnight', '')]
    assert '12 am' not in wv.render_week_html([day])
    assert not any('12 am' in line for line in wv.render_week_text([day]))


def test_store_rows_read_the_store_field_names():
    rows = wv.store_rows_for_preview(
        [{'title': 'Swim', 'start_time': '2026-09-09 16:00',
          'child_name': 'Jack'}],
        [{'task': 'Pay for lunch', 'deadline': '2026-09-10',
          'child_name': 'Lucie'}])
    days = wv.build_week(rows, date(2026, 9, 6))
    flat = [(e['kind'], e['title'], e['time'], e['kids'])
            for d in days for e in d['items']]
    assert flat == [('event', 'Swim', '4 pm', ['Jack']),
                    ('action', 'Pay for lunch', '', ['Lucie'])]
