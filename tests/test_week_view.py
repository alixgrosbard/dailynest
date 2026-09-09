"""The Sunday letter is the week ahead, one day at a time (2026-09-06).

Founder, reviewing Astra's "Make the briefing parents can rely on" plan:
"I like the Sunday week view - let's test for me first." On the first
mock (2026-09-08): keep the letter's own look, never repeat a week row
under Tomorrow / Later, and name it so nobody thinks the everyday format
changed. Flag SUNDAY_WEEK_VIEW, default OFF, founder-only. OFF and every
non-Sunday letter are byte-identical.
"""
import os
import re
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
             'time': '4:00 PM', 'child': 'Jack',
             '_editorial_layer': 'must_know'},
            {'title': 'Picture day', 'date': '2026-09-08',
             'time': '9:00 AM', 'child': 'Lucie'},
            {'title': 'Monday assembly', 'date': '2026-09-07',
             'child': 'Jack'},                      # tomorrow
            {'title': 'Curriculum night', 'date': '2026-09-10 18:30',
             'child': 'Family'},
            {'title': 'Harvest festival', 'date': '2026-10-03',
             'child': 'Jack'},                      # outside the week
            {'title': 'Dismissed thing', 'date': '2026-09-09',
             'child': 'Jack', 'dismissed_at': '2026-09-05'},
            {'title': 'Sunday itself', 'date': '2026-09-06',
             'child': 'Jack'},                      # today
        ],
        'action_items': [
            {'task': 'Sign the field trip form', 'deadline': '2026-09-11',
             'child': 'Lucie'},
            {'task': 'Undated to-do', 'deadline': None, 'child': ''},
        ],
    }


def _headings(html):
    return re.findall(r'class="dn-section-heading"[^>]*>(.*?)</div>', html)


def _plain(heading_html):
    return re.sub('<[^>]+>', '', heading_html).split('&middot;')[0].strip()


# ---- the pure helpers -------------------------------------------------------

def test_week_is_the_seven_days_after_today():
    days = wv.week_days(date(2026, 9, 6))
    assert [d.isoformat() for d in days] == [
        '2026-09-07', '2026-09-08', '2026-09-09', '2026-09-10',
        '2026-09-11', '2026-09-12', '2026-09-13']
    assert [h for h, _ in wv.week_headings(date(2026, 9, 6))][:2] == [
        'Monday, Sep 7', 'Tuesday, Sep 8']


# ---- the switch -------------------------------------------------------------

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

def test_off_letter_is_the_everyday_letter(monkeypatch):
    monkeypatch.delenv('SUNDAY_WEEK_VIEW', raising=False)
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    html = sender._generate_html_v2(_letter(), 3)
    assert wv.WEEK_VIEW_MARKER not in html
    assert 'Your daily briefing.' in html
    assert wv.HERO not in html
    assert [_plain(h) for h in _headings(html)] == [
        'Today', 'Tomorrow', 'Later', 'To do']
    assert 'Nothing scheduled.' not in html
    text = sender._generate_text_one_brain(_letter())
    assert 'YOUR DAILY BRIEFING.' in text and 'YOUR WEEK AHEAD.' not in text
    assert sender._generate_subject(_letter()) == 'DailyNest: Soccer practice'


def test_sunday_founder_letter_is_grouped_by_day_with_nothing_repeated(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    html = sender._generate_html_v2(_letter(), 3)
    assert wv.WEEK_VIEW_MARKER in html
    assert wv.HERO in html and 'Your daily briefing.' not in html
    assert [_plain(h) for h in _headings(html)] == [
        'Today',
        'Monday, Sep 7', 'Tuesday, Sep 8', 'Wednesday, Sep 9',
        'Thursday, Sep 10', 'Friday, Sep 11', 'Saturday, Sep 12',
        'Sunday, Sep 13',
        'Later', 'To do']
    # Today and To do keep the ordinary full row; the week and Later are
    # compact glance rows (title, time, kid; no description, no buttons).
    assert 'class="dn-row-title">Sunday itself' in html
    todo_part = html[html.index('>To do<'):]
    assert 'data-dn-one-brain-row="1"' in todo_part and 'Undated to-do' in todo_part
    week_part = html[html.index('Monday, Sep 7'):html.index('>To do<')]
    assert 'data-dn-one-brain-row="1"' not in week_part
    assert 'class="dn-glance"' in week_part
    assert '+ Calendar' not in week_part and 'Hide' not in week_part
    # Every week row appears exactly once; nothing under Tomorrow / Later.
    for title in ('Monday assembly', 'Soccer practice', 'Picture day',
                  'Curriculum night', 'Sign the field trip form',
                  'Harvest festival'):
        assert html.count(f'>{title}<') + html.count(f'>{title} <') \
            + html.count(f'{title}</td>') >= 1, title
        assert week_part.count(title) == 1, title
    assert 'Dismissed thing' not in html
    # Today's own row stays first; the October row goes to Later, compact
    # with its date instead of a clock.
    assert html.index('Sunday itself') < html.index('Monday assembly')
    assert html.index('Harvest festival') > html.index('Sunday, Sep 13')
    assert '>Oct 3</td>' in html
    # Times ride the glance rows; the dated to-do sits in its day with Due.
    assert '>9:00 AM</td>' in html and '>4:00 PM</td>' in html
    assert html.index('Friday, Sep 11') < html.index('Sign the field trip form') \
        < html.index('Saturday, Sep 12')
    assert '>Due</span>Sign the field trip form' in html
    assert html.index('Undated to-do') > html.index('>To do<')
    # Empty days keep their heading with a quiet note.
    assert html.count('Nothing scheduled.') == 3     # Wed, Sat, Sun
    # One factual line under the hero.
    assert '5 things across 4 days this week. Tuesday is the busiest. ' \
           '1 to-do due this week.' in html
    text = sender._generate_text_one_brain(_letter())
    assert 'YOUR WEEK AHEAD.' in text
    assert 'THURSDAY, SEP 10' in text and 'TOMORROW' not in text
    assert '  9:00 AM Picture day (Lucie)' in text
    assert '  Due: Sign the field trip form (Lucie)' in text
    assert '5 things across 4 days this week.' in text
    assert sender._generate_subject(_letter()) == \
        'DailyNest: Your week ahead · Soccer practice'


def test_monday_and_other_families_get_the_plain_letter(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    sender = _sender()
    sender._v2_local_now_cache = MONDAY
    html = sender._generate_html_v2(_letter(), 3)
    assert wv.WEEK_VIEW_MARKER not in html and 'Tomorrow' in html
    other = _sender('someone@example.com')
    other._v2_local_now_cache = SUNDAY
    assert wv.WEEK_VIEW_MARKER not in other._generate_html_v2(_letter(), 3)


def test_empty_letter_grows_no_day_headings(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    parsed = _letter()
    parsed['events'], parsed['action_items'] = [], []
    html = sender._generate_html_v2(parsed, 0)
    assert 'Nothing scheduled.' not in html
    assert _headings(html) == []


def test_preview_force_renders_on_any_day_without_the_flag(monkeypatch):
    monkeypatch.delenv('SUNDAY_WEEK_VIEW', raising=False)
    sender = _sender('someone@example.com')
    sender._v2_local_now_cache = MONDAY
    parsed = _letter()
    parsed['_force_week_view'] = True
    html = sender._generate_html_v2(parsed, 3)
    assert wv.WEEK_VIEW_MARKER in html and 'Tuesday, Sep 8' in html


def test_a_stored_midnight_is_no_time_stated(monkeypatch):
    """A school-closed day stored as midnight must not print '12 am'.

    Cursor Bugbot on PR #351. `stored_clock` already reads a zero clock as
    "no time stated", and a store row's `start_time` carries one often
    enough that the preview would otherwise open the day with an invented
    midnight. The preview hands the renderer a bare day, so the letter
    prints no time, and the row sorts with the all-day rows."""
    events, _actions = wv.store_rows_for_preview(
        [{'title': 'No school', 'start_time': '2026-09-09 00:00:00'},
         {'title': 'Dentist', 'start_time': '2026-09-09 08:15'}], [])
    assert [(e['title'], e['date'], e['time']) for e in events] == [
        ('No school', '2026-09-09', ''), ('Dentist', '2026-09-09', '8:15 AM')]
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    parsed = _letter()
    parsed['_force_week_view'] = True
    parsed['events'], parsed['action_items'] = events, []
    html = sender._generate_html_v2(parsed, 2)
    assert '12:00 AM' not in html and '12 am' not in html.lower()
    assert html.index('Dentist') < html.index('No school')


def test_store_rows_read_the_store_field_names():
    events, actions = wv.store_rows_for_preview(
        [{'title': 'Swim', 'start_time': '2026-09-09 16:00',
          'child_name': 'Jack'}],
        [{'task': 'Pay for lunch', 'deadline': '2026-09-10',
          'child_name': 'Lucie'}])
    assert events == [{'title': 'Swim', 'date': '2026-09-09', 'time': '4:00 PM',
                       'child': 'Jack', 'location': '', 'description': ''}]
    assert actions == [{'task': 'Pay for lunch', 'deadline': '2026-09-10',
                        'child': 'Lucie'}]


def test_glance_rows_drop_the_registered_school_prefix_and_tag_closures(monkeypatch):
    monkeypatch.setenv('SUNDAY_WEEK_VIEW', '1')
    sender = _sender()
    sender._v2_local_now_cache = SUNDAY
    sender._render_children_cache = [
        {'name': 'Jack', 'school': 'Ethical Culture Fieldston School'}]
    parsed = _letter()
    parsed['events'] = [
        {'title': 'Ethical Culture Fieldston School: 2nd Grade half day',
         'date': '2026-09-10', 'time': '12:00 PM', 'child': 'Jack'},
        {'title': 'Ethical Culture Fieldston School: Yom Kippur, school closed',
         'date': '2026-09-11', 'child': ''},
        {'title': 'Ethical Culture Fieldston School: Homecoming',
         'date': '2026-10-03', 'child': ''},
        {'title': 'Sunday itself', 'date': '2026-09-06', 'child': 'Jack'},
    ]
    parsed['action_items'] = []
    html = sender._generate_html_v2(parsed, 4)
    week_part = html[html.index('Monday, Sep 7'):]
    assert 'Ethical Culture Fieldston School:' not in week_part
    assert '2nd Grade half day' in week_part and '>Half day</span>' in week_part
    assert '>No school</span>' in week_part
    # Today keeps the full title untouched.
    assert 'class="dn-row-title">Sunday itself' in html
    text = sender._generate_text_one_brain(parsed)
    assert '  12:00 PM 2nd Grade half day (Jack)' in text
