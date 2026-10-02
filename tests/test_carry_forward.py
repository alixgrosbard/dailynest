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

def test_unset_is_on_for_the_founder_only(monkeypatch):
    # 2026-10-02: Render is at its 300-variable cap, so unset means ON
    # for the founder list and nobody else; 0 turns it off.
    monkeypatch.delenv('CARRY_FORWARD_ENABLED', raising=False)
    monkeypatch.delenv('CARRY_FORWARD_ACCOUNTS', raising=False)
    monkeypatch.delenv('CARRY_FORWARD_FLEET', raising=False)
    assert cf.enabled_for(FOUNDER)
    assert not cf.enabled_for('parent@example.com')
    monkeypatch.setenv('CARRY_FORWARD_FLEET', '1')
    assert not cf.enabled_for('parent@example.com')
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '0')
    assert not cf.enabled_for(FOUNDER)


def test_founder_only_and_env_list_only_narrows(monkeypatch):
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '1')
    monkeypatch.delenv('CARRY_FORWARD_ACCOUNTS', raising=False)
    assert cf.enabled_for(FOUNDER)
    assert cf.enabled_for('  AlixGrosbard@gmail.com ')
    assert not cf.enabled_for('someone@else.com')
    monkeypatch.setenv('CARRY_FORWARD_ACCOUNTS', 'someone@else.com')
    assert not cf.enabled_for('someone@else.com')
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


def test_fleet_switch_opens_every_family(monkeypatch):
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '1')
    monkeypatch.delenv('CARRY_FORWARD_ACCOUNTS', raising=False)
    monkeypatch.delenv('CARRY_FORWARD_FLEET', raising=False)
    assert not cf.enabled_for('parent@example.com')
    monkeypatch.setenv('CARRY_FORWARD_FLEET', '1')
    assert cf.enabled_for('parent@example.com')
    assert cf.enabled_for(FOUNDER)
    monkeypatch.setenv('CARRY_FORWARD_ENABLED', '0')
    assert not cf.enabled_for('parent@example.com')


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
