"""The simple letter (founder 2026-10-23): one model call writes the
letter from the emails; code verifies every date and time against an
exact quote from the cited email. Every test is mocked: no network, no
real model call."""
import json
import os
import sys
import time
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import simple_letter as sl

TODAY = '2026-10-23'


def _ms(iso):
    """Gmail's receipt clock (epoch ms) for an ISO instant in UTC."""
    from datetime import datetime, timezone
    return str(int(datetime.fromisoformat(iso).replace(
        tzinfo=timezone.utc).timestamp() * 1000))


def _email(gid, subject, body, sent='2026-10-20T15:00:00', thread='',
           sender='Ms Rivera <teacher@school.org>'):
    return {'gmail_id': gid, 'thread_id': thread, 'subject': subject,
            'sender': sender, 'body': body, 'received_at': _ms(sent),
            'date': ''}


class _Resp:
    def __init__(self, text):
        self.content = [SimpleNamespace(type='text', text=text)]
        self.usage = None
        self.model = 'fake'
        self.stop_reason = 'end_turn'


class _Client:
    """Hands back one canned reply and remembers the prompt."""

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        if isinstance(self.reply, Exception):
            raise self.reply
        return _Resp(self.reply if isinstance(self.reply, str)
                     else json.dumps(self.reply))


class _DB:
    def __init__(self, history=None, tz='America/New_York'):
        self.history = history or []
        self.tz = tz

    def get_user(self, uid):
        return {'id': uid, 'timezone': self.tz}

    def get_user_digest_history(self, uid, limit=5):
        return self.history


def _build(items, emails, history=None, fetch=None, children=None,
           previous_run=None, actions=()):
    client = _Client({'items': items})
    parsed = sl.build_simple_letter(
        _DB(history), 'u1', 'mom@example.com', emails,
        children or [{'name': 'Lucie', 'grade': '2', 'school': 'ECFS'}],
        TODAY, model='grok-4.6', fetch_original=fetch or (lambda u, g: None),
        client=client, previous_run=previous_run, parent_actions_list=actions)
    return parsed, client


def _item(**kw):
    base = {'kind': 'event', 'title': 'Fall Concert', 'kid': 'Lucie',
            'date': '2026-10-29', 'end_date': '', 'time': '7:00 PM',
            'place': 'Auditorium', 'note': 'Wear black', 'email': 1,
            'date_quote': 'The fall concert is Thursday, Oct 29 at 7:00 PM'}
    base.update(kw)
    return base


CONCERT = _email('g1', 'Fall concert',
                 'Hi families. The fall concert is Thursday, Oct 29 at '
                 '7:00 PM in the Auditorium. Wear black.')


# ---------------------------------------------------------------- verifying

def test_date_and_time_in_the_quote_pass():
    parsed, _ = _build([_item()], [CONCERT])
    ev = parsed['events'][0]
    assert ev['date'] == '2026-10-29' and ev['time'] == '7:00 PM'
    assert ev['location'] == 'Auditorium' and ev['gmail_id'] == 'g1'
    assert parsed['_simple_stats']['date_in_quote'] == 1
    assert parsed['_simple_stats']['blanked_dates'] == 0


def test_date_not_in_the_quote_is_blanked_but_the_row_stays():
    parsed, _ = _build([_item(date='2026-10-30')], [CONCERT])
    ev = parsed['events'][0]
    assert ev['title'] == 'Fall Concert' and ev['description'] == 'Wear black'
    assert ev['date'] == '' and ev['end_date'] == '' and ev['time'] == ''
    stats = parsed['_simple_stats']
    assert stats['blanked_dates'] == 1 and stats['date_in_quote'] == 0


def test_time_not_in_the_quote_is_blanked_date_kept():
    parsed, _ = _build([_item(time='6:00 PM')], [CONCERT])
    ev = parsed['events'][0]
    assert ev['date'] == '2026-10-29' and ev['time'] == ''
    assert parsed['_simple_stats']['blanked_times'] == 1


def test_time_spellings_all_verify():
    for written in ('7pm', '7 p.m.', '7:00pm', '19:00', '7 PM'):
        email = _email('g1', 'Concert',
                       f'The concert is Thursday, Oct 29 at {written} sharp.')
        quote = f'The concert is Thursday, Oct 29 at {written} sharp.'
        parsed, _ = _build([_item(date_quote=quote)], [email])
        assert parsed['events'][0]['time'] == '7:00 PM', written


def test_shared_meridiem_range_gives_the_start_time():
    email = _email('g1', 'Concert', 'Concert Thursday, Oct 29, 6 to 9 PM.')
    parsed, _ = _build([_item(time='6:00 PM', date_quote=(
        'Concert Thursday, Oct 29, 6 to 9 PM'))], [email])
    assert parsed['events'][0]['time'] == '6:00 PM'


def test_converted_time_zone_is_accepted_and_a_guess_is_not():
    email = _email('g1', 'Webinar',
                   'Parent webinar Thursday, Oct 29 at 4:00 PM PST.')
    quote = 'Parent webinar Thursday, Oct 29 at 4:00 PM PST'
    ok, _ = _build([_item(time='7:00 PM', date_quote=quote)], [email])
    assert ok['events'][0]['time'] == '7:00 PM'
    bad, _ = _build([_item(time='6:00 PM', date_quote=quote)], [email])
    assert bad['events'][0]['time'] == ''


def test_relative_word_resolves_from_the_emails_sent_day():
    # Sent Thu Oct 22: "tomorrow" is Oct 23, not the next day, Oct 24.
    email = _email('g1', 'Picnic', 'Class picnic is tomorrow at 6pm.',
                   sent='2026-10-22T15:00:00')
    parsed, _ = _build([_item(
        title='Class picnic', date='2026-10-23', time='6:00 PM',
        date_quote='Class picnic is tomorrow at 6pm')], [email])
    assert parsed['events'][0]['date'] == '2026-10-23'
    wrong, _ = _build([_item(
        title='Class picnic', date='2026-10-24', time='6:00 PM',
        date_quote='Class picnic is tomorrow at 6pm')], [email])
    assert wrong['events'][0]['date'] == ''


def test_range_keeps_both_ends_when_the_quote_states_them():
    email = _email('g1', 'Trip', 'Camping trip Oct 29-30 for grade 2.')
    parsed, _ = _build([_item(
        title='Camping trip', date='2026-10-29', end_date='2026-10-30',
        time='', date_quote='Camping trip Oct 29-30')], [email])
    ev = parsed['events'][0]
    assert ev['date'] == '2026-10-29' and ev['end_date'] == '2026-10-30'


def test_quote_not_in_the_cited_email_blanks_date_time_place():
    parsed, _ = _build([_item(date_quote='Concert is Oct 29 at 7:00 PM sharp '
                                         'in the gym')], [CONCERT])
    ev = parsed['events'][0]
    assert ev['date'] == '' and ev['time'] == '' and ev['location'] == ''
    assert ev['title'] == 'Fall Concert'
    assert parsed['_simple_stats']['quote_failed'] == 1


def test_quote_must_come_from_the_cited_email_not_another():
    other = _email('g2', 'Newsletter', 'Nothing on Oct 29 here.',
                   sent='2026-10-21T15:00:00')
    # The newer thread is numbered last, so the concert is EMAIL 1.
    right, _ = _build([_item(email=1)], [CONCERT, other])
    assert right['events'][0]['date'] == '2026-10-29'
    wrong, _ = _build([_item(email=2)], [CONCERT, other])
    assert wrong['events'][0]['date'] == ''
    assert wrong['events'][0]['gmail_id'] == 'g2'


def test_unknown_email_number_blanks_everything_claimed():
    parsed, _ = _build([_item(email=99)], [CONCERT])
    ev = parsed['events'][0]
    assert ev['date'] == '' and ev['gmail_id'] == ''


def test_reply_header_time_is_never_an_event_time():
    email = _email('g1', 'Re: Concert',
                   'See you there.\nOn Tue, Oct 20 at 7:54 PM Mom wrote:')
    parsed, _ = _build([_item(
        date_quote='On Tue, Oct 20 at 7:54 PM Mom wrote', date='2026-10-20',
        time='7:54 PM')], [email])
    # Trimming strips the quoted tail, so the quote is not even there.
    assert parsed['events'][0]['date'] == ''


# ------------------------------------------------------------------ mapping

def test_mapping_to_the_renderers_fields():
    items = [
        _item(),
        _item(kind='todo', title='Sign permission slip', date='2026-10-29',
              time='', place='', note='Return to Ms Rivera',
              date_quote='Thursday, Oct 29'),
        _item(kind='change', title='No school Friday', kid='', date='',
              time='', place='', note='Teacher day', date_quote=''),
    ]
    parsed, _ = _build(items, [CONCERT])
    assert parsed['_simple_letter'] and parsed['_one_brain_two_layer']
    assert parsed['_email_count'] == 1
    ev = parsed['events'][0]
    for key in ('title', 'date', 'end_date', 'time', 'child', 'location',
                'description', 'source_subject', 'gmail_id', 'source_quote'):
        assert key in ev
    assert ev['child'] == 'Lucie' and ev['source_subject'] == 'Fall concert'
    act = parsed['action_items'][0]
    assert act['task'] == 'Sign permission slip'
    assert act['deadline'] == '2026-10-29' and act['urgency'] == 'medium'
    assert act['parent_actionable'] == 1 and act['gmail_id'] == 'g1'
    # A change stays an event with its title; the renderer leads with it.
    assert [e['title'] for e in parsed['events']] == [
        'Fall Concert', 'No school Friday']


def test_past_events_are_dropped_but_a_late_todo_stays():
    """No hardcoded overdue cutoff (Astra, PR 700): a to-do leaves only
    when an email says it is over, however late it is."""
    email = _email('g1', 'Old', 'Pizza night was Monday, Oct 19 at 6:00 PM. '
                   'Form was due Wednesday, Oct 21. Fee was due Friday, '
                   'Oct 16.', sent='2026-10-14T15:00:00')
    items = [
        _item(title='Pizza night', date='2026-10-19', time='6:00 PM',
              date_quote='Pizza night was Monday, Oct 19 at 6:00 PM'),
        _item(kind='todo', title='Return form', date='2026-10-21', time='',
              date_quote='Form was due Wednesday, Oct 21'),
        _item(kind='todo', title='Pay fee', date='2026-10-16', time='',
              date_quote='Fee was due Friday, Oct 16'),
    ]
    parsed, _ = _build(items, [email])
    assert parsed['events'] == []
    assert [a['task'] for a in parsed['action_items']] == [
        'Return form', 'Pay fee']
    assert parsed['_simple_stats']['dropped_past'] == 1


def test_an_expired_opportunity_with_a_found_quote_leaves_and_without_stays():
    email = _email('g1', 'Fundraiser', 'The raffle closed. Raffle tickets '
                   'were due Friday, Oct 16. This offer has expired.',
                   sent='2026-10-14T15:00:00')
    over = _item(kind='todo', title='Buy raffle tickets', date='2026-10-16',
                 time='', status='expired',
                 status_quote='This offer has expired',
                 date_quote='Raffle tickets were due Friday, Oct 16')
    parsed, _ = _build([over], [email])
    assert parsed['action_items'] == []
    assert parsed['_simple_stats']['dropped_status'] == 1
    # The AI says it is over but none of its quotes is in the email: the
    # to-do stays.
    fake = dict(over, title='Return form', status_quote='It is all over',
                date_quote='Form closed for good on Oct 16')
    parsed, _ = _build([fake], [email])
    assert [a['task'] for a in parsed['action_items']] == ['Return form']
    # A to-do the AI marks current stays however late.
    late = dict(over, status='current', status_quote='')
    parsed, _ = _build([late], [email])
    assert [a['task'] for a in parsed['action_items']] == [
        'Buy raffle tickets']


def test_unconverted_foreign_zone_time_is_blanked():
    """Jen Himmel, Oct 20: a 1:00 PM PST party printed as 1:00 PM in
    New York. Only the converted clock (4:00 PM) is proof."""
    email = _email('g1', 'Party', "Bode's party is Sunday, Oct 25 at "
                   '1:00 PM PST.')
    quote = "Bode's party is Sunday, Oct 25 at 1:00 PM PST"
    bad, _ = _build([_item(date='2026-10-25', time='1:00 PM',
                           date_quote=quote, place='')], [email])
    assert bad['events'][0]['date'] == '2026-10-25'
    assert bad['events'][0]['time'] == ''
    ok, _ = _build([_item(date='2026-10-25', time='4:00 PM',
                          date_quote=quote, place='')], [email])
    assert ok['events'][0]['time'] == '4:00 PM'


def test_place_not_written_in_the_email_is_blanked():
    parsed, _ = _build([_item(place='Camp Mikell')], [CONCERT])
    ev = parsed['events'][0]
    assert ev['date'] == '2026-10-29' and ev['location'] == ''


def test_a_multi_day_event_still_running_is_kept():
    email = _email('g1', 'Trip', 'Camping trip Oct 22-24.')
    parsed, _ = _build([_item(
        title='Camping trip', date='2026-10-22', end_date='2026-10-24',
        time='', date_quote='Camping trip Oct 22-24')], [email])
    assert len(parsed['events']) == 1


# ----------------------------------------------------------------- threads

def test_threads_grouped_newest_thread_last_messages_oldest_first():
    a1 = _email('a1', 'Concert', 'first', sent='2026-10-10T12:00:00',
                thread='T-A')
    b1 = _email('b1', 'Picnic', 'only picnic', sent='2026-10-15T12:00:00',
                thread='T-B')
    a2 = _email('a2', 'Re: Concert', 'moved', sent='2026-10-18T12:00:00',
                thread='T-A')
    threads, numbered, info = sl.prepare_emails(
        [a2, b1, a1], 'mom@example.com', sl._zone(None))
    # Thread B's newest is Oct 15, thread A's is Oct 18: A is last.
    assert [[m['id'] for m in t['messages']] for t in threads] == [
        ['b1'], ['a1', 'a2']]
    assert [numbered[n]['id'] for n in (1, 2, 3)] == ['b1', 'a1', 'a2']
    assert info['threads'] == 2 and info['emails'] == 3


def test_subject_groups_a_thread_when_there_is_no_thread_id():
    x = _email('x1', 'Soccer practice', 'one', sent='2026-10-10T12:00:00')
    y = _email('x2', 'Re: Soccer Practice', 'two', sent='2026-10-12T12:00:00')
    threads, _, _ = sl.prepare_emails([y, x], 'mom@example.com',
                                      sl._zone(None))
    assert len(threads) == 1
    assert [m['id'] for m in threads[0]['messages']] == ['x1', 'x2']


def test_prompt_budget_drops_the_oldest_threads_first():
    emails = [_email(f'm{i}', f'Topic {i}', 'Please read this long note about the school year. ' * 40,
                     sent=f'2026-10-{10 + i:02d}T12:00:00') for i in range(5)]
    threads, numbered, info = sl.prepare_emails(
        emails, 'mom@example.com', sl._zone(None), budget=6000)
    ids = [m['id'] for t in threads for m in t['messages']]
    assert info['threads_dropped'] >= 1
    assert 'm0' not in ids and 'm4' in ids
    assert sorted(numbered) == list(range(1, len(ids) + 1))


def test_prompt_names_sent_time_in_family_zone_and_hides_nothing_else():
    threads, _, _ = sl.prepare_emails(
        [_email('g1', 'Hello', 'body text', sent='2026-10-20T23:30:00')],
        'mom@example.com', sl._zone('America/New_York'))
    prompt = sl.build_prompt(TODAY, sl._zone('America/New_York'),
                             [{'name': 'Lucie', 'grade': '2',
                               'school': 'ECFS'}], threads, ['Old title'])
    assert 'Friday, October 23, 2026' in prompt
    assert 'Sent: Tue Oct 20, 2026 7:30 PM' in prompt
    assert 'LAST LETTER, for continuity only' in prompt
    assert '- Lucie, grade 2, ECFS' in prompt and '- Old title' in prompt


# ------------------------------------------------------------------- memory

LAST_LETTER = (
    '<a href="https://dailynest.io/email/item/event/12?u=u1&amp;s=memA1111'
    '&amp;t=abc">See email</a>'
    '<a href="https://dailynest.io/email/memB2222?t=zzz">See email</a>'
    '<a href="https://dailynest.io/email/item/action/9?u=u1&amp;s=g1x1x1x1'
    '&amp;t=q">See email</a>'
    '<a href="https://dailynest.io/email/item/event/3?u=u1&amp;s=sms-123456'
    '&amp;t=q">See email</a>')


def test_ids_come_from_both_link_shapes_in_order_without_repeats():
    html = LAST_LETTER + LAST_LETTER
    assert sl.letter_email_ids(html) == ['memA1111', 'memB2222', 'g1x1x1x1']


def test_missing_ids_are_fetched_and_present_ones_are_not():
    fetched = []

    def fetch(uid, gid):
        fetched.append(gid)
        if gid == 'memB2222':
            raise RuntimeError('gmail down')
        return {'gmail_id': gid, 'subject': 'Old mail', 'sender': 'x@y.org',
                'body': 'Bake sale Friday, Oct 30 at 3 PM',
                'received_at': _ms('2026-10-18T12:00:00')}

    history = [{'sent_at': '2026-10-22T11:00:00', 'digest_content':
                LAST_LETTER}]
    got, stats = sl.memory_emails(
        _DB(history), 'u1', TODAY, {'g1x1x1x1'}, fetch_original=fetch)
    assert fetched == ['memA1111', 'memB2222']
    assert [e['gmail_id'] for e in got] == ['memA1111']
    assert stats == {'memory_ids': 2, 'memory_fetched': 1,
                     'memory_failed': 1, 'memory_incomplete': 0,
                     'memory_source': 'bootstrap_delivered'}


def test_memory_fetch_is_capped_at_thirty():
    links = ''.join(
        f'<a href="/email/mem{i:04d}xx?t=1">x</a>' for i in range(45))
    fetched = []

    def fetch(uid, gid):
        fetched.append(gid)
        return {'gmail_id': gid, 'subject': 's', 'body': 'b'}

    got, stats = sl.memory_emails(
        _DB([{'sent_at': '2026-10-22T11:00:00', 'digest_content': links}]),
        'u1', TODAY, set(), fetch_original=fetch)
    assert len(fetched) == 30 and stats['memory_ids'] == 45


def test_memory_fetch_stops_after_its_time_budget():
    ticks = iter(range(0, 1000, 20))
    got, stats = sl.memory_emails(
        _DB([{'sent_at': '2026-10-22T11:00:00', 'digest_content':
              LAST_LETTER}]),
        'u1', TODAY, set(),
        fetch_original=lambda u, g: {'gmail_id': g, 'body': 'b'},
        seconds=45, clock=lambda: next(ticks))
    assert stats['memory_fetched'] <= 3


def test_memory_mail_reaches_the_prompt_and_can_back_a_date():
    history = [{'sent_at': '2026-10-22T11:00:00', 'digest_content':
                '<a href="/email/memA1111?t=1">See email</a>'}]
    fetch = lambda u, g: {  # noqa: E731
        'gmail_id': g, 'subject': 'Bake sale', 'sender': 'pta@school.org',
        'body': 'Bake sale Friday, Oct 30 at 3:00 PM in the lobby.',
        'received_at': _ms('2026-10-18T12:00:00')}
    parsed, client = _build(
        [_item(title='Bake sale', date='2026-10-30', time='3:00 PM',
               date_quote='Bake sale Friday, Oct 30 at 3:00 PM')],
        [], history=history, fetch=fetch)
    assert parsed['events'][0]['date'] == '2026-10-30'
    assert parsed['events'][0]['gmail_id'] == 'memA1111'
    assert parsed['_simple_stats']['memory_fetched'] == 1
    assert 'Bake sale' in client.prompts[0]


def test_our_own_letters_are_not_evidence():
    ours = _email('own1', 'Your daily briefing', 'Concert Oct 29 at 7:00 PM',
                  sender='DailyNest <briefing@dailynest.io>')
    threads, numbered, _ = sl.prepare_emails(
        [ours, CONCERT], 'mom@example.com', sl._zone(None))
    assert [m['id'] for m in numbered.values()] == ['g1']


# ----------------------------------------------------------------- failures

def test_model_failure_returns_an_error_without_raising():
    client = _Client(RuntimeError('provider down'))
    parsed = sl.build_simple_letter(
        _DB(), 'u1', 'mom@example.com', [CONCERT], [], TODAY,
        model='grok-4.6', fetch_original=lambda u, g: None, client=client)
    assert 'error' in parsed and 'provider down' in parsed['error']


def test_unreadable_reply_returns_an_error_without_raising():
    client = _Client('I could not do that.')
    parsed = sl.build_simple_letter(
        _DB(), 'u1', 'mom@example.com', [CONCERT], [], TODAY,
        model='grok-4.6', fetch_original=lambda u, g: None, client=client)
    assert 'error' in parsed


# ---------------------------------------------------------------- bake-off

def test_bakeoff_routes_simple_to_the_new_engine_and_judges_it(monkeypatch):
    seen = {}

    def fake_shadow(db, uid, email, emails, children, today_iso):
        seen['emails'] = emails
        return {'_shadow_html': '<html>letter</html>', 'events': [],
                'action_items': [], '_email_count': 1,
                '_simple_stats': {'items': 2},
                '_writer_draft': {'events': [{'title': 'Fall Concert',
                                              'date': '2026-10-30'}],
                                  'action_items': []}}

    monkeypatch.setattr(oneshot_digest, '_simple_letter_shadow', fake_shadow)
    monkeypatch.setattr(oneshot_digest, 'send_shadow_digest',
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError('simple must not use the writer')))
    rows = [{'title': 'Fall Concert', 'child': '', 'time': '', 'kind': 'event',
             'dated': True, 'day': 'Thu', '_raw': {}}]
    monkeypatch.setattr(oneshot_digest, 'bakeoff_rows', lambda html: rows)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_final_rows',
                        lambda *a, **k: [{'title': 'Fall Concert'}])
    judged = {}

    def fake_judge(user_email, emails, children, letters, **k):
        judged['letters'] = letters
        return {}

    monkeypatch.setattr(oneshot_digest, 'bakeoff_judge', fake_judge)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_verdict_log', lambda v: {})
    monkeypatch.setattr(oneshot_digest, 'save_bakeoff_verdict',
                        lambda *a: None)
    # A second writer so the judge has two letters to compare.
    monkeypatch.setattr(
        oneshot_digest, 'send_shadow_digest',
        lambda *a, **k: {'_shadow_html': '<html>other</html>', 'events': [],
                         'action_items': [], '_email_count': 1})

    class _BDB:
        def get_user_children(self, uid):
            return [{'name': 'Lucie'}]

        def get_user_digest_history(self, uid, limit=1):
            return []

        def get_user(self, uid):
            return {'timezone': 'America/New_York'}

    results = oneshot_digest.run_writer_bakeoff(
        _BDB(), 'u1', 'a@b.com', models=['simple', 'grok-4.6'],
        emails=[{'gmail_id': 'm1'}])
    assert seen['emails'] == [{'gmail_id': 'm1'}]
    assert results[0]['writer'] == 'simple' and results[0]['simple'] == {
        'items': 2}
    assert 'simple:final' in judged['letters']
    # The model's own answer goes to the judge beside the checked letter.
    assert [r['date'] for r in judged['letters']['simple:draft']] == [
        '2026-10-30']


def test_simple_shadow_renders_saves_and_never_raises(monkeypatch):
    import simple_letter
    saved = []
    monkeypatch.setattr(simple_letter, 'build_simple_letter',
                        lambda *a, **k: {'events': [], '_simple_stats': {}})
    monkeypatch.setattr(simple_letter, 'render_simple_letter',
                        lambda *a, **k: ('<html/>', 'text', 'Your briefing'))
    monkeypatch.setattr(oneshot_digest, 'save_shadow_artifact',
                        lambda email, subject, html: saved.append(subject))
    out = oneshot_digest._simple_letter_shadow(
        None, 'u1', 'a@b.com', [], [], TODAY)
    assert out['_shadow_html'] == '<html/>'
    assert saved == ['[simple letter] Your briefing']
    monkeypatch.setattr(simple_letter, 'build_simple_letter',
                        lambda *a, **k: (_ for _ in ()).throw(KeyError('x')))
    assert 'error' in oneshot_digest._simple_letter_shadow(
        None, 'u1', 'a@b.com', [], [], TODAY)


def test_route_accepts_simple_without_resolving_it_as_a_model(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                   '&user=alixgrosbard@gmail.com&models=simple')
    assert r.status_code == 200
    assert r.get_json()['models'] == ['simple']


# ============================================================================
# Astra's review of PR 700: one factual-claim contract, render-only, instants,
# literal provenance, remembered mail, the stages kept
# ============================================================================
import datetime as _dt
from unittest.mock import MagicMock

import attachment_text

NOW = _dt.datetime(2026, 10, 23, 7, 0)
SCHOOL = 'Ethical Culture Fieldston School'


class _RenderDB:
    """Enough of the database for the 2.0 renderer, with an optional
    stored school calendar."""

    def __init__(self, stored=None, children=None):
        self.stored = stored or []
        self.children = children if children is not None else [
            {'name': 'Lucie', 'school': SCHOOL, 'grade': '2'},
            {'name': 'Jack', 'school': SCHOOL, 'grade': '4'}]

    def get_user_children(self, _uid):
        return self.children

    def get_user(self, _uid):
        return {'email': 'mom@example.com', 'timezone': 'America/New_York',
                'digest_time': '07:00'}

    def get_school_calendar_events_for_user(self, _uid, start=None, end=None,
                                            kinds=None):
        return list(self.stored)

    def __getattr__(self, _name):
        return lambda *a, **k: None


def _render(parsed, db=None):
    return sl.render_simple_letter(db or _RenderDB(), 'u1', parsed, now=NOW)


# ------------------------------------------- one claim contract: prose too

def test_a_date_and_clock_in_the_note_the_item_lacks_drops_the_note():
    """Reviewer repro: the concert is Oct 29 at 7 PM, the note says "Come
    October 30 at 9:00 PM". The structured fields are checked; the prose is
    a second claim, read by the same readers, and does not survive."""
    parsed, _ = _build([_item(note='Come October 30 at 9:00 PM')], [CONCERT])
    ev = parsed['events'][0]
    assert ev['date'] == '2026-10-29' and ev['time'] == '7:00 PM'
    assert ev['description'] == ''
    stats = parsed['_simple_stats']
    assert stats['prose_claim_unverified'] == 1
    item = parsed['_simple_items'][0]
    assert any(c['field'] == 'note'
               and c['reason'].startswith('prose_claim_unverified')
               for c in item['changes'])
    html, text, _subject = _render(parsed)
    assert 'October 30' not in html + text and '9:00 PM' not in html + text


def test_a_note_that_restates_the_verified_date_and_time_stays():
    parsed, _ = _build([_item(note='Wear black, doors 7:00 PM Oct 29')],
                       [CONCERT])
    assert parsed['events'][0]['description'].startswith('Wear black')
    assert parsed['_simple_stats']['prose_claim_unverified'] == 0


def test_a_title_that_states_an_unverified_claim_is_counted_not_changed():
    parsed, _ = _build([_item(title='Fall Concert Oct 31')], [CONCERT])
    assert parsed['events'][0]['title'] == 'Fall Concert Oct 31'
    stats = parsed['_simple_stats']
    assert stats['title_claim_unverified'] == 1 and stats['failures'] >= 1
    item = parsed['_simple_items'][0]
    assert any(c['field'] == 'title'
               and c['reason'].startswith('title_claim_unverified')
               for c in item['changes'])


def test_the_prompt_keeps_dates_and_times_out_of_title_and_note():
    _, client = _build([_item()], [CONCERT])
    prompt = client.prompts[0]
    assert 'must not state a date' in prompt and 'role' in prompt
    assert '"status_quote"' in prompt


# ------------------------------------------------------ render-only letters

def test_undated_closure_stays_undated_through_render_while_an_unmarked_letter_resolves():
    """Reviewer repro: "Fall Recess - school closed" with no day, and a
    stored school closure. The legacy render fills the stored dates in; a
    letter that was checked is printed as checked."""
    stored = [{'date': '2026-11-25', 'end_date': '2026-11-29',
               'title': 'Fall Recess - school closed', 'kind': 'no_school',
               'school_key': 'ecfs.org', 'school_name': SCHOOL}]
    item = _item(kind='change', title='Fall Recess - school closed',
                 kid='Jack,Lucie', date='', time='', place='',
                 note=SCHOOL + ' school closed', date_quote='')
    parsed, _ = _build([item], [CONCERT])
    assert parsed['_render_only'] is True
    db = _RenderDB(stored=stored)
    html, _text, _subject = _render(parsed, db)
    import oneshot_digest as od
    rows = {r['title']: r for r in od.bakeoff_rows(html)}
    assert rows['Fall Recess - school closed']['dated'] is False
    assert parsed['_simple_stats']['display_mismatch'] == 0
    # The same letter WITHOUT the marker is resolved by the legacy pass.
    unmarked = {k: v for k, v in parsed.items() if k != '_render_only'}
    html2, _t, _s = _render(unmarked, _RenderDB(stored=stored))
    rows2 = {r['title']: r for r in od.bakeoff_rows(html2)}
    assert rows2['Fall Recess - school closed']['dated'] is True


def test_render_only_skips_the_fold_and_an_unmarked_letter_still_folds():
    from digest_sender import DigestSender
    twin_a = {'title': 'Fieldston picture day', 'date': '2026-10-26',
              'child': 'Lucie', 'gmail_id': 'g1'}
    twin_b = {'title': 'Fieldston picture day', 'date': '2026-10-26',
              'child': 'Lucie', 'gmail_id': 'g1'}
    base = {'_one_brain_two_layer': True, 'events': [twin_a, twin_b],
            'action_items': []}

    def titles(data):
        sender = DigestSender(None, 'https://dailynest.io', _RenderDB(),
                              user_id='u1')
        sender._v2_local_now_cache = NOW
        sender._evening_letter_active_cache = False
        sender._cached_user_email = 'mom@example.com'
        return [i.get('title') for _h, rows in
                sender._one_brain_chronological_sections(data)
                for _k, i in rows]
    assert titles(base) == ['Fieldston picture day']
    assert titles(dict(base, _render_only=True)) == [
        'Fieldston picture day'] * 2


def test_a_render_only_letter_keeps_a_late_todo_the_legacy_render_would_drop():
    from digest_sender import DigestSender
    late = {'task': 'Return the field trip form', 'deadline': '2026-10-10'}
    base = {'_one_brain_two_layer': True, 'action_items': [late],
            'events': [{'title': 'Picture day', 'date': '2026-10-26'}]}

    def tasks(data):
        sender = DigestSender(None, 'https://dailynest.io', _RenderDB(),
                              user_id='u1')
        sender._v2_local_now_cache = NOW
        sender._evening_letter_active_cache = False
        sender._cached_user_email = 'mom@example.com'
        return [i.get('task') for _h, rows in
                sender._one_brain_chronological_sections(data)
                for k, i in rows if k != 'event']
    assert tasks(base) == []
    assert tasks(dict(base, _render_only=True)) == ['Return the field trip form']


# ---------------------------------------------- the post-render audit

def test_a_clean_letter_audits_clean():
    parsed, _ = _build([_item()], [CONCERT])
    _html, _text, _subject = _render(parsed)
    audit = parsed['_simple_audit']
    assert audit['rows'] == 1 and audit['mismatches'] == []
    assert parsed['_simple_stats']['display_mismatch'] == 0
    assert parsed['_simple_stats']['failures'] == 0


def test_a_date_changed_after_the_check_is_a_display_mismatch():
    parsed, _ = _build([_item()], [CONCERT])
    parsed['events'][0]['date'] = '2026-10-30'      # a legacy pass edits it
    _render(parsed)
    audit = parsed['_simple_audit']
    assert [m['kind'] for m in audit['mismatches']] == ['wrong_date']
    assert parsed['_simple_stats']['display_mismatch'] == 1
    assert parsed['_simple_stats']['failures'] == 1


def test_a_row_with_no_checked_item_is_a_display_mismatch():
    parsed, _ = _build([_item()], [CONCERT])
    parsed['events'].append({'title': 'Bake sale', 'date': '2026-10-28',
                             'time': '3:00 PM'})
    _render(parsed)
    kinds = [m['kind'] for m in parsed['_simple_audit']['mismatches']]
    assert kinds == ['no_checked_item']
    assert parsed['_simple_stats']['failures'] == 1


def test_a_clock_added_after_the_check_is_a_display_mismatch():
    parsed, _ = _build([_item(time='')], [CONCERT])
    assert parsed['events'][0]['time'] == ''
    parsed['events'][0]['time'] = '9:00 PM'
    _render(parsed)
    kinds = [m['kind'] for m in parsed['_simple_audit']['mismatches']]
    assert kinds == ['time_shown_for_item_without_time']


# ------------------------------------------------ complete instants (zones)

PACIFIC = _email('g1', 'Webinar', 'Parent webinar October 29 at 10:00 PM '
                 'Pacific. Link below.')
PACIFIC_QUOTE = 'Parent webinar October 29 at 10:00 PM Pacific'


def test_pacific_ten_pm_is_one_am_eastern_the_next_day():
    ok, _ = _build([_item(title='Parent webinar', date='2026-10-30',
                          time='1:00 AM', place='',
                          date_quote=PACIFIC_QUOTE)], [PACIFIC])
    ev = ok['events'][0]
    assert ev['date'] == '2026-10-30' and ev['time'] == '1:00 AM'
    bad, _ = _build([_item(title='Parent webinar', date='2026-10-29',
                           time='1:00 AM', place='',
                           date_quote=PACIFIC_QUOTE)], [PACIFIC])
    assert bad['events'][0]['date'] == '' and bad['events'][0]['time'] == ''
    unconverted, _ = _build([_item(title='Parent webinar',
                                   date='2026-10-29', time='10:00 PM',
                                   place='', date_quote=PACIFIC_QUOTE)],
                            [PACIFIC])
    assert unconverted['events'][0]['time'] == ''
    reasons = [c['reason'] for c in unconverted['_simple_items'][0]['changes']]
    assert reasons  # every change names its reason


def test_candidate_instants_follow_the_source_zone_and_the_family_zone():
    ny = sl._zone('America/New_York')
    pairs = sl.candidate_instants(PACIFIC_QUOTE, {'2026-10-29'},
                                  {22 * 60}, ny)
    assert pairs == {('2026-10-30', 60)}
    # No zone named: the written pair stands as written.
    assert sl.candidate_instants('Concert October 29 at 7 PM',
                                 {'2026-10-29'}, {19 * 60}, ny) == {
        ('2026-10-29', 19 * 60)}


# ------------------------------------------------ literal provenance by name

def test_a_weekday_with_an_absolute_date_never_also_yields_the_22nd():
    anchor = _dt.date(2026, 10, 20)
    assert sl.quote_dates('The concert is Thursday, October 29 at 7 PM',
                          anchor) == {'2026-10-29'}
    # With no absolute date a relative word is still read from the sent day.
    assert sl.quote_dates('Picnic tomorrow at 6pm', anchor) == {'2026-10-21'}
    parsed, _ = _build([_item(date='2026-10-22')], [CONCERT])
    assert parsed['events'][0]['date'] == ''


def test_stats_name_what_they_check_literally():
    parsed, _ = _build([_item()], [CONCERT])
    stats = parsed['_simple_stats']
    for key in ('quote_found', 'date_in_quote', 'time_in_quote'):
        assert stats[key] == 1
    assert 'verified_dates' not in stats


def test_old_date_role_is_never_printed_as_the_event_day():
    email = _email('g1', 'Concert moved', 'Concert moved from October 29 to '
                   'October 30 at 7:00 PM.')
    quote = 'Concert moved from October 29 to October 30 at 7:00 PM'
    old = _item(date='2026-10-29', time='', place='', role='old_date',
                status='moved', status_quote='Concert moved from October 29',
                date_quote=quote)
    new = _item(date='2026-10-30', time='7:00 PM', place='',
                role='new_date', status='current', date_quote=quote)
    parsed, _ = _build([old, new], [email])
    assert [e['date'] for e in parsed['events']] == ['2026-10-30']
    stats = parsed['_simple_stats']
    assert stats['dropped_old_date'] == 1
    assert [i['printed'] for i in parsed['_simple_items']] == [False, True]
    html, _t, _s = _render(parsed)
    import oneshot_digest as od
    rows = od.bakeoff_rows(html)
    assert len(rows) == 1 and rows[0]['day'].endswith('Oct 30')
    assert parsed['_simple_stats']['display_mismatch'] == 0


def test_a_cancelled_item_renders_as_a_change():
    email = _email('g1', 'Cancelled', 'The fall concert on Thursday, Oct 29 '
                   'is cancelled.')
    quote = 'The fall concert on Thursday, Oct 29 is cancelled'
    item = _item(kind='change', time='', place='', status='cancelled',
                 status_quote='is cancelled', date_quote=quote)
    parsed, _ = _build([item], [email])
    assert parsed['events'][0]['status'] == 'cancelled'
    assert parsed['events'][0]['date'] == '2026-10-29'


def test_role_and_status_are_stored_on_the_checked_item():
    parsed, _ = _build([_item(role='deadline', status='current')], [CONCERT])
    item = parsed['_simple_items'][0]
    assert item['role'] == 'deadline' and item['status'] == 'current'
    # Anything else is read as unknown / current, never invented.
    parsed, _ = _build([_item(role='whenever', status='maybe')], [CONCERT])
    item = parsed['_simple_items'][0]
    assert item['role'] == '' and item['status'] == 'current'


# --------------------------------------------- remembered mail, same evidence

def _saved_run(ids=('memA1111',), today='2026-10-22',
               user='mom@example.com', user_id='u1'):
    return {'today': today, 'user': user, 'user_id': user_id,
            'checked_items': [
        {'gmail_id': g, 'title': f'Remembered {i}', 'printed': True}
        for i, g in enumerate(ids)]}


def test_memory_comes_from_the_candidates_own_run_before_the_delivered_letter():
    history = [{'sent_at': '2026-10-22T11:00:00', 'digest_content':
                '<a href="/email/delivered1?t=1">See email</a>'}]
    fetched = []

    def fetch(uid, gid):
        fetched.append(gid)
        return {'gmail_id': gid, 'subject': 'Old', 'body': 'b'}

    got, stats = sl.memory_emails(
        _DB(history), 'u1', TODAY, set(), fetch_original=fetch,
        previous_run=_saved_run())
    assert fetched == ['memA1111'] and stats['memory_source'] == 'saved_run'
    got, stats = sl.memory_emails(
        _DB(history), 'u1', TODAY, set(), fetch_original=fetch)
    assert fetched[-1] == 'delivered1'
    assert stats['memory_source'] == 'bootstrap_delivered'


def test_memory_mail_carries_attachment_text_through_the_gmail_path():
    pdf = (attachment_text.PDF_MARKER + '\nBake sale Friday, Oct 30 at '
           '3:00 PM in the lobby.')

    def fetch(uid, gid):
        return {'gmail_id': gid, 'subject': 'Newsletter', 'sender': 'a@b.org',
                'body': 'See the attached flyer.\n\n' + pdf,
                'received_at': _ms('2026-10-18T12:00:00'), 'has_pdf': True}

    parsed, client = _build(
        [_item(title='Bake sale', date='2026-10-30', time='3:00 PM',
               date_quote='Bake sale Friday, Oct 30 at 3:00 PM')],
        [], fetch=fetch, previous_run=_saved_run())
    assert parsed['events'][0]['date'] == '2026-10-30'
    assert 'Bake sale Friday, Oct 30' in client.prompts[0]
    inv = [r for r in parsed['_simple_trace']['inventory']
           if r['id'] == 'memA1111'][0]
    assert inv['from_memory'] is True and inv['attachments'] == 1
    assert inv['evidence_complete'] is True
    assert parsed['_simple_stats']['memory_incomplete'] == 0


def test_memory_mail_whose_attachment_gave_no_text_is_incomplete():
    def fetch(uid, gid):
        return {'gmail_id': gid, 'subject': 'Newsletter', 'body': 'See flyer.',
                'received_at': _ms('2026-10-18T12:00:00'),
                'pdf_no_text': True}

    parsed, _ = _build([], [], fetch=fetch, previous_run=_saved_run())
    inv = [r for r in parsed['_simple_trace']['inventory']
           if r['id'] == 'memA1111'][0]
    assert inv['attachments'] == 1 and inv['evidence_complete'] is False
    assert parsed['_simple_stats']['memory_incomplete'] == 1


def test_the_default_fetch_is_the_gmail_gather_path(monkeypatch):
    """No `fetch_original` given: a remembered email is read with
    GmailClient._get_email_details (attachments and all), bound to the
    mailbox, and returned in the gather's own shape."""
    calls = {}

    class FakeGmail:
        def __init__(self, credentials=None):
            calls['creds'] = credentials

        def _get_email_details(self, gid):
            calls.setdefault('ids', []).append(gid)
            return {'threadId': 't1', 'sender': 'a@b.org', 'subject': 'Flyer',
                    'date': '', 'received_at': _ms('2026-10-18T12:00:00'),
                    'body': 'Hello\n\n' + attachment_text.PDF_MARKER
                            + '\nBake sale Oct 30', 'has_pdf': True,
                    'pdf_no_text': False,
                    'attachment_extraction_status': 'completed'}

    import auth
    import gmail_client
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: 'creds')
    monkeypatch.setattr(gmail_client, 'GmailClient', FakeGmail)
    fetch = sl.make_gmail_fetch('u1')
    row = fetch('u1', 'memA1111')
    assert calls['ids'] == ['memA1111'] and calls['creds'] == 'creds'
    assert row['gmail_id'] == 'memA1111' and row['has_pdf'] is True
    assert 'Bake sale Oct 30' in row['body']
    # And memory_emails uses it when none is injected.
    got, stats = sl.memory_emails(
        _DB(), 'u1', TODAY, set(), previous_run=_saved_run())
    assert [e['gmail_id'] for e in got] == ['memA1111']
    assert got[0]['_attachments'] == 1 and got[0]['_evidence_complete']


# -------------------------------------------------------- parent state

def test_parent_actions_reach_the_prompt_and_drop_nothing():
    class DB(_DB):
        def get_dismissed_items_detailed(self, uid, days=60, limit=400):
            return [{'id': 1, 'kind': 'event', 'title': 'Bake sale',
                     'kid': 'Lucie', 'item_date': '2026-10-30',
                     'dismissed_at': '2026-10-21 10:00:00'}]

        def get_done_actions(self, uid, limit=20):
            return [{'task': 'Sign slip', 'child_name': 'Jack',
                     'deadline': '2026-10-24', 'done_at': '2026-10-22 08:00'},
                    {'task': 'Ancient form', 'child_name': '',
                     'deadline': '', 'done_at': '2026-08-01 08:00'}]

    acts = sl.parent_actions(DB(), 'u1', TODAY)
    assert [(a['what'], a['title']) for a in acts] == [
        ('done', 'Sign slip'), ('hid', 'Bake sale')]
    parsed, client = _build([_item()], [CONCERT], actions=acts)
    assert 'PARENT ACTIONS (the parent marked these done or hid them' in (
        client.prompts[0])
    assert '- done: Sign slip for Jack' in client.prompts[0]
    # Context only: an item the parent hid is still the AI's call.
    assert len(parsed['events']) == 1
    assert parsed['_simple_trace']['parent_actions'] == acts


# ------------------------------------------------- every stage is kept

def test_the_artifact_keeps_every_stage():
    parsed, _ = _build([_item(note='Come October 30 at 9:00 PM')], [CONCERT])
    html, _t, subject = _render(parsed)
    art = sl.build_artifact(parsed, html, subject)
    for key in ('inventory', 'parent_actions', 'model', 'settings',
                'prompt_chars', 'prompt_sha256', 'raw_text', 'raw_items',
                'checked_items', 'stats', 'audit', 'html_sha256', 'memory'):
        assert key in art, key
    assert art['model'] == 'grok-4.6' and art['settings']['max_tokens']
    assert len(art['prompt_sha256']) == 64 and len(art['html_sha256']) == 64
    inv = art['inventory'][0]
    for key in ('id', 'subject', 'sent', 'chars', 'attachments',
                'evidence_complete', 'from_memory', 'dropped_for_budget'):
        assert key in inv, key
    assert art['raw_items'][0]['note'] == 'Come October 30 at 9:00 PM'
    changes = art['checked_items'][0]['changes']
    assert changes and all({'field', 'was', 'now', 'reason'} <= set(c)
                           for c in changes)
    json.dumps(art)                    # all of it is plain JSON


def test_the_inventory_names_what_was_dropped_for_budget():
    emails = [_email(f'm{i}', f'Topic {i}', 'Please read this long note. ' * 60,
                     sent=f'2026-10-{10 + i:02d}T12:00:00') for i in range(5)]
    _t, _n, info = sl.prepare_emails(
        emails, 'mom@example.com', sl._zone(None), budget=6000)
    dropped = [r['id'] for r in info['inventory'] if r['dropped_for_budget']]
    kept = [r['id'] for r in info['inventory'] if r['n']]
    assert dropped and 'm0' in dropped and 'm4' in kept


def test_runs_are_saved_beside_the_html_and_read_back_from_a_previous_day(
        tmp_path, monkeypatch):
    import oneshot_digest as od
    monkeypatch.setattr(od, 'shadow_artifact_dir', lambda: str(tmp_path))
    art = {'today': '2026-10-22', 'user': 'mom@example.com', 'user_id': 'u1',
           'checked_items': [
               {'gmail_id': 'g1', 'title': 'Concert', 'printed': True}]}
    where = sl.save_run('mom@example.com', art,
                        now=_dt.datetime(2026, 10, 22, 19, 0, 0))
    assert where and where.endswith('.simple.json') and '_mom-' in where
    assert sl.load_previous_run('mom@example.com', '2026-10-23')[
        'checked_items'][0]['gmail_id'] == 'g1'
    assert sl.load_previous_run('mom@example.com', '2026-10-22') is None
    assert sl.load_previous_run('dad@example.com', '2026-10-23') is None
    # Another family with the same local part never reads this run, by
    # file name or by what the run says it belongs to.
    assert sl.load_previous_run('mom@other.org', '2026-10-23') is None
    assert sl.load_previous_run('mom@example.com', '2026-10-23',
                                user_id='u2') is None
    forged = dict(art, user='mom@other.org')
    sl.save_run('mom@example.com', forged,
                now=_dt.datetime(2026, 10, 22, 20, 0, 0))
    assert sl.load_previous_run('mom@example.com', '2026-10-23')[
        'user'] == 'mom@example.com'
    assert sl.load_previous_run('mom@other.org', '2026-10-23') is None
    # The shadow viewer lists HTML only: the JSON never shows up there.
    assert not any(a['name'].endswith('.json')
                   for a in od.list_shadow_artifacts())


def test_build_reads_its_own_last_run_as_memory(tmp_path, monkeypatch):
    import oneshot_digest as od
    monkeypatch.setattr(od, 'shadow_artifact_dir', lambda: str(tmp_path))
    sl.save_run('mom@example.com', _saved_run(('memA1111',)),
                now=_dt.datetime(2026, 10, 22, 19, 0, 0))
    # A different family's run, same local part: never memory here.
    sl.save_run('mom@other.org', _saved_run(('strangerX',),
                                            user='mom@other.org'),
                now=_dt.datetime(2026, 10, 22, 20, 0, 0))
    fetched = []

    def fetch(uid, gid):
        fetched.append(gid)
        return {'gmail_id': gid, 'subject': 'Old', 'body': 'b'}

    client = _Client({'items': []})
    parsed = sl.build_simple_letter(
        _DB(), 'u1', 'mom@example.com', [CONCERT], [], TODAY,
        model='grok-4.6', fetch_original=fetch, client=client,
        parent_actions_list=[])
    assert fetched == ['memA1111']
    assert parsed['_simple_stats']['memory_source'] == 'saved_run'
    assert 'Remembered 0' in client.prompts[0]


# ----------------------------------------------- the judge sees the draft

def test_the_raw_answer_is_kept_as_a_draft_for_the_judge():
    """The checker blanks a wrong date; the draft still carries what the
    model said, so draft vs final exposes what the check changed."""
    parsed, _ = _build([_item(date='2026-10-30')], [CONCERT])
    assert parsed['events'][0]['date'] == ''
    draft = parsed['_simple_draft']
    assert draft['events'][0]['date'] == '2026-10-30'
    assert draft['events'][0]['gmail_id'] == 'g1'
    import oneshot_digest as od
    rows = od.bakeoff_draft_rows(draft, [CONCERT])
    assert rows[0]['date'] == '2026-10-30' and rows[0]['source_id'] == 'g1'


def test_the_shadow_hands_the_draft_to_the_bakeoff_under_the_writers_key(
        monkeypatch):
    import simple_letter
    import oneshot_digest as od
    saved = []
    monkeypatch.setattr(simple_letter, 'build_simple_letter',
                        lambda *a, **k: {'events': [], '_simple_stats': {},
                                         '_simple_draft': {
                                             'events': [{'title': 'x'}],
                                             'action_items': []}})
    monkeypatch.setattr(simple_letter, 'render_simple_letter',
                        lambda *a, **k: ('<html/>', 'text', 'Your briefing'))
    monkeypatch.setattr(od, 'save_shadow_artifact', lambda *a: 'p')
    monkeypatch.setattr(simple_letter, 'save_run',
                        lambda email, art: saved.append(art))
    out = od._simple_letter_shadow(None, 'u1', 'a@b.com', [], [], TODAY)
    assert out['_writer_draft']['events'][0]['title'] == 'x'
    assert '_simple_draft' not in out and len(saved) == 1
