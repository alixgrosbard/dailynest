"""THE CLEAN LETTER (founder 2026-10-05, clean_letter.py).

"TOO MANY ITEMS. God this shouldn't be this hard." then "Not necessarily
fewer if the family genuinely has that many important things to flag. Just
CLEANER." and "No repeats. No standalone events that say things like 'Bring
shoes'." Four accounts, default on for them only; everyone else's letter is
byte-identical.
"""

import re
from datetime import date, datetime

import pytest

import carry_forward
import clean_letter
import letter_fit
from digest_sender import DigestSender

TODAY = date(2026, 10, 5)          # a Monday
FOUNDER = 'alixgrosbard@gmail.com'
STRANGER = 'parent@example.com'


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    for name in ('CLEAN_LETTER', 'CLEAN_LETTER_ACCOUNTS', 'TODO_CAP',
                 'TODO_CAP_COUNT', 'TODO_LAYOUT_V2', 'SCHEDULE_CHANGE_FIRST',
                 'ONE_BRAIN_FIT_LETTER', 'LETTER_STANDARD_ENFORCE'):
        monkeypatch.delenv(name, raising=False)


def _sender(email=FOUNDER, hour=7):
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=None, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 5, hour, 0)
    sender._evening_letter_active_cache = hour >= 15
    sender._cached_user_email = email
    return sender


def _ev(title, day=None, eid=None, **kw):
    row = {'title': title}
    if day:
        row['date'] = day
    if eid:
        row['event_id'] = eid
    row.update(kw)
    return row


def _todo(task, due=None, aid=None, **kw):
    row = {'task': task}
    if due:
        row['deadline'] = due
    if aid:
        row['_action_id'] = aid
    row.update(kw)
    return row


def _letter():
    return {
        '_one_brain_two_layer': True,
        'events': [
            _ev('Soccer practice', '2026-10-05', 'e1', time='4:00 PM',
                child='Jack'),
            _ev('8th Grade ELA: Unit 1 Test', '2026-10-06', 'e2', child='Jack'),
            _ev('Bring shoes for gym', '2026-10-06', 'e3', child='Jack'),
            _ev('Picture day', '2026-10-08', 'e4'),
            _ev('Pumpkin patch trip', '2026-10-10', 'e10'),
            _ev('Holiday - schools closed', '2026-10-12', 'e5',
                _school_calendar_kind='no_school', _school_calendar=True),
            _ev('Northwestern Middle School: Holiday', '2026-10-12', 'e6',
                child='Jack'),
            _ev('Fall festival', '2026-10-25', 'e7'),
            _ev('Book fair', '2026-10-28', 'e8', _editorial_layer='must_know'),
            _ev('Mystery thing', None, 'e9'),
        ],
        'action_items': [
            _todo('Complete 8th Grade ELA Unit 1 Test', '2026-10-06', 'a1',
                  child='Jack'),
            _todo('RSVP for Fall festival', '2026-10-10', 'a2'),
            _todo('Wear red Friday', '2026-10-09', 'a3'),
            _todo('Pay field trip fee', '2026-10-30', 'a4'),
            _todo('Return library books', None, 'a5'),
        ],
    }


def _sections(sender, data=None):
    return sender._one_brain_chronological_sections(data or _letter())


def _titles(sections, heading=None):
    out = []
    for name, rows in sections:
        if heading is None or name == heading:
            out.extend(str(item.get('title') or item.get('task'))
                       for _kind, item in rows)
    return out


def _render(email, data_fn=_letter, hour=7):
    sender = _sender(email, hour)
    html = sender._generate_html_v2_one_brain(data_fn(), 10)
    text = sender._generate_text_one_brain(data_fn())
    subject = sender._generate_subject_impl(data_fn())
    return sender, html, text, subject


# ------------------------------------------------------------ switch
def test_allowlist_is_the_four_and_default_on_for_them_only():
    assert clean_letter.ALLOWLIST == frozenset({
        'alixgrosbard@gmail.com', 'beckykatzdavis@gmail.com',
        'jpkafenbaum@gmail.com', 'rachel.senio@gmail.com'})
    for email in clean_letter.ALLOWLIST:
        assert clean_letter.enabled_for(email)
        assert clean_letter.enabled_for(email.upper())
    assert not clean_letter.enabled_for(STRANGER)
    assert not clean_letter.enabled_for('')


def test_switch_off_and_narrow_only(monkeypatch):
    monkeypatch.setenv('CLEAN_LETTER', '0')
    assert not clean_letter.enabled_for(FOUNDER)
    monkeypatch.setenv('CLEAN_LETTER', '1')
    assert clean_letter.enabled_for(FOUNDER)
    assert not clean_letter.enabled_for(STRANGER)
    monkeypatch.setenv('CLEAN_LETTER_ACCOUNTS',
                       f'beckykatzdavis@gmail.com,{STRANGER}')
    assert not clean_letter.enabled_for(FOUNDER)
    assert clean_letter.enabled_for('beckykatzdavis@gmail.com')
    assert not clean_letter.enabled_for(STRANGER)     # never widens


def test_everyone_else_is_byte_identical(monkeypatch):
    """A stranger's letter does not move whatever the switch says, and is
    the same letter the founder gets with the switch off."""
    _s, html, text, subject = _render(STRANGER)
    for value in ('0', '1', 'garbage'):
        monkeypatch.setenv('CLEAN_LETTER', value)
        _s2, html2, text2, subject2 = _render(STRANGER)
        assert (html2, text2, subject2) == (html, text, subject)
    monkeypatch.setenv('CLEAN_LETTER', '0')
    _s3, html3, text3, subject3 = _render(FOUNDER)
    assert (html3, text3, subject3) == (html, text, subject)
    assert 'dn-clean-held' not in html
    assert 'THIS WEEK' not in text


# ------------------------------------------------------------ shape
def test_shape_of_the_clean_letter():
    sections = _sections(_sender())
    headings = [name for name, _rows in sections]
    assert headings == ['Today', 'Tomorrow', 'This week', 'Coming up', 'To do']
    assert _titles(sections, 'Today') == ['Soccer practice']
    assert _titles(sections, 'Tomorrow') == ['8th Grade ELA: Unit 1 Test']
    assert _titles(sections, 'This week') == ['Picture day',
                                              'Pumpkin patch trip']
    # Beyond this week only a closure within 14 days or a must-know row.
    assert _titles(sections, 'Coming up') == ['Holiday - schools closed',
                                              'Book fair']
    assert _titles(sections, 'To do') == ['RSVP for Fall festival']
    printed = _titles(sections)
    for gone in ('Fall festival', 'Mystery thing', 'Bring shoes for gym',
                 'Wear red Friday', 'Complete 8th Grade ELA Unit 1 Test',
                 'Pay field trip fee', 'Return library books',
                 'Northwestern Middle School: Holiday'):
        assert gone not in printed


def test_this_week_has_no_cap_and_is_compact_and_sorted():
    data = _letter()
    data['events'] += [_ev(f'Club meeting {n}', f'2026-10-{7 + n % 4:02d}',
                           f'c{n}') for n in range(12)]
    sections = _sections(_sender(), data)
    week = dict(sections)['This week']
    assert len(week) == 14
    days = [item['date'] for _k, item in week]
    assert days == sorted(days)
    assert all(item.get('_fit_mode') == 'compact' for _k, item in week)
    for heading in ('Today', 'Tomorrow'):
        assert all(item.get('_fit_mode') != 'compact'
                   for _k, item in dict(sections)[heading])


def test_today_and_tomorrow_are_never_dropped():
    data = _letter()
    data['events'] += [_ev(f'Thing {n}', '2026-10-05', f't{n}',
                           time=f'{n % 12 + 1}:00 PM') for n in range(30)]
    data['events'] += [_ev(f'Other {n}', '2026-10-06', f'o{n}',
                           time=f'{n % 12 + 1}:15 PM') for n in range(25)]
    sections = dict(_sections(_sender(), data))
    assert len(sections['Today']) == 31
    assert len(sections['Tomorrow']) == 26


def test_closure_within_fourteen_days_prints_and_far_closure_does_not():
    data = _letter()
    data['events'].append(_ev('No school - teacher planning day',
                              '2026-10-30', 'e20'))
    printed = _titles(_sections(_sender(), data))
    assert 'Holiday - schools closed' in printed           # day+7
    assert 'No school - teacher planning day' not in printed  # day+25


def test_published_closure_is_kept_over_the_school_email_copy():
    sections = _sections(_sender())
    printed = _titles(sections)
    assert printed.count('Holiday - schools closed') == 1
    assert 'Northwestern Middle School: Holiday' not in printed


def test_email_closure_that_says_more_stays():
    events = [
        _ev('Holiday - schools closed', '2026-10-12',
            _school_calendar_kind='no_school', _school_calendar=True),
        _ev('Northwestern: Holiday, aftercare open 8-6', '2026-10-12'),
    ]
    assert clean_letter.closure_duplicates(events) == []


def test_to_do_is_real_asks_with_dates_through_the_existing_cap():
    data = _letter()
    data['action_items'] = [
        _todo(f'Pay lunch account {n}', f'2026-10-{8 + n:02d}', f'p{n}')
        for n in range(8)] + [
        _todo('Sign permission slip', '2026-10-05', 'x1'),
        _todo('RSVP to Ari party', '2026-10-06', 'x2'),
        _todo('Submit the health form', None, 'x3'),
        _todo('Study for the spelling test', '2026-10-07', 'x4'),
        _todo('Buy a costume', '2026-10-07', 'x5'),
    ]
    todo = dict(_sections(_sender(), data))['To do']
    tasks = [item['task'] for _k, item in todo]
    # Today and tomorrow are never cut; five at most otherwise (todo_cap).
    assert tasks[:2] == ['Sign permission slip', 'RSVP to Ari party']
    assert len(tasks) == 5
    # Past the cap of five, an undated ask waits behind the dated ones.
    assert 'Submit the health form' not in tasks
    assert 'Study for the spelling test' not in tasks
    assert 'Buy a costume' not in tasks


def test_undated_real_ask_prints_after_the_dated_ones():
    data = _letter()
    data['action_items'] = [
        _todo('Register Imogen for WyldLife Weekend Camp', None, 'u1'),
        _todo('Pay lunch account', '2026-10-09', 'u2'),
        _todo('Return library books', None, 'u3'),
        _todo('Bring a water bottle', None, 'u4'),
        _todo('Sign the field trip form', '2026-10-07', 'u5'),
    ]
    todo = dict(_sections(_sender(), data))['To do']
    assert [item['task'] for _k, item in todo] == [
        'Sign the field trip form', 'Pay lunch account',
        'Register Imogen for WyldLife Weekend Camp']


def test_undated_real_ask_with_unreadable_date_still_prints():
    assert clean_letter.todo_in_window({'deadline': 'soon'}, TODAY)
    assert clean_letter.todo_in_window({}, TODAY)
    assert not clean_letter.todo_in_window({'deadline': '2026-11-30'}, TODAY)


@pytest.mark.parametrize('task,ask', [
    ('Pay the field trip fee', True),
    ('RSVP for the bake sale', True),
    ('Sign and return the permission slip', True),
    ('Register Charlie for winter soccer', True),
    ('Reply to Daya on Sunday soccer', True),
    ('Book a parent-teacher conference slot', True),
    ('Submit the health form', True),
    ('Return the medical form to the nurse', True),
    ('Complete the 8th Grade ELA Unit 1 Test', False),
    ('Read chapter 3', False),
    ('Bring sneakers', False),
    ('Wear red', False),
    ('Return library books', False),
    ('Make a sign for the game', False),
    ('Book report due', False),
    ('Review notes for the quiz', False),
])
def test_real_ask(task, ask):
    assert clean_letter.is_real_ask({'task': task}) is ask


@pytest.mark.parametrize('title,prep', [
    ('Bring shoes', True),
    ('Wear red for spirit day', True),
    ('Pack a snack', True),
    ('Send Eddie in athletic shoes for Green Chimneys', True),
    ('Dress warm for the field trip', True),
    ('Study for the spelling test', True),
    ('Eddie: Bring your library book', True),
    ('Reminder: Bring a water bottle', True),
    ('Soccer practice', False),
    ('Practice at Field 3', False),
    ('Bring and sign the permission slip', False),
    ('Picture day', False),
])
def test_prep(title, prep):
    assert clean_letter.is_prep({'title': title}, 'event') is prep


def test_prep_prints_only_as_the_gray_line_under_its_event():
    data = {
        '_one_brain_two_layer': True,
        'events': [
            _ev('Green Chimneys field trip', '2026-10-06', 'g1', child='Eddie'),
            _ev('Bring a bag lunch for the Green Chimneys field trip',
                '2026-10-06', 'g2', child='Eddie'),
        ],
        'action_items': [
            _todo('Pack sneakers for the Green Chimneys field trip',
                  '2026-10-06', 'g3', child='Eddie'),
        ],
    }
    sections = _sections(_sender(), data)
    rows = [item for _h, rows in sections for _k, item in rows]
    assert [r.get('title') for r in rows] == ['Green Chimneys field trip']
    line = rows[0].get('_context_line') or ''
    assert 'bag lunch' in line and 'Pack sneakers' in line


def test_a_to_do_that_restates_its_event_does_not_print():
    data = {
        '_one_brain_two_layer': True,
        'events': [_ev('Physical Science: Chemistry Quiz #2', '2026-10-06',
                       'q1', child='Jack')],
        'action_items': [_todo('Complete Physical Science Chemistry Quiz #2',
                               '2026-10-06', 'q2', child='Jack')],
    }
    sections = _sections(_sender(), data)
    rows = [item for _h, rows in sections for _k, item in rows]
    assert len(rows) == 1
    assert 'Complete' not in (rows[0].get('_context_line') or '')


# ------------------------------------------------------------ surfaces
def _visible_titles_html(html):
    return re.findall(r'<div class="dn-row-title">(?:<[^>]+>)*([^<]+)', html)


def test_text_twin_matches_html_and_subject_is_printed():
    _sender_obj, html, text, subject = _render(FOUNDER)
    sections = _sections(_sender())
    printed = _titles(sections)
    for title in printed:
        assert title in html
        assert title in text
    shown = [t.strip() for t in _visible_titles_html(html)]
    assert 'Soccer practice' in shown and 'Picture day' in shown
    for gone in ('Fall festival', 'Mystery thing', 'Bring shoes for gym'):
        assert gone not in text.splitlines()
        assert gone not in [t.strip() for t in _visible_titles_html(html)]
    assert subject.startswith('DailyNest: ')
    lead = subject[len('DailyNest: '):]
    assert lead == 'Your daily briefing' or lead in printed
    assert 'THIS WEEK' in text and 'COMING UP' in text


def test_subject_never_leads_with_a_row_that_does_not_print():
    def data():
        letter = _letter()
        for item in letter['events']:
            item.pop('_editorial_layer', None)
        letter['events'].append(_ev('Science fair', '2026-11-01', 'f1',
                                    _editorial_layer='must_know'))
        letter['events'].append(_ev('Spelling bee', '2026-10-07', 'f2',
                                    _editorial_layer='must_know'))
        return letter
    _s, html, text, subject = _render(FOUNDER, data)
    assert subject == 'DailyNest: Science fair' or subject == (
        'DailyNest: Spelling bee')
    # Both are must-know and print; the soonest leads.
    assert subject == 'DailyNest: Spelling bee'
    _s, _html, _text, old_subject = _render(STRANGER, data)
    assert old_subject == 'DailyNest: Spelling bee'


def test_subject_skips_a_must_know_that_is_held_back():
    def data():
        return {'_one_brain_two_layer': True,
                'events': [_ev('Soccer practice', '2026-10-05', 'e1')],
                'action_items': [_todo('Pay the winter trip deposit',
                                       '2026-11-20', 'd1',
                                       _editorial_layer='must_know')]}
    _s, _html, _text, subject = _render(FOUNDER, data)
    assert subject == 'DailyNest: Your daily briefing'
    _s, _html, _text, old = _render(STRANGER, data)
    assert old == 'DailyNest: Pay the winter trip deposit'


def test_preheader_leads_with_a_printed_row():
    _s, html, _text, _subject = _render(FOUNDER)
    pre = re.search(r'display:none[^>]*>([^<]*)<', html)
    assert pre and 'Soccer practice' in pre.group(1)


def test_schedule_change_stays_on_top_and_leads_the_subject():
    def data():
        letter = _letter()
        letter['events'].append(_ev('Horace Mann: no Thursday ASP',
                                    '2026-10-08', 'c1', child='Ari'))
        return letter
    _s, html, text, subject = _render(FOUNDER, data)
    sections = _sections(_sender(), data())
    assert sections[0][0] == 'Schedule change'
    assert subject == 'DailyNest: Horace Mann: no Thursday ASP'
    assert text.index('SCHEDULE CHANGE') < text.index('TODAY')


def test_evening_letter_keeps_tonight_framing():
    def data():
        return {'_one_brain_two_layer': True,
                'events': [_ev('Choir concert', '2026-10-05', 'n1',
                               time='7:30 PM'),
                           _ev('Picture day', '2026-10-06', 'n2'),
                           _ev('Book fair', '2026-10-08', 'n3')],
                'action_items': []}
    sections = _sections(_sender(hour=18), data())
    assert [name for name, _r in sections] == ['Tonight', 'Tomorrow',
                                               'This week']
    _s, _html, text, subject = _render(FOUNDER, data, hour=18)
    assert 'TONIGHT' in text and 'TODAY' not in text


@pytest.mark.parametrize('data', [
    {'_one_brain_two_layer': True, 'events': [], 'action_items': []},
    {'_one_brain_two_layer': True},
])
def test_empty_letters_do_not_raise(data):
    sender = _sender()
    sender._generate_html_v2_one_brain(dict(data), 0)
    sender._generate_text_one_brain(dict(data))
    assert sender._generate_subject_impl(dict(data)) == (
        'DailyNest: Your daily briefing')


def test_never_empties_a_letter_that_had_only_far_rows():
    data = {'_one_brain_two_layer': True,
            'events': [_ev('Fall festival', '2026-10-25', 'e7')],
            'action_items': []}
    sections = _sections(_sender(), data)
    assert _titles(sections) == ['Fall festival']


# ------------------------------------------------------------ memory
def test_held_back_far_rows_are_listed_for_carry_forward_and_never_mailed():
    _s, html, _text, _subject = _render(FOUNDER)
    assert clean_letter.held_event_ids(html) == ['e7']
    mailed = letter_fit.mailed_html(html)
    assert 'dn-clean-held' not in mailed
    assert 'e7' not in re.findall(r'event_id=([^&"]+)', mailed)


class _Db:
    def __init__(self, rows):
        self.rows = rows

    def get_pending_event(self, item_id):
        return self.rows.get(item_id)

    def get_action_item(self, _item_id):
        return None


def test_carry_forward_brings_back_a_held_far_row(monkeypatch):
    monkeypatch.setattr(carry_forward, 'ai_filter',
                        lambda rows, *a, **k: (list(rows), []))
    stored = {'e7': {'id': 'e7', 'user_id': 'u1', 'title': 'Fall festival',
                     'start_time': '2026-10-25 10:00:00'}}
    letter_html = '<html><body>x<!--dn-clean-held:e=e7--></body></html>'
    parsed = carry_forward.carry_forward(
        _Db(stored), 'u1', {'events': [], 'action_items': []}, '2026-10-06',
        letter_html=letter_html)
    assert [e['title'] for e in parsed['events']] == ['Fall festival']
    assert parsed['_carry_forward']['held_back'] == 1
    assert parsed['_carry_forward']['shipped'] == 0


def test_stored_rows_are_never_touched():
    data = _letter()
    before = repr(data)
    _sections(_sender(), data)
    for item in data['events'] + data['action_items']:
        assert not item.get('dismissed_at')
        assert not item.get('hidden_at')
        assert not item.get('done')
    assert 'dismissed_at' not in before
