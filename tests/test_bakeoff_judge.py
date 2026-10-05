"""The writer bake-off judge, rebuilt 2026-10-05.

It reads the same mail window the writers did, grades each writer's draft
and final letter apart and blind, and every finding must carry a quote
that code finds in the email. Every test injects fakes: no network, no
model, no Gmail."""
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest as od

TODAY = '2026-10-03'
KIDS = [{'name': 'Jack', 'grade': '2', 'school': 'Riverside'}]


def _row(title, date='2026-10-04', kind='event', child='', time='',
         source_id='', detail=''):
    return {'title': title, 'day': date or 'no date', 'date': date,
            'kind': kind, 'role': 'todo' if kind == 'action' else 'event',
            'child': child, 'time': time, 'dated': bool(date),
            'detail': detail, 'source_id': source_id,
            '_raw': {'title': title, 'task': title, 'date': date,
                     'deadline': date, 'time': time, 'child': child}}


def _email(n, subject='', body='', sent='Sat, 03 Oct 2026 10:00:00 -0400',
           gid=None):
    gid = gid or f'g{n}'
    return {'id': gid, 'gmail_id': gid, 'subject': subject or f'Subject {n}',
            'sender': f'sender{n}@school.org', 'date': sent, 'body': body}


class _FakeJudge:
    """An Anthropic-shaped client that returns canned JSON per call."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []
        self.models = []
        self.messages = self

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        self.models.append(kw.get('model'))
        reply = self.replies.pop(0) if len(self.replies) > 1 else (
            self.replies[0])
        if isinstance(reply, Exception):
            raise reply
        block = type('B', (), {'text': reply})()
        return type('R', (), {'content': [block]})()


@pytest.fixture(autouse=True)
def _quiet_usage(monkeypatch):
    monkeypatch.setattr(od, '_log_oneshot_call', lambda *a, **k: None)


HOTEL_EMAIL = _email(1, subject='Paris plans', body=(
    'Please confirm the hotel concierge itinerary for Paris next week.'))


def _junk(row=2, **over):
    f = {'row': row, 'email': 1, 'why': 'adult travel',
         'quote': 'confirm the hotel concierge itinerary'}
    f.update(over)
    return f


def _entries(emails):
    return [od._judge_entry(e) for e in emails]


# --- 1. the judge reads what the writers read ---------------------------

def test_window_uses_the_writers_caps_not_1500_characters():
    body = ' '.join(f'word{i}' for i in range(900))  # ~6,000 characters
    em = _email(1, body=body + ' ENDMARK')
    assert len(body) > 1500
    entries, dropped, _info = od.build_judge_window([em], KIDS)
    block = od._judge_email_block(entries)
    assert 'word899' in block and dropped == []
    # A cap the planner stamped on an email is honoured, never raised.
    capped = dict(em, _writer_body_cap=400)
    assert len(od._judge_entry(capped)['text']) < 450
    assert len(od._judge_entry(em)['text']) > 1500


def test_overflow_keeps_cited_emails_and_drops_the_least_relevant(capsys):
    emails = [
        _email(1, subject='Jack picture day', body='Jack ' + 'a ' * 300),
        _email(2, subject='Town newsletter', body='parks ' * 300),
        _email(3, subject='Jack soccer practice', body='Jack ' + 'b ' * 300),
        _email(4, subject='Coupons', body='sale ' * 300),
    ]
    sizes = [od._judge_entry(e)['size'] for e in emails]
    # Room for the cited email plus one other: the most kid-relevant.
    entries, dropped, _info = od.build_judge_window(
        emails, KIDS, cited_ids=['g4'], budget=sizes[3] + max(
            sizes[0], sizes[2]) + 10)
    kept = [e['em']['subject'] for e in entries]
    assert 'Coupons' in kept                      # cited: always stays
    assert 'Town newsletter' in dropped           # least relevant goes
    assert len(kept) == 2 and len(dropped) == 2
    out = capsys.readouterr().out
    assert '[writer-bakeoff-judge] window dropped=2' in out
    assert 'Town newsletter' in out


# --- 2. carried rows get their original email ---------------------------

def test_carried_original_is_fetched_by_id_and_skips_texts_and_uploads():
    asked = []

    def fake(uid, sid):
        asked.append((uid, sid))
        return {'gmail_id': sid, 'subject': 'Old camp mail',
                'sender': 'camp@x.org', 'date': 'Mon, 28 Sep 2026 09:00:00 +0000',
                'body': 'Camp starts July 6.', 'received_at': '1',
                'source_timestamp': '2026-09-28T09:00:00Z'}

    out = od.fetch_carried_emails(
        'u1', ['sms-1', 'upload-2', 'fwd-3', 'abc123', ''], fake)
    assert asked == [('u1', 'abc123')]
    assert out[0]['gmail_id'] == 'abc123' and out[0]['_carried'] is True
    assert out[0]['subject'] == 'Old camp mail'
    assert 'Camp starts July 6.' in od._judge_email_text(out[0])


def test_carried_fetch_is_bounded_in_count_and_time_and_never_raises(
        monkeypatch):
    monkeypatch.setattr(od, 'JUDGE_CARRIED_MAX_FETCHES', 3)
    calls = []

    def boom(uid, sid):
        calls.append(sid)
        raise RuntimeError('gmail is down')

    assert od.fetch_carried_emails(
        'u1', [f'id{i}' for i in range(10)], boom) == []
    assert len(calls) == 3                          # stops at the cap
    monkeypatch.setattr(od, 'JUDGE_CARRIED_SECONDS', 0)
    calls.clear()
    od.fetch_carried_emails('u1', ['a', 'b'], boom)
    assert calls == []                              # out of time: no fetch


def test_a_carried_row_reaches_the_judge_as_numbered_older_mail():
    letters = {'a:final': [_row('Camp week', source_id='old1')],
               'b:final': [_row('Camp week', source_id='old1')]}
    judge = _FakeJudge('{"letters": {}}')
    fetched = []

    def fake(uid, sid):
        fetched.append(sid)
        return {'gmail_id': sid, 'subject': 'Camp week sign-up',
                'sender': 'c@x.org', 'date': 'Mon, 28 Sep 2026 09:00:00 +0000',
                'body': 'Camp week is July 6.'}

    out = od.bakeoff_judge(
        'a@b.com', [_email(1, 'Picture day')], KIDS, letters,
        today_iso=TODAY, vendor='anthropic', client_for=lambda v: judge,
        fetch_original=fake, user_id='u1', seeds=[1, 2])
    assert fetched == ['old1']
    assert out['window']['carried_fetched'] == 1
    assert 'EMAIL 2 (sent 2026-09-28) [older mail' in judge.prompts[0]
    assert 'cites EMAIL 2' in judge.prompts[0]


# --- 3. today's date and stable numbers ---------------------------------

def test_prompt_states_todays_date_and_numbers_every_email_with_its_day():
    emails = [_email(n, f'Mail {n}', sent='Sat, 03 Oct 2026 10:00:00 -0400')
              for n in range(1, 8)]
    entries, _, _info = od.build_judge_window(emails, KIDS)
    prompt = od.bakeoff_judge_prompt(
        entries, KIDS, [('A', [_row('Picture day')])], TODAY)
    assert f'Today is {TODAY}' in prompt
    assert 'EMAIL 7 (sent 2026-10-03)' in prompt
    assert 'Jack' in prompt and 'LETTER A' in prompt


# --- 4. draft and final ---------------------------------------------------

def _persist_fake_db():
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': 'parent@example.com', 'display_name': 'Pat'}
    db.get_user_children.return_value = [{'name': 'Maya'}]
    db.get_open_action_items.return_value = []
    db.get_week_ahead_events.return_value = []
    return db


def _run_writer(monkeypatch, persist):
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    reply = json.dumps({'events': [{
        'title': 'Soccer practice', 'date': '2026-10-08', 'time': '16:00',
        'child': 'Maya', 'source_subject': 'Soccer'}], 'action_items': []})
    monkeypatch.setattr(
        od, '_messages_create',
        lambda _c, **kw: SimpleNamespace(
            content=[SimpleNamespace(type='text', text=reply)], usage=None))
    emails = [{'id': 'm1', 'gmail_id': 'm1', 'subject': 'Soccer',
               'body': 'Soccer practice Thursday', 'sender': 'a@b.c'}]
    return od.run_oneshot_digest(
        _persist_fake_db(), 'u1', emails=emails, persist=persist,
        as_of='2026-10-05', client=object())


def test_writer_draft_is_kept_on_a_shadow_run_and_never_on_a_live_one(
        monkeypatch):
    shadow = _run_writer(monkeypatch, persist=False)
    draft = shadow['_writer_draft']
    assert set(draft) == set(od._WRITER_DRAFT_KEYS)
    assert [e['title'] for e in draft['events']] == ['Soccer practice']
    live = _run_writer(monkeypatch, persist=True)
    assert '_writer_draft' not in live


def test_the_draft_is_a_copy_the_pipeline_cannot_edit(monkeypatch):
    shadow = _run_writer(monkeypatch, persist=False)
    shadow['events'].append({'title': 'added later'})
    shadow['events'][0]['title'] = 'rewritten later'
    assert [e['title'] for e in shadow['_writer_draft']['events']] == [
        'Soccer practice']


def test_the_draft_never_leaks_into_the_rendered_letter():
    db = MagicMock()
    db.get_user.return_value = {
        'id': 'u1', 'email': 'p@example.com', 'display_name': 'Pat',
        'timezone': 'America/New_York'}
    db.get_user_children.return_value = [{'name': 'Maya'}]
    parsed = {'summary': '', 'events': [{
        'title': 'Soccer practice', 'date': '2026-10-08 16:00',
        'time': '16:00', 'child': 'Maya'}], 'action_items': [],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        '_email_count': 1,
        '_writer_draft': {'events': [{'title': 'DRAFTONLYZZZ',
                                      'date': '2026-10-09'}]}}
    html, text, subject = od.render_oneshot_html(db, 'u1', parsed)
    assert 'DRAFTONLYZZZ' not in html + text + subject
    # Nothing outside the engine knows the key, so no store can read it.
    import glob
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in glob.glob(os.path.join(root, '*.py')):
        if os.path.basename(path) == 'oneshot_digest.py':
            continue
        with open(path, encoding='utf-8', errors='ignore') as fh:
            assert '_writer_draft' not in fh.read(), path


def test_final_rows_are_matched_back_to_the_parsed_row(monkeypatch):
    html_rows = [
        {'title': 'Riverside: Picture Day', 'child': 'Jack', 'time': '',
         'kind': 'event', 'dated': True, 'day': 'Sat, Oct 4',
         '_raw': {}},
        {'title': 'Pay club dues', 'child': '', 'time': '', 'kind': 'action',
         'dated': True, 'day': 'Tomorrow', '_raw': {}},
        {'title': 'Something the renderer added', 'child': '', 'time': '',
         'kind': 'event', 'dated': False, 'day': '', '_raw': {}}]
    parsed = {
        'events': [{'title': 'Picture Day', 'date': '2026-10-04 09:00',
                    'description': 'Order forms due Friday',
                    'gmail_id': 'g9', 'child': 'Jack'}],
        'action_items': [{'task': 'Pay club dues', 'deadline': '2026-10-04',
                          'source_subject': 'Club dues'}]}
    emails = [_email(1, 'Club dues', gid='gdues')]
    rows = od.bakeoff_final_rows(
        '<html>', parsed, emails, TODAY, rows=html_rows)
    pic, dues, extra = rows
    assert (pic['date'], pic['role'], pic['source_id']) == (
        '2026-10-04', 'event', 'g9')
    assert pic['detail'] == 'Order forms due Friday'
    assert (dues['date'], dues['role'], dues['source_id']) == (
        '2026-10-04', 'todo', 'gdues')          # source by unique subject
    assert extra['detail'] == '' and extra['source_id'] == ''
    assert extra['date'] == ''                  # HTML-only fallback


def test_a_draft_row_carries_its_date_role_and_source():
    draft = {'events': [{'title': 'Ski lesson', 'date': '2027-01-09 08:00',
                         'child': 'Jack', 'gmail_id': 'g5',
                         'description': 'Lessons begin'}],
             'action_items': [{'task': 'Sign waiver', 'deadline': '2026-10-10',
                               'source_subject': 'Waivers'}]}
    rows = od.bakeoff_draft_rows(draft, [_email(1, 'Waivers', gid='gw')])
    ski, waiver = rows
    assert (ski['date'], ski['role'], ski['source_id']) == (
        '2027-01-09', 'event', 'g5')
    assert (waiver['date'], waiver['role'], waiver['source_id']) == (
        '2026-10-10', 'todo', 'gw')
    assert od.bakeoff_draft_rows(None) == []


# --- delivered letter is out of the vote ----------------------------------

class _DB:
    def get_user_children(self, uid):
        return KIDS

    def get_user(self, uid):
        return {'timezone': 'America/New_York'}

    def get_user_digest_history(self, uid, limit=1):
        return [{'digest_content': 'delivered-html'}]


def _bakeoff_with_fakes(monkeypatch, judge='auto'):
    monkeypatch.setattr(od, '_fetch_window_emails',
                        lambda *a, **k: [_email(1, 'Soccer')])
    monkeypatch.setattr(od, '_augment_gathered_emails',
                        lambda emails, **k: emails)
    monkeypatch.setattr(
        od, 'send_shadow_digest',
        lambda *a, **k: {'_shadow_html': 'x', 'events': [],
                         '_writer_draft': {'events': [
                             {'title': 'Soccer game', 'date': '2026-10-04'}]}})
    monkeypatch.setattr(od, 'bakeoff_rows',
                        lambda html: [_row('Soccer game')] if html else [])
    seen = {}

    def fake_judge(email, emails, children, letters, **kw):
        seen['letters'] = sorted(letters)
        seen['kw'] = kw
        return {'user': 'a', 'night': kw.get('today_iso')}

    monkeypatch.setattr(od, 'bakeoff_judge', fake_judge)
    saved = []
    monkeypatch.setattr(od, 'save_bakeoff_verdict',
                        lambda email, v: saved.append(v))
    od.run_writer_bakeoff(_DB(), 'u1', 'a@b.com', judge=judge)
    return seen, saved


def test_each_writer_gives_a_draft_and_a_final_and_delivered_is_not_judged(
        monkeypatch):
    seen, saved = _bakeoff_with_fakes(monkeypatch)
    expected = sorted(f'{m}:{part}' for m in od.WRITER_BAKEOFF_MODELS
                      for part in ('draft', 'final'))
    assert seen['letters'] == expected
    assert not any(n.startswith('delivered') for n in seen['letters'])
    assert seen['kw']['vendor'] == 'auto' and seen['kw']['user_id'] == 'u1'
    assert seen['kw']['today_iso']
    assert len(saved) == 1                       # the verdict is kept


def test_judge_off_skips_the_judge_entirely(monkeypatch):
    seen, saved = _bakeoff_with_fakes(monkeypatch, judge='off')
    assert seen == {} and saved == []
    seen, _ = _bakeoff_with_fakes(monkeypatch, judge=False)
    assert seen == {}
    seen, _ = _bakeoff_with_fakes(monkeypatch, judge='openai')
    assert seen['kw']['vendor'] == 'openai'


# --- blind, shuffled twice ------------------------------------------------

def _empty_reply():
    return json.dumps({'letters': {}})


def test_drafts_and_finals_are_judged_blind_in_two_different_shuffles():
    letters = {'grok-4.6:draft': [_row('Soccer game')],
               'grok-4.6:final': [_row('Soccer game')],
               'gpt-6.1-sol:final': [_row('Piano')]}
    judge = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge(
        'a@b.com', [_email(1)], KIDS, letters, today_iso=TODAY,
        vendor='anthropic', client_for=lambda v: judge, seeds=[3, 3])
    assert len(judge.prompts) == 2
    for prompt in judge.prompts:                  # nobody is named
        for word in ('grok', 'gpt', 'sol', 'draft', 'final', 'delivered'):
            assert word not in prompt.lower().replace('hold', '')
        assert prompt.count('LETTER ') == 3
    keys = [s['key'] for s in out['shuffles']]
    assert len(keys) == 2 and keys[0] != keys[1]  # two different lineups
    for key in keys:
        assert sorted(key.values()) == sorted(letters)
    assert out['judge_vendor'] == 'anthropic'
    assert out['judge_model'] == od.WRITER_JUDGE_MODEL
    assert out['judge_is_contestant'] is False


def test_each_shuffle_is_mapped_back_to_the_writer_that_wrote_it():
    letters = {'a:final': [_row('Soccer game'), _row('Hotel concierge')],
               'b:final': [_row('Soccer game')]}
    (_s1, order1), (_s2, order2) = od._shuffle_orders(list(letters), [5, 6])

    def reply_for(order):
        label = 'AB'[order.index('a:final')]
        return json.dumps({'letters': {label: {
            'junk': [_junk(2)], 'writing': 7}}})

    judge = _FakeJudge(reply_for(order1), reply_for(order2))
    out = od.bakeoff_judge(
        'a@b.com', [HOTEL_EMAIL], KIDS, letters, today_iso=TODAY,
        vendor='anthropic', client_for=lambda v: judge, seeds=[5, 6])
    for shuffle in out['shuffles']:
        assert [j['row'] for j in shuffle['grades']['a:final']['junk']] == [2]
        assert shuffle['grades']['b:final']['junk'] == []
        assert shuffle['grades']['a:final']['writing'] == 7


def test_shuffle_agree_says_whether_both_reads_chose_the_same_winner():
    letters = {'a:final': [_row('Hotel concierge')],
               'b:final': [_row('Hotel concierge')]}
    (_s1, o1), (_s2, o2) = od._shuffle_orders(list(letters), [1, 2])

    def reply(order, bad):
        label = 'AB'[order.index(bad)]
        return json.dumps({'letters': {label: {'junk': [_junk(1)]}}})

    same = _FakeJudge(reply(o1, 'b:final'), reply(o2, 'b:final'))
    out = od.bakeoff_judge('a@b.com', [HOTEL_EMAIL], KIDS, letters,
                           today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: same,
                           seeds=[1, 2])
    assert out['shuffle_agree'] is True
    assert [s['winner'] for s in out['shuffles']] == ['a:final'] * 2
    split = _FakeJudge(reply(o1, 'b:final'), reply(o2, 'a:final'))
    out = od.bakeoff_judge('a@b.com', [HOTEL_EMAIL], KIDS, letters,
                           today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: split,
                           seeds=[1, 2])
    assert out['shuffle_agree'] is False


def test_a_second_shuffle_that_fails_keeps_the_first():
    letters = {'a:final': [_row('x')], 'b:final': [_row('y')]}
    judge = _FakeJudge(_empty_reply(), 'not json')
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert len(out['shuffles']) == 1 and out['shuffle_errors']
    assert out['shuffle_agree'] is None
    first = _FakeJudge('no json here')
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: first)
    assert 'error' in out and 'shuffles' not in out


# --- verification: a claim code cannot prove is dropped ------------------

def _grade(raw, rows, emails, repeats=0):
    return od.grade_judged_letter(
        raw, rows, _entries(emails), TODAY, repeats)


def test_a_quote_that_is_not_in_the_email_is_dropped_and_counted():
    emails = [_email(1, body='Picture day is Saturday, October 10.')]
    rows = [_row('Picture day', date='2026-10-04')]
    good = {'row': 1, 'email': 1, 'quote': 'Picture day is Saturday, October 10',
            'letter_date': '2026-10-04', 'email_date': '2026-10-10',
            'role': 'event_day'}
    made_up = dict(good, quote='Picture day is moved to October 10 for sure')
    g = _grade({'wrong_date': [good, made_up]}, rows, emails)
    assert [f['email_date'] for f in g['wrong_date']] == ['2026-10-10']
    assert g['unverified']['wrong_date'] == 1
    short = dict(good, quote='Oct 10')
    assert _grade({'wrong_date': [short]}, rows, emails)['wrong_date'] == []


def test_a_date_the_quote_does_not_say_is_dropped():
    emails = [_email(1, body='Picture day is Saturday, October 10.')]
    rows = [_row('Picture day', date='2026-10-04')]
    claim = {'row': 1, 'email': 1, 'quote': 'Picture day is Saturday, October 10',
             'letter_date': '2026-10-04', 'email_date': '2026-10-17',
             'role': 'event_day'}                 # quote says the 10th
    g = _grade({'wrong_date': [claim]}, rows, emails)
    assert g['wrong_date'] == [] and g['unverified']['wrong_date'] == 1
    same = dict(claim, email_date='2026-10-04')   # no actual mismatch
    assert _grade({'wrong_date': [same]}, rows, emails)['wrong_date'] == []


def test_a_row_that_does_not_exist_or_shows_another_date_is_dropped():
    emails = [_email(1, body='Picture day is Saturday, October 10.')]
    rows = [_row('Picture day', date='2026-10-04')]
    base = {'row': 1, 'email': 1, 'quote': 'Picture day is Saturday, October 10',
            'letter_date': '2026-10-04', 'email_date': '2026-10-10',
            'role': 'event_day'}
    assert len(_grade({'wrong_date': [base]}, rows, emails)['wrong_date']) == 1
    for bad in (dict(base, row=2), dict(base, row=0), dict(base, email=9),
                dict(base, letter_date='2026-10-05'),
                dict(base, role='whenever')):
        g = _grade({'wrong_date': [bad]}, rows, emails)
        assert g['wrong_date'] == [] and g['unverified']['wrong_date'] == 1


def test_missing_and_wrong_kid_are_each_checked():
    emails = [_email(1, body='Lucie has a dentist visit on October 12.')]
    rows = [_row('Soccer game', child='Jack'), _row('Piano', child='Jack')]
    raw = {
        'missing': [
            {'email': 1, 'quote': 'Lucie has a dentist visit on October 12',
             'what': 'Lucie dentist visit'},
            {'email': 1, 'quote': 'a quote nobody ever wrote down',
             'what': 'Lucie dentist visit'},
            {'email': 1, 'quote': 'Lucie has a dentist visit on October 12',
             'what': 'Soccer game'}],            # the letter has it already
        'wrong_kid': [
            {'row': 1, 'email': 1,
             'quote': 'Lucie has a dentist visit', 'letter_kid': 'Jack',
             'right_kid': 'Lucie'},
            {'row': 7, 'email': 1, 'quote': 'Lucie has a dentist visit',
             'letter_kid': 'Jack', 'right_kid': 'Lucie'},
            {'row': 1, 'email': 1, 'quote': 'Lucie has a dentist visit',
             'letter_kid': 'Jack', 'right_kid': 'jack'},
            # The row is pilled Jack, not Mia: the judge misread the letter.
            {'row': 2, 'email': 1, 'quote': 'Lucie has a dentist visit',
             'letter_kid': 'Mia', 'right_kid': 'Lucie'}],
        'writing': 99}
    g = _grade(raw, rows, emails)
    assert [m['what'] for m in g['missing']] == ['Lucie dentist visit']
    assert g['unverified']['missing'] == 2
    assert [k['row'] for k in g['wrong_kid']] == [1]
    assert g['unverified']['wrong_kid'] == 3
    assert g['writing'] is None                  # out of range: ignored


ROSTER = [{'name': 'Jack Stone', 'grade': '2', 'activities': 'Rockets Baseball'},
          {'name': 'Lucie Stone', 'grade': '0', 'activities': 'Ballet'}]


def _kid_claim(quote, right='Jack', shown='Lucie', email_body=None):
    em = _email(1, body=email_body or quote)
    rows = [_row('Welcome picnic', child=shown)]
    f = {'row': 1, 'email': 1, 'quote': quote, 'letter_kid': shown,
         'right_kid': right}
    return od.grade_judged_letter(
        {'wrong_kid': [f]}, rows, _entries([em]), TODAY, 0, ROSTER)


def test_a_wrong_kid_claim_needs_the_quote_to_prove_the_right_kid():
    # Names the kid: proof.
    assert _kid_claim('Jack is signed up for the picnic')['wrong_kid']
    # Says nothing about who: no proof.
    g = _kid_claim('The picnic starts at noon on the lawn')
    assert g['wrong_kid'] == [] and g['unverified']['wrong_kid'] == 1
    # A grade only Jack has (Lucie is in kindergarten): proof.
    assert _kid_claim('Dear 2nd grade families, the picnic is Friday')[
        'wrong_kid']
    # A grade only Lucie has proves nothing about Jack.
    assert _kid_claim('Dear Kindergarten families, the picnic is Friday')[
        'wrong_kid'] == []
    # A parent-typed programme only Jack has: proof. A name must match as
    # a word, so "Jackson" does not name Jack.
    assert _kid_claim('Rockets Baseball picnic is Friday at noon')[
        'wrong_kid']
    assert _kid_claim('Jackson Elementary picnic Friday at noon')[
        'wrong_kid'] == []


def test_junk_needs_an_email_a_quote_a_shared_word_and_wording_that_proves_it():
    rows = [_row('Soccer game'), _row('Hotel concierge')]
    ok = _grade({'junk': [_junk(2)]}, rows, [HOTEL_EMAIL])
    assert [j['row'] for j in ok['junk']] == [2]
    assert ok['junk'][0]['proof']
    bad = {
        'no email': {'row': 2, 'why': 'adult'},
        'no quote': {'row': 2, 'email': 1, 'why': 'adult'},
        'quote not in the email': _junk(2, quote='book the Ritz hotel suite'),
        'no word shared with the row': _junk(
            1, quote='confirm the hotel concierge itinerary'),
        'row out of range': _junk(9),
    }
    for name, f in bad.items():
        g = _grade({'junk': [f]}, rows, [HOTEL_EMAIL])
        assert g['junk'] == [] and g['unverified']['junk'] == 1, name
    # Plain kid-looking wording is not proof, whatever the judge thinks.
    dentist = _email(1, body='Lucie has a dentist visit on October 12.')
    g = _grade({'junk': [_junk(1, quote='Lucie has a dentist visit',
                               why='boring')]},
               [_row('Dentist visit')], [dentist])
    assert g['junk'] == []


def test_a_marketing_sender_or_a_brand_pitch_is_proof_of_junk():
    promo = dict(_email(1, body='Big summer sale on strollers this weekend.'),
                 sender='deals@mg.babybrand.com')
    g = _grade({'junk': [_junk(1, quote='Big summer sale on strollers')]},
               [_row('Stroller sale')], [promo])
    assert g['junk'][0]['proof'] == 'marketing sender'
    pitch = _email(1, body='We would love a paid collab with you this fall.')
    g = _grade({'junk': [_junk(1, quote='a paid collab with you this fall')]},
               [_row('Paid collab this fall')], [pitch])
    assert len(g['junk']) == 1
    school = _email(1, body='Big summer sale on strollers this weekend.')
    g = _grade({'junk': [_junk(1, quote='Big summer sale on strollers')]},
               [_row('Stroller sale')], [school])
    assert g['junk'] == []                       # a school sender, no needle


def test_one_missing_item_quoted_twice_counts_once():
    em = _email(1, body=('Picture day is October 14 for all grades. '
                         'Order forms for picture day are due Friday. '
                         'Book fair opens October 20 in the library.'))
    rows = [_row('Soccer')]

    def miss(quote, what, email=1):
        return {'email': email, 'quote': quote, 'what': what}

    raw = {'missing': [
        miss('Picture day is October 14 for all grades', 'Picture day'),
        # Same email, overlapping quote, different words for it.
        miss('Picture day is October 14', 'School photos'),
        # Same thing by name, different part of the email.
        miss('Order forms for picture day are due Friday', 'Picture day'),
        miss('Book fair opens October 20 in the library', 'Book fair')]}
    g = od.grade_judged_letter(raw, rows, _entries([em]), TODAY, 0, KIDS)
    assert [m['what'] for m in g['missing']] == ['Picture day', 'Book fair']
    assert g['unverified']['missing'] == 0


def test_repeats_are_counted_by_code_not_by_the_judge():
    rows = [_row('Soccer practice', time='4 PM'),
            _row('Soccer practice', time='4 PM'),
            _row('Piano', date='2026-10-06')]
    assert od.bakeoff_repeat_count(rows, KIDS) == 1
    letters = {'a:final': rows, 'b:final': [_row('Piano')]}
    judge = _FakeJudge(json.dumps({'letters': {
        'A': {'repeats': ['nothing repeated']}, 'B': {}}}))
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    for s in out['shuffles']:
        assert s['grades']['a:final']['repeats'] == 1
        assert s['grades']['b:final']['repeats'] == 0


# --- the judge is a setting, and it goes on the books --------------------

def test_auto_falls_back_to_chatgpt_when_the_claude_account_is_disabled():
    letters = {'grok-4.6:final': [_row('a')], 'gpt-6.1-sol:final': [_row('b')]}
    claude = _FakeJudge(RuntimeError(
        'Error code: 400 - {"message": "This organization has been disabled."}'))
    chatgpt = _FakeJudge(_empty_reply())
    clients = {'anthropic': claude, 'openai': chatgpt}
    out = od.bakeoff_judge(
        'a@b.com', [], KIDS, letters, today_iso=TODAY, vendor='auto',
        client_for=lambda v: clients[v], seeds=[1, 2])
    assert out['judge_vendor'] == 'openai'
    assert len(claude.prompts) == 1               # asked once, then never
    assert len(chatgpt.prompts) == 2              # both shuffles
    assert chatgpt.models[0] == __import__('llm_client').check_openai_model()
    assert out['judge_is_contestant'] is True     # gpt-6.1-sol also wrote


def test_a_missing_claude_key_also_falls_back_and_claude_judging_is_clean():
    letters = {'grok-4.6:final': [_row('a')], 'gpt-6.1-sol:final': [_row('b')]}

    def clients(vendor):
        if vendor == 'anthropic':
            raise RuntimeError('no Claude key')
        return _FakeJudge(_empty_reply())

    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='auto', client_for=clients)
    assert out['judge_vendor'] == 'openai'
    ok = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='auto', client_for=lambda v: ok)
    assert out['judge_vendor'] == 'anthropic'
    assert out['judge_is_contestant'] is False


def test_an_explicit_vendor_never_falls_back_and_other_errors_do_not():
    letters = {'a:final': [_row('a')], 'b:final': [_row('b')]}
    disabled = RuntimeError('organization has been disabled')
    out = od.bakeoff_judge(
        'a@b.com', [], KIDS, letters, today_iso=TODAY, vendor='anthropic',
        client_for=lambda v: _FakeJudge(disabled))
    assert 'disabled' in out['error']
    called = []

    def clients(v):
        called.append(v)
        return _FakeJudge(RuntimeError('500 server error'))

    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='auto', client_for=clients)
    assert called == ['anthropic'] and 'error' in out


def test_the_judge_call_goes_on_the_books(monkeypatch):
    logged = []
    monkeypatch.setattr(od, '_log_oneshot_call',
                        lambda resp, caller, model, uid: logged.append(
                            (caller, model, uid)))
    letters = {'a:final': [_row('a')], 'b:final': [_row('b')]}
    od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                     vendor='anthropic', user_id='u7',
                     client_for=lambda v: _FakeJudge(_empty_reply()))
    assert logged == [('oneshot_digest.bakeoff_judge',
                       od.WRITER_JUDGE_MODEL, 'u7')] * 2


def test_the_judge_goes_through_the_one_wrapped_call(monkeypatch):
    seen = []
    real = od._messages_create
    monkeypatch.setattr(od, '_messages_create',
                        lambda c, **kw: seen.append(kw['max_tokens'])
                        or real(c, **kw))
    letters = {'a:final': [_row('a')], 'b:final': [_row('b')]}
    od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                     vendor='anthropic',
                     client_for=lambda v: _FakeJudge(_empty_reply()))
    assert seen == [od.JUDGE_MAX_TOKENS] * 2


# --- the gates -----------------------------------------------------------

def _g(wrong_date=0, wrong_kid=0, missing=0, junk=0, repeats=0, writing=5):
    return {'wrong_date': [{}] * wrong_date, 'wrong_kid': [{}] * wrong_kid,
            'missing': [{}] * missing, 'junk': [{}] * junk,
            'repeats': repeats, 'writing': writing}


def test_a_letter_with_fewer_missing_items_but_more_wrong_dates_fails_gate_1():
    grades = {'grok-4.6:final': _g(wrong_date=1, missing=5),
              'new:final': _g(wrong_date=2, missing=0)}
    gates = od.bakeoff_gate_compare(grades)
    assert gates['new:final'] == {'passes_vs_baseline': False,
                                  'first_failed_gate': 'wrong_date'}
    assert gates['grok-4.6:final']['passes_vs_baseline'] is True


def test_gates_are_checked_in_order_and_equal_counts_pass():
    base = _g(wrong_date=1, wrong_kid=1, missing=2, junk=1, repeats=1)
    grades = {'grok-4.6:final': base,
              'tie:final': dict(base, writing=1),          # writing is no gate
              'kid:final': _g(wrong_date=1, wrong_kid=2, missing=0),
              'gap:final': _g(wrong_date=0, wrong_kid=1, missing=3),
              'noise:final': _g(wrong_date=0, wrong_kid=0, missing=0,
                                junk=2, repeats=1)}
    gates = od.bakeoff_gate_compare(grades)
    assert gates['tie:final']['passes_vs_baseline'] is True
    assert gates['kid:final']['first_failed_gate'] == 'wrong_kid'
    assert gates['gap:final']['first_failed_gate'] == 'missing'
    assert gates['noise:final']['first_failed_gate'] == 'repeats_junk'


def test_both_shuffles_must_pass_and_writing_only_breaks_ties():
    s1 = {'grok-4.6:final': _g(missing=1), 'new:final': _g(missing=0)}
    s2 = {'grok-4.6:final': _g(missing=1), 'new:final': _g(missing=2)}
    gates = od.bakeoff_gate_compare([s1, s2])
    assert gates['new:final'] == {'passes_vs_baseline': False,
                                  'first_failed_gate': 'missing'}
    assert od.bakeoff_gate_compare(s1)['new:final'][
        'passes_vs_baseline'] is True
    tied = {'a:final': _g(writing=3), 'b:final': _g(writing=9)}
    assert od.bakeoff_gate_winner(tied) == 'b:final'
    worse = {'a:final': _g(wrong_date=1, writing=10), 'b:final': _g()}
    assert od.bakeoff_gate_winner(worse) == 'b:final'
    nobase = od.bakeoff_gate_compare({'x:final': _g()})
    assert nobase['x:final']['passes_vs_baseline'] is None


def test_the_verdict_carries_the_pass_flags_for_the_pass_rule():
    letters = {'grok-4.6:final': [_row('Soccer game')],
               'new:final': [_row('Soccer game')]}
    judge = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['passes'] == {'grok-4.6:final': True, 'new:final': True}
    assert out['family'] == 'a' and out['night'] == TODAY


# --- the pass rule ---------------------------------------------------------

def _verdict(family, night, **passes):
    return {'family': family, 'night': night, 'passes': dict(passes)}


def _good(name='new'):
    """Three families, three nights, every family on two nights."""
    plan = [('alix', '2026-10-05'), ('alix', '2026-10-06'),
            ('becky', '2026-10-05'), ('becky', '2026-10-07'),
            ('jordan', '2026-10-06'), ('jordan', '2026-10-07')]
    out = []
    for family, night in plan:
        out.append(_verdict(family, night, **{name: True}))
    return out


def test_a_writer_needs_three_families_three_nights_and_two_nights_each():
    assert od.bakeoff_pass_rule(_good()) == {'new': True}
    detail = od.bakeoff_pass_detail(_good())['new']
    assert (detail['families'], detail['nights'], detail['reason']) == (
        3, 3, '')
    # Two families is not enough, however many nights.
    two = [v for v in _good() if v['family'] != 'jordan']
    assert od.bakeoff_pass_rule(two) == {'new': False}
    assert 'needs 3 families' in od.bakeoff_pass_detail(two)['new']['reason']
    # Two nights is not enough, however many families.
    nights = [_verdict(f, n, new=True) for f in ('alix', 'becky', 'jordan')
              for n in ('2026-10-05', '2026-10-06')]
    assert od.bakeoff_pass_rule(nights) == {'new': False}
    assert 'needs 3 nights' in od.bakeoff_pass_detail(nights)['new']['reason']
    # Three families on three nights, but each seen only once.
    once = [_verdict('alix', '2026-10-05', new=True),
            _verdict('becky', '2026-10-06', new=True),
            _verdict('jordan', '2026-10-07', new=True)]
    assert od.bakeoff_pass_rule(once) == {'new': False}
    assert 'only 1 night' in od.bakeoff_pass_detail(once)['new']['reason']
    # One failure anywhere fails the writer.
    bad = _good() + [_verdict('lauren', '2026-10-08', new=False)]
    assert od.bakeoff_pass_rule(bad) == {'new': False}
    assert 'lauren 2026-10-08' in od.bakeoff_pass_detail(bad)['new']['reason']
    # A judge that failed (no passes) is skipped, not counted as a fail.
    assert od.bakeoff_pass_rule(
        _good() + [{'family': 'x', 'night': '2026-10-09'}]) == {'new': True}
    # A letter missing from one verdict cannot be said to have passed there.
    missing = _good() + [_verdict('lauren', '2026-10-08', other=True)]
    assert od.bakeoff_pass_rule(missing)['new'] is False
    assert od.bakeoff_pass_rule([]) == {}


def test_the_judges_own_company_never_counts_as_passing():
    ex = {'gpt-6.1-sol:final': 'judge_same_company'}
    verdicts = []
    for v in _good('gpt-6.1-sol:final'):
        v = dict(v, excluded=ex)
        verdicts.append(v)
    detail = od.bakeoff_pass_detail(verdicts)['gpt-6.1-sol:final']
    assert detail['passes'] is False
    assert detail['excluded'] == 'judge_same_company'
    assert detail['reason'].startswith('judge_same_company')
    assert od.bakeoff_pass_rule(verdicts) == {'gpt-6.1-sol:final': False}
    # Nights where another company judged still count for it, and only
    # those: here that is not enough nights to pass.
    mixed = [dict(v, excluded=ex) if v['night'] != '2026-10-07' else v
             for v in _good('gpt-6.1-sol:final')]
    d = od.bakeoff_pass_detail(mixed)['gpt-6.1-sol:final']
    assert d['passes'] is False and d['nights'] == 1


def test_an_openai_judge_leaves_gpt_writers_out_of_the_vote():
    letters = {'grok-4.6:final': [_row('Soccer game')],
               'gpt-6.1-sol:final': [_row('Soccer game')],
               'grok-4.7:final': [_row('Soccer game'),
                                  _row('Hotel concierge')]}
    (_a, o1), (_b, o2) = od._shuffle_orders(list(letters), [1, 2])

    def reply(order):
        # The judge faults grok-4.7 only; the gpt letter would "win".
        label = 'ABC'[order.index('grok-4.7:final')]
        return json.dumps({'letters': {label: {'junk': [_junk(2)]}}})

    judge = _FakeJudge(reply(o1), reply(o2))
    out = od.bakeoff_judge(
        'a@b.com', [HOTEL_EMAIL], KIDS, letters, today_iso=TODAY,
        vendor='openai', client_for=lambda v: judge, seeds=[1, 2])
    assert out['judge_is_contestant'] is True
    assert out['excluded'] == {'gpt-6.1-sol:final': 'judge_same_company'}
    assert 'gpt-6.1-sol:final' not in out['passes']
    assert out['gates']['gpt-6.1-sol:final']['excluded'] == (
        'judge_same_company')
    assert out['gates']['gpt-6.1-sol:final']['passes_vs_baseline'] is None
    assert all(s['winner'] != 'gpt-6.1-sol:final' for s in out['shuffles'])
    assert out['passes']['grok-4.7:final'] is False
    # Claude judging leaves every non-Claude writer in.
    judge = _FakeJudge(reply(o1), reply(o2))
    out = od.bakeoff_judge(
        'a@b.com', [HOTEL_EMAIL], KIDS, letters, today_iso=TODAY,
        vendor='anthropic', client_for=lambda v: judge, seeds=[1, 2])
    assert out['excluded'] == {} and 'gpt-6.1-sol:final' in out['passes']
    assert od._judge_same_company('anthropic', 'claude-opus-4-7:final')


# --- Jen Himmel's ski booking (RECONSTRUCTION) ---------------------------
# The sentences below are ours, not the family's email. The facts come from
# the reviewer's report: a ski lesson booked in early October for January
# showed up in the letter on the day it was BOOKED.

SKI_EMAIL = _email(
    1, subject='Your ski lesson booking is confirmed',
    body=('Hi! Your booking on October 1 is confirmed. '
          'Lessons begin Saturday, January 9. See you on the mountain.'),
    sent='Sat, 03 Oct 2026 09:00:00 -0400')
SKI_QUOTE = ('Your booking on October 1 is confirmed. '
             'Lessons begin Saturday, January 9.')


def _ski_finding(**over):
    f = {'row': 1, 'email': 1, 'quote': SKI_QUOTE,
         'letter_date': '2026-10-01', 'email_date': '2027-01-09',
         'role': 'booking_or_sent_day'}
    f.update(over)
    return f


def test_ski_row_on_the_booking_day_is_a_verified_wrong_date():
    rows = [_row('Ski lesson', date='2026-10-01', child='Jack')]
    g = _grade({'wrong_date': [_ski_finding()]}, rows, [SKI_EMAIL])
    assert len(g['wrong_date']) == 1
    assert g['wrong_date'][0]['role'] == 'booking_or_sent_day'
    assert g['unverified']['wrong_date'] == 0


def test_ski_row_on_the_lesson_day_has_no_wrong_date_finding():
    rows = [_row('Ski lesson', date='2027-01-09', child='Jack')]
    # The judge cannot claim a mismatch: the letter already shows Jan 9.
    g = _grade({'wrong_date': [_ski_finding(letter_date='2027-01-09')]},
               rows, [SKI_EMAIL])
    assert g['wrong_date'] == []
    # And the old claim does not stick to a row that is on the right day.
    g = _grade({'wrong_date': [_ski_finding()]}, rows, [SKI_EMAIL])
    assert g['wrong_date'] == []


def test_ski_finding_with_a_made_up_quote_is_dropped_as_unverified():
    rows = [_row('Ski lesson', date='2026-10-01', child='Jack')]
    fake = _ski_finding(
        quote='Your booking on October 1 is confirmed and lessons begin '
              'on January 9 at the lodge')
    g = _grade({'wrong_date': [fake]}, rows, [SKI_EMAIL])
    assert g['wrong_date'] == [] and g['unverified']['wrong_date'] == 1


def test_ski_case_end_to_end_through_the_judge_with_a_fake_client():
    letters = {'grok-4.6:final': [_row('Ski lesson', date='2026-10-01')],
               'new:final': [_row('Ski lesson', date='2027-01-09')]}
    (_a, o1), (_b, o2) = od._shuffle_orders(list(letters), [1, 2])

    def reply(order):
        label = 'AB'[order.index('grok-4.6:final')]
        return json.dumps({'letters': {label: {
            'wrong_date': [_ski_finding()]}}})

    judge = _FakeJudge(reply(o1), reply(o2))
    out = od.bakeoff_judge(
        'jen@example.com', [SKI_EMAIL], KIDS, letters, today_iso=TODAY,
        vendor='anthropic', client_for=lambda v: judge, seeds=[1, 2])
    for s in out['shuffles']:
        assert len(s['grades']['grok-4.6:final']['wrong_date']) == 1
        assert s['grades']['new:final']['wrong_date'] == []
    assert out['gates']['new:final']['passes_vs_baseline'] is True
    assert 'EMAIL 1 (sent 2026-10-03)' in judge.prompts[0]


# --- wrong-date claims must be tied to their own row ---------------------

ZOO_EMAIL = _email(
    1, subject='Zoo trip and forms',
    body=('Zoo field trip Oct 7. Permission form due September 30. '
          'Please return it to the office.'),
    sent='Fri, 25 Sep 2026 09:00:00 -0400')
ZOO_QUOTE = 'permission form due September 30'


def _date_claim(row, quote, letter_date, email_date, role='deadline'):
    return {'row': row, 'email': 1, 'quote': quote,
            'letter_date': letter_date, 'email_date': email_date,
            'role': role}


def _wd(rows, claims, email=ZOO_EMAIL):
    return od.grade_judged_letter(
        {'wrong_date': claims}, rows, _entries([email]), TODAY, 0, KIDS)


def test_reviewer_examples_a_correct_zoo_row_and_an_unrelated_piano_row_are_refused():
    rows = [_row('Zoo field trip', date='2026-10-07'),
            _row('Piano recital', date='2026-10-07')]
    claims = [_date_claim(1, ZOO_QUOTE, '2026-10-07', '2026-09-30'),
              _date_claim(2, ZOO_QUOTE, '2026-10-07', '2026-09-30')]
    g = _wd(rows, claims)
    assert g['wrong_date'] == [] and g['unverified']['wrong_date'] == 2


def test_a_wrong_date_quote_must_share_a_word_with_the_row():
    piano = [_row('Piano recital', date='2026-10-12')]  # date not in the email
    claim = _date_claim(1, ZOO_QUOTE, '2026-10-12', '2026-09-30')
    assert _wd(piano, [claim])['wrong_date'] == []
    # The row's own detail line counts as its words too.
    forms = [_row('Piano recital', date='2026-10-12',
                  detail='Permission slip packet')]
    assert len(_wd(forms, [claim])['wrong_date']) == 1
    # A plural folds: "forms" in the quote, "form" in the row.
    form = [_row('Return the form', date='2026-10-12')]
    assert len(_wd(form, [_date_claim(
        1, 'Permission forms due September 30', '2026-10-12', '2026-09-30',
    )], email=_email(1, body='Permission forms due September 30.',
                     sent='Fri, 25 Sep 2026 09:00:00 -0400'))['wrong_date']) == 1


def test_a_wrong_date_quote_must_be_more_than_a_bare_date():
    rows = [_row('Zoo permission form', date='2026-10-12')]
    for quote in ('September 30', 'due Sept 30', 'Zoo, September 30'):
        em = _email(1, body=f'Notes. {quote}. More notes.',
                    sent='Fri, 25 Sep 2026 09:00:00 -0400')
        g = _wd(rows, [_date_claim(1, quote, '2026-10-12', '2026-09-30')],
                email=em)
        assert g['wrong_date'] == [], quote


def test_a_wrong_date_is_refused_when_the_email_also_states_the_rows_own_date():
    # The row says Oct 7 and the same email says the zoo trip IS Oct 7.
    rows = [_row('Zoo permission form', date='2026-10-07')]
    quote = 'Zoo field trip Oct 7. Permission form due September 30'
    claim = _date_claim(1, quote, '2026-10-07', '2026-09-30')
    assert _wd(rows, [claim])['wrong_date'] == []
    # Control: with a letter date the email never states, the same claim
    # stands.
    other = [_row('Zoo permission form', date='2026-10-12')]
    assert len(_wd(other, [_date_claim(
        1, quote, '2026-10-12', '2026-09-30')])['wrong_date']) == 1


def test_a_role_that_contradicts_the_quotes_wording_is_dropped():
    rows = [_row('Zoo permission form', date='2026-10-12')]
    quote = 'The zoo permission form is due September 30'
    em = _email(1, body=quote + '.', sent='Fri, 25 Sep 2026 09:00:00 -0400')
    ok = _date_claim(1, quote, '2026-10-12', '2026-09-30', 'deadline')
    assert len(_wd(rows, [ok], email=em)['wrong_date']) == 1
    for role in ('event_day', 'booking_or_sent_day', 'changed_day'):
        g = _wd(rows, [dict(ok, role=role)], email=em)
        assert g['wrong_date'] == [], role
    # No cue words at all: only event_day is allowed.
    plain = _email(1, body='Zoo trip is Saturday, October 10.',
                   sent='Fri, 25 Sep 2026 09:00:00 -0400')
    zoo = [_row('Zoo trip', date='2026-10-04')]
    claim = _date_claim(1, 'Zoo trip is Saturday, October 10', '2026-10-04',
                        '2026-10-10', 'event_day')
    assert len(_wd(zoo, [claim], email=plain)['wrong_date']) == 1
    assert _wd(zoo, [dict(claim, role='deadline')], email=plain)[
        'wrong_date'] == []
    # Changed-day wording supports changed_day, not event_day.
    moved = _email(1, body='Picture day is moved to Saturday, October 10.',
                   sent='Fri, 25 Sep 2026 09:00:00 -0400')
    pic = [_row('Picture day', date='2026-10-04')]
    claim = _date_claim(1, 'Picture day is moved to Saturday, October 10',
                        '2026-10-04', '2026-10-10', 'changed_day')
    assert len(_wd(pic, [claim], email=moved)['wrong_date']) == 1
    assert _wd(pic, [dict(claim, role='event_day')], email=moved)[
        'wrong_date'] == []


# --- the reading cap is a real cap ----------------------------------------

def _big(n, size=8000, gid=None, subject=None):
    body = ' '.join(f'w{n}x{i}' for i in range(size // 6))
    return _email(n, subject=subject or f'Jack mail {n}', body=body, gid=gid)


def test_120_large_cited_emails_plus_carried_mail_stay_inside_the_budget(
        capsys):
    emails = [_big(n) for n in range(1, 121)]
    cited = [e['gmail_id'] for e in emails] + [f'old{i}' for i in range(10)]
    asked = []

    def loader(ids):
        asked.append(list(ids))
        return [dict(_big(500 + i, gid=f'old{i}'), _carried=True)
                for i in range(10)]

    raw = sum(od._judge_entry(e)['size'] for e in emails)
    assert raw > 2 * od._JUDGE_WINDOW_CHARS       # the measured overshoot
    entries, dropped, info = od.build_judge_window(
        emails, KIDS, cited_ids=cited, carried_loader=loader)
    assert asked == [[f'old{i}' for i in range(10)]]
    assert od._judge_window_total(entries) <= od._JUDGE_WINDOW_CHARS
    assert info['chars'] <= od._JUDGE_WINDOW_CHARS
    block = od._judge_email_block(entries)
    assert len(block) <= od._JUDGE_WINDOW_CHARS   # what the judge reads
    assert info['trimmed_to'] is not None         # bodies were shortened
    assert info['cited_dropped'] > 0              # last resort was needed
    out = capsys.readouterr().out
    assert '[writer-bakeoff-judge] window dropped=' in out
    assert 'trimmed_to=' in out and 'cited_dropped=' in out


def test_uncited_mail_goes_first_then_bodies_shrink_then_cited_mail():
    emails = [_big(n, size=6000) for n in range(1, 7)]
    cited = [emails[0]['gmail_id'], emails[1]['gmail_id']]
    sizes = [od._judge_entry(e)['size'] for e in emails]
    # (1) Room for the two cited emails whole: only uncited mail goes.
    entries, dropped, info = od.build_judge_window(
        emails, KIDS, cited_ids=cited, budget=sizes[0] + sizes[1] + 10)
    assert {e['id'] for e in entries} == set(cited)
    assert len(dropped) == 4 and info['trimmed_to'] is None
    # (2) Not enough room for them whole: every body is shortened by the
    # writer's own ladder and both cited emails stay.
    budget = int((sizes[0] + sizes[1]) * 0.6)
    entries, dropped, info = od.build_judge_window(
        emails, KIDS, cited_ids=cited, budget=budget)
    assert {e['id'] for e in entries} == set(cited)
    assert info['trimmed_to'] in od._WRITER_CAP_STEPS
    assert od._judge_window_total(entries) <= budget
    assert info['cited_dropped'] == 0
    # (3) Last resort: not even the floor fits, so the least relevant
    # cited mail goes. The most relevant (names the kid in the subject)
    # is kept.
    floor_size = od._judge_entry(dict(
        emails[0], _writer_body_cap=2500))['size']
    entries, dropped, info = od.build_judge_window(
        emails, KIDS, cited_ids=cited, budget=floor_size + 50)
    assert len(entries) == 1 and info['cited_dropped'] == 1
    assert od._judge_window_total(entries) <= floor_size + 50


def test_the_judge_window_in_a_real_run_counts_carried_mail_in_the_budget(
        monkeypatch):
    monkeypatch.setattr(od, '_JUDGE_WINDOW_CHARS', 20000)
    emails = [_big(n, size=4000) for n in range(1, 6)]
    letters = {'a:final': [_row('Camp', source_id='old1')],
               'b:final': [_row('Camp', source_id='old1')]}
    judge = _FakeJudge('{"letters": {}}')

    def fake(uid, sid):
        return {'gmail_id': sid, 'subject': 'Old camp mail',
                'sender': 'c@x.org', 'date': 'Mon, 28 Sep 2026 09:00:00 +0000',
                'body': ' '.join(f'c{i}' for i in range(5000))}

    out = od.bakeoff_judge('a@b.com', emails, KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge,
                           fetch_original=fake, user_id='u1', seeds=[1, 2])
    assert out['window']['chars'] <= 20000
    assert out['window']['carried_fetched'] == 1
    assert len(judge.prompts[0]) < 20000 + 12000   # window + letters + rules


# --- the ChatGPT judge cannot hang for minutes -----------------------------

def test_the_chatgpt_judge_client_retries_at_most_once(monkeypatch):
    import openai
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    seen = {}

    class _FakeOpenAI:
        def __init__(self, **kw):
            seen.update(kw)
            self.chat = SimpleNamespace(completions=None)

    monkeypatch.setattr(openai, 'OpenAI', _FakeOpenAI)
    od._judge_client_for('openai')
    assert seen['max_retries'] == 1 and seen['timeout'] == 600.0


# --- the log line, the saved verdict, the route ----------------------------

def test_the_log_line_is_compact_and_truncates_quotes():
    letters = {'a:final': [_row('Ski lesson', date='2026-10-01')],
               'b:final': [_row('Ski lesson', date='2027-01-09')]}
    judge = _FakeJudge(json.dumps({'letters': {
        'A': {'wrong_date': [_ski_finding()]},
        'B': {'wrong_date': [_ski_finding()]}}}))
    out = od.bakeoff_judge('jen@example.com', [SKI_EMAIL], KIDS, letters,
                           today_iso=TODAY, vendor='anthropic',
                           client_for=lambda v: judge)
    line = od.bakeoff_verdict_log(out)
    assert set(line['letters']) == {'a:final', 'b:final'}
    assert all(len(f['quote']) <= 160 for f in line['findings'])
    assert 'judge_is_contestant' in line and 'shuffle_agree' in line
    assert len(json.dumps(line)) < 4000
    assert 'unv' in next(iter(line['letters'].values()))


def test_verdicts_are_saved_and_read_back_for_the_pass_rule(monkeypatch):
    store = {}
    monkeypatch.setattr(
        od, 'save_shadow_artifact',
        lambda src, subject, html: store.setdefault('x', (src, subject, html)))
    verdict = {'family': 'alix', 'night': TODAY,
               'passes': {'new:final': True}, 'note': 'a </script> trick'}
    od.save_bakeoff_verdict('alix@x.com', verdict)
    src, subject, html = store['x']
    assert subject.startswith(od._JUDGE_VERDICT_MARK)
    monkeypatch.setattr(od, 'list_shadow_artifacts',
                        lambda limit=40: [{'name': 'n', 'subject': subject}])
    monkeypatch.setattr(od, 'read_shadow_artifact', lambda name: html)
    assert od.load_bakeoff_verdicts() == [verdict]


def test_route_takes_a_judge_and_hands_it_to_the_run(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    import web_server

    class _WDB:
        def get_user_by_email(self, addr):
            return {'id': 'id-' + addr}

    monkeypatch.setattr(web_server, 'Database', lambda: _WDB())
    monkeypatch.setattr(od, 'bakeoff_quiet_now', lambda: True)
    monkeypatch.setattr(od, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(od, 'bakeoff_letters_in_flight', lambda: 0)
    url = ('/admin/writer-bakeoff?key=test-admin-key-only&execute=1'
           '&user=alixgrosbard@gmail.com')
    assert client.get(url + '&judge=sideways').status_code == 400
    with patch.object(od, 'spawn_writer_bakeoff') as spawn:
        d = client.get(url + '&judge=openai').get_json()
    assert d['judge'] == 'openai'
    assert spawn.call_args.kwargs['judge'] == 'openai'
    with patch.object(od, 'spawn_writer_bakeoff') as spawn:
        d = client.get(url).get_json()
    assert d['judge'] == 'auto' and spawn.call_args.kwargs['judge'] == 'auto'


def test_the_spawned_run_passes_the_judge_choice_along(monkeypatch):
    got = []
    monkeypatch.setattr(od, 'run_writer_bakeoff',
                        lambda db, uid, email, **k: got.append(k['judge']))
    t = od.spawn_writer_bakeoff(None, None, families=[('u1', 'a@b.com')],
                                quiet_only=False, judge='off')
    t.join(5)
    assert got == ['off']


def test_the_report_route_is_gated_read_only_and_runs_the_pass_rule(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    verdicts = _good('grok-4.7:final') + [
        dict(v, excluded={'gpt-6.1-sol:final': 'judge_same_company'},
             passes={'gpt-6.1-sol:final': True, 'grok-4.7:final': True})
        for v in _good()]
    monkeypatch.setattr(od, 'load_bakeoff_verdicts', lambda limit=200: verdicts)
    assert client.get('/admin/writer-bakeoff/report').status_code == 404
    assert client.get(
        '/admin/writer-bakeoff/report?key=wrong').status_code == 404
    started = []
    monkeypatch.setattr(od, 'spawn_writer_bakeoff',
                        lambda *a, **k: started.append(1))
    r = client.get('/admin/writer-bakeoff/report?key=test-admin-key-only')
    assert r.status_code == 200
    d = r.get_json()
    assert d['verdicts'] == len(verdicts)
    assert d['rule'] == {'families': 3, 'nights': 3, 'nights_per_family': 2}
    grok = d['writers']['grok-4.7:final']
    assert grok['passes'] is True and grok['families'] == 3
    sol = d['writers']['gpt-6.1-sol:final']
    assert sol['passes'] is False and sol['excluded'] == 'judge_same_company'
    assert started == []                          # it never starts a run
