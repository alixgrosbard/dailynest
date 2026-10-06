"""Yesterday's letter is today's list (founder 2026-09-29).

A row the family saw in their last delivered letter comes back, word for
word, unless the parent closed it, a check hid it, or its date passed.
The writer no longer has to retype it. Flag CARRY_FORWARD_ENABLED,
default OFF, founder-only.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import carry_forward as cf

FOUNDER = 'alixgrosbard@gmail.com'
TODAY = '2026-10-06'


@pytest.fixture(autouse=True)
def _no_real_second_reader(monkeypatch):
    """The second reader is a real model call. No test here may reach
    one: without an injected client it fails open, as it does live."""
    import llm_client

    def _refuse(*a, **k):
        raise RuntimeError('no model calls in tests')

    monkeypatch.setattr(llm_client, 'make_check_client', _refuse)


class _AnyDb:
    """Renderer stand-in: every lookup answers nothing."""

    def __getattr__(self, name):
        return lambda *a, **k: None


class FakeDb:
    def __init__(self, events=None, actions=None, history=None):
        self.events = {e['event_id']: e for e in events or []}
        self.actions = {a['item_id']: a for a in actions or []}
        self.history = history or []

    def get_pending_event(self, event_id):
        return self.events.get(event_id)

    def get_action_item(self, item_id):
        return self.actions.get(item_id)

    def get_user_digest_history(self, user_id, limit=10):
        rows = sorted(self.history, key=lambda r: r['sent_at'], reverse=True)
        return rows[:limit]


def _ev(event_id, title, start, user_id='u1', **extra):
    row = {'event_id': event_id, 'user_id': user_id, 'title': title,
           'start_time': start, 'child_name': 'Jack',
           'source_email_id': f'g-{event_id}',
           'source_subject': f'About {title}',
           'source_mailbox_user_id': user_id}
    row.update(extra)
    return row


def _ac(item_id, task, deadline, user_id='u1', **extra):
    row = {'item_id': item_id, 'user_id': user_id, 'task': task,
           'deadline': deadline, 'child_name': 'Lucie', 'done': 0,
           'source_email_id': f'g-{item_id}', 'source_subject': task}
    row.update(extra)
    return row


def _track(kind, item_id, aff='dismiss'):
    return (f'<a href="https://dailynest.io/track?u=u1&amp;kind={kind}'
            f'&amp;id={item_id}&amp;aff={aff}&amp;src=digest&amp;t=x">Hide</a>')


def _letter_html(event_ids=(), action_ids=()):
    parts = [_track('event', i) for i in event_ids]
    parts += [_track('action', i) for i in action_ids]
    return '<html><body>' + ''.join(parts) + '</body></html>'


# ---- switch -------------------------------------------------------------

def test_unset_is_on_for_every_family(monkeypatch):
    # 2026-10-04: Alix, after four first letters graded clean: "turn on
    # memory". Render is at its 300-variable cap, so unset means ON for
    # everyone; 0 turns it off for everyone.
    monkeypatch.delenv('CARRY_FORWARD_ENABLED', raising=False)
    monkeypatch.delenv('CARRY_FORWARD_ACCOUNTS', raising=False)
    assert cf.enabled_for(FOUNDER)
    assert cf.enabled_for('parent@example.com')
    for email in ('beckykatzdavis@gmail.com', 'jpkafenbaum@gmail.com',
                  'rachel.senio@gmail.com'):
        assert cf.enabled_for(email)
    assert not cf.enabled_for('')
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '0')
    assert not cf.enabled_for(FOUNDER)
    assert not cf.enabled_for('parent@example.com')
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '1')
    assert cf.enabled_for('parent@example.com')


def test_env_list_only_narrows(monkeypatch):
    monkeypatch.delenv('CARRY_FORWARD_ENABLED', raising=False)
    monkeypatch.setenv('CARRY_FORWARD_ACCOUNTS', FOUNDER)
    assert cf.enabled_for('  AlixGrosbard@gmail.com ')
    assert not cf.enabled_for('rachel.senio@gmail.com')
    assert not cf.enabled_for('someone@else.com')
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '0')
    assert not cf.enabled_for(FOUNDER)


# ---- reading the delivered letter --------------------------------------

def test_shipped_ids_reads_every_link_shape():
    html = (_track('event', 'ev-1') + _track('action', 'ac-1', 'done')
            + '<a href="https://dailynest.io/event/ev-2/dismiss?u=u1&t=x">H</a>'
            + '<a href="https://dailynest.io/action/ac-2/dismiss?u=u1">H</a>'
            + '<a href="https://dailynest.io/done/ac-3">Did it</a>'
            + _track('event', 'ev-1', 'see_email'))
    assert cf.shipped_ids(html) == (['ev-1', 'ev-2'], ['ac-1', 'ac-2', 'ac-3'])


def test_hidden_footer_unhide_links_are_not_shown_rows():
    html = ('<a href="https://dailynest.io/digest/unhide/event/ev-9?t=x">Add</a>'
            + _track('event', 'ev-8', 'unhide'))
    assert cf.shipped_ids(html) == ([], [])


def test_reads_the_real_renderer_links():
    """The ids come out of the exact HTML the one-brain renderer writes."""
    os.environ.setdefault('SECRET_KEY', 'test-secret')
    from digest_sender import DigestSender
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=_AnyDb(), user_id='u1')
    sender._use_v2_layout = True
    sender._render_variant = 'new'
    sender._force_layout_refresh = True
    sender._cached_user_email = FOUNDER
    parsed = {
        '_one_brain_two_layer': True, 'summary': '', 'schedule_changes': [],
        'items_to_bring': [], 'coming_up': [],
        'events': [
            {'title': 'Soccer practice', 'date': '2026-10-08',
             'time': '16:00', 'child': 'Jack', 'event_id': 'ev-1'},
            {'title': 'Picture day', 'date': '2026-10-20',
             'child': 'Lucie', 'event_id': 'ev-2'},
        ],
        'action_items': [
            {'task': 'Sign the field trip form', 'deadline': '2026-10-11',
             'child': 'Lucie', '_action_id': 'ac-1',
             '_done_url': 'https://dailynest.io/done/ac-1'},
        ],
    }
    html = sender._generate_html_v2(parsed, 3)
    events, actions = cf.shipped_ids(html)
    assert set(events) == {'ev-1', 'ev-2'}
    assert actions == ['ac-1']


# ---- what comes back ----------------------------------------------------

def _db_with_yesterday(events, actions):
    html = _letter_html([e['event_id'] for e in events],
                        [a['item_id'] for a in actions])
    return FakeDb(events, actions, history=[
        {'sent_at': '2026-10-05 11:01:00', 'digest_content': html}])


def test_open_row_the_writer_dropped_comes_back_word_for_word():
    db = _db_with_yesterday(
        [_ev('ev-1', 'Rising Ballers: first class', '2026-10-09 16:30',
             location='Pier 40', description='Bring water')],
        [_ac('ac-1', 'Return the Magnus Health form', '2026-10-10')])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []}, TODAY)
    (ev,) = out['events']
    assert ev['title'] == 'Rising Ballers: first class'
    assert (ev['date'], ev['time']) == ('2026-10-09', '16:30')
    assert ev['location'] == 'Pier 40' and ev['description'] == 'Bring water'
    assert ev['child'] == 'Jack'
    assert ev['gmail_id'] == 'g-ev-1'
    assert ev['source_subject'] == 'About Rising Ballers: first class'
    assert ev['_from_store'] and ev['_carried']
    assert out['action_items'] == []
    assert out['_carry_forward']['carried'] == 1
    assert out['_carry_forward']['todo_not_carried'] == 1


@pytest.mark.parametrize('event, reason', [
    (_ev('ev-1', 'Hidden by parent', '2026-10-09', dismissed_at='2026-10-05'),
     'parent_hid'),
    (_ev('ev-1', 'Hidden by a check', '2026-10-09', hidden_at='2026-10-05'),
     'machine_hid'),
    (_ev('ev-1', 'Already happened', '2026-10-05 09:00'), 'date_passed'),
    (_ev('ev-1', 'Someone else', '2026-10-09', user_id='u2'), 'not_owned'),
])
def test_closed_events_stay_out(event, reason):
    db = _db_with_yesterday([event], [])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []}, TODAY)
    assert out['events'] == []
    assert out['_carry_forward'].get(reason) == 1


def test_multi_day_event_stays_until_its_last_day():
    db = _db_with_yesterday(
        [_ev('ev-1', 'Book fair', '2026-10-05', end_time='2026-10-07')], [])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []}, TODAY)
    assert [e['title'] for e in out['events']] == ['Book fair']


def test_only_dated_events_come_back_never_todos():
    """Founder 2026-10-01: "Real events are dropping for customers.
    Important ones." and "I don't want junk." Every replay's noise was a
    loose to-do; the dated events it saved were real."""
    db = _db_with_yesterday(
        [_ev('ev-1', 'ECFS Homecoming canceled', '2026-10-10'),
         _ev('ev-2', 'Undated thing', '')],
        [_ac('ac-1', "Fill out Jack's dismissal form", '2026-10-08'),
         _ac('ac-2', 'Post in the class WhatsApp', None)])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []}, TODAY)
    assert [e['title'] for e in out['events']] == ['ECFS Homecoming canceled']
    assert out['action_items'] == []
    counts = out['_carry_forward']
    assert counts['todo_not_carried'] == 2
    assert counts['undated'] == 1


def _held_comment(events='', actions=''):
    parts = ([f'e={events}'] if events else []) + (
        [f'a={actions}'] if actions else [])
    return '<!--dn-clean-held:' + ';'.join(parts) + '-->'


def test_only_the_to_dos_in_the_clean_held_comment_come_back():
    """The clean letter lists the to-dos it held back (``a=``). Exactly
    those come back; a stored to-do the comment never named, and a to-do
    that was merely shipped, do not."""
    db = FakeDb(
        actions=[_ac('ac-held', 'Pay the field trip fee', '2026-10-25'),
                 _ac('ac-loose', 'Order the yearbook', '2026-10-25'),
                 _ac('ac-shown', 'Sign the dismissal form', '2026-10-08')],
        history=[])
    html = ('<html>' + _track('action', 'ac-shown') + _held_comment(
        actions='ac-held') + '</html>')
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []},
                           TODAY, letter_html=html)
    assert [a['task'] for a in out['action_items']] == [
        'Pay the field trip fee']
    counts = out['_carry_forward']
    assert counts['todo_not_carried'] == 1          # the shipped one
    assert counts['carried'] == 1
    assert counts['held_back'] == 1


@pytest.mark.parametrize('stored, reason', [
    ({'done': 1}, 'parent_done'),
    ({'dismissed_at': '2026-10-05'}, 'parent_hid'),
    ({'hidden_at': '2026-10-05'}, 'machine_hid'),
    ({'deadline': '2026-10-01', 'task': 'Bring a snack'}, 'date_passed'),
])
def test_a_closed_held_to_do_stays_out(stored, reason):
    row = _ac('ac-1', 'Pay the field trip fee', '2026-10-25')
    row.update(stored)
    out = cf.carry_forward(
        FakeDb(actions=[row]), 'u1', {'events': [], 'action_items': []},
        TODAY, letter_html=_held_comment(actions='ac-1'))
    assert out['action_items'] == []
    assert out['_carry_forward'].get(reason) == 1


def test_a_held_to_do_skips_the_second_reader(monkeypatch):
    """The reader's prompt judges events; a to-do the ordinary letter
    would show is not asked about."""
    def _boom(*a, **k):
        raise AssertionError('the reader must not see a held to-do')

    monkeypatch.setattr(cf, 'ai_filter', _boom)
    db = FakeDb(actions=[_ac('ac-1', 'Pay the field trip fee', '2026-10-25')])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []},
                           TODAY, letter_html=_held_comment(actions='ac-1'))
    assert [a['task'] for a in out['action_items']] == [
        'Pay the field trip fee']


def test_the_writer_already_wrote_a_held_to_do_no_twin():
    db = FakeDb(actions=[_ac('ac-1', 'Pay the field trip fee', '2026-10-25')])
    parsed = {'events': [], 'action_items': [
        {'task': 'Pay the field trip fee', 'deadline': '2026-10-25',
         'child': 'Lucie'}]}
    out = cf.carry_forward(db, 'u1', parsed, TODAY,
                           letter_html=_held_comment(actions='ac-1'))
    assert len(out['action_items']) == 1
    assert out['_carry_forward']['already_written'] == 1


# Pairs from Cursor's replays: the next letter already said it.
@pytest.mark.parametrize('stored, written, kind, written_kind', [
    ('Club of Riverdale session booking',
     'Club of Riverdale tennis session', 'event', 'event'),
    ('Return library book before the next F day',
     'Return library books to the 3rd floor library', 'action', 'action'),
    ('Add Support: JG to the calendar', 'Support: JG', 'action', 'event'),
])
def test_topic_covered_by_other_words(stored, written, kind, written_kind):
    assert cf.topic_covered(stored, 'Lucie', [(written, 'Lucie', written_kind)],
                            kind=kind)


@pytest.mark.parametrize('stored, child, kind, written, written_child, '
                         'written_kind', [
    # A different named kid is a different row.
    ("Fill out Jack's dismissal form", 'Jack', 'action',
     "Return Lucie's Pre-K dismissal form", 'Lucie', 'action'),
    # One shared word is not the same thing.
    ("Lucie's Pre-K dismissal form", 'Lucie', 'action',
     'Pre-K parent meeting', '', 'event'),
    # A to-do about an event is not the event (Cursor's third replay).
    ("Confirm Open School Night childcare with Missy's office", '',
     'action', 'Open School Night', '', 'event'),
    ("Pick up Jack's baseball glove", 'Jack', 'action',
     'Baseball practice', 'Jack', 'event'),
])
def test_topic_not_covered_by_a_lookalike(stored, child, kind, written,
                                          written_child, written_kind):
    assert not cf.topic_covered(stored, child,
                                [(written, written_child, written_kind)],
                                kind=kind)


def test_reworded_event_is_not_added_twice():
    db = _db_with_yesterday(
        [_ev('ev-1', 'Club of Riverdale session booking', '2026-10-09')], [])
    parsed = {'events': [{'title': 'Club of Riverdale tennis session',
                          'date': '2026-10-09', 'child': 'Jack'}],
              'action_items': []}
    out = cf.carry_forward(db, 'u1', parsed, TODAY)
    assert len(out['events']) == 1
    assert out['_carry_forward']['already_written'] == 1


def test_writer_already_wrote_it_no_twin():
    db = _db_with_yesterday(
        [_ev('ev-1', 'ECFS Homecoming', '2026-10-10')], [])
    parsed = {'events': [{'title': 'ECFS Homecoming', 'date': '2026-10-10',
                          'child': 'Jack'}], 'action_items': []}
    out = cf.carry_forward(db, 'u1', parsed, TODAY)
    assert len(out['events']) == 1
    assert out['_carry_forward']['already_written'] == 1


def test_household_partner_row_counts_as_ours():
    db = _db_with_yesterday(
        [_ev('ev-1', 'Shared row', '2026-10-09', user_id='u2',
             household_id='hh1')], [])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []},
                           TODAY, household_id='hh1')
    assert [e['title'] for e in out['events']] == ['Shared row']


def test_only_letters_before_today_count():
    ev = _ev('ev-1', 'From this morning', '2026-10-09')
    db = FakeDb([ev], [], history=[{'sent_at': '2026-10-06 11:00:00',
                                    'digest_content': _letter_html(['ev-1'])}])
    out = cf.carry_forward(db, 'u1', {'events': [], 'action_items': []}, TODAY)
    assert out['events'] == []


def test_fail_open_on_a_broken_store():
    class Broken(FakeDb):
        def get_pending_event(self, event_id):
            raise RuntimeError('db down')

    db = Broken([], [], history=[{'sent_at': '2026-10-05 11:00:00',
                                  'digest_content': _letter_html(['ev-1'])}])
    parsed = {'events': [{'title': 'Writer row', 'date': '2026-10-09'}],
              'action_items': []}
    out = cf.carry_forward(db, 'u1', parsed, TODAY)
    assert [e['title'] for e in out['events']] == ['Writer row']


def test_no_letter_yet_changes_nothing():
    parsed = {'events': [{'title': 'Writer row'}], 'action_items': []}
    out = cf.carry_forward(FakeDb(), 'u1', parsed, TODAY)
    assert out['events'] == [{'title': 'Writer row'}]


# ---- the free proof ------------------------------------------------------

def test_replay_names_the_rows_that_vanished_while_open(monkeypatch):
    rows = [
        _ev('ev-1', 'Still shown', '2026-10-09'),
        _ev('ev-2', 'Vanished while open', '2026-10-12'),
        _ev('ev-3', 'Parent hid it', '2026-10-12', dismissed_at='x'),
        _ev('ev-4', 'Happened yesterday', '2026-10-05'),
        _ev('ev-5', 'Soccer practice at Pier 40', '2026-10-09'),
        _ev('ev-6', 'Soccer practice at Pier 40 today', '2026-10-09'),
    ]
    actions = [
        _ac('ac-1', "Return Jack's take-home folder each morning", None),
        _ac('ac-2', 'Bring dance shoes to ballet', '2026-10-05'),
    ]
    db = FakeDb(rows, actions, history=[
        {'sent_at': '2026-10-05 11:00:00',
         'digest_content': _letter_html(['ev-1', 'ev-2', 'ev-3', 'ev-4',
                                         'ev-5'], ['ac-1', 'ac-2'])},
        {'sent_at': '2026-10-06 11:00:00',
         'digest_content': _letter_html(['ev-1', 'ev-6'])},
    ])

    class _Now:
        @staticmethod
        def utcnow():
            from datetime import datetime
            return datetime(2026, 10, 6, 12, 0)

    monkeypatch.setattr(cf, 'datetime', type('D', (), {
        'utcnow': staticmethod(_Now.utcnow),
        'strptime': staticmethod(__import__('datetime').datetime.strptime)}))
    report = cf.replay_report(db, 'u1', days=7)
    t = report['totals']
    assert (t['shown'], t['still_shown'], t['reworded'], t['closed'],
            t['left_out'], t['vanished_open']) == (7, 1, 1, 3, 1, 1)
    assert [r['title'] for r in report['nights'][0]['vanished_open']] == [
        'Vanished while open']
    left_out = {r['title']: r['reason']
                for r in report['nights'][0]['left_out']}
    assert left_out == {
        'Happened yesterday': 'date_passed',
        'Bring dance shoes to ballet': 'date_passed',
        "Return Jack's take-home folder each morning": 'todo_not_carried'}
    assert report['kept_today_pct'] == pytest.approx(66.7)


def test_carried_rows_survive_the_finalizer_and_fold_with_a_reworded_twin():
    """The finalizer's floors and one-fact-one-row fold still run on
    carried rows: a real kid row stays, a reworded writer twin on the
    same day folds into one row, never two."""
    from oneshot_digest import finalize_one_brain_letter
    children = [{'name': 'Jack', 'school': 'ECFS', 'grade': '2'}]
    db = _db_with_yesterday(
        [_ev('ev-1', 'Jack: chess lesson', '2026-10-08 15:30'),
         _ev('ev-2', 'ECFS picture retake day', '2026-10-14')], [])
    parsed = {'events': [{'title': 'Picture retake day at ECFS',
                          'date': '2026-10-14', 'child': 'Jack'}],
              'action_items': [], 'schedule_changes': [],
              'items_to_bring': [], 'coming_up': []}
    out = cf.carry_forward(db, 'u1', parsed, TODAY, children=children)
    out = finalize_one_brain_letter(out, children, today_iso=TODAY)
    visible = [e['title'] for e in out['events']
               if not e.get('_check_hidden')]
    assert 'Jack: chess lesson' in visible
    assert sum('retake' in t.lower() for t in visible) == 1


def test_admin_replay_route_is_keyed_and_read_only(monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'k')
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '0')
    db = FakeDb([_ev('ev-1', 'Kept', '2099-01-01')], [], history=[
        {'sent_at': '2099-01-01 11:00:00', 'digest_content': _letter_html(['ev-1'])},
    ])
    db.get_user_by_email = lambda email: (
        {'id': 'u1', 'email': email} if email == FOUNDER else None)
    monkeypatch.setattr(web_server, 'Database', lambda: db)
    client = web_server.app.test_client()
    assert client.get('/admin/carry-forward/replay?key=bad&user=x').status_code == 404
    assert client.get('/admin/carry-forward/replay?key=k&user=nobody@x.com').status_code == 404
    resp = client.get(f'/admin/carry-forward/replay?key=k&user={FOUNDER}&days=3')
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['user'] == FOUNDER and body['days'] == 3
    assert body['carry_forward_on_for_user'] is False


# ---- the second reader (founder 2026-10-02) ------------------------------
#
# The friends' replay: Rachel's kindergarten open school night came back
# (real), and so did a dance shop closing for the day and a studio phone
# notice (noise) and the same school night under a class code (repeat).
# Rows below are invented stand-ins for those shapes.


class _Reply:
    def __init__(self, text):
        from types import SimpleNamespace
        self.content = [SimpleNamespace(type='text', text=text)]
        self.usage = None


class FakeReader:
    def __init__(self, answer):
        self.answer = answer
        self.prompts = []
        self.messages = self

    def create(self, **kwargs):
        prompt = ''.join(
            m.get('content') if isinstance(m.get('content'), str)
            else ''.join(b.get('text', '') for b in m.get('content') or [])
            for m in kwargs.get('messages') or [])
        self.prompts.append(str(kwargs.get('system') or '') + prompt)
        if isinstance(self.answer, Exception):
            raise self.answer
        return _Reply(self.answer)


def _friends_db():
    return _db_with_yesterday([
        _ev('ev-1', 'Kindergarten Open School Night', '2026-10-06 18:00',
            child_name='Mila'),
        _ev('ev-2', 'Dance shop closed for the day', '2026-10-08',
            child_name='', source_subject='Store hours update'),
        _ev('ev-3', 'K-104 Open School Night', '2026-10-06 18:00',
            child_name='Mila'),
    ], [])


def test_second_reader_drops_noise_and_keeps_the_school_night():
    reader = FakeReader('{"drop": [{"idx": 1, "why": "shop hours"}]}')
    out = cf.carry_forward(_friends_db(), 'u1',
                           {'events': [], 'action_items': []}, TODAY,
                           children=[{'name': 'Mila'}], client=reader,
                           model='gpt-test')
    assert [e['title'] for e in out['events']] == [
        'Kindergarten Open School Night']
    # The class-code twin never reaches the reader: the second wording of
    # a row already coming back counts as already written.
    assert out['_carry_forward']['already_written'] == 1
    assert out['_carry_forward']['carried'] == 1
    assert out['_carry_forward']['ai_dropped'] == 1
    (prompt,) = reader.prompts
    assert 'K-104' not in prompt.split('CANDIDATES:')[1]
    assert 'Mila' in prompt and 'Store hours update' in prompt
    assert '#0 | Kindergarten Open School Night' in prompt


@pytest.mark.parametrize('answer', [
    RuntimeError('vendor down'),
    'not json at all',
    '{"keep": [0]}',
    '{"drop": [{"idx": 7, "why": "out of range"}, {"idx": "x"}, "junk"]}',
])
def test_second_reader_failure_or_nonsense_keeps_every_row(answer):
    out = cf.carry_forward(_friends_db(), 'u1',
                           {'events': [], 'action_items': []}, TODAY,
                           client=FakeReader(answer), model='gpt-test')
    assert out['_carry_forward']['carried'] == 2
    assert 'ai_dropped' not in out['_carry_forward']


def test_no_reader_built_keeps_every_row():
    out = cf.carry_forward(_friends_db(), 'u1',
                           {'events': [], 'action_items': []}, TODAY)
    assert out['_carry_forward']['carried'] == 2


def test_nothing_to_bring_back_makes_no_model_call():
    reader = FakeReader('{"drop": [{"idx": 0, "why": "x"}]}')
    db = _db_with_yesterday(
        [_ev('ev-1', 'Rising Ballers: first class', '2026-10-09 16:30')], [])
    parsed = {'events': [{'title': 'Rising Ballers: first class',
                          'date': '2026-10-09', 'child': 'Jack'}],
              'action_items': []}
    out = cf.carry_forward(db, 'u1', parsed, TODAY, client=reader,
                           model='gpt-test')
    assert reader.prompts == []
    assert out['_carry_forward']['carried'] == 0


def test_reader_sees_what_the_letter_already_has():
    reader = FakeReader('{"drop": []}')
    parsed = {'events': [{'title': 'Picture retake day', 'date': '2026-10-14',
                          'child': 'Jack'}], 'action_items': []}
    cf.carry_forward(_friends_db(), 'u1', parsed, TODAY, client=reader,
                     model='gpt-test')
    (prompt,) = reader.prompts
    letter_part = prompt.split('ALREADY IN THE LETTER:')[1].split(
        'CANDIDATES:')[0]
    assert 'Picture retake day' in letter_part
    assert 'Open School Night' not in letter_part


def test_replay_with_ai_marks_keep_and_drop(monkeypatch):
    db = FakeDb([
        _ev('ev-1', 'Kindergarten Open School Night', '2026-10-09 18:00'),
        _ev('ev-2', 'Dance shop closed for the day', '2026-10-09'),
    ], [], history=[
        {'sent_at': '2026-10-05 11:00:00',
         'digest_content': _letter_html(['ev-1', 'ev-2'])},
        {'sent_at': '2026-10-06 11:00:00', 'digest_content': _letter_html()},
    ])
    monkeypatch.setattr(cf, 'datetime', type('D', (), {
        'utcnow': staticmethod(
            lambda: __import__('datetime').datetime(2026, 10, 6, 12, 0)),
        'strptime': staticmethod(__import__('datetime').datetime.strptime)}))
    reader = FakeReader('{"drop": [{"idx": 1, "why": "shop hours"}]}')
    report = cf.replay_report(db, 'u1', days=7, ai=True, client=reader,
                              model='gpt-test')
    rows = {r['title']: r for r in report['nights'][0]['vanished_open']}
    assert rows['Kindergarten Open School Night']['ai'] == 'keep'
    assert rows['Dance shop closed for the day']['ai'] == 'drop'
    assert rows['Dance shop closed for the day']['ai_why'] == 'shop hours'
    assert (report['totals']['ai_kept'], report['totals']['ai_dropped']) == (
        1, 1)
    assert '_rows' not in report['nights'][0]
    plain = cf.replay_report(db, 'u1', days=7)
    assert 'ai_kept' not in plain['totals']
    assert all('ai' not in r for r in plain['nights'][0]['vanished_open'])


def test_admin_replay_route_ai_flag(monkeypatch):
    import web_server
    monkeypatch.setenv('ADMIN_KEY', 'k')
    db = FakeDb([], [], history=[])
    db.get_user_by_email = lambda email: {'id': 'u1', 'email': email}
    db.get_user_children = lambda uid: [{'name': 'Jack'}]
    monkeypatch.setattr(web_server, 'Database', lambda: db)
    seen = {}

    def _report(db_, uid, **kw):
        seen.update(kw)
        return {}

    monkeypatch.setattr(cf, 'replay_report', _report)
    client = web_server.app.test_client()
    body = client.get(
        f'/admin/carry-forward/replay?key=k&user={FOUNDER}&ai=1').get_json()
    assert body['ai'] is True
    assert seen['ai'] is True and seen['children'] == [{'name': 'Jack'}]
    body = client.get(
        f'/admin/carry-forward/replay?key=k&user={FOUNDER}').get_json()
    assert body['ai'] is False and seen['children'] == []
