"""One school event, printed once: full-path tests of the family letter.

A family letter sometimes lists the same school event twice. These tests
build whole letters (the real one-brain build, then the real renderer) and
read the rows back off the rendered HTML, the way a parent sees them. They
do not test one helper.

Every family, sender, school and email here is invented (every sender
address ends in ``.example``). The writer is canned: each test hands the
build the rows a writer makes on that shape of mail, mistakes included, the
same convention as ``tests/fixtures/letter_facts/cases.json``. So the file
answers "does the pipeline catch the writer's mistake before the letter goes
out", not "what would the real writer write".

Nothing here reaches a model, Gmail, Resend, Twilio or the production
database: every world is a temporary SQLite file, every model call is
patched out, and any outbound socket connection fails the test.

Ten of these tests failed on main before the fix that ships with them: a
copy under a new message id lost the row's link to its email, an explicit
move printed the event twice, and a parent's time fix was lost when the copy
arrived. One is still an expected failure and says why.
"""
from __future__ import annotations

import contextlib
import io
import os
import re
import socket
import tempfile
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from unittest.mock import patch

import pytest

import letter_facts_eval as lfe

FAMILY_A = 'same-event-a@example.com'
FAMILY_B = 'same-event-b@example.com'
SCHOOL = 'Hillcrest Elementary'
DAY = '2026-10-14'

PTO = 'Hillcrest PTO <pto@hillcrest-elem.example>'
SUBJ = 'Hillcrest Weekly Bulletin'
BODY = ("Hillcrest Weekly Bulletin\n\n"
        "FALL FESTIVAL\n"
        "The Fall Festival is Saturday, October 24 at 10:00 AM on the back field. "
        "Games, a bake table and a pumpkin walk.\n\n"
        "DATES AHEAD\n"
        "Saturday, October 24, 10:00 AM: PTO Fall Festival, back field\n\n"
        "The PTO")
BULLETIN = {'id': 'bulletin-1', 'sent': 'Mon, 12 Oct 2026 08:00:00 -0400',
            'sender': PTO, 'subject': SUBJ, 'body': BODY}
COPY = dict(BULLETIN, id='bulletin-2', sent='Mon, 12 Oct 2026 15:30:00 -0400')

CORR_SUBJ = 'Fall Festival time change'
CORR_BODY = ("Hello families,\n\nPlease note a change: the Fall Festival on "
             "Saturday, October 24 has moved to 11:00 AM. Same place, the back "
             "field.\n\nThe PTO")
CORRECTION = {'id': 'correction-1', 'sent': 'Tue, 13 Oct 2026 09:00:00 -0400',
              'sender': PTO, 'subject': CORR_SUBJ, 'body': CORR_BODY}

FWD_SUBJ = 'Fwd: Hillcrest Weekly Bulletin'
FWD_BODY = ("FYI, in case you missed it.\n\n"
            "---------- Forwarded message ---------\n"
            "From: Hillcrest PTO <pto@hillcrest-elem.example>\n"
            "Date: Mon, Oct 12, 2026 at 8:00 AM\n"
            "Subject: Hillcrest Weekly Bulletin\n"
            "To: Hillcrest families <families@hillcrest-elem.example>\n\n" + BODY)
STALE_FORWARD = {'id': 'forward-1', 'sent': 'Tue, 13 Oct 2026 18:00:00 -0400',
                 'sender': 'Room Parent <roomparent@hillcrest-families.example>',
                 'subject': FWD_SUBJ, 'body': FWD_BODY}

Q_SENTENCE = 'The Fall Festival is Saturday, October 24 at 10:00 AM on the back field'
Q_LISTING = 'Saturday, October 24, 10:00 AM: PTO Fall Festival, back field'
Q_MOVE = 'the Fall Festival on Saturday, October 24 has moved to 11:00 AM'


def bulletin_rows(src, subject=SUBJ, child='Maya'):
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'location': 'Back field',
            'child': child, 'src': src, 'source_subject': subject}
    return [dict(base, title='Fall Festival', source_quote=Q_SENTENCE,
                 description='Starts at 10:00 AM. Games, a bake table and a pumpkin walk.'),
            dict(base, title='PTO Fall Festival', source_quote=Q_LISTING)]


def correction_rows(src='correction-1'):
    return [{'title': 'Fall Festival', 'date': '2026-10-24', 'time': '11:00 AM',
             'location': 'Back field', 'child': 'Maya', 'src': src,
             'source_subject': CORR_SUBJ, 'source_quote': Q_MOVE,
             'description': 'Moved to 11:00 AM. Same place.'}]


FAIR_BODY = ("Hillcrest Weekly Bulletin\n\nSaturday, October 24 on the back field:\n"
             "Book Fair opens at 10:00 AM in the library.\n"
             "Bake Sale starts at 10:00 AM by the front doors.\n\nThe PTO")
TWO_EVENTS = dict(BULLETIN, id='two-1', body=FAIR_BODY)
TWO_EVENTS_COPY = dict(COPY, id='two-2', body=FAIR_BODY)


def two_event_rows(src):
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'child': 'Maya', 'src': src,
            'source_subject': SUBJ}
    return [dict(base, title='Book Fair', location='Library',
                 source_quote='Book Fair opens at 10:00 AM in the library'),
            dict(base, title='Bake Sale', location='Front doors',
                 source_quote='Bake Sale starts at 10:00 AM by the front doors')]


COACH = 'Coach Dana <coach@riverbend-soccer.example>'
CLINIC_SUBJ = 'Saturday soccer clinic'
CLINIC_BOTH = {
    'id': 'clinic-1', 'sent': 'Mon, 12 Oct 2026 08:00:00 -0400', 'sender': COACH,
    'subject': CLINIC_SUBJ,
    'body': ("Hi families,\n\nSoccer clinic on Saturday, October 24: the first session "
             "is at 9:00 AM and the second session is at 11:00 AM, both at Miller "
             "Field.\n\nCoach Dana")}
CLINIC_BOTH_COPY = dict(CLINIC_BOTH, id='clinic-2', sent='Mon, 12 Oct 2026 15:30:00 -0400')
CLINIC_FIRST = dict(
    CLINIC_BOTH, id='clinic-a',
    body="Hi families,\n\nSoccer clinic on Saturday, October 24 at 9:00 AM at Miller "
         "Field.\n\nCoach Dana")
ADDED_SUBJ = 'Second soccer clinic session added'
ADDED_QUOTE = 'We added a second soccer clinic session on Saturday, October 24 at 11:00 AM'
CLINIC_ADDED = dict(
    CLINIC_BOTH, id='clinic-b', sent='Tue, 13 Oct 2026 09:00:00 -0400', subject=ADDED_SUBJ,
    body=f"Hi families,\n\n{ADDED_QUOTE} at Miller Field. The 9:00 AM session is still "
         "on.\n\nCoach Dana")
MOVED_SUBJ = 'Soccer clinic time change'
CLINIC_MOVED = dict(
    CLINIC_BOTH, id='clinic-c', sent='Tue, 13 Oct 2026 09:00:00 -0400', subject=MOVED_SUBJ,
    body="Hi families,\n\nThe soccer clinic on Saturday, October 24 has moved to 1:00 PM."
         "\n\nCoach Dana")
CLINIC_ADDED_GUARD = dict(CLINIC_ADDED, sent='Mon, 12 Oct 2026 15:00:00 -0400')


def clinic_rows(src, times=('9:00 AM', '11:00 AM'), subject=CLINIC_SUBJ,
                quote='Soccer clinic on Saturday, October 24'):
    return [{'title': 'Soccer clinic', 'date': '2026-10-24', 'time': t,
             'location': 'Miller Field', 'child': 'Maya', 'src': src,
             'source_subject': subject, 'source_quote': quote} for t in times]


ALL_FIXTURE_EMAILS = [BULLETIN, COPY, CORRECTION, STALE_FORWARD, TWO_EVENTS,
                      TWO_EVENTS_COPY, CLINIC_BOTH, CLINIC_BOTH_COPY, CLINIC_FIRST,
                      CLINIC_ADDED, CLINIC_MOVED]


def _describe(rows):
    if not rows:
        return '  (the letter printed no rows)'
    return '\n'.join(
        f"  [{r['kind']}] {r['title']!r} date={r['date']!r} time={r['time']!r} "
        f"kids={r['kids']} source_id={r['source_id']!r} link={r['link']!r} "
        f"detail={r['detail']!r}" for r in rows)


def _events(result):
    return [r for r in result['rows'] if r['kind'] == 'event']


def _row_text(row):
    return ' '.join([row['title'], row['detail'], row['time']])


@pytest.fixture(scope='module', autouse=True)
def _leaves_nothing_patched():
    """The harness patches the environment and four functions. A leak
    changes the result of whatever test file runs next in the same process."""
    import carry_forward
    import oneshot_digest as od

    def env():
        return {k: v for k, v in os.environ.items() if k != 'PYTEST_CURRENT_TEST'}

    watched = [(od, '_log_oneshot_call'), (od, 'record_writer_plan'),
               (od, '_lookback_already_claimed'), (od, '_messages_create'),
               (carry_forward, 'ai_filter')]
    env_before = env()
    before = [getattr(module, name) for module, name in watched]
    yield
    assert env() == env_before, 'this file left environment changes behind'
    for (module, name), was in zip(watched, before):
        assert getattr(module, name) is was, (
            f'this file left {module.__name__}.{name} patched')


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*_a, **_k):
        raise AssertionError('network call in an offline test')
    monkeypatch.setattr(socket.socket, 'connect', refuse)


class _World:
    """One temporary SQLite database, shipped defaults, every model call off."""

    def __init__(self, extra_env=None):
        import carry_forward
        import oneshot_digest as od
        from database import Database

        self.od = od
        self.stack = ExitStack()
        try:
            tmp = self.stack.enter_context(
                tempfile.TemporaryDirectory(prefix='same-event-twice-'))
            db_path = os.path.join(tmp, 'world.db')
            lfe._apply_env(self.stack, {'env': extra_env or {}}, live=False)
            self.stack.enter_context(patch.dict(os.environ, {'DATABASE_PATH': db_path}))
            self.db = Database(db_path)
            for name, fake in (('_log_oneshot_call', lambda *a, **k: None),
                               ('record_writer_plan', lambda *a, **k: None),
                               ('_lookback_already_claimed', lambda *a, **k: True)):
                self.stack.enter_context(patch.object(od, name, fake))
            self.ai_filter_calls = []

            def keep_every_candidate(candidates, letter_rows, **_kw):
                self.ai_filter_calls.append(len(candidates))
                return list(candidates), []
            self.stack.enter_context(
                patch.object(carry_forward, 'ai_filter', keep_every_candidate))
        except BaseException:
            self.stack.close()
            raise
        self.emails = {}

    def close(self):
        self.stack.close()

    def family(self, email, name, kids, tz='America/New_York'):
        uid = lfe._make_family(self.db, email, name, kids, tz)
        self.emails[uid] = email
        return uid

    def letter(self, uid, day, emails, rows, record=True):
        od = self.od
        email_dicts = [lfe._email_dict(i + 1, em) for i, em in enumerate(emails)]
        position = {em['id']: i + 1 for i, em in enumerate(emails)}
        events = []
        for row in rows:
            row = dict(row)
            src = row.pop('src', None)
            if src is not None:
                row['source_email_num'] = position[src]
            events.append(row)
        payload = {'events': events, 'action_items': []}

        def canned_writer(_client, **_kw):
            return lfe._ns_response(payload)

        buf = io.StringIO()
        with patch.object(od, '_messages_create', canned_writer), \
                contextlib.redirect_stdout(buf):
            parsed = od.run_oneshot_digest(
                self.db, uid, emails=email_dicts, persist=True, as_of=day,
                check=False, client=object(), caller_prefix='letter_facts_eval',
                school_retry_emails=[], school_retry_may1_emails=[])
        if not isinstance(parsed, dict) or parsed.get('error'):
            pytest.fail(f'the build for {day} returned an error: {parsed!r}\n{buf.getvalue()}')

        from digest_sender import DigestSender
        import letter_standard
        sender = DigestSender(None, 'https://dailynest.io', self.db, uid)
        d = date.fromisoformat(day)
        sender._v2_local_now_cache = datetime(d.year, d.month, d.day, 7, 0)
        sender._evening_letter_active_cache = False
        sender._cached_user_email = self.emails[uid]
        with contextlib.redirect_stdout(buf):
            html = sender._generate_html_v2_one_brain(parsed, len(email_dicts))
        letter = letter_standard.parse(
            html, letter_day=d, sent_at=sender._v2_local_now_cache + timedelta(minutes=1))

        rows = []
        for r in letter['rows']:
            source_id, link = '', ''
            for href, _text in r.get('links') or []:
                m = re.search(r'/email/([^/?#]+)', href)
                if m:
                    source_id, link = m.group(1), href
                elif not link:
                    link = href
            rows.append({'kind': r['kind'], 'title': r['title'], 'date': r['date'],
                         'time': r['time'], 'detail': r['description'],
                         'kids': r['kids'], 'id': r['id'], 'source_id': source_id,
                         'link': link})
        if record:
            hid = self.db.log_digest(len(email_dicts), len(rows), html, user_id=uid,
                                     subject='Your daily briefing')
            self.db.set_digest_history_sent_at(hid, f'{day} 11:01:00')
        return {'rows': rows, 'html': html, 'letter': letter, 'parsed': parsed,
                'stored': lfe._stored_rows(self.db, uid), 'log': buf.getvalue()}


@pytest.fixture
def make_world():
    worlds = []

    def factory(extra_env=None):
        world = _World(extra_env)
        worlds.append(world)
        return world
    yield factory
    # Newest first: each world patched the environment on top of the one
    # before it, so closing them oldest first would leave those patches on.
    for world in reversed(worlds):
        world.close()


def _family_a(world, kids=None):
    kids = kids or [{'name': 'Maya', 'school': SCHOOL, 'grade': 3}]
    return world.family(FAMILY_A, 'Sam', kids)


def _family_b(world):
    return world.family(FAMILY_B, 'Pat', [{'name': 'Noor', 'school': SCHOOL, 'grade': 2}])


def _ordered(emails, rows, order):
    if order == 'reversed':
        return emails[::-1], rows[::-1]
    return list(emails), list(rows)


def _single_window(make_world, emails, rows, order):
    world = make_world()
    uid = _family_a(world)
    emails, rows = _ordered(emails, rows, order)
    return world.letter(uid, DAY, emails, rows, record=False)


ORDERS = pytest.mark.parametrize('order', ['as_arrived', 'reversed'])


def _one_event(result, what):
    events = _events(result)
    assert len(events) == 1, (
        f'{what}: expected exactly 1 event row, the letter printed {len(events)}:\n'
        f'{_describe(result["rows"])}')
    return events[0]


# ------------------------------------------------------------- one window

@ORDERS
def test_two_labels_in_one_bulletin_are_one_row(make_world, order):
    result = _single_window(make_world, [BULLETIN], bulletin_rows('bulletin-1'), order)
    row = _one_event(result, 'one bulletin naming the festival two ways')
    assert 'Fall Festival' in row['title'], _describe(result['rows'])
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['date'] == '2026-10-24', _describe(result['rows'])
    assert row['source_id'] == 'bulletin-1', _describe(result['rows'])


@ORDERS
def test_a_copy_with_a_new_message_id_is_one_row_linked_to_the_original(make_world, order):
    rows = bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2')
    result = _single_window(make_world, [BULLETIN, COPY], rows, order)
    events = _events(result)
    assert len(events) == 1, (
        f'the bulletin and its copy printed {len(events)} event rows, not 1:\n'
        f'{_describe(result["rows"])}')
    assert events[0]['time'] == '10:00 AM', _describe(result['rows'])
    assert events[0]['source_id'] == 'bulletin-1', (
        'the row must link to the original email (bulletin-1), never the copy '
        f'and never a Gmail search:\n{_describe(result["rows"])}')


@ORDERS
def test_an_explicit_move_replaces_the_old_time(make_world, order):
    rows = bulletin_rows('bulletin-1') + correction_rows()
    result = _single_window(make_world, [BULLETIN, CORRECTION], rows, order)
    events = _events(result)
    assert len(events) == 1, (
        f'a moved event printed {len(events)} rows, not 1:\n{_describe(result["rows"])}')
    row = events[0]
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'correction-1', _describe(result['rows'])
    assert '10:00' not in _row_text(row), _describe(result['rows'])


@ORDERS
def test_a_move_then_a_stale_forward_is_one_11am_row_linked_to_the_correction(
        make_world, order):
    emails = [BULLETIN, COPY, CORRECTION, STALE_FORWARD]
    rows = (bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2') + correction_rows()
            + bulletin_rows('forward-1', FWD_SUBJ))
    result = _single_window(make_world, emails, rows, order)
    events = _events(result)
    assert len(events) == 1, (
        f'a moved event with a copy and a stale forward printed {len(events)} rows, '
        f'not 1:\n{_describe(result["rows"])}')
    row = events[0]
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'correction-1', _describe(result['rows'])
    assert '10:00' not in _row_text(row), _describe(result['rows'])


@ORDERS
def test_two_different_events_at_the_same_time_stay_two_rows(make_world, order):
    rows = two_event_rows('two-1') + two_event_rows('two-2')
    result = _single_window(make_world, [TWO_EVENTS, TWO_EVENTS_COPY], rows, order)
    events = _events(result)
    assert len(events) == 2, (
        f'two real events at 10:00 AM printed {len(events)} rows, not 2:\n'
        f'{_describe(result["rows"])}')
    titles = sorted(e['title'] for e in events)
    assert any('Book Fair' in t for t in titles) and any('Bake Sale' in t for t in titles), (
        _describe(result['rows']))
    assert [e['time'] for e in events] == ['10:00 AM', '10:00 AM'], _describe(result['rows'])


@ORDERS
def test_two_sessions_of_one_activity_stay_two_rows(make_world, order):
    rows = clinic_rows('clinic-1') + clinic_rows('clinic-2')
    result = _single_window(make_world, [CLINIC_BOTH, CLINIC_BOTH_COPY], rows, order)
    events = [e for e in _events(result) if 'Soccer clinic' in e['title']]
    assert len(events) == 2, (
        f'two clinic sessions printed {len(events)} rows, not 2:\n{_describe(result["rows"])}')
    assert sorted(e['time'] for e in events) == ['11:00 AM', '9:00 AM'], (
        _describe(result['rows']))


@ORDERS
def test_a_session_added_by_a_later_email_is_not_a_move(make_world, order):
    rows = (clinic_rows('clinic-a', ('9:00 AM',))
            + clinic_rows('clinic-b', ('11:00 AM',), ADDED_SUBJ, ADDED_QUOTE))
    result = _single_window(make_world, [CLINIC_FIRST, CLINIC_ADDED], rows, order)
    events = [e for e in _events(result) if 'Soccer clinic' in e['title']]
    assert len(events) == 2, (
        f'a session added by a later email printed {len(events)} rows, not 2:\n'
        f'{_describe(result["rows"])}')
    by_time = {e['time']: e for e in events}
    assert sorted(by_time) == ['11:00 AM', '9:00 AM'], _describe(result['rows'])
    assert by_time['9:00 AM']['source_id'] == 'clinic-a', _describe(result['rows'])
    assert by_time['11:00 AM']['source_id'] == 'clinic-b', _describe(result['rows'])


@ORDERS
def test_a_move_that_does_not_say_which_session_removes_no_row(make_world, order):
    emails = [CLINIC_FIRST, CLINIC_ADDED_GUARD, CLINIC_MOVED]
    rows = (clinic_rows('clinic-a', ('9:00 AM',))
            + clinic_rows('clinic-b', ('11:00 AM',), ADDED_SUBJ, ADDED_QUOTE)
            + clinic_rows('clinic-c', ('1:00 PM',), MOVED_SUBJ,
                          'The soccer clinic on Saturday, October 24 has moved to 1:00 PM'))
    result = _single_window(make_world, emails, rows, order)
    events = [e for e in _events(result) if 'Soccer clinic' in e['title']]
    assert sorted(e['time'] for e in events) == ['11:00 AM', '1:00 PM', '9:00 AM'], (
        'nobody can tell which session moved to 1:00 PM, so no clinic row may be '
        f'removed:\n{_describe(result["rows"])}')


# -------------------------------------------------------- second household

@pytest.mark.parametrize('first', ['a_first', 'b_first'])
def test_a_second_household_without_the_correction_is_unchanged(make_world, first):
    b_emails = [dict(BULLETIN, id='b-bulletin-1'), dict(COPY, id='b-bulletin-2'),
                dict(STALE_FORWARD, id='b-forward-1')]
    b_rows = (bulletin_rows('b-bulletin-1', child='Noor')
              + bulletin_rows('b-bulletin-2', child='Noor')
              + bulletin_rows('b-forward-1', FWD_SUBJ, child='Noor'))
    a_emails = [BULLETIN, COPY, CORRECTION, STALE_FORWARD]
    a_rows = (bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2') + correction_rows()
              + bulletin_rows('forward-1', FWD_SUBJ))

    world = make_world()
    a = _family_a(world)
    b = _family_b(world)
    built = {}

    def build_a():
        built['a'] = world.letter(a, DAY, a_emails, a_rows)

    def build_b():
        built['b'] = world.letter(b, DAY, b_emails, b_rows)

    for step in ((build_a, build_b) if first == 'a_first' else (build_b, build_a)):
        step()

    result = built['b']
    events = _events(result)
    assert len(events) == 1, (
        f'household B printed {len(events)} event rows, not 1:\n{_describe(result["rows"])}')
    row = events[0]
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'b-bulletin-1', (
        f'household B must link to its own original email:\n{_describe(result["rows"])}')
    for foreign in ('bulletin-1', 'bulletin-2', 'correction-1', 'forward-1'):
        pattern = rf'(?<![\w-]){re.escape(foreign)}(?![\w-])'
        assert not re.search(pattern, result['html']), (
            f"household A's message id {foreign} appears in B's letter")
    assert '11:00' not in result['html'], "household A's 11:00 AM appears in B's letter"

    alone_world = make_world()
    alone = _family_b(alone_world)
    alone_result = alone_world.letter(alone, DAY, b_emails, b_rows)
    alone_events = _events(alone_result)
    assert len(alone_events) == 1, _describe(alone_result['rows'])

    def key(r):
        return (r['title'], r['date'], r['time'], r['detail'], r['source_id'])
    assert key(row) == key(alone_events[0]), (
        "household B's row changed because household A shares the database:\n"
        f'  shared: {key(row)}\n  alone:  {key(alone_events[0])}')


# ------------------------------------------------------------ parent edits

PILOT_ENV = {'BRIEFING_UPGRADES_ENABLED': '1', 'BRIEFING_UPGRADES_ALLOWLIST': FAMILY_A}
COPY_TUESDAY = dict(COPY, sent='Tue, 13 Oct 2026 15:30:00 -0400')
SECOND_LETTER_EMAILS = [BULLETIN, COPY_TUESDAY, STALE_FORWARD]


def _letter_after_a_parent_edit(make_world, **edit):
    world = make_world(PILOT_ENV)
    uid = _family_a(world, [{'name': 'Maya', 'school': SCHOOL, 'grade': 3},
                            {'name': 'Leo', 'school': SCHOOL, 'grade': 1}])
    first = world.letter(uid, '2026-10-13', [BULLETIN], bulletin_rows('bulletin-1'))
    festival = _one_event(first, 'the first letter')
    decision = world.db.save_parent_item_correction(uid, 'event', festival['id'], **edit)
    assert decision, 'the parent edit was not recorded as a decision'
    rows = (bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2')
            + bulletin_rows('forward-1', FWD_SUBJ))
    return world.letter(uid, DAY, SECOND_LETTER_EMAILS, rows)


def test_a_parents_kid_fix_survives_the_copy(make_world):
    result = _letter_after_a_parent_edit(make_world, new_child='Leo')
    row = _one_event(result, "the letter after the parent's kid fix")
    assert row['kids'] == ['Leo'], (
        f"the parent moved the festival to Leo, the letter says otherwise:\n"
        f'{_describe(result["rows"])}')


def test_a_parents_time_fix_survives_the_copy(make_world):
    result = _letter_after_a_parent_edit(make_world, new_date='2026-10-24 09:30:00')
    row = _one_event(result, "the letter after the parent's time fix")
    assert '9:30' in row['time'], (
        f"the parent set 9:30, the letter says otherwise:\n{_describe(result['rows'])}")
    assert '10:00' not in row['time'], _describe(result['rows'])
    held = [s for s in result['stored']
            if 'festival' in s['title'].lower() and s['time'].startswith('09:30')]
    assert held, (
        "the store no longer holds the festival at 09:30:\n"
        + '\n'.join(f"  {s['title']!r} {s['date']} {s['time']!r} hidden={s['hidden']}"
                    for s in result['stored']))


# --------------------------------------------------------- across letters

COPY_LATER = dict(COPY, sent='Tue, 13 Oct 2026 15:30:00 -0400')
CORRECTION_LATER = dict(CORRECTION, sent='Wed, 14 Oct 2026 09:00:00 -0400')
FORWARD_LATER = dict(STALE_FORWARD, sent='Thu, 15 Oct 2026 18:00:00 -0400')
FORWARD_LATE = dict(STALE_FORWARD, id='forward-2', sent='Sun, 18 Oct 2026 18:00:00 -0400')


def _four_letters(world, uid):
    results = {}
    results['10-13'] = world.letter(uid, '2026-10-13', [BULLETIN],
                                    bulletin_rows('bulletin-1'))
    results['10-14'] = world.letter(
        uid, '2026-10-14', [BULLETIN, COPY_LATER],
        bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2'))
    results['10-15'] = world.letter(
        uid, '2026-10-15', [COPY_LATER, CORRECTION_LATER],
        bulletin_rows('bulletin-2') + correction_rows())
    results['10-16'] = world.letter(
        uid, '2026-10-16', [CORRECTION_LATER, FORWARD_LATER],
        correction_rows() + bulletin_rows('forward-1', FWD_SUBJ))
    return results


def test_a_copy_on_a_later_day_is_still_one_row_linked_to_the_original(make_world):
    world = make_world()
    uid = _family_a(world)
    first = world.letter(uid, '2026-10-13', [BULLETIN], bulletin_rows('bulletin-1'))
    second = world.letter(
        uid, '2026-10-14', [BULLETIN, COPY_LATER],
        bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2'))
    for day, result in (('2026-10-13', first), ('2026-10-14', second)):
        row = _one_event(result, f'the {day} letter')
        assert row['time'] == '10:00 AM', f'{day}:\n{_describe(result["rows"])}'
        assert row['source_id'] == 'bulletin-1', (
            f'{day}: the row must keep linking to the original:\n{_describe(result["rows"])}')


def test_a_move_on_a_later_day_is_one_11am_row_linked_to_the_correction(make_world):
    world = make_world()
    uid = _family_a(world)
    results = _four_letters(world, uid)
    for day in ('10-15', '10-16'):
        result = results[day]
        events = _events(result)
        assert len(events) == 1, (
            f'the {day} letter printed {len(events)} event rows, not 1:\n'
            f'{_describe(result["rows"])}')
        row = events[0]
        assert row['time'] == '11:00 AM', f'{day}:\n{_describe(result["rows"])}'
        assert row['source_id'] == 'correction-1', f'{day}:\n{_describe(result["rows"])}'
        assert '10:00' not in _row_text(row), f'{day}:\n{_describe(result["rows"])}'


@pytest.mark.xfail(strict=True, reason=(
    "Needs item state (one lasting id, carry by id, explicit changes): once the "
    "correction has left the two-day window, nothing in this build knows the time "
    "moved, so a stale forwarded copy brings 10:00 AM back. Outside the narrow fix "
    "in this change; tracked as an open question on the PR."))
def test_a_late_stale_forward_does_not_bring_the_old_time_back(make_world):
    world = make_world()
    uid = _family_a(world)
    _four_letters(world, uid)
    result = world.letter(uid, '2026-10-19', [FORWARD_LATE],
                          bulletin_rows('forward-2', FWD_SUBJ))
    row = _one_event(result, 'the 2026-10-19 letter')
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'correction-1', _describe(result['rows'])


# --------------------------------------------------------------- fixtures

def test_no_fixture_names_a_real_family():
    for em in ALL_FIXTURE_EMAILS:
        address = re.search(r'<([^>]+)>', em['sender']).group(1)
        assert address.endswith('.example'), f"{em['id']}: sender {address} is not invented"
    for address in (FAMILY_A, FAMILY_B):
        assert address.endswith('@example.com')
    with open(__file__, encoding='utf-8') as fh:
        assert '@gmail' + '.com' not in fh.read()
