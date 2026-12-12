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
from urllib.parse import parse_qs, urlsplit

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


REPAIR_ON = {'SAME_EVENT_REPAIR_ENABLED': '1'}
WORLD_SWITCHES = ('SAME_EVENT_REPAIR_ENABLED', 'BRIEFING_UPGRADES_ENABLED',
                  'BRIEFING_UPGRADES_ALLOWLIST')
STOCK_DETAIL = 'Starts at 10:00 AM. Games, a bake table and a pumpkin walk.'
GATE_DETAIL = 'Starts at 10:00 AM at Gate B; bring the signed permission slip.'


def bulletin_rows(src, subject=SUBJ, child='Maya', description=STOCK_DETAIL):
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'location': 'Back field',
            'child': child, 'src': src, 'source_subject': subject}
    return [dict(base, title='Fall Festival', source_quote=Q_SENTENCE,
                 description=description),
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


WALK_PTO = PTO
WALK_BODY_TWO = ("Hillcrest Weekly Bulletin\n\nWALKATHON\n"
                 "The Walkathon is Saturday, October 17 at 10:00 AM on the track.\n"
                 "A second Walkathon is Saturday, October 24 at 10:00 AM on the track.\n\n"
                 "The PTO")
WALK_TWO = {'id': 'walk-1', 'sent': 'Mon, 12 Oct 2026 08:00:00 -0400',
            'sender': WALK_PTO, 'subject': SUBJ, 'body': WALK_BODY_TWO}
WALK_BODY_ONE = ("Hillcrest Weekly Bulletin\n\nWALKATHON\n"
                 "The Walkathon is Saturday, October 24 at 10:00 AM on the track.\n\n"
                 "DATES AHEAD\nSaturday, October 24, 10:00 AM: PTO Walkathon, track\n\n"
                 "The PTO")
WALK_ONE = dict(WALK_TWO, id='walk-2', body=WALK_BODY_ONE)
WALK_ONE_NORTH = dict(
    WALK_TWO, id='walk-3',
    body=WALK_BODY_ONE.replace('on the track', 'at the North Campus')
                      .replace(', track', ', North Campus'))

WALK_FIX_SUBJ = 'Walkathon time change'
OFFICE = 'Hillcrest Office <office@hillcrest-elem.example>'


def _walk_fix(sentence, sender=WALK_PTO):
    return {'id': 'walk-fix', 'sent': 'Tue, 13 Oct 2026 09:00:00 -0400',
            'sender': sender, 'subject': WALK_FIX_SUBJ,
            'body': f"Hello families,\n\n{sentence}\n\nThe PTO"}


WALK_UNDATED = 'The Walkathon has moved to 11:00 AM.'
WALK_OCT17 = 'The Walkathon on Saturday, October 17 has moved to 11:00 AM.'
WALK_OCT24 = 'The Walkathon on Saturday, October 24 has moved to 11:00 AM.'
WALK_FIFTH = 'The Walkathon has moved to 11:00 AM for fifth graders only.'
WALK_CAMPUS = 'The Walkathon has moved to 11:00 AM at the North Campus.'
FIX_UNDATED = _walk_fix(WALK_UNDATED)
FIX_OCT17 = _walk_fix(WALK_OCT17)
FIX_OCT24 = _walk_fix(WALK_OCT24)
FIX_FIFTH = _walk_fix(WALK_FIFTH)
FIX_CAMPUS = _walk_fix(WALK_CAMPUS)
FIX_OTHER_OFFICE = _walk_fix(WALK_UNDATED, OFFICE)


def walk_two_rows(src='walk-1'):
    base = {'title': 'Walkathon', 'time': '10:00 AM', 'location': 'Track',
            'child': 'Maya', 'src': src, 'source_subject': SUBJ}
    return [dict(base, date='2026-10-17',
                 source_quote='The Walkathon is Saturday, October 17 at 10:00 AM on the track'),
            dict(base, date='2026-10-24',
                 source_quote='A second Walkathon is Saturday, October 24 at 10:00 AM '
                              'on the track')]


def walk_one_rows(src='walk-2', place='Track'):
    where = 'on the track' if place == 'Track' else 'at the North Campus'
    listed = 'track' if place == 'Track' else place
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'location': place,
            'child': 'Maya', 'src': src, 'source_subject': SUBJ}
    return [dict(base, title='Walkathon',
                 source_quote=f'The Walkathon is Saturday, October 24 at 10:00 AM {where}'),
            dict(base, title='PTO Walkathon',
                 source_quote=f'Saturday, October 24, 10:00 AM: PTO Walkathon, {listed}')]


def walk_fix_rows(day, sentence, place='Track', title='Walkathon'):
    return [{'title': title, 'date': day, 'time': '11:00 AM', 'location': place,
             'child': 'Maya', 'src': 'walk-fix', 'source_subject': WALK_FIX_SUBJ,
             'source_quote': sentence.rstrip('.')}]


REQUOTE = {'id': 'requote-1', 'sent': 'Tue, 13 Oct 2026 09:00:00 -0400', 'sender': PTO,
           'subject': 'Re: Hillcrest Weekly Bulletin',
           'body': ("One correction to yesterday's bulletin: parking is in the Elm Street "
                    "lot, not the front lot.\n\n"
                    "On Mon, Oct 12, 2026 at 8:00 AM Hillcrest PTO "
                    "<pto@hillcrest-elem.example> wrote:\n\n" + BODY)}
CHATTY_FORWARD = dict(
    STALE_FORWARD, id='forward-3',
    body=FWD_BODY.replace('FYI, in case you missed it.',
                          'FYI the time has changed to 11:00 AM, see the new note.', 1))

ALL_FIXTURE_EMAILS = [BULLETIN, COPY, CORRECTION, STALE_FORWARD, TWO_EVENTS,
                      TWO_EVENTS_COPY, CLINIC_BOTH, CLINIC_BOTH_COPY, CLINIC_FIRST,
                      CLINIC_ADDED, CLINIC_MOVED, WALK_TWO, WALK_ONE, WALK_ONE_NORTH,
                      FIX_UNDATED, FIX_OCT17, FIX_OCT24, FIX_FIFTH, FIX_CAMPUS,
                      FIX_OTHER_OFFICE, REQUOTE, CHATTY_FORWARD]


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


def _source_id_of(href):
    """The Gmail id a row link points at: the ``s`` value of an item link, the
    id in a plain ``/email/<id>`` link, or '' for a search link."""
    parts = urlsplit(href)
    if parts.path.startswith('/email/item/'):
        return (parse_qs(parts.query).get('s') or [''])[0]
    m = re.match(r'/email/([^/?#]+)', parts.path)
    return m.group(1) if m else ''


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
            # A test may hold two worlds at once, and the newer one's
            # environment would otherwise sit on top of the older one's.
            # Each letter is built under its own world's settings.
            self.env = {**lfe._ENV, **(extra_env or {}), 'DATABASE_PATH': db_path}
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
        with patch.dict(os.environ, self.env):
            for name in WORLD_SWITCHES:
                if name not in self.env:
                    os.environ.pop(name, None)
            return self._letter(uid, day, emails, rows, record)

    def _letter(self, uid, day, emails, rows, record):
        od = self.od
        import main
        email_dicts = []
        for i, em in enumerate(emails):
            fixture = {k: v for k, v in em.items() if k != 'ownership'}
            built = lfe._email_dict(i + 1, fixture)
            if 'ownership' in em:
                owner = {k: (uid if v == '__UID__' else v)
                         for k, v in em['ownership'].items()}
                built.update(owner)
            else:
                built = main._stamp_scanned_mailbox([built], uid)[0]
            email_dicts.append(built)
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
                found = _source_id_of(href)
                if found:
                    source_id, link = found, href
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


def _single_window(make_world, emails, rows, order, env=None):
    world = make_world(env)
    uid = _family_a(world)
    emails, rows = _ordered(emails, rows, order)
    return world.letter(uid, DAY, emails, rows, record=False)


ORDERS = pytest.mark.parametrize('order', ['as_arrived', 'reversed'])
SWITCH = pytest.mark.parametrize(
    'switch', [{}, REPAIR_ON], ids=['switch_off', 'switch_on'])


def _one_event(result, what):
    events = _events(result)
    assert len(events) == 1, (
        f'{what}: expected exactly 1 event row, the letter printed {len(events)}:\n'
        f'{_describe(result["rows"])}')
    return events[0]


# ------------------------------------------------------------- one window

@ORDERS
@SWITCH
def test_two_labels_in_one_bulletin_are_one_row(make_world, order, switch):
    result = _single_window(make_world, [BULLETIN], bulletin_rows('bulletin-1'), order,
                            switch)
    row = _one_event(result, 'one bulletin naming the festival two ways')
    assert 'Fall Festival' in row['title'], _describe(result['rows'])
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['date'] == '2026-10-24', _describe(result['rows'])
    assert row['source_id'] == 'bulletin-1', _describe(result['rows'])


@ORDERS
def test_a_copy_with_a_new_message_id_is_one_row_linked_to_the_original(make_world, order):
    rows = bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2')
    result = _single_window(make_world, [BULLETIN, COPY], rows, order, REPAIR_ON)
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
    result = _single_window(make_world, [BULLETIN, CORRECTION], rows, order, REPAIR_ON)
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
    result = _single_window(make_world, emails, rows, order, REPAIR_ON)
    events = _events(result)
    assert len(events) == 1, (
        f'a moved event with a copy and a stale forward printed {len(events)} rows, '
        f'not 1:\n{_describe(result["rows"])}')
    row = events[0]
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'correction-1', _describe(result['rows'])
    assert '10:00' not in _row_text(row), _describe(result['rows'])


@ORDERS
@SWITCH
def test_two_different_events_at_the_same_time_stay_two_rows(make_world, order, switch):
    rows = two_event_rows('two-1') + two_event_rows('two-2')
    result = _single_window(make_world, [TWO_EVENTS, TWO_EVENTS_COPY], rows, order,
                            switch)
    events = _events(result)
    assert len(events) == 2, (
        f'two real events at 10:00 AM printed {len(events)} rows, not 2:\n'
        f'{_describe(result["rows"])}')
    titles = sorted(e['title'] for e in events)
    assert any('Book Fair' in t for t in titles) and any('Bake Sale' in t for t in titles), (
        _describe(result['rows']))
    assert [e['time'] for e in events] == ['10:00 AM', '10:00 AM'], _describe(result['rows'])


@ORDERS
@SWITCH
def test_two_sessions_of_one_activity_stay_two_rows(make_world, order, switch):
    rows = clinic_rows('clinic-1') + clinic_rows('clinic-2')
    result = _single_window(make_world, [CLINIC_BOTH, CLINIC_BOTH_COPY], rows, order,
                            switch)
    events = [e for e in _events(result) if 'Soccer clinic' in e['title']]
    assert len(events) == 2, (
        f'two clinic sessions printed {len(events)} rows, not 2:\n{_describe(result["rows"])}')
    assert sorted(e['time'] for e in events) == ['11:00 AM', '9:00 AM'], (
        _describe(result['rows']))


@ORDERS
@SWITCH
def test_a_session_added_by_a_later_email_is_not_a_move(make_world, order, switch):
    rows = (clinic_rows('clinic-a', ('9:00 AM',))
            + clinic_rows('clinic-b', ('11:00 AM',), ADDED_SUBJ, ADDED_QUOTE))
    result = _single_window(make_world, [CLINIC_FIRST, CLINIC_ADDED], rows, order, switch)
    events = [e for e in _events(result) if 'Soccer clinic' in e['title']]
    assert len(events) == 2, (
        f'a session added by a later email printed {len(events)} rows, not 2:\n'
        f'{_describe(result["rows"])}')
    by_time = {e['time']: e for e in events}
    assert sorted(by_time) == ['11:00 AM', '9:00 AM'], _describe(result['rows'])
    assert by_time['9:00 AM']['source_id'] == 'clinic-a', _describe(result['rows'])
    assert by_time['11:00 AM']['source_id'] == 'clinic-b', _describe(result['rows'])


@ORDERS
@SWITCH
def test_a_move_that_does_not_say_which_session_removes_no_row(make_world, order, switch):
    emails = [CLINIC_FIRST, CLINIC_ADDED_GUARD, CLINIC_MOVED]
    rows = (clinic_rows('clinic-a', ('9:00 AM',))
            + clinic_rows('clinic-b', ('11:00 AM',), ADDED_SUBJ, ADDED_QUOTE)
            + clinic_rows('clinic-c', ('1:00 PM',), MOVED_SUBJ,
                          'The soccer clinic on Saturday, October 24 has moved to 1:00 PM'))
    result = _single_window(make_world, emails, rows, order, switch)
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

    world = make_world(REPAIR_ON)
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

    alone_world = make_world(REPAIR_ON)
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


PILOT_OFF_REASON = (
    "Outside the pilot a Fix It edit is a plain store change with no saved decision, so "
    "nothing tells the next build a parent made it and the copy's row wins. Needs the "
    "saved-decision path for every family; not changed here.")
PILOT = pytest.mark.parametrize('pilot', [
    pytest.param('pilot_on', id='pilot_on'),
    pytest.param('pilot_off', id='pilot_off',
                 marks=pytest.mark.xfail(strict=True, reason=PILOT_OFF_REASON))])


def _letter_after_a_parent_edit(make_world, pilot='pilot_on', description=STOCK_DETAIL,
                                **edit):
    world = make_world({**PILOT_ENV, **REPAIR_ON} if pilot == 'pilot_on' else REPAIR_ON)
    uid = _family_a(world, [{'name': 'Maya', 'school': SCHOOL, 'grade': 3},
                            {'name': 'Leo', 'school': SCHOOL, 'grade': 1}])
    first = world.letter(uid, '2026-10-13', [BULLETIN],
                         bulletin_rows('bulletin-1', description=description))
    festival = _one_event(first, 'the first letter')
    if pilot == 'pilot_on':
        decision = world.db.save_parent_item_correction(uid, 'event', festival['id'], **edit)
        assert decision, 'the parent edit was not recorded as a decision'
    else:
        changed = world.db.update_item_attribution_and_date(
            user_id=uid, item_kind='event', item_id=festival['id'],
            new_child=edit.get('new_child'), new_date=edit.get('new_date'))
        assert changed is True, 'the Fix It store change did not apply'
    rows = (bulletin_rows('bulletin-1', description=description)
            + bulletin_rows('bulletin-2', description=description)
            + bulletin_rows('forward-1', FWD_SUBJ, description=description))
    return world.letter(uid, DAY, SECOND_LETTER_EMAILS, rows)


@PILOT
def test_a_parents_kid_fix_survives_the_copy(make_world, pilot):
    result = _letter_after_a_parent_edit(make_world, pilot, new_child='Leo')
    row = _one_event(result, "the letter after the parent's kid fix")
    assert row['kids'] == ['Leo'], (
        f"the parent moved the festival to Leo, the letter says otherwise:\n"
        f'{_describe(result["rows"])}')


def _assert_the_parents_time_won(result):
    row = _one_event(result, "the letter after the parent's time fix")
    assert '9:30' in row['time'], (
        f"the parent set 9:30, the letter says otherwise:\n{_describe(result['rows'])}")
    assert '10:00' not in row['time'], _describe(result['rows'])
    assert '10:00' not in _row_text(row), _describe(result['rows'])
    held = [s for s in result['stored']
            if 'festival' in s['title'].lower() and s['time'].startswith('09:30')]
    assert held, (
        "the store no longer holds the festival at 09:30:\n"
        + '\n'.join(f"  {s['title']!r} {s['date']} {s['time']!r} hidden={s['hidden']}"
                    for s in result['stored']))
    return row


@PILOT
def test_a_parents_time_fix_survives_the_copy(make_world, pilot):
    result = _letter_after_a_parent_edit(make_world, pilot, new_date='2026-10-24 09:30:00')
    _assert_the_parents_time_won(result)


def test_a_parents_time_fix_keeps_the_other_instructions_in_the_detail(make_world):
    result = _letter_after_a_parent_edit(
        make_world, description=GATE_DETAIL, new_date='2026-10-24 09:30:00')
    row = _assert_the_parents_time_won(result)
    assert 'Gate B' in row['detail'], _describe(result['rows'])
    assert 'signed permission slip' in row['detail'], _describe(result['rows'])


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
    world = make_world(REPAIR_ON)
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
    world = make_world(REPAIR_ON)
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
    world = make_world(REPAIR_ON)
    uid = _family_a(world)
    _four_letters(world, uid)
    result = world.letter(uid, '2026-10-19', [FORWARD_LATE],
                          bulletin_rows('forward-2', FWD_SUBJ))
    row = _one_event(result, 'the 2026-10-19 letter')
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'correction-1', _describe(result['rows'])


# ------------------------------------------- a move must name its event

def _walkathons(result):
    return [e for e in _events(result) if 'Walkathon' in e['title']]


def _date_time_source(rows):
    return sorted((r['date'], r['time'], r['source_id']) for r in rows)


@ORDERS
def test_an_undated_move_does_not_move_two_walkathons(make_world, order):
    result = _single_window(make_world, [WALK_TWO, FIX_UNDATED], walk_two_rows(), order,
                            REPAIR_ON)
    # Main prints the two Saturdays as one row ("Also Oct 24."). Nothing about
    # it may change: not the time, not the link, not the second date.
    assert _printed(result) == MAIN_PRINTS[('two_walkathons_undated', order)], (
        'a move that names no date cannot say which Walkathon moved, so the letter '
        f'must print exactly what it prints without the repair:\n{_describe(result["rows"])}')


@ORDERS
@pytest.mark.parametrize('which', ['oct17', 'oct24'])
def test_a_dated_move_moves_only_that_walkathon(make_world, order, which):
    fix, sentence, moved, kept = {
        'oct17': (FIX_OCT17, WALK_OCT17, '2026-10-17', '2026-10-24'),
        'oct24': (FIX_OCT24, WALK_OCT24, '2026-10-24', '2026-10-17')}[which]
    rows = walk_two_rows() + walk_fix_rows(moved, sentence)
    result = _single_window(make_world, [WALK_TWO, fix], rows, order, REPAIR_ON)
    assert _date_time_source(_walkathons(result)) == sorted([
        (moved, '11:00 AM', 'walk-fix'), (kept, '10:00 AM', 'walk-1')]), (
        f'only the Walkathon on {moved} moved:\n{_describe(result["rows"])}')


# ------------------------------------- the whole sentence, same address

@ORDERS
def test_a_move_for_fifth_graders_only_does_not_move_the_row(make_world, order):
    result = _single_window(make_world, [WALK_ONE, FIX_FIFTH], walk_one_rows(), order,
                            REPAIR_ON)
    row = _one_event(result, 'a move that is for fifth graders only')
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'walk-2', _describe(result['rows'])


@ORDERS
def test_a_move_at_another_campus_does_not_move_the_row(make_world, order):
    result = _single_window(make_world, [WALK_ONE, FIX_CAMPUS], walk_one_rows(), order,
                            REPAIR_ON)
    row = _one_event(result, 'a move to a campus the row is not at')
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'walk-2', _describe(result['rows'])


@ORDERS
def test_a_move_at_the_rows_own_campus_moves_it(make_world, order):
    rows = (walk_one_rows('walk-3', 'North Campus')
            + walk_fix_rows('2026-10-24', WALK_CAMPUS, 'North Campus'))
    result = _single_window(make_world, [WALK_ONE_NORTH, FIX_CAMPUS], rows, order,
                            REPAIR_ON)
    row = _one_event(result, 'a move at the campus the row is at')
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'walk-fix', _describe(result['rows'])


@ORDERS
def test_a_move_from_another_address_on_the_same_domain_does_not_move_the_row(
        make_world, order):
    result = _single_window(make_world, [WALK_ONE, FIX_OTHER_OFFICE], walk_one_rows(),
                            order, REPAIR_ON)
    row = _one_event(result, 'a move sent from a different address')
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'walk-2', _describe(result['rows'])


# ------------------------------- only the old time leaves the detail

@ORDERS
def test_a_move_keeps_the_other_instructions_in_the_detail(make_world, order):
    rows = bulletin_rows('bulletin-1', description=GATE_DETAIL) + correction_rows()
    result = _single_window(make_world, [BULLETIN, CORRECTION], rows, order, REPAIR_ON)
    row = _one_event(result, 'a moved event whose detail has other instructions')
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'correction-1', _describe(result['rows'])
    assert 'Gate B' in row['detail'], _describe(result['rows'])
    assert 'signed permission slip' in row['detail'], _describe(result['rows'])
    assert '10:00' not in _row_text(row), _describe(result['rows'])


# --------------------------------- a number in a restriction counts

def _off_and_on(make_world, emails, rows, order):
    """The same inputs built twice: shipped defaults, then the switch on."""
    off = _single_window(make_world, emails, rows, order)
    on = _single_window(make_world, emails, rows, order, REPAIR_ON)
    return off, on


def walk_at(place, eid):
    where = 'at' if place.startswith('Campus') else 'in'
    body = ("Hillcrest Weekly Bulletin\n\nWALKATHON\n"
            f"The Walkathon is Saturday, October 24 at 10:00 AM {where} {place}.\n\n"
            f"DATES AHEAD\nSaturday, October 24, 10:00 AM: PTO Walkathon, {place}\n\n"
            "The PTO")
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'location': place,
            'child': 'Maya', 'src': eid, 'source_subject': SUBJ}
    rows = [dict(base, title='Walkathon',
                 source_quote=f'The Walkathon is Saturday, October 24 at 10:00 AM '
                              f'{where} {place}'),
            dict(base, title='PTO Walkathon',
                 source_quote=f'Saturday, October 24, 10:00 AM: PTO Walkathon, {place}')]
    return dict(WALK_TWO, id=eid, body=body), rows


def walk_for_grade(n, eid):
    body = ("Hillcrest Weekly Bulletin\n\nWALKATHON\n"
            f"Grade {n}: the Walkathon is Saturday, October 24 at 10:00 AM on the "
            "track.\n\n"
            f"DATES AHEAD\nSaturday, October 24, 10:00 AM: Grade {n} PTO Walkathon, "
            "track\n\nThe PTO")
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'location': 'Track',
            'child': 'Maya', 'src': eid, 'source_subject': SUBJ}
    rows = [dict(base, title=f'Grade {n}: Walkathon',
                 source_quote=f'Grade {n}: the Walkathon is Saturday, October 24 at '
                              '10:00 AM on the track'),
            dict(base, title=f'Grade {n}: PTO Walkathon',
                 source_quote=f'Saturday, October 24, 10:00 AM: Grade {n} PTO '
                              'Walkathon, track')]
    return dict(WALK_TWO, id=eid, body=body), rows


def _numbered_inputs(kind, subject, tail):
    sentence = f'The Walkathon has moved to 11:00 AM {tail}.'
    if kind == 'place':
        email, rows = walk_at(subject, 'walk-b')
        place, title = subject, 'Walkathon'
    else:
        email, rows = walk_for_grade(subject, 'walk-b')
        place, title = 'Track', f'Grade {subject}: Walkathon'
    return [email, _walk_fix(sentence)], rows, sentence, place, title


NUMBERED = [
    pytest.param('place', 'Room 101', 'in Room 202', False, id='room_other'),
    pytest.param('place', 'Room 202', 'in Room 202', True, id='room_same'),
    pytest.param('place', 'Campus 1', 'at Campus 2', False, id='campus_other'),
    pytest.param('place', 'Campus 2', 'at Campus 2', True, id='campus_same'),
    pytest.param('place', 'Room 5A', 'in Room 5B', False, id='class_other'),
    pytest.param('place', 'Room 5B', 'in Room 5B', True, id='class_same'),
    pytest.param('grade', '4', 'for Grade 5', False, id='grade_other'),
    pytest.param('grade', '4', 'for 5th grade', False, id='grade_other_ordinal'),
    pytest.param('grade', '4', 'for fifth graders only', False,
                 id='grade_other_words'),
    pytest.param('grade', '5', 'for Grade 5', True, id='grade_same'),
    pytest.param('grade', '5', 'for 5th grade', True, id='grade_same_ordinal'),
    pytest.param('grade', '5', 'for fifth graders only', True, id='grade_same_words'),
]


@ORDERS
@pytest.mark.parametrize('kind, subject, tail, moves', NUMBERED)
def test_a_numbered_restriction_must_match_the_row(
        make_world, order, kind, subject, tail, moves):
    emails, rows, sentence, place, title = _numbered_inputs(kind, subject, tail)
    if not moves:
        off, on = _off_and_on(make_world, emails, rows, order)
        assert _events(off), (
            f'the switch-off letter printed no event row:\n{_describe(off["rows"])}')
        assert _printed(on) == _printed(off), (
            f'"{sentence}" is about another room, campus or grade than the row, so the '
            f'letter must print what it prints without the repair:\n'
            f'  switch off:\n{_describe(off["rows"])}\n'
            f'  switch on:\n{_describe(on["rows"])}')
        assert [e['time'] for e in _events(on)] == ['10:00 AM'] * len(_events(on)), (
            _describe(on['rows']))
        return
    rows = rows + walk_fix_rows('2026-10-24', sentence, place, title)
    result = _single_window(make_world, emails, rows, order, REPAIR_ON)
    row = _one_event(result, f'a move "{sentence}" for the row at {subject}')
    assert row['time'] == '11:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'walk-fix', _describe(result['rows'])


def _two_places(first, second, eid='walk-b'):
    """One bulletin whose sentence puts the Walkathon at `first` and whose
    DATES AHEAD line puts "PTO Walkathon" at `second`."""
    body = ("Hillcrest Weekly Bulletin\n\nWALKATHON\n"
            f"The Walkathon is Saturday, October 24 at 10:00 AM in {first}.\n\n"
            f"DATES AHEAD\nSaturday, October 24, 10:00 AM: PTO Walkathon, {second}\n\n"
            "The PTO")
    base = {'date': '2026-10-24', 'time': '10:00 AM', 'child': 'Maya', 'src': eid,
            'source_subject': SUBJ}
    rows = [dict(base, title='Walkathon', location=first,
                 source_quote=f'The Walkathon is Saturday, October 24 at 10:00 AM '
                              f'in {first}'),
            dict(base, title='PTO Walkathon', location=second,
                 source_quote=f'Saturday, October 24, 10:00 AM: PTO Walkathon, '
                              f'{second}')]
    return dict(WALK_TWO, id=eid, body=body), rows


@ORDERS
def test_a_twin_in_another_room_does_not_move_with_the_row(make_world, order):
    email, rows = _two_places('Room 202', 'Room 101')
    sentence = 'The Walkathon has moved to 11:00 AM in Room 202.'
    rows = rows + walk_fix_rows('2026-10-24', sentence, 'Room 202')
    result = _single_window(make_world, [email, _walk_fix(sentence)], rows, order,
                            REPAIR_ON)
    stranded = [e for e in _events(result)
                if 'Room 101' in e['title'] + ' ' + e['detail']
                and e['time'] == '11:00 AM']
    assert not stranded, (
        'the Walkathon in Room 101 was moved by a sentence about Room 202:\n'
        f'{_describe(result["rows"])}')
    assert any(e['time'] == '11:00 AM' and e['source_id'] == 'walk-fix'
               for e in _events(result)), (
        f'the Walkathon in Room 202 did not move:\n{_describe(result["rows"])}')


@ORDERS
def test_a_twin_in_the_named_room_does_not_move_alone(make_world, order):
    email, rows = _two_places('Room 101', 'Room 202')
    emails = [email, _walk_fix('The Walkathon has moved to 11:00 AM in Room 202.')]
    off, on = _off_and_on(make_world, emails, rows, order)
    assert _events(off), _describe(off['rows'])
    assert _printed(on) == _printed(off), (
        'the row in Room 101 is the one the sentence names by title, and it is not in '
        'Room 202; the other row only shares its time, so nothing may change:\n'
        f'  switch off:\n{_describe(off["rows"])}\n  switch on:\n{_describe(on["rows"])}')


# ------------------------- a move needs proof of whose mail it is

def _owned(email, **ownership):
    return dict(email, ownership=ownership)


UNPROVEN = {
    'correction_no_owner': (
        [BULLETIN, _owned(CORRECTION)],
        bulletin_rows('bulletin-1') + correction_rows()),
    'original_no_owner': (
        [_owned(BULLETIN), CORRECTION],
        bulletin_rows('bulletin-1') + correction_rows()),
    'correction_conflicting_owner': (
        [BULLETIN, _owned(CORRECTION, source_mailbox_user_id='__UID__',
                          mailbox_user_id='someone-else')],
        bulletin_rows('bulletin-1') + correction_rows()),
    'original_conflicting_owner': (
        [_owned(BULLETIN, source_mailbox_user_id='__UID__',
                mailbox_user_id='someone-else'), CORRECTION],
        bulletin_rows('bulletin-1') + correction_rows()),
    'correction_no_message_id': (
        [BULLETIN, _owned(CORRECTION, source_mailbox_user_id='__UID__', id='',
                          gmail_id='')],
        bulletin_rows('bulletin-1') + correction_rows()),
    'copy_twin_no_owner': (
        [BULLETIN, _owned(COPY), CORRECTION],
        bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2') + correction_rows()),
}


@ORDERS
@pytest.mark.parametrize('kind', list(UNPROVEN))
def test_an_unproven_owner_or_id_changes_nothing(make_world, order, kind):
    emails, rows = UNPROVEN[kind]
    off, on = _off_and_on(make_world, emails, rows, order)
    assert any(e['time'] == '10:00 AM' for e in _events(off)), (
        f'the switch-off letter has no 10:00 AM row:\n{_describe(off["rows"])}')
    assert _printed(on) == _printed(off), (
        f'{kind}: nothing proves whose mail this is, so the letter must print what it '
        f'prints without the repair:\n  switch off:\n{_describe(off["rows"])}\n'
        f'  switch on:\n{_describe(on["rows"])}')


# ------------------------------------------------ what counts as a copy

NO_OWNER = {'no_owner': ({}, {}),
            'two_owners': ({'mailbox_user_id': 'box-one'}, {'mailbox_user_id': 'box-two'}),
            'conflicting': (
                {'source_mailbox_user_id': '__UID__', 'mailbox_user_id': 'someone-else'},
                {'source_mailbox_user_id': '__UID__', 'mailbox_user_id': 'someone-else'})}


@ORDERS
@pytest.mark.parametrize('kind', list(NO_OWNER))
def test_copies_without_a_verified_owner_pick_no_original(make_world, order, kind):
    first, second = NO_OWNER[kind]
    emails = [dict(BULLETIN, ownership=first), dict(COPY, ownership=second)]
    rows = bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2')
    result = _single_window(make_world, emails, rows, order, REPAIR_ON)
    row = _one_event(result, f'a copy whose owner is unverified ({kind})')
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == '', (
        'no email can be shown to be the original, so the row may link to none of '
        f'them:\n{_describe(result["rows"])}')


@ORDERS
def test_a_correction_that_carries_the_old_bulletin_is_not_a_copy(make_world, order):
    result = _single_window(make_world, [BULLETIN, REQUOTE], bulletin_rows('bulletin-1'),
                            order, REPAIR_ON)
    row = _one_event(result, 'a correction that quotes the whole old bulletin')
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == '', _describe(result['rows'])


@ORDERS
def test_a_forward_with_its_own_news_is_not_a_copy(make_world, order):
    result = _single_window(make_world, [BULLETIN, CHATTY_FORWARD],
                            bulletin_rows('bulletin-1'), order, REPAIR_ON)
    row = _one_event(result, 'a forward whose own words change the time')
    assert row['source_id'] == '', _describe(result['rows'])


@ORDERS
def test_a_plain_forward_is_a_copy_of_the_original(make_world, order):
    rows = bulletin_rows('bulletin-1') + bulletin_rows('forward-1', FWD_SUBJ)
    result = _single_window(make_world, [BULLETIN, STALE_FORWARD], rows, order, REPAIR_ON)
    row = _one_event(result, 'a plain forward of the bulletin')
    assert row['time'] == '10:00 AM', _describe(result['rows'])
    assert row['source_id'] == 'bulletin-1', _describe(result['rows'])


# ------------------------------------------- the switch off is main

def _printed(result):
    return [(r['title'], r['date'], r['time'], r['source_id'], r['detail'])
            for r in result['rows']]


OFF_CASES = {
    'copy': ([BULLETIN, COPY], bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2')),
    'move': ([BULLETIN, CORRECTION], bulletin_rows('bulletin-1') + correction_rows()),
    'move_copy_forward': (
        [BULLETIN, COPY, CORRECTION, STALE_FORWARD],
        bulletin_rows('bulletin-1') + bulletin_rows('bulletin-2') + correction_rows()
        + bulletin_rows('forward-1', FWD_SUBJ)),
    'plain_forward': ([BULLETIN, STALE_FORWARD],
                      bulletin_rows('bulletin-1') + bulletin_rows('forward-1', FWD_SUBJ)),
    'two_walkathons_undated': ([WALK_TWO, FIX_UNDATED], walk_two_rows()),
    'fifth_graders': ([WALK_ONE, FIX_FIFTH], walk_one_rows()),
}

# Measured by running these exact builds on untouched origin/main.
MAIN_PRINTS = {('copy', 'as_arrived'): [('PTO Fall Festival',
                           '2026-10-24',
                           '10:00 AM',
                           '',
                           'Back field · Games, a bake table and a pumpkin walk.')],
 ('copy', 'reversed'): [('PTO Fall Festival',
                         '2026-10-24',
                         '10:00 AM',
                         '',
                         'Back field · Games, a bake table and a pumpkin walk.')],
 ('fifth_graders', 'as_arrived'): [('PTO Walkathon',
                                    '2026-10-24',
                                    '10:00 AM',
                                    'walk-2',
                                    'Track')],
 ('fifth_graders', 'reversed'): [('PTO Walkathon',
                                  '2026-10-24',
                                  '10:00 AM',
                                  'walk-2',
                                  'Track')],
 ('move', 'as_arrived'): [('PTO Fall Festival',
                           '2026-10-24',
                           '10:00 AM',
                           'bulletin-1',
                           'Back field · Games, a bake table and a pumpkin walk.'),
                          ('Fall Festival',
                           '2026-10-24',
                           '11:00 AM',
                           'correction-1',
                           'Back field · Moved to 11:00 AM. Same place.')],
 ('move', 'reversed'): [('PTO Fall Festival',
                         '2026-10-24',
                         '10:00 AM',
                         'bulletin-1',
                         'Back field · Games, a bake table and a pumpkin walk.'),
                        ('Fall Festival',
                         '2026-10-24',
                         '11:00 AM',
                         'correction-1',
                         'Back field · Moved to 11:00 AM. Same place.')],
 ('move_copy_forward', 'as_arrived'): [('PTO Fall Festival',
                                        '2026-10-24',
                                        '10:00 AM',
                                        '',
                                        'Back field · Games, a bake table and a pumpkin walk.'),
                                       ('Fall Festival',
                                        '2026-10-24',
                                        '11:00 AM',
                                        'correction-1',
                                        'Back field · Moved to 11:00 AM. Same place.')],
 ('move_copy_forward', 'reversed'): [('PTO Fall Festival',
                                      '2026-10-24',
                                      '10:00 AM',
                                      '',
                                      'Back field · Games, a bake table and a pumpkin walk.'),
                                     ('Fall Festival',
                                      '2026-10-24',
                                      '11:00 AM',
                                      'correction-1',
                                      'Back field · Moved to 11:00 AM. Same place.')],
 ('plain_forward', 'as_arrived'): [('PTO Fall Festival',
                                    '2026-10-24',
                                    '10:00 AM',
                                    '',
                                    'Back field · Games, a bake table and a pumpkin walk.')],
 ('plain_forward', 'reversed'): [('PTO Fall Festival',
                                  '2026-10-24',
                                  '10:00 AM',
                                  '',
                                  'Back field · Games, a bake table and a pumpkin walk.')],
 ('two_walkathons_undated', 'as_arrived'): [('Walkathon',
                                             '2026-10-17',
                                             '10:00 AM',
                                             'walk-1',
                                             'Track · Also Oct 24.')],
 ('two_walkathons_undated', 'reversed'): [('Walkathon',
                                           '2026-10-17',
                                           '10:00 AM',
                                           'walk-1',
                                           'Track · Also Oct 24.')]}

MAIN_FOUR_LETTERS = {'10-13': [('PTO Fall Festival',
            '2026-10-24',
            '10:00 AM',
            'bulletin-1',
            'Back field · Games, a bake table and a pumpkin walk.')],
 '10-14': [('PTO Fall Festival',
            '2026-10-24',
            '10:00 AM',
            'bulletin-1',
            'Back field · Games, a bake table and a pumpkin walk.')],
 '10-15': [('PTO Fall Festival',
            '2026-10-24',
            '10:00 AM',
            'bulletin-1',
            'Back field · Games, a bake table and a pumpkin walk.'),
           ('Fall Festival',
            '2026-10-24',
            '11:00 AM',
            'correction-1',
            'Back field · Moved to 11:00 AM. Same place.')],
 '10-16': [('PTO Fall Festival',
            '2026-10-24',
            '10:00 AM',
            'bulletin-1',
            'Back field · Games, a bake table and a pumpkin walk.'),
           ('Fall Festival',
            '2026-10-24',
            '11:00 AM',
            'correction-1',
            'Back field · Moved to 11:00 AM. Same place.')]}


@ORDERS
@pytest.mark.parametrize('case', list(OFF_CASES))
def test_with_the_switch_off_a_letter_prints_what_main_prints(make_world, order, case):
    emails, rows = OFF_CASES[case]
    result = _single_window(make_world, emails, rows, order)
    assert _printed(result) == MAIN_PRINTS[(case, order)], (
        f'with the switch off the letter must match main:\n{_describe(result["rows"])}')


def test_with_the_switch_off_the_four_letters_print_what_main_prints(make_world):
    world = make_world()
    uid = _family_a(world)
    results = _four_letters(world, uid)
    printed = {day: _printed(result) for day, result in results.items()}
    assert printed == MAIN_FOUR_LETTERS, '\n'.join(
        f'{day}:\n{_describe(result["rows"])}' for day, result in results.items())


# ----------------------------------------- the letter-facts recital case

@SWITCH
def test_the_moved_recital_from_the_letter_facts_check(make_world, switch):
    case = next(c for c in lfe.load_cases() if c['id'] == 'newer_email_moves_the_clock')
    ids = {i + 1: em['id'] for i, em in enumerate(case['emails'])}
    rows = []
    for written in case['writer']['events']:
        row = dict(written)
        row['src'] = ids[row.pop('source_email_num')]
        rows.append(row)
    world = make_world(switch)
    uid = _family_a(world)
    result = world.letter(uid, case['letter_day'], case['emails'], rows, record=False)
    recital = [e for e in _events(result) if 'recital' in e['title'].lower()]
    assert len(recital) == 1, (
        f'expected one recital row, the letter printed {len(recital)}:\n'
        f'{_describe(result["rows"])}')
    if switch:
        assert '2:00' in recital[0]['time'] and '10:00' not in recital[0]['time'], (
            f'with the switch on the recital moved to 2:00:\n{_describe(result["rows"])}')
    else:
        assert recital[0]['time'] == '10:00 AM', _describe(result['rows'])


# --------------------------------------------------------------- fixtures

def test_no_fixture_names_a_real_family():
    for em in ALL_FIXTURE_EMAILS:
        address = re.search(r'<([^>]+)>', em['sender']).group(1)
        assert address.endswith('.example'), f"{em['id']}: sender {address} is not invented"
    for address in (FAMILY_A, FAMILY_B):
        assert address.endswith('@example.com')
    with open(__file__, encoding='utf-8') as fh:
        assert '@gmail' + '.com' not in fh.read()
