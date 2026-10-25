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
           sender='Ms Rivera <teacher@school.org>', status='completed'):
    """A Gmail message as the gather produces it. `status` is Gmail's own
    `attachment_extraction_status`; None leaves the metadata out."""
    em = {'gmail_id': gid, 'thread_id': thread, 'subject': subject,
          'sender': sender, 'body': body, 'received_at': _ms(sent),
          'date': ''}
    if status:
        em['attachment_extraction_status'] = status
    return em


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
        _item(kind='change', title='No school, teacher day', kid='', date='',
              time='', place='', note='Teacher day', date_quote=''),
    ]
    parsed, _ = _build(items, [CONCERT])
    assert parsed['_simple_letter'] and '_render_only' not in parsed
    assert '_one_brain_two_layer' not in parsed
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
        'Fall Concert', 'No school, teacher day']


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
                     'memory_failed': 1, 'memory_incomplete': 1,
                     'memory_unread': 1, 'memory_unread_ids': ['memB2222'],
                     'memory_source': 'bootstrap_delivered',
                     'fetch_ok': ['memA1111'], 'fetch_failed': ['memB2222']}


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
    simple_rows = [{'title': 'Fall Concert', 'child': '', 'time': '',
                    'kind': 'event', 'dated': True, 'day': '2026-10-29',
                    'date': '2026-10-29', 'source_id': 'm1', '_raw': {}}]
    remembered = [{'gmail_id': 'old1', 'subject': 'Older', 'body': 'b'}]

    def fake_shadow(db, uid, email, emails, children, today_iso):
        seen['emails'] = emails
        return {'_shadow_html': '<html>letter</html>', 'events': [],
                'action_items': [], '_email_count': 1,
                '_simple_stats': {'items': 2},
                '_simple_rows': simple_rows,
                '_simple_sources': remembered,
                '_simple_eligibility': {'eligible': False,
                                        'reasons': ['audit_error']},
                '_writer_draft': {'events': [{'title': 'Fall Concert',
                                              'date': '2026-10-30'}],
                                  'action_items': []}}

    monkeypatch.setattr(oneshot_digest, '_simple_letter_shadow', fake_shadow)
    rows = [{'title': 'Fall Concert', 'child': '', 'time': '', 'kind': 'event',
             'dated': True, 'day': 'Thu', '_raw': {}}]
    monkeypatch.setattr(oneshot_digest, 'bakeoff_rows', lambda html: rows)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_final_rows',
                        lambda *a, **k: [{'title': 'Fall Concert'}])
    judged = {}

    def fake_judge(user_email, emails, children, letters, **k):
        judged['letters'] = letters
        judged.update(k)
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
            return {'timezone': 'America/Chicago'}

    results = oneshot_digest.run_writer_bakeoff(
        _BDB(), 'u1', 'a@b.com', models=['simple', 'grok-4.6'],
        emails=[{'gmail_id': 'm1'}])
    assert seen['emails'] == [{'gmail_id': 'm1'}]
    assert results[0]['writer'] == 'simple' and results[0]['simple'] == {
        'items': 2}
    assert results[0]['eligible'] is False
    assert results[0]['ineligible_reasons'] == ['audit_error']
    # The simple letter's rows come straight from the checked items.
    assert judged['letters']['simple:final'] == simple_rows
    # The model's own answer goes to the judge beside the checked letter.
    assert [r['date'] for r in judged['letters']['simple:draft']] == [
        '2026-10-30']
    # The judge gets the remembered mail, eligibility and the family zone.
    assert judged['extra_emails'] == remembered
    assert judged['family_tz'] == 'America/Chicago'
    assert judged['eligibility'] == {
        'simple:final': {'eligible': False, 'reasons': ['audit_error']},
        'simple:draft': {'eligible': False, 'reasons': ['audit_error']}}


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


def _render(parsed):
    return sl.render_simple_letter(parsed, now=NOW)


def _rows(html):
    return sl.parse_simple_rows(html)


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


def test_a_relative_word_in_a_note_is_read_from_the_letters_day():
    """Reviewer repro: a verified Oct 29 concert, a note that says "Come
    tomorrow for the concert" in an Oct 23 letter. "Tomorrow" is Oct 24:
    the note contradicts the checked date and is dropped."""
    parsed, _ = _build([_item(note='Come tomorrow for the concert')],
                       [CONCERT])
    assert parsed['events'][0]['date'] == '2026-10-29'
    assert parsed['events'][0]['description'] == ''
    assert parsed['_simple_stats']['prose_claim_unverified'] == 1
    reason = parsed['_simple_items'][0]['changes'][-1]['reason']
    assert '2026-10-24' in reason
    # The same word is fine when the item really is tomorrow.
    email = _email('g1', 'Concert', 'The concert is Saturday, Oct 24 at '
                   '7:00 PM.')
    ok, _ = _build([_item(date='2026-10-24', note='Come tomorrow',
                          date_quote='The concert is Saturday, Oct 24 at '
                                     '7:00 PM')], [email])
    assert ok['events'][0]['description'] == 'Come tomorrow'
    # A bare weekday is read from the letter's day too.
    wrong, _ = _build([_item(note='Come Saturday')], [CONCERT])
    assert wrong['events'][0]['description'] == ''
    right, _ = _build([_item(note='Come Thursday')], [CONCERT])
    assert right['events'][0]['description'] == 'Come Thursday'


def test_prose_the_readers_cannot_assess_still_prints_and_is_counted():
    parsed, _ = _build([_item(note='Every Thursday after school'),
                        _item(title='Pizza night', note='Bring cash next week',
                              email=1)], [CONCERT])
    assert [e['description'] for e in parsed['events']] == [
        'Every Thursday after school', 'Bring cash next week']
    stats = parsed['_simple_stats']
    assert stats['prose_unassessed'] == 2
    listed = parsed['_simple_trace']['prose_unassessed']
    assert [u['field'] for u in listed] == ['note', 'note']
    assert 'Thursday' in listed[0]['why'] and 'next week' in listed[1]['why']
    html, _t, _s = _render(parsed)
    assert 'Every Thursday after school' in html


def test_a_title_that_states_an_unverified_claim_is_counted_not_changed():
    parsed, _ = _build([_item(title='Fall Concert Oct 31')], [CONCERT])
    assert parsed['events'][0]['title'] == 'Fall Concert Oct 31'
    stats = parsed['_simple_stats']
    assert stats['title_claim_unverified'] == 1 and stats['failures'] >= 1
    item = parsed['_simple_items'][0]
    assert any(c['field'] == 'title'
               and c['reason'].startswith('title_claim_unverified')
               for c in item['changes'])
    # ... and the letter is not eligible to count.
    _render(parsed)
    reasons = parsed['_simple_eligibility']['reasons']
    assert any(r.startswith('title_claim_unverified') for r in reasons)


def test_the_prompt_keeps_dates_and_times_out_of_title_and_note():
    _, client = _build([_item()], [CONCERT])
    prompt = client.prompts[0]
    assert 'must not state a date' in prompt and 'role' in prompt
    assert '"status_quote"' in prompt


# ------------------------------------------------------- the own renderer

def test_the_letter_is_printed_by_its_own_renderer_one_row_per_item():
    items = [
        _item(),
        _item(kind='todo', title='Sign permission slip', date='2026-10-29',
              time='', place='', note='', date_quote='Thursday, Oct 29'),
        _item(title='Pizza night', date='', time='', place='', note='',
              date_quote=''),
    ]
    parsed, _ = _build(items, [CONCERT])
    html, text, subject = _render(parsed)
    assert html.startswith('<!DOCTYPE html>') and 'FDF8F3' in html
    assert 'http' not in html.replace('https://dailynest.io', '')
    rows = _rows(html)
    assert [r['item'] for r in rows] == [0, 2, 1] or sorted(
        r['item'] for r in rows) == [0, 1, 2]
    by_item = {r['item']: r for r in rows}
    assert by_item[0]['fields']['date'] == 'Thu, Oct 29'
    assert by_item[0]['fields']['time'] == '7:00 PM'
    assert by_item[0]['fields']['place'] == 'Auditorium'
    assert by_item[0]['section'] == 'later'
    assert by_item[1]['section'] == 'todo'
    assert by_item[2]['section'] == 'confirm'       # checked, no date
    assert by_item[2]['fields']['date'] == ''
    assert parsed['_simple_audit']['mismatches'] == []
    assert 'Fall Concert' in text and 'Sign permission slip' in text
    assert subject.startswith('Your daily briefing')


def test_sections_run_in_order_and_dates_pick_today_tomorrow_later():
    email = _email('g1', 'Week', 'Picnic Friday, Oct 23 at 12:00 PM. Swim '
                   'Saturday, Oct 24 at 9:00 AM. Fair Monday, Oct 26 at '
                   '3:00 PM. Closed Thursday, Oct 29 for a teacher day.')
    items = [
        _item(title='Fair', date='2026-10-26', time='3:00 PM', place='',
              note='', date_quote='Fair Monday, Oct 26 at 3:00 PM'),
        _item(title='Swim', date='2026-10-24', time='9:00 AM', place='',
              note='', date_quote='Swim Saturday, Oct 24 at 9:00 AM'),
        _item(title='Picnic', date='2026-10-23', time='12:00 PM', place='',
              note='', date_quote='Picnic Friday, Oct 23 at 12:00 PM'),
        _item(kind='change', title='School closed', date='2026-10-29',
              time='', place='', note='',
              date_quote='Closed Thursday, Oct 29 for a teacher day'),
    ]
    parsed, _ = _build(items, [email])
    html, _t, _s = _render(parsed)
    order = [r['section'] for r in _rows(html)]
    assert order == ['changes', 'today', 'tomorrow', 'later']
    assert [r['fields']['title'] for r in _rows(html)] == [
        'School closed', 'Picnic', 'Swim', 'Fair']


def test_a_checked_undated_cancellation_and_a_future_event_both_print():
    """Reviewer repro: no legacy filter can delete what the check kept."""
    email = _email('g1', 'Notes', 'Chess club is cancelled. The recital is '
                   'Sunday, Dec 13 at 2:00 PM.')
    items = [
        _item(kind='change', title='Chess club', date='', time='', place='',
              note='', status='cancelled', status_quote='is cancelled',
              date_quote='Chess club is cancelled'),
        _item(title='Recital', date='2026-12-13', time='2:00 PM', place='',
              note='', date_quote='The recital is Sunday, Dec 13 at 2:00 PM'),
    ]
    parsed, _ = _build(items, [email])
    html, text, _s = _render(parsed)
    rows = {r['fields']['title']: r for r in _rows(html)}
    assert set(rows) == {'Chess club', 'Recital'}
    assert rows['Chess club']['section'] == 'changes'
    assert rows['Chess club']['fields']['status'] == 'Cancelled'
    assert rows['Chess club']['fields']['date'] == ''
    assert rows['Recital']['fields']['date'] == 'Sun, Dec 13'
    assert '[Cancelled]' in text
    assert parsed['_simple_audit']['mismatches'] == []


def test_a_cancelled_and_a_moved_item_carry_a_visible_label():
    email = _email('g1', 'Changes', 'The fall concert on Thursday, Oct 29 is '
                   'cancelled. Picture day moved to Monday, Nov 2.')
    items = [
        _item(kind='change', time='', place='', status='cancelled',
              status_quote='is cancelled', date_quote='The fall concert on '
              'Thursday, Oct 29 is cancelled'),
        _item(kind='change', title='Picture day', date='2026-11-02', time='',
              place='', status='moved', role='new_date',
              status_quote='moved to Monday, Nov 2',
              date_quote='Picture day moved to Monday, Nov 2'),
        _item(kind='change', title='Unproven', date='2026-11-04', time='',
              place='', status='cancelled', status_quote='all off',
              date_quote='Fall Wednesday, Nov 4'),
    ]
    parsed, _ = _build(items, [email])
    html, _t, _s = _render(parsed)
    labels = {r['fields']['title']: r['fields'].get('status')
              for r in _rows(html)}
    assert labels['Fall Concert'] == 'Cancelled'
    assert labels['Picture day'] == 'Moved to Mon, Nov 2'
    assert labels['Unproven'] == 'Cancelled? Check the email'
    assert parsed['_simple_audit']['mismatches'] == []


def test_the_legacy_render_flags_are_gone():
    import inspect
    import digest_sender
    assert '_render_only' not in inspect.getsource(digest_sender)
    parsed, _ = _build([_item()], [CONCERT])
    assert '_render_only' not in parsed


# ---------------------------------------------- the post-render audit

def test_a_clean_letter_audits_clean():
    parsed, _ = _build([_item()], [CONCERT])
    _render(parsed)
    audit = parsed['_simple_audit']
    assert audit['rows'] == 1 and audit['expected'] == 1
    assert audit['matched'] == 1 and audit['mismatches'] == []
    assert parsed['_simple_stats']['display_mismatch'] == 0
    assert parsed['_simple_stats']['failures'] == 0
    assert parsed['_simple_eligibility'] == {'eligible': True, 'reasons': []}


def _audit(html, parsed):
    return sl.audit_render(html, parsed['_simple_items'], TODAY)


def test_a_date_changed_after_the_check_is_a_display_mismatch():
    parsed, _ = _build([_item()], [CONCERT])
    html, _t, _s = _render(parsed)
    edited = html.replace('Thu, Oct 29', 'Fri, Oct 30')
    kinds = {m['kind'] for m in _audit(edited, parsed)['mismatches']}
    assert 'wrong_date' in kinds
    # An attribute left right while the visible text changed still fails.
    assert 'Thu, Oct 29' not in edited and 'data-date="2026-10-29"' in edited


def test_a_clock_place_or_label_changed_after_the_check_is_caught():
    parsed, _ = _build([_item()], [CONCERT])
    html, _t, _s = _render(parsed)
    for old, new, kind in (('7:00 PM', '9:00 PM', 'wrong_time'),
                           ('Auditorium', 'Gym', 'wrong_place'),
                           ('data-status="current"',
                            'data-status="cancelled"', 'wrong_status')):
        kinds = {m['kind'] for m in _audit(html.replace(old, new, 1),
                                           parsed)['mismatches']}
        assert kind in kinds, (old, kinds)


def test_a_checked_item_missing_from_the_letter_is_caught():
    parsed, _ = _build([_item(), _item(title='Bake sale', date='2026-10-30',
                                       time='3:00 PM', place='',
                                       date_quote='The fall concert is '
                                       'Thursday, Oct 29 at 7:00 PM')],
                       [CONCERT])
    html, _t, _s = _render(parsed)
    assert parsed['_simple_audit']['mismatches'] == []
    # Drop the second row from the HTML: the audit names it.
    start = html.index('<div class="sl-row" data-item="1"')
    end = html.index('</div></div>', start) + len('</div></div>')
    audit = _audit(html[:start] + html[end:], parsed)
    assert any(m['kind'] == 'missing_item' and m['item_index'] == 1
               for m in audit['mismatches'])


def test_a_doubled_row_and_a_row_with_no_checked_item_are_caught():
    parsed, _ = _build([_item()], [CONCERT])
    html, _t, _s = _render(parsed)
    start = html.index('<div class="sl-row"')
    end = html.index('</div></div>', start) + len('</div></div>')
    row = html[start:end]
    doubled = _audit(html[:end] + row + html[end:], parsed)
    assert any(m['kind'] == 'duplicate_item' for m in doubled['mismatches'])
    ghost = row.replace('data-item="0"', 'data-item="7"')
    extra = _audit(html[:end] + ghost + html[end:], parsed)
    assert any(m['kind'] == 'extra_row' for m in extra['mismatches'])
    # A row for an item that was left out is also an extra row.
    parsed['_simple_items'][0]['printed'] = False
    left = _audit(html, parsed)
    assert any(m['kind'] == 'extra_row' for m in left['mismatches'])


def test_an_audit_that_raises_makes_the_letter_ineligible(monkeypatch):
    parsed, _ = _build([_item()], [CONCERT])
    monkeypatch.setattr(sl, 'audit_render',
                        lambda *a, **k: (_ for _ in ()).throw(KeyError('x')))
    _render(parsed)
    assert parsed['_simple_stats']['audit_error'] == 1
    assert parsed['_simple_stats']['failures'] >= 1
    assert 'audit_error' in parsed['_simple_eligibility']['reasons']
    assert parsed['_simple_eligibility']['eligible'] is False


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
    rows = _rows(html)
    assert len(rows) == 1 and rows[0]['fields']['date'] == 'Fri, Oct 30'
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
                'received_at': _ms('2026-10-18T12:00:00'), 'has_pdf': True,
                'attachment_extraction_status': 'completed'}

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
    bundle = sl.source_bundle_entry(got[0])
    assert bundle['attachments'] == 1 and bundle['evidence_complete'] is True
    assert bundle['from_memory'] is True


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


# ============================================================================
# Astra's second review: one source bundle, the ledger, eligibility
# ============================================================================

# ------------------------------------------------ one source bundle, honest

def test_absent_metadata_is_unknown_never_complete():
    bare = _email('g1', 'Note', 'Hello', status=None)
    entry = sl.source_bundle_entry(bare)
    assert entry['evidence_complete'] is None
    assert entry['attachments'] == 0 and entry['attachment_failures'] == []
    done = sl.source_bundle_entry(_email('g1', 'Note', 'Hello'))
    assert done['evidence_complete'] is True


def test_a_failed_or_pending_attachment_or_a_cut_text_is_incomplete():
    def state(**extra):
        return sl.source_bundle_entry(
            dict(_email('g1', 'Flyer', 'See flyer'), **extra))
    failed = state(pdf_extraction_failed=True)
    assert failed['evidence_complete'] is False
    assert failed['attachment_failures'] == ['pdf_extraction_failed']
    assert failed['attachments'] == 1
    assert state(pdf_no_text=True)['evidence_complete'] is False
    assert state(attachment_extraction_status='pending')[
        'evidence_complete'] is False
    assert state(truncated=True)['truncated'] is True
    assert state(body_truncated=True)['evidence_complete'] is False
    cut = sl.source_bundle_entry(_email('g1', 'Long', 'x'), text='abc [truncated]')
    assert cut['truncated'] is True and cut['evidence_complete'] is False


def test_fresh_and_remembered_mail_go_through_the_same_adapter():
    fresh = _email('g1', 'Flyer', 'See flyer', status='completed')
    remembered = sl._email_from_original(dict(fresh))
    a, b = sl.source_bundle_entry(fresh), sl.source_bundle_entry(remembered)
    for key in ('id', 'subject', 'sender', 'sent', 'body', 'attachments',
                'attachment_failures', 'truncated', 'evidence_complete'):
        assert a[key] == b[key], key
    assert a['from_memory'] is False and b['from_memory'] is True


def test_the_window_email_carries_what_gmail_could_and_could_not_read():
    details = {'threadId': 't1', 'sender': 'a@b.org', 'subject': 'Flyer',
               'date': '', 'received_at': '1', 'body': 'See the flyer',
               'pdf_extraction_failed': True, 'pdf_no_text': False,
               'attachment_extraction_status': 'pending', 'has_pdf': False,
               'has_image': True}
    row = oneshot_digest._window_email_from_details('m1', details)
    assert row['pdf_extraction_failed'] is True
    assert row['attachment_extraction_status'] == 'pending'
    assert row['has_image'] is True and row['pdf_no_text'] is False
    entry = sl.source_bundle_entry(row)
    assert entry['evidence_complete'] is False
    # Details without that metadata add no keys (additive only).
    plain = oneshot_digest._window_email_from_details(
        'm2', {'threadId': 't', 'body': 'b'})
    assert 'attachment_extraction_status' not in plain


def test_the_bundle_is_in_the_inventory_and_on_every_checked_item():
    flyer = _email('g1', 'Fall concert',
                   'The fall concert is Thursday, Oct 29 at 7:00 PM.',
                   status='completed')
    flyer['pdf_extraction_failed'] = True
    parsed, _ = _build([_item()], [flyer])
    item = parsed['_simple_items'][0]
    assert item['evidence_complete'] is False
    assert item['attachment_failures'] == ['pdf_extraction_failed']
    inv = parsed['_simple_trace']['inventory'][0]
    assert inv['attachment_failures'] == ['pdf_extraction_failed']
    assert inv['evidence_complete'] is False and inv['truncated'] is False


# ------------------------------------------------------------ eligibility

def test_a_clean_letter_on_complete_evidence_is_eligible():
    parsed, _ = _build([_item()], [CONCERT])
    _render(parsed)
    assert parsed['_simple_eligibility'] == {'eligible': True, 'reasons': []}


def test_fresh_mail_with_a_failed_attachment_makes_the_letter_ineligible():
    flyer = dict(CONCERT, pdf_extraction_failed=True)
    parsed, _ = _build([_item()], [flyer])
    _render(parsed)
    elig = parsed['_simple_eligibility']
    assert elig['eligible'] is False
    assert any(r.startswith('source_evidence_incomplete') and 'g1' in r
               for r in elig['reasons'])


def test_unknown_evidence_also_makes_the_letter_ineligible():
    bare = _email('g1', 'Fall concert', CONCERT['body'], status=None)
    parsed, _ = _build([_item()], [bare])
    _render(parsed)
    reasons = parsed['_simple_eligibility']['reasons']
    assert reasons and 'unknown' in reasons[0]


def test_a_display_mismatch_or_no_items_makes_the_letter_ineligible():
    parsed, _ = _build([_item()], [CONCERT])
    html, _t, _s = _render(parsed)
    assert sl.ineligible_reasons(dict(
        parsed, _simple_audit={'mismatches': [{'kind': 'wrong_date'}]})) == [
        'display_mismatch: 1']
    empty, _ = _build([], [CONCERT])
    _render(empty)
    assert 'no_items' in empty['_simple_eligibility']['reasons']
    assert sl.ineligible_reasons({'error': 'boom'})[0].startswith(
        'build_error')


# ------------------------------------------- the source ledger (memory)

def _day_run(items, emails, fetch, previous, today):
    """One day's build; returns (parsed, client, the saved-run dict)."""
    client = _Client({'items': items})
    parsed = sl.build_simple_letter(
        _DB(), 'u1', 'mom@example.com', emails,
        [{'name': 'Lucie', 'grade': '2', 'school': 'ECFS'}], today,
        model='grok-4.6', fetch_original=fetch, client=client,
        previous_run=previous, parent_actions_list=[])
    _render(parsed)
    art = sl.build_artifact(parsed)
    art['user'], art['user_id'], art['today'] = 'mom@example.com', 'u1', today
    return parsed, client, art


INVITE = _email('inv1', 'Party invitation',
                'Please RSVP to the birthday party on Saturday, Nov 7 at '
                '2:00 PM.', sent='2026-10-20T15:00:00')
CONFIRM = _email('conf1', 'RSVP received',
                 'Thanks, your RSVP for the birthday party on Saturday, '
                 'Nov 7 is confirmed.', sent='2026-10-21T15:00:00')


def test_a_resolution_is_remembered_after_it_leaves_the_window():
    """Invitation on day 1; confirmation on day 2; on day 3 the confirmation
    has aged out of the window but the invitation has not. The ledger
    remembers the invitation was resolved and by which email, so the
    confirmation is fetched again and the model sees both."""
    rsvp = {'kind': 'todo', 'title': 'RSVP to the birthday party',
            'kid': 'Lucie', 'date': '2026-11-07', 'time': '', 'place': '',
            'note': '', 'email': 1, 'date_quote': 'on Saturday, Nov 7 at '
            '2:00 PM'}
    # Day 1: the invitation is the source; the to-do is open.
    p1, _c, run1 = _day_run([dict(rsvp)], [INVITE], lambda u, g: None, None,
                            '2026-10-20')
    ledger1 = run1['source_ledger']
    assert ledger1['inv1']['status'] == 'open'
    # Day 2: the confirmation arrives; the model marks the same to-do done
    # (the cited email is the confirmation).
    done = dict(rsvp, email=2, status='done',
                status_quote='your RSVP for the birthday party on Saturday, '
                             'Nov 7 is confirmed',
                date_quote='RSVP for the birthday party on Saturday, Nov 7',
                resolves=[1])
    p2, _c, run2 = _day_run([done], [INVITE, CONFIRM], lambda u, g: None,
                            run1, '2026-10-21')
    ledger2 = run2['source_ledger']
    assert p2['_simple_items'][0]['printed'] is False
    assert ledger2['conf1']['status'] == 'resolved'
    assert ledger2['inv1']['status'] == 'resolved'
    assert ledger2['inv1']['resolved_by'] == ['conf1']
    # Day 3: the window still holds the invitation, not the confirmation.
    fetched = []

    def fetch(_u, gid):
        fetched.append(gid)
        return dict(CONFIRM) if gid == 'conf1' else None

    p3, client3, run3 = _day_run([], [INVITE], fetch, run2, '2026-10-22')
    assert fetched == ['conf1']
    assert 'is confirmed' in client3.prompts[0]
    # An empty answer carries the ledger forward unchanged.
    assert run3['source_ledger'] == ledger2


def test_an_empty_or_failed_answer_never_overwrites_the_ledger():
    first, _c, run1 = _day_run([_item()], [CONCERT], lambda u, g: None, None,
                               '2026-10-21')
    ledger = run1['source_ledger']
    assert ledger['g1']['status'] == 'open'
    _p, _c, run2 = _day_run([], [CONCERT], lambda u, g: None, run1,
                            '2026-10-22')
    assert run2['source_ledger'] == ledger
    # A failed model call: the error run carries the previous ledger and
    # is never read back as a previous run.
    bad = sl.build_simple_letter(
        _DB(), 'u1', 'mom@example.com', [CONCERT], [], '2026-10-22',
        model='grok-4.6', fetch_original=lambda u, g: None,
        client=_Client(RuntimeError('down')), previous_run=run1,
        parent_actions_list=[])
    art = sl.build_artifact(bad)
    assert art['source_ledger'] == ledger and 'checked_items' not in art


def test_every_cited_source_is_recorded_printed_or_not():
    other = _email('g2', 'Raffle', 'Raffle tickets were due Friday, Oct 16. '
                   'This offer has expired.', sent='2026-10-14T15:00:00')
    over = _item(kind='todo', title='Buy raffle tickets', date='2026-10-16',
                 time='', place='', status='expired', email=1,
                 status_quote='This offer has expired',
                 date_quote='Raffle tickets were due Friday, Oct 16')
    # Oldest thread first: the raffle mail is EMAIL 1, the concert EMAIL 2.
    parsed, _c, run = _day_run([_item(email=2), over], [CONCERT, other],
                               lambda u, g: None, None, '2026-10-23')
    printed = [i['printed'] for i in parsed['_simple_items']]
    assert printed == [True, False]
    ledger = run['source_ledger']
    assert set(ledger) == {'g1', 'g2'}
    assert ledger['g1']['status'] == 'open'
    assert ledger['g2']['status'] == 'resolved'
    assert ledger['g2']['resolved_by'] == ['g2']
    e = ledger['g1']
    assert e['first_seen'] == '2026-10-23' == e['last_seen']
    assert e['subject'] == 'Fall concert' and e['titles']


def test_a_failed_fetch_is_retried_then_cleared_or_dropped():
    saved = {'today': '2026-10-21', 'user': 'mom@example.com',
             'user_id': 'u1', 'checked_items': [],
             'source_ledger': {'memA1111': {
                 'first_seen': '2026-10-19', 'last_seen': '2026-10-20',
                 'status': 'open', 'resolved_by': [], 'fetch_failures': 0,
                 'first_failure': '', 'titles': [], 'thread': '',
                 'subject': 'Old'}}}
    answer = [_item(email=1)]
    # Day 2: the fetch fails; the entry stays, with one failure.
    _p, _c, run2 = _day_run(answer, [CONCERT], lambda u, g: None, saved,
                            '2026-10-22')
    e = run2['source_ledger']['memA1111']
    assert e['fetch_failures'] == 1 and e['first_failure'] == '2026-10-22'
    assert run2['memory']['fetch_failed'] == ['memA1111']
    # Day 3: it is retried and this time it comes back; failures clear.
    ok = lambda u, g: dict(_email(g, 'Old', 'Old note'))  # noqa: E731
    _p, _c, run3 = _day_run(answer, [CONCERT], ok, run2, '2026-10-23')
    e = run3['source_ledger']['memA1111']
    assert e['fetch_failures'] == 0 and e['first_failure'] == ''
    assert run3['memory']['fetch_ok'] == ['memA1111']
    # An OPEN source that keeps failing is an unresolved obligation: it
    # survives the retry limit, stays in the plan, and every run that
    # cannot read it is ineligible (Astra, Oct 24).
    run = saved
    for day in ('2026-10-22', '2026-10-23', '2026-10-24', '2026-10-25'):
        p, _c, run = _day_run(answer, [CONCERT], lambda u, g: None, run,
                              day)
        assert 'memory_unavailable: 1' in p['_simple_eligibility'][
            'reasons']
    assert run['source_ledger']['memA1111']['fetch_failures'] == 4
    assert 'memA1111' in sl.memory_plan(run['source_ledger'], set(),
                                        '2026-10-26')
    # A RESOLVED source we cannot read is missing evidence too (Astra, Oct
    # 24, 7:54pm ET): the candidate's closure never lets it drop, however
    # many failures or days. Only a successful read clears the record.
    gone = {'memX': dict(saved['source_ledger']['memA1111'],
                         status='resolved', fetch_failures=3,
                         first_failure='2026-10-21')}
    assert 'memX' in sl.update_ledger(gone, [], {}, '2026-10-23')
    stale = {'memX': dict(saved['source_ledger']['memA1111'],
                          status='resolved', fetch_failures=1,
                          first_failure='2026-09-01',
                          last_seen='2026-08-20')}
    kept = sl.update_ledger(stale, [], {}, '2026-10-23')
    assert 'memX' in sl.memory_plan(kept, set(), '2026-10-23')
    # A source that fetched fine and nobody cites still ages out.
    fine = {'memY': dict(saved['source_ledger']['memA1111'],
                         status='resolved', fetch_failures=0,
                         last_seen='2026-08-20')}
    assert sl.update_ledger(fine, [], {}, '2026-10-23') == {}


def test_a_wrongly_closed_source_that_goes_missing_keeps_blocking():
    """Astra's sequence: the candidate wrongly closes a form, then the
    original becomes unreadable. Every later day stays ineligible, also
    after three failures, while another item is still printed."""
    both, fee, form = _fee_form_day1()
    _p, _c, run1 = _day_run([dict(form)], [both], lambda u, g: None, None,
                            '2026-10-20')
    got = _email('got1', 'Form received', 'We received your museum '
                 'permission form for the trip on October 28.',
                 sent='2026-10-21T15:00:00')
    wrong = dict(form, email=2, status='done', resolves=[1],
                 status_quote='We received your museum permission form',
                 date_quote='the trip on October 28')
    fetch = lambda u, g: dict(both) if g == 'both1' else None  # noqa: E731
    _p, _c, run = _day_run([wrong], [got], fetch, run1, '2026-10-21')
    assert run['source_ledger']['both1']['status'] == 'resolved'
    for day in ('2026-10-22', '2026-10-23', '2026-10-24', '2026-10-25'):
        p, _c, run = _day_run([_item()], [CONCERT, got],
                              lambda u, g: None, run, day)
        assert any(r.startswith('memory_unavailable') for r in
                   p['_simple_eligibility']['reasons']), day
    assert 'both1' in run['source_ledger']


def test_memory_plan_wants_open_sources_failures_and_resolvers_newest_first():
    ledger = {
        'open1': {'status': 'open', 'last_seen': '2026-10-20'},
        'open2': {'status': 'open', 'last_seen': '2026-10-22'},
        'done1': {'status': 'resolved', 'last_seen': '2026-10-21',
                  'resolved_by': ['res1']},
        'res1': {'status': 'resolved', 'last_seen': '2026-10-21',
                 'resolved_by': []},
        'oldres': {'status': 'resolved', 'last_seen': '2026-08-01',
                   'resolved_by': ['gone']},
        'bad1': {'status': 'resolved', 'last_seen': '2026-10-19',
                 'fetch_failures': 1},
        'sms-1': {'status': 'open', 'last_seen': '2026-10-22'},
    }
    plan = sl.memory_plan(ledger, {'open1'}, '2026-10-23')
    # Open and failing sources first; then a source resolved in the last 21
    # days AND its resolver, so the original is reread beside its receipt.
    assert plan == ['open2', 'bad1', 'done1', 'res1']
    assert sl.memory_plan(ledger, set(), '2026-10-23', limit=2) == [
        'open2', 'open1']
    assert 'gone' not in plan and 'oldres' not in plan


def test_a_run_saved_before_the_ledger_existed_still_has_memory():
    legacy = _saved_run(('memA1111', 'memB2222'))
    ledger, titles = sl.ledger_from_run(legacy, TODAY)
    assert sorted(ledger) == ['memA1111', 'memB2222']
    assert all(e['status'] == 'open' for e in ledger.values())
    assert titles == ['Remembered 0', 'Remembered 1']


# --- Astra's third review ---------------------------------------------------

def test_a_row_citing_no_email_is_an_ineligible_unresolved_citation():
    """The concert is real; 'Register for robotics club' cites EMAIL 999,
    which does not exist. The row is kept for the record, with nothing
    claimed, and the letter cannot count."""
    ghost = {'kind': 'todo', 'title': 'Register for robotics club',
             'kid': '', 'date': '', 'time': '', 'place': '', 'note': '',
             'email': 999, 'date_quote': ''}
    parsed, _ = _build([_item(), ghost], [CONCERT])
    _render(parsed)
    it = parsed['_simple_items'][1]
    assert it['citation'] == 'unresolved' and it['gmail_id'] == ''
    assert parsed['_simple_stats']['unresolved_citation'] == 1
    elig = parsed['_simple_eligibility']
    assert elig['eligible'] is False
    assert 'unresolved_citation: 1' in elig['reasons']


def test_an_unread_uncited_flyer_makes_the_letter_ineligible():
    """No row cites the flyer, but its PDF could not be read: an obligation
    in it could be missing, so the letter is not fully checked."""
    flyer = dict(_email('g2', 'Flyer', 'See the attached flyer',
                        sent='2026-10-19T15:00:00'),
                 pdf_extraction_failed=True)
    parsed, _ = _build([_item(email=2)], [CONCERT, flyer])
    _render(parsed)
    assert parsed['_simple_items'][0]['gmail_id'] == 'g1'
    reasons = parsed['_simple_eligibility']['reasons']
    assert any(r.startswith('source_evidence_incomplete') and 'g2' in r
               for r in reasons)


def test_an_unfetched_memory_source_makes_the_letter_ineligible():
    saved = {'today': '2026-10-21', 'user': 'mom@example.com',
             'user_id': 'u1', 'checked_items': [],
             'source_ledger': {'memA1111': {
                 'first_seen': '2026-10-19', 'last_seen': '2026-10-20',
                 'status': 'open', 'resolved_by': [], 'fetch_failures': 0,
                 'first_failure': '', 'titles': [], 'thread': '',
                 'subject': 'Old'}}}
    parsed, _c, run = _day_run([_item()], [CONCERT], lambda u, g: None,
                               saved, '2026-10-22')
    assert parsed['_simple_stats']['memory_unread'] == 1
    assert run['memory']['unread'] == ['memA1111']
    assert 'memory_unavailable: 1' in parsed['_simple_eligibility'][
        'reasons']


SCHOOL_FEES = _email('fee1', 'Weekly school newsletter',
                     'Reminder: pay annual school fees by Friday, Oct 30.',
                     sent='2026-10-20T15:00:00', thread='news')
SLIP_DONE = _email('slip1', 'Re: Weekly school newsletter',
                   'Thanks, we received your museum permission slip for '
                   'the trip on Tuesday, Oct 27.',
                   sent='2026-10-21T15:00:00', thread='news')
FEE_ITEM = {'kind': 'todo', 'title': 'Pay annual school fees', 'kid': '',
            'date': '2026-10-30', 'time': '', 'place': '', 'note': '',
            'email': 1, 'date_quote': 'pay annual school fees by Friday, '
            'Oct 30'}
SLIP_ITEM = {'kind': 'todo', 'title': 'Return museum permission slip',
             'kid': '', 'date': '2026-10-27', 'time': '', 'place': '',
             'note': '', 'email': 2, 'status': 'done',
             'status_quote': 'we received your museum permission slip',
             'date_quote': 'the trip on Tuesday, Oct 27'}


def test_a_shared_thread_never_retires_another_obligation():
    """Fees and a permission slip on one newsletter thread: confirming the
    slip proves nothing about the fees, which stay open and are fetched
    again tomorrow."""
    _p1, _c, run1 = _day_run([dict(FEE_ITEM)], [SCHOOL_FEES],
                             lambda u, g: None, None, '2026-10-20')
    assert run1['source_ledger']['fee1']['thread'] == run1[
        'source_ledger']['fee1']['thread'] != ''
    # Day 2: the window holds only the slip confirmation; the model reports
    # only the slip, done.
    slip = dict(SLIP_ITEM, email=1)
    _p2, _c, run2 = _day_run([slip], [SLIP_DONE], lambda u, g: None, run1,
                             '2026-10-21')
    ledger = run2['source_ledger']
    assert ledger['slip1']['status'] == 'resolved'
    assert ledger['fee1']['status'] == 'open'
    assert ledger['fee1']['resolved_by'] == []
    assert 'fee1' in sl.memory_plan(ledger, set(), '2026-10-22')


def test_only_an_explicit_link_to_a_shown_email_retires_it():
    _p1, _c, run1 = _day_run([dict(FEE_ITEM)], [SCHOOL_FEES],
                             lambda u, g: None, None, '2026-10-20')
    # The AI links the slip to EMAIL 1 (the fees mail): linked, so the fee
    # source is retired, and the slip is recorded as its resolver.
    linked = dict(SLIP_ITEM, resolves=[1, 2, 999])
    parsed, _c, run2 = _day_run([dict(FEE_ITEM), linked],
                                [SCHOOL_FEES, SLIP_DONE],
                                lambda u, g: None, run1, '2026-10-21')
    # Its own email and an email it was never shown are never links.
    assert parsed['_simple_items'][1]['resolves_ids'] == ['fee1']
    # The fees item itself still cites fee1 as current, so it stays open.
    assert run2['source_ledger']['fee1']['status'] == 'open'
    # Even linked, the slip's receipt settles the SLIP, not the fee the
    # fees email asked for: the link is recorded, the fee stays owed.
    only_slip, _c, run3 = _day_run([linked], [SCHOOL_FEES, SLIP_DONE],
                                   lambda u, g: None, run1, '2026-10-21')
    assert run3['source_ledger']['fee1']['status'] == 'open'
    assert run3['source_ledger']['fee1']['resolved_by'] == ['slip1']
    # A receipt for the fee itself, linked back, does retire it.
    paid = _email('paid1', 'Payment received', 'We received your payment: '
                  'annual school fees paid in full.',
                  sent='2026-10-22T15:00:00')
    fee_done = dict(FEE_ITEM, email=2, status='done', resolves=[1],
                    status_quote='annual school fees paid in full',
                    date_quote='')
    _p, _c, run4 = _day_run([fee_done], [SCHOOL_FEES, paid],
                            lambda u, g: None, run1, '2026-10-22')
    assert run4['source_ledger']['fee1']['status'] == 'resolved'
    assert run4['source_ledger']['fee1']['resolved_by'] == ['paid1']


# --- Astra's fourth review (Notion, Oct 24) ---------------------------------

FORM = _email('form1', 'Museum trip', 'Please return the museum permission '
              'form by October 28.', sent='2026-10-21T15:00:00')


def test_a_deadline_quote_never_proves_a_task_is_done():
    """The model marks the form done but quotes only the deadline: the
    status is not proven, so the form stays in the letter."""
    claim = {'kind': 'todo', 'title': 'Return museum permission form',
             'kid': '', 'date': '2026-10-28', 'time': '', 'place': '',
             'note': '', 'email': 1, 'status': 'done',
             'date_quote': 'return the museum permission form by October 28'}
    parsed, _ = _build([claim], [FORM])
    it = parsed['_simple_items'][0]
    assert it['status_proven'] is False and it['printed'] is True
    # The same claim with the email's own words for "done" is proven.
    receipt = _email('form1', 'Museum trip', 'We received your museum '
                     'permission form. Trip is October 28.',
                     sent='2026-10-21T15:00:00')
    proven = dict(claim, status_quote='We received your museum permission '
                  'form', date_quote='Trip is October 28')
    parsed, _ = _build([proven], [receipt])
    assert parsed['_simple_items'][0]['status_proven'] is True
    assert parsed['_simple_items'][0]['printed'] is False


def test_one_receipt_never_retires_an_email_that_asked_for_two_things():
    both = _email('both1', 'Trip and fees', 'Please pay the class fee by '
                  'Friday, Oct 30 and return the museum permission form by '
                  'October 28.', sent='2026-10-20T15:00:00')
    got = _email('got1', 'Form received', 'We received your museum '
                 'permission form for the trip on October 28.',
                 sent='2026-10-21T15:00:00')
    fee = {'kind': 'todo', 'title': 'Pay class fee', 'kid': '',
           'date': '2026-10-30', 'time': '', 'place': '', 'note': '',
           'email': 1, 'date_quote': 'pay the class fee by Friday, Oct 30'}
    form = {'kind': 'todo', 'title': 'Return museum permission form',
            'kid': '', 'date': '2026-10-28', 'time': '', 'place': '',
            'note': '', 'email': 1,
            'date_quote': 'return the museum permission form by October 28'}
    _p, _c, run1 = _day_run([fee, form], [both], lambda u, g: None, None,
                            '2026-10-20')
    assert len(run1['source_ledger']['both1']['open_titles']) == 2
    # Day 2: only the receipt is in the window; the original is fetched
    # from memory (EMAIL 1, older), the receipt is EMAIL 2, and the model
    # reports only the form, linked back to the original.
    done = dict(form, email=2, status='done', resolves=[1],
                status_quote='We received your museum permission form',
                date_quote='the trip on October 28')
    fetch = lambda u, g: dict(both) if g == 'both1' else None  # noqa: E731
    _p, _c, run2 = _day_run([done], [got], fetch, run1, '2026-10-21')
    ledger = run2['source_ledger']
    assert ledger['both1']['status'] == 'open'
    assert ledger['both1']['resolved_by'] == ['got1']
    assert 'both1' in sl.memory_plan(ledger, {'got1'}, '2026-10-22')
    # An email that asked for exactly one thing IS retired by its link.
    one = {'only1': {'first_seen': '2026-10-20', 'last_seen': '2026-10-20',
                     'status': 'open', 'resolved_by': [],
                     'fetch_failures': 0, 'first_failure': '',
                     'titles': ['form museum permission return'],
                     'open_titles': ['|form museum permission return'],
                     'thread': '', 'subject': 'Form'}}
    numbered = {1: {'id': 'got1', 'email': got}}
    item = {'gmail_id': 'got1', 'title': 'Return museum permission form',
            'status': 'done', 'status_proven': True, 'kind': 'todo',
            'resolves_ids': ['only1'], 'date': '2026-10-28'}
    after = sl.update_ledger(one, [item], numbered, '2026-10-21')
    assert after['only1']['status'] == 'resolved'


# --- Astra's fifth review (Notion, Oct 24, 9:21am ET) -----------------------

def _fee_form_day1():
    both = _email('both1', 'Trip and fees', 'Please pay the class fee by '
                  'Friday, Oct 30 and return the museum permission form by '
                  'October 28.', sent='2026-10-20T15:00:00')
    fee = {'kind': 'todo', 'title': 'Pay class fee', 'kid': '',
           'date': '2026-10-30', 'time': '', 'place': '', 'note': '',
           'email': 1, 'date_quote': 'pay the class fee by Friday, Oct 30'}
    form = {'kind': 'todo', 'title': 'Return museum permission form',
            'kid': '', 'date': '2026-10-28', 'time': '', 'place': '',
            'note': '', 'email': 1,
            'date_quote': 'return the museum permission form by October 28'}
    return both, fee, form


def test_an_obligation_the_letter_forgot_today_is_still_remembered():
    """Day 1 lists the fee and the form; day 2 mentions only the form; day 3
    a real receipt closes the form. The fee is still owed, so the original
    email stays open and in the next plan."""
    both, fee, form = _fee_form_day1()
    _p, _c, run1 = _day_run([fee, form], [both], lambda u, g: None, None,
                            '2026-10-20')
    _p, _c, run2 = _day_run([dict(form)], [both], lambda u, g: None, run1,
                            '2026-10-21')
    assert len(run2['source_ledger']['both1']['open_titles']) == 2
    got = _email('got1', 'Form received', 'We received your museum '
                 'permission form for the trip on October 28.',
                 sent='2026-10-22T15:00:00')
    done = dict(form, email=2, status='done', resolves=[1],
                status_quote='We received your museum permission form',
                date_quote='the trip on October 28')
    fetch = lambda u, g: dict(both) if g == 'both1' else None  # noqa: E731
    _p, _c, run3 = _day_run([done], [got], fetch, run2, '2026-10-22')
    ledger = run3['source_ledger']
    assert ledger['both1']['status'] == 'open'
    assert ledger['both1']['open_titles'] == ['|class fee pay']
    assert 'both1' in sl.memory_plan(ledger, {'got1'}, '2026-10-23')


def test_the_same_task_for_two_children_is_two_obligations():
    shared = _email('kids1', 'Forms', 'Please return the museum permission '
                    'forms for Lucie and Jack by October 28.',
                    sent='2026-10-20T15:00:00')
    base = {'kind': 'todo', 'title': 'Return museum permission form',
            'date': '2026-10-28', 'time': '', 'place': '', 'note': '',
            'email': 1, 'date_quote': 'Lucie and Jack by October 28'}
    lucie, jack = dict(base, kid='Lucie'), dict(base, kid='Jack')
    _p, _c, run1 = _day_run([lucie, jack], [shared], lambda u, g: None,
                            None, '2026-10-20')
    assert len(run1['source_ledger']['kids1']['open_titles']) == 2
    got = _email('lucie1', 'Form received', "We received Lucie's museum "
                 'permission form for October 28.',
                 sent='2026-10-21T15:00:00')
    done = dict(lucie, email=2, status='done', resolves=[1],
                status_quote="We received Lucie's museum permission form",
                date_quote='permission form for October 28')
    fetch = lambda u, g: dict(shared) if g == 'kids1' else None  # noqa: E731
    _p, _c, run2 = _day_run([done], [got], fetch, run1, '2026-10-21')
    e = run2['source_ledger']['kids1']
    assert e['status'] == 'open'
    assert e['open_titles'] == ['jack|form museum permission return']



# --- Astra's sixth review (Notion, Oct 24, 5:20pm ET) -----------------------

def test_a_repeated_receipt_never_closes_what_it_left_open():
    """Day 1 fee + form; day 2 the form receipt closes the form and leaves
    the fee; day 3 the SAME receipt is read again (and linked again). The
    fee stays owed and the original stays in the plan."""
    both, fee, form = _fee_form_day1()
    _p, _c, run1 = _day_run([fee, form], [both], lambda u, g: None, None,
                            '2026-10-20')
    got = _email('got1', 'Form received', 'We received your museum '
                 'permission form for the trip on October 28.',
                 sent='2026-10-21T15:00:00')
    done = dict(form, email=2, status='done', resolves=[1],
                status_quote='We received your museum permission form',
                date_quote='the trip on October 28')
    fetch = lambda u, g: dict(both) if g == 'both1' else None  # noqa: E731
    _p, _c, run2 = _day_run([done], [got], fetch, run1, '2026-10-21')
    assert run2['source_ledger']['both1']['open_titles'] == [
        '|class fee pay']
    # Day 3: the receipt again, in the window again, linked again. The
    # model's receipt item uses other words, so it matches nothing.
    again = dict(done, title='Museum form received')
    _p, _c, run3 = _day_run([again], [got], fetch, run2, '2026-10-22')
    e = run3['source_ledger']['both1']
    assert e['status'] == 'open' and e['open_titles'] == ['|class fee pay']
    assert 'both1' in sl.memory_plan(run3['source_ledger'], {'got1'},
                                     '2026-10-23')


def test_a_repeated_receipt_for_one_child_never_closes_the_other():
    shared = _email('kids1', 'Forms', 'Please return the museum permission '
                    'forms for Lucie and Jack by October 28.',
                    sent='2026-10-20T15:00:00')
    base = {'kind': 'todo', 'title': 'Return museum permission form',
            'date': '2026-10-28', 'time': '', 'place': '', 'note': '',
            'email': 1, 'date_quote': 'Lucie and Jack by October 28'}
    lucie, jack = dict(base, kid='Lucie'), dict(base, kid='Jack')
    _p, _c, run1 = _day_run([lucie, jack], [shared], lambda u, g: None,
                            None, '2026-10-20')
    got = _email('lucie1', 'Form received', "We received Lucie's museum "
                 'permission form for October 28.',
                 sent='2026-10-21T15:00:00')
    done = dict(lucie, email=2, status='done', resolves=[1],
                status_quote="We received Lucie's museum permission form",
                date_quote='permission form for October 28')
    fetch = lambda u, g: dict(shared) if g == 'kids1' else None  # noqa: E731
    _p, _c, run2 = _day_run([done], [got], fetch, run1, '2026-10-21')
    _p, _c, run3 = _day_run([dict(done, title='Form received')], [got],
                            fetch, run2, '2026-10-22')
    e = run3['source_ledger']['kids1']
    assert e['status'] == 'open'
    assert e['open_titles'] == ['jack|form museum permission return']


def test_a_closed_source_is_reread_beside_its_receipt_for_21_days():
    """A closure is not final at once: for 21 days the original is fetched
    with its receipt, so the AI can reopen a wrong closure and the judge
    still sees the evidence."""
    ledger = {
        'orig1': {'status': 'resolved', 'last_seen': '2026-10-20',
                  'resolved_on': '2026-10-21', 'resolved_by': ['rcpt1']},
        'rcpt1': {'status': 'resolved', 'last_seen': '2026-10-21',
                  'resolved_by': ['rcpt1']},
        'old1': {'status': 'resolved', 'last_seen': '2026-09-01',
                 'resolved_on': '2026-09-02', 'resolved_by': ['oldr']},
    }
    plan = sl.memory_plan(ledger, set(), '2026-10-30')
    assert 'orig1' in plan and 'rcpt1' in plan
    assert 'old1' not in plan and 'oldr' not in plan



def test_replaying_the_identical_completion_is_a_no_op():
    """Astra's exact repro (PR review, Oct 24): day 3 returns the IDENTICAL
    receipt item and link with the original fetched again. The fee stays."""
    both, fee, form = _fee_form_day1()
    _p, _c, run1 = _day_run([fee, form], [both], lambda u, g: None, None,
                            '2026-10-20')
    got = _email('got1', 'Form received', 'We received your museum '
                 'permission form for the trip on October 28.',
                 sent='2026-10-21T15:00:00')
    done = dict(form, email=2, status='done', resolves=[1],
                status_quote='We received your museum permission form',
                date_quote='the trip on October 28')
    fetch = lambda u, g: dict(both) if g == 'both1' else None  # noqa: E731
    _p, _c, run2 = _day_run([dict(done)], [got], fetch, run1, '2026-10-21')
    _p, _c, run3 = _day_run([dict(done)], [got], fetch, run2, '2026-10-22')
    e = run3['source_ledger']['both1']
    assert e['status'] == 'open' and e['open_titles'] == ['|class fee pay']
    assert sl.memory_plan(run3['source_ledger'], {'got1'},
                          '2026-10-23')[0] == 'both1'


def test_a_new_receipt_with_other_words_never_closes_the_last_task():
    """The count of what remains never decides which task a receipt
    settles: after the form is closed, a DIFFERENT receipt worded
    differently does not close the fee."""
    ledger = {'both1': {'first_seen': '2026-10-20', 'last_seen': '2026-10-21',
                        'status': 'open', 'resolved_by': ['got1'],
                        'fetch_failures': 0, 'first_failure': '',
                        'titles': [], 'open_titles': ['|class fee pay'],
                        'thread': '', 'subject': 'Trip and fees'}}
    other = _email('got2', 'Thanks', 'Thanks, all set for the trip.')
    item = {'gmail_id': 'got2', 'title': 'Trip paperwork complete',
            'kid': '', 'status': 'done', 'status_proven': True,
            'kind': 'todo', 'resolves_ids': ['both1'], 'date': ''}
    after = sl.update_ledger(ledger, [item], {1: {'id': 'got2',
                                                  'email': other}},
                             '2026-10-22')
    assert after['both1']['status'] == 'open'
    assert after['both1']['open_titles'] == ['|class fee pay']
