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


def _build(items, emails, history=None, fetch=None, children=None):
    client = _Client({'items': items})
    parsed = sl.build_simple_letter(
        _DB(history), 'u1', 'mom@example.com', emails,
        children or [{'name': 'Lucie', 'grade': '2', 'school': 'ECFS'}],
        TODAY, model='grok-4.6', fetch_original=fetch or (lambda u, g: None),
        client=client)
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
    assert parsed['_simple_stats']['verified_dates'] == 1
    assert parsed['_simple_stats']['blanked_dates'] == 0


def test_date_not_in_the_quote_is_blanked_but_the_row_stays():
    parsed, _ = _build([_item(date='2026-10-30')], [CONCERT])
    ev = parsed['events'][0]
    assert ev['title'] == 'Fall Concert' and ev['description'] == 'Wear black'
    assert ev['date'] == '' and ev['end_date'] == '' and ev['time'] == ''
    stats = parsed['_simple_stats']
    assert stats['blanked_dates'] == 1 and stats['verified_dates'] == 0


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


def test_past_events_dropped_recent_todo_kept_old_todo_dropped():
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
    # Two days past is inside the letter's grace; a week past is over.
    assert [a['task'] for a in parsed['action_items']] == ['Return form']
    assert parsed['_simple_stats']['dropped_past'] == 2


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
                     'memory_failed': 1}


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
                '_simple_stats': {'items': 2}}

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
    assert 'simple:draft' not in judged['letters']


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
