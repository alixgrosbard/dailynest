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
           gid=None, status='completed'):
    """`status` is Gmail's own attachment_extraction_status; None leaves
    the metadata out (the evidence is then unknown)."""
    gid = gid or f'g{n}'
    em = {'id': gid, 'gmail_id': gid, 'subject': subject or f'Subject {n}',
          'sender': f'sender{n}@school.org', 'date': sent, 'body': body}
    if status:
        em['attachment_extraction_status'] = status
    return em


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
                    'location': 'The gym',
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
    assert pic['place'] == 'The gym'       # the judge sees the place shown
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

def _full(**cats):
    """One letter's complete grade: every finding list, empty unless
    given."""
    g = {'wrong_date': [], 'wrong_time': [], 'missing_fact': [],
         'missing': [], 'wrong_kid': [], 'junk': [], 'writing': 5}
    g.update(cats)
    return g


def _reply(graded=None, labels='ABCDEFGH'):
    """A complete judge reply: every label graded, `graded` merged in."""
    graded = graded or {}
    return json.dumps({'letters': {
        L: _full(**graded.get(L, {})) for L in labels}})


def _empty_reply():
    return _reply()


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
        return _reply({label: {'junk': [_junk(2)], 'writing': 7}})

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
        return _reply({label: {'junk': [_junk(1)]}})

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


def test_a_second_shuffle_that_fails_keeps_the_first_for_the_record_only():
    letters = {'grok-4.6:final': [_row('x')], 'b:final': [_row('y')]}
    judge = _FakeJudge(_empty_reply(), 'not json')
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert len(out['shuffles']) == 1 and out['shuffle_errors']
    assert out['shuffle_agree'] is None
    # One read is not the blind double check: nothing counts that night.
    assert out['countable'] is False and out['passes'] == {}
    assert od.bakeoff_pass_rule([dict(out, family='x')]) == {}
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
    emails = [_email(1, body=('Lucie has a dentist visit on October 12. '
                              'Lucie plays in the soccer game on Sunday.'))]
    rows = [_row('Soccer game', child='Jack'), _row('Piano', child='Jack')]
    raw = {
        'missing': [
            {'email': 1, 'quote': 'Lucie has a dentist visit on October 12',
             'what': 'Lucie dentist visit'},
            {'email': 1, 'quote': 'a quote nobody ever wrote down',
             'what': 'Lucie dentist visit'},
            {'email': 1, 'quote': 'Lucie plays in the soccer game on Sunday',
             'what': 'Soccer game'}],            # the letter has it already
        'wrong_kid': [
            {'row': 1, 'email': 1,
             'quote': 'Lucie plays in the soccer game', 'letter_kid': 'Jack',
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
        miss('Picture day is October 14', 'Picture day photos'),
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
    judge = _FakeJudge(_reply({'A': {'repeats': ['nothing repeated']}}))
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

def _g(wrong_date=0, wrong_kid=0, missing=0, junk=0, repeats=0, writing=5,
       wrong_time=0, missing_fact=0):
    return {'wrong_date': [{}] * wrong_date, 'wrong_kid': [{}] * wrong_kid,
            'wrong_time': [{}] * wrong_time,
            'missing_fact': [{}] * missing_fact,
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
    # A letter that was not in a night's run (the models list was
    # narrowed, or it errored) is neither a pass nor a fail there.
    missing = _good() + [_verdict('lauren', '2026-10-08', other=True)]
    assert od.bakeoff_pass_rule(missing)['new'] is True
    assert od.bakeoff_pass_detail(missing)['new']['families'] == 3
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
        return _reply({label: {'junk': [_junk(2)]}})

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
        return _reply({label: {'wrong_date': [_ski_finding()]}})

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
    # Changed-day wording supports changed_day, not event_day, and only
    # when the quote itself shows both the old day and the new one.
    moved = _email(1, body=('Picture day is moved from October 4 to '
                            'Saturday, October 10.'),
                   sent='Fri, 25 Sep 2026 09:00:00 -0400')
    pic = [_row('Picture day', date='2026-10-04')]
    claim = _date_claim(
        1, 'Picture day is moved from October 4 to Saturday, October 10',
        '2026-10-04', '2026-10-10', 'changed_day')
    assert len(_wd(pic, [claim], email=moved)['wrong_date']) == 1
    assert _wd(pic, [dict(claim, role='event_day')], email=moved)[
        'wrong_date'] == []
    # Only the new day in the quote: the old day is not proven, refused.
    new_only = _email(1, body='Picture day is moved to Saturday, October 10.',
                      sent='Fri, 25 Sep 2026 09:00:00 -0400')
    half = dict(claim, quote='Picture day is moved to Saturday, October 10')
    g = _wd(pic, [half], email=new_only)
    assert g['wrong_date'] == [] and g['unverified']['wrong_date'] == 1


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
    judge = _FakeJudge(_reply({'A': {'wrong_date': [_ski_finding()]},
                               'B': {'wrong_date': [_ski_finding()]}}))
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
    name = '2026-10-05T010203_bakeoff-verdict-alix.html'
    page = f'<!-- subject: {subject} -->\n' + html
    monkeypatch.setattr(od, '_bakeoff_verdict_names',
                        lambda limit=200: [name])
    monkeypatch.setattr(od, 'read_shadow_artifact',
                        lambda n: page if n == name else None)
    assert od.load_bakeoff_verdicts() == [verdict]
    # An artifact without the verdict mark is never read as a verdict.
    monkeypatch.setattr(od, 'read_shadow_artifact', lambda n: html)
    assert od.load_bakeoff_verdicts() == []


def test_verdict_files_are_found_by_name_without_reading_every_header(
        monkeypatch):
    import report_store
    keys = ['2026-10-05T010203_bakeoff-verdict-alix.html',
            '2026-10-06T010203_bakeoff-verdict-becky.html',
            '2026-10-06T020304_alix.html', 'junk.txt']
    monkeypatch.setattr(report_store, 'list', lambda *a, **k: [
        {'key': f'{od.SHADOW_REPORT_NAMESPACE}/{k}', 'bytes': 1,
         'mtime': 0} for k in keys])
    monkeypatch.setattr(report_store, 'get', lambda *a, **k: (
        _ for _ in ()).throw(AssertionError('no header reads')))
    assert od._bakeoff_verdict_names() == [keys[1], keys[0]]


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


def _reset_report(monkeypatch):
    monkeypatch.setattr(od, '_bakeoff_report_state', {
        'result': None, 'computed_at': None, 'running': False,
        'error': None})


def test_the_report_route_is_gated_read_only_and_runs_the_pass_rule(
        client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    _reset_report(monkeypatch)
    verdicts = _good('grok-4.7:final') + [
        dict(v, excluded={'gpt-6.1-sol:final': 'judge_same_company'},
             passes={'gpt-6.1-sol:final': True, 'grok-4.7:final': True})
        for v in _good()]
    loads = []
    monkeypatch.setattr(od, 'load_bakeoff_verdicts',
                        lambda limit=200: loads.append(1) or verdicts)
    assert client.get('/admin/writer-bakeoff/report').status_code == 404
    assert client.get(
        '/admin/writer-bakeoff/report?key=wrong').status_code == 404
    started, threads = [], []
    monkeypatch.setattr(od, 'spawn_writer_bakeoff',
                        lambda *a, **k: started.append(1))

    class _Thread:
        def __init__(self, target=None, **kw):
            threads.append(target)

        def start(self):
            pass

    monkeypatch.setattr(od.threading, 'Thread', _Thread)
    url = '/admin/writer-bakeoff/report?key=test-admin-key-only'
    r = client.get(url)
    assert r.status_code == 200
    # The request never reads storage: it answers at once and hands the
    # reading to one background build.
    assert r.get_json()['status'] == 'building' and loads == []
    assert len(threads) == 1
    assert client.get(url).get_json()['status'] == 'building'
    assert len(threads) == 1                      # never two builds at once
    threads[0]()                                  # the background build
    d = client.get(url).get_json()
    assert d['status'] == 'ready' and loads == [1]
    assert d['verdicts'] == len(verdicts)
    assert d['rule'] == {'families': 3, 'nights': 3, 'nights_per_family': 2}
    grok = d['writers']['grok-4.7:final']
    assert grok['passes'] is True and grok['families'] == 3
    sol = d['writers']['gpt-6.1-sol:final']
    assert sol['passes'] is False and sol['excluded'] == 'judge_same_company'
    assert len(threads) == 1                      # fresh: no rebuild
    client.get(url + '&refresh=1')
    assert len(threads) == 2                      # asked for: one rebuild
    assert started == []                          # it never starts a run


def test_a_report_build_that_fails_says_so_and_can_build_again(monkeypatch):
    _reset_report(monkeypatch)

    def boom(limit=200):
        raise OSError('storage down')

    monkeypatch.setattr(od, 'load_bakeoff_verdicts', boom)
    monkeypatch.setattr(od.threading, 'Thread', lambda target=None, **k: (
        type('T', (), {'start': lambda self: target()})()))
    snap = od.bakeoff_report_snapshot()
    snap = od.bakeoff_report_snapshot()
    assert 'storage down' in (snap['error'] or '')
    assert od._bakeoff_report_state['running'] is False


# --- review fixes, 2026-10-17 (Claude + Astra) ----------------------------

# 1. A grade that is not there is never a clean grade.

def test_an_empty_or_partial_judge_reply_is_an_error_never_a_pass():
    letters = {'grok-4.6:final': [_row('Soccer game')],
               'new:final': [_row('Soccer game')]}
    partial_one_list = json.dumps({'letters': {
        L: {k: v for k, v in _full().items() if k != 'missing'}
        for L in 'AB'}})
    for reply in ('{}', json.dumps({'letters': {}}),
                  json.dumps({'letters': {'A': _full()}}),
                  json.dumps({'letters': {'A': _full(), 'B': 'clean'}}),
                  partial_one_list):
        judge = _FakeJudge(reply)
        out = od.bakeoff_judge('a@b.com', [], KIDS, letters,
                               today_iso=TODAY, vendor='anthropic',
                               client_for=lambda v: judge)
        assert 'incomplete grade' in out.get('error', ''), reply
        assert not out.get('passes')
        assert od.bakeoff_pass_rule(
            [dict(out, family='x')] * 6) == {}, reply


def test_an_incomplete_second_shuffle_means_the_night_does_not_count():
    letters = {'grok-4.6:final': [_row('Soccer game')],
               'new:final': [_row('Soccer game')]}
    judge = _FakeJudge(_empty_reply(), json.dumps({'letters': {'A': {}}}))
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert len(out['shuffles']) == 1
    assert 'incomplete grade' in out['shuffle_errors'][0]
    assert out['countable'] is False and out['passes'] == {}
    # Even a verdict that carries pass flags is ignored when not countable.
    stale = [dict(v, countable=False) for v in _good()]
    assert od.bakeoff_pass_rule(stale) == {}


def test_a_complete_reply_on_both_shuffles_counts():
    letters = {'grok-4.6:final': [_row('Soccer game')],
               'new:final': [_row('Soccer game')]}
    judge = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['countable'] is True
    assert out['passes'] == {'grok-4.6:final': True, 'new:final': True}


# 2. A real quote proves only the thing it is about.

TWO_KIDS = [{'name': 'Jack', 'grade': '2'}, {'name': 'Lucie', 'grade': '0'}]
RECITAL = _email(1, body=('Lucie has her dance recital on Saturday, '
                          'October 10 at 3pm in the gym.'))


def test_lucies_dance_quote_does_not_convict_jacks_soccer_row():
    rows = [_row('Soccer practice', child='Jack')]
    f = {'row': 1, 'email': 1, 'quote': 'Lucie has her dance recital',
         'letter_kid': 'Jack', 'right_kid': 'Lucie'}
    g = od.grade_judged_letter({'wrong_kid': [f]}, rows, _entries([RECITAL]),
                               TODAY, 0, TWO_KIDS)
    assert g['wrong_kid'] == [] and g['unverified']['wrong_kid'] == 1
    # The same quote does convict a dance row filed under Jack.
    rows = [_row('Dance recital', child='Jack')]
    g = od.grade_judged_letter({'wrong_kid': [f]}, rows, _entries([RECITAL]),
                               TODAY, 0, TWO_KIDS)
    assert [k['row'] for k in g['wrong_kid']] == [1]


def test_a_weekday_or_a_kid_name_is_not_a_shared_subject():
    rows = [_row('Jack: soccer Saturday', child='Jack')]
    f = {'row': 1, 'email': 1,
         'quote': 'Lucie has her dance recital on Saturday',
         'letter_kid': 'Jack', 'right_kid': 'Lucie'}
    g = od.grade_judged_letter({'wrong_kid': [f]}, rows, _entries([RECITAL]),
                               TODAY, 0, TWO_KIDS)
    assert g['wrong_kid'] == []


def test_a_real_quote_cannot_prove_an_invented_missing_item():
    rows = [_row('Soccer practice', child='Jack')]
    raw = {'missing': [
        {'email': 1, 'quote': 'Lucie has her dance recital on Saturday',
         'what': 'Robotics payment due'}]}
    g = od.grade_judged_letter(raw, rows, _entries([RECITAL]), TODAY, 0,
                               TWO_KIDS)
    assert g['missing'] == [] and g['unverified']['missing'] == 1
    raw['missing'][0]['what'] = 'Lucie dance recital'
    g = od.grade_judged_letter(raw, rows, _entries([RECITAL]), TODAY, 0,
                               TWO_KIDS)
    assert [m['what'] for m in g['missing']] == ['Lucie dance recital']


def test_a_missing_item_the_letter_already_has_is_not_missing():
    raw = {'missing': [
        {'email': 1, 'quote': 'Lucie has her dance recital on Saturday',
         'what': 'Lucie dance recital Saturday 3pm'}]}
    for title in ('Dance recital', 'Lucie: recital in the gym',
                  'Ballet: dance recital'):
        rows = [_row(title, child='Lucie')]
        g = od.grade_judged_letter(raw, rows, _entries([RECITAL]), TODAY, 0,
                                   TWO_KIDS)
        assert g['missing'] == [], title
    # A different thing for the same kid does not cover it.
    rows = [_row('Dance class pickup', child='Lucie')]
    g = od.grade_judged_letter(raw, rows, _entries([RECITAL]), TODAY, 0,
                               TWO_KIDS)
    assert len(g['missing']) == 1


# 3. Each date must mean what the finding says it means.

def test_the_correct_lesson_day_cannot_be_accused_with_the_booking_day():
    rows = [_row('Ski lesson', date='2027-01-09', child='Jack')]
    inverted = _ski_finding(letter_date='2027-01-09',
                            email_date='2026-10-01')
    for role in od._JUDGE_ROLES:
        g = _grade({'wrong_date': [dict(inverted, role=role)]}, rows,
                   [SKI_EMAIL])
        assert g['wrong_date'] == [], role
    # The real mistake (the row on the booking day) still sticks.
    rows = [_row('Ski lesson', date='2026-10-01', child='Jack')]
    g = _grade({'wrong_date': [_ski_finding()]}, rows, [SKI_EMAIL])
    assert len(g['wrong_date']) == 1


def test_a_booking_finding_holds_when_the_row_shows_the_day_it_was_sent():
    em = _email(1, subject='Ski school', sent='Thu, 01 Oct 2026 09:00:00 -0400',
                body='Ski lessons begin Saturday, January 9 at the lodge.')
    rows = [_row('Ski lessons', date='2026-10-01')]
    f = {'row': 1, 'email': 1, 'role': 'booking_or_sent_day',
         'quote': 'Ski lessons begin Saturday, January 9 at the lodge',
         'letter_date': '2026-10-01', 'email_date': '2027-01-09'}
    g = _grade({'wrong_date': [f]}, rows, [em])
    assert g['wrong_date'] == []                 # no booking cue in the quote
    em['body'] = ('Your ski lessons are booked. Ski lessons begin Saturday, '
                  'January 9 at the lodge.')
    f['quote'] = ('Your ski lessons are booked. Ski lessons begin Saturday, '
                  'January 9 at the lodge')
    g = _grade({'wrong_date': [f]}, rows, [em])
    assert len(g['wrong_date']) == 1             # the row shows the sent day


MOVED = _email(1, subject='Practice change',
               body='Soccer practice moved from October 3 to October 10.',
               sent='Thu, 01 Oct 2026 09:00:00 -0400')


def test_a_changed_day_finding_must_name_the_new_day_as_the_real_one():
    quote = 'Soccer practice moved from October 3 to October 10'
    old_row = [_row('Soccer practice', date='2026-10-03')]
    good = {'row': 1, 'email': 1, 'quote': quote, 'role': 'changed_day',
            'letter_date': '2026-10-03', 'email_date': '2026-10-10'}
    assert len(_grade({'wrong_date': [good]}, old_row, [MOVED])[
        'wrong_date']) == 1
    # The row on the NEW day is right; calling the old day the real one
    # is refused.
    new_row = [_row('Soccer practice', date='2026-10-10')]
    flipped = dict(good, letter_date='2026-10-10', email_date='2026-10-03')
    assert _grade({'wrong_date': [flipped]}, new_row, [MOVED])[
        'wrong_date'] == []


def test_a_deadline_finding_needs_a_due_cue_on_the_real_day():
    em = _email(1, body=('Picture order forms are due October 9. Order '
                         'forms open October 2 for picture packages.'),
                sent='Thu, 01 Oct 2026 09:00:00 -0400')
    row = [_row('Picture order form', date='2026-10-14', kind='action')]
    good = {'row': 1, 'email': 1, 'role': 'deadline',
            'quote': 'Picture order forms are due October 9',
            'letter_date': '2026-10-14', 'email_date': '2026-10-09'}
    assert len(_grade({'wrong_date': [good]}, row, [em])['wrong_date']) == 1
    # The day the forms OPEN is not a due date.
    opens = dict(good, quote='Order forms open October 2 for picture packages',
                 email_date='2026-10-02')
    assert _grade({'wrong_date': [opens]}, row, [em])['wrong_date'] == []


# 4. A night that cannot be compared is skipped, not failed.

def test_no_baseline_letter_skips_the_night_for_everyone():
    letters = {'new:final': [_row('Soccer game')],
               'other:final': [_row('Soccer game')]}
    judge = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['gates']['new:final']['first_failed_gate'] == 'not_comparable'
    assert out['passes'] == {}
    # Passing nights elsewhere are not undone by a night with no baseline.
    verdicts = _good() + [dict(out, family='lauren')]
    assert od.bakeoff_pass_rule(verdicts) == {'new': True}
    # And a None that slipped into a saved verdict is skipped too.
    verdicts = _good() + [_verdict('lauren', '2026-10-08', new=None)]
    assert od.bakeoff_pass_rule(verdicts) == {'new': True}
    assert od.bakeoff_pass_detail(verdicts)['new']['families'] == 3


# 5. The judge grades the letter the parent saw.

def test_the_rendered_day_and_kind_win_over_the_matched_parsed_row():
    rendered = [{'title': 'Picture day', 'child': '', 'time': '',
                 'kind': 'event', 'dated': True, 'day': 'Thu, Oct 8',
                 '_raw': {}}]
    parsed = {'action_items': [{'task': 'Picture day', 'deadline': '2026-10-09',
                                'description': 'Wear the blue shirt',
                                'gmail_id': 'g1'}]}
    out = od.bakeoff_final_rows('', parsed, today_iso=TODAY, rows=rendered)
    assert out[0]['date'] == '2026-10-08'        # what the parent saw
    assert out[0]['role'] == 'event'             # printed as an event
    assert out[0]['detail'] == 'Wear the blue shirt'
    assert out[0]['source_id'] == 'g1'
    # A label that is not a day leaves the row undated, as it was shown.
    rendered[0]['day'] = 'Ongoing'
    out = od.bakeoff_final_rows('', parsed, today_iso=TODAY, rows=rendered)
    assert out[0]['date'] == ''


# 7. One family's learning is never evidence against another's letter.

def test_learned_marketing_domains_are_not_junk_proof(monkeypatch):
    import attribution_rules as ar
    monkeypatch.setattr(ar, '_LEARNED_BY_ACCOUNT', {})
    ar.set_learned_marketing_domains({'learnedbrand.com'}, user_id='family-a')
    em = dict(_email(1, body='Soccer clinic signups open this week.'),
              sender='hello@learnedbrand.com')
    g = _grade({'junk': [_junk(1, quote='Soccer clinic signups open')]},
               [_row('Soccer clinic signups')], [em])
    assert g['junk'] == [] and g['unverified']['junk'] == 1
    # That account's own learned list still answers for that account.
    assert ar.is_marketing_sender(
        'hello@learnedbrand.com', user_id='family-a') is True
    # No account, another account, or a judge that skips learned lists:
    # not proof.
    assert ar.is_marketing_sender('hello@learnedbrand.com') is False
    assert ar.is_marketing_sender(
        'hello@learnedbrand.com', user_id='family-b') is False
    assert ar.is_marketing_sender(
        'hello@learnedbrand.com', user_id='family-a',
        include_learned=False) is False
    # The fixed lists still count as proof.
    assert ar.is_marketing_sender('deals@mg.babybrand.com',
                                  include_learned=False) is True


def test_each_date_owns_only_the_words_next_to_it():
    import datetime as dt
    entry = od._judge_entry(_email(1, sent='Thu, 01 Oct 2026 09:00:00 -0400'))
    anchor = dt.date(2026, 10, 1)
    q = 'Forms go home Monday and are due back; packages open October 2'
    assert od._date_role_holds('deadline', q, '2026-10-09', '2026-10-02',
                               entry, anchor) is False
    q = 'Booked on Oct 2 for lessons starting January 9'
    assert od._date_role_holds('booking_or_sent_day', q, '2026-10-02',
                               '2027-01-09', entry, anchor) is True
    assert od._date_role_holds('booking_or_sent_day', q, '2027-01-09',
                               '2026-10-02', entry, anchor) is False
    assert od._date_role_holds('event_day', q, '2027-01-10', '2026-10-02',
                               entry, anchor) is False


# --- round 2 (Astra, 2026-10-17) -------------------------------------------

ORIGINAL = _email(1, subject='Practice change', body=(
    'Soccer practice moved from the original date of October 3 to '
    'October 10.'), sent='Thu, 01 Oct 2026 09:00:00 -0400')


def test_a_quote_that_stops_at_the_old_day_cannot_convict_the_new_day():
    right = [_row('Soccer practice', date='2026-10-10')]
    cut = {'row': 1, 'email': 1, 'role': 'changed_day',
           'quote': 'Soccer practice moved from the original date of '
                    'October 3',
           'letter_date': '2026-10-10', 'email_date': '2026-10-03'}
    for role in od._JUDGE_ROLES:
        assert _grade({'wrong_date': [dict(cut, role=role)]}, right,
                      [ORIGINAL])['wrong_date'] == [], role
    # The whole sentence still convicts a row left on the old day.
    wrong = [_row('Soccer practice', date='2026-10-03')]
    full = dict(cut, quote=('Soccer practice moved from the original date '
                            'of October 3 to October 10'),
                letter_date='2026-10-03', email_date='2026-10-10')
    assert len(_grade({'wrong_date': [full]}, wrong, [ORIGINAL])[
        'wrong_date']) == 1
    # And with the full sentence the dates cannot be swapped.
    swapped = dict(full, letter_date='2026-10-10', email_date='2026-10-03')
    assert _grade({'wrong_date': [swapped]}, right, [ORIGINAL])[
        'wrong_date'] == []


def test_which_side_of_a_change_a_date_is_on():
    assert od._date_side('moved from the original date of ') == 'old'
    assert od._date_side(' to ') == 'new'
    assert od._date_side('Picture day was rescheduled to ') == 'new'
    assert od._date_side('originally scheduled for ') == 'old'
    assert od._date_side('Lessons begin ') is None


ZOO_FORM = _email(1, subject='Zoo trip', body=(
    'Return the zoo permission form by October 6 for the zoo field trip '
    'on October 10.'), sent='Thu, 01 Oct 2026 09:00:00 -0400')


def test_the_trip_event_does_not_cover_the_missing_permission_form():
    raw = {'missing': [{
        'email': 1, 'what': 'Return zoo permission form',
        'quote': ('Return the zoo permission form by October 6 for the zoo '
                  'field trip on October 10')}]}
    trip = [_row('Zoo field trip', date='2026-10-10')]
    g = od.grade_judged_letter(raw, trip, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1                 # the to-do really is missing
    # A to-do for the form covers it, whatever its exact words.
    for title in ('Return zoo permission form', 'Zoo permission slip'):
        todo = trip + [_row(title, date='2026-10-06', kind='action')]
        g = od.grade_judged_letter(raw, todo, _entries([ZOO_FORM]), TODAY,
                                   0, KIDS)
        assert g['missing'] == [], title
    # So does the trip row when its own detail line asks for the form.
    told = [_row('Zoo field trip', date='2026-10-10',
                 detail='Return the zoo permission form by Oct 6')]
    g = od.grade_judged_letter(raw, told, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert g['missing'] == []
    # A missing EVENT is covered by the event row.
    raw_event = {'missing': [dict(raw['missing'][0], what='Zoo field trip')]}
    g = od.grade_judged_letter(raw_event, trip, _entries([ZOO_FORM]), TODAY,
                               0, KIDS)
    assert g['missing'] == []


# --- round 3 (Astra, 2026-10-17) -------------------------------------------

def test_a_form_named_without_a_verb_is_still_a_to_do_the_trip_cannot_cover():
    trip = [_row('Zoo field trip', date='2026-10-10')]
    quote = ('Return the zoo permission form by October 6 for the zoo field '
             'trip on October 10')
    for what in ('Zoo field trip permission form', 'Permission form',
                 'Zoo trip form'):
        raw = {'missing': [{'email': 1, 'what': what, 'quote': quote}]}
        g = od.grade_judged_letter(raw, trip, _entries([ZOO_FORM]), TODAY, 0,
                                   KIDS)
        assert len(g['missing']) == 1, what
    # A to-do about something else on the same trip does not cover it.
    lunch = trip + [_row('Pack lunch for the zoo field trip',
                         date='2026-10-10', kind='action')]
    raw = {'missing': [{'email': 1, 'what': 'Zoo field trip permission form',
                        'quote': quote}]}
    g = od.grade_judged_letter(raw, lunch, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1
    # The form's own to-do does.
    form = trip + [_row('Zoo permission slip', date='2026-10-06',
                        kind='action')]
    g = od.grade_judged_letter(raw, form, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert g['missing'] == []


def test_what_counts_as_a_thing_to_do():
    assert od._item_is_todo('Return zoo permission form')
    assert od._item_is_todo('Zoo field trip permission form')
    assert od._item_is_todo('Robotics payment')
    assert not od._item_is_todo('Registration night')
    assert not od._item_is_todo('Zoo field trip')
    assert od._item_is_todo('Robotics club',
                            'Please sign the robotics club permission form')
    assert not od._item_is_todo('Robotics club', 'Robotics club meets Friday')


def test_an_event_whose_detail_asks_for_the_form_covers_it():
    quote = ('Return the zoo permission form by October 6 for the zoo field '
             'trip on October 10')
    raw = {'missing': [{'email': 1, 'what': 'Zoo field trip permission form',
                        'quote': quote}]}
    told = [_row('Zoo field trip', date='2026-10-10',
                 detail='Return the permission form by Oct 6')]
    g = od.grade_judged_letter(raw, told, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert g['missing'] == []
    # A detail line about something else still does not.
    other = [_row('Zoo field trip', date='2026-10-10',
                  detail='Bring a packed lunch and water')]
    g = od.grade_judged_letter(raw, other, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1



# --- round 4 (Astra, 2026-10-17) -------------------------------------------

def test_a_different_task_for_the_same_trip_does_not_cover_the_form():
    quote = ('Return the zoo permission form by October 6 for the zoo field '
             'trip on October 10')
    raw = {'missing': [{'email': 1,
                        'what': 'Return zoo field trip permission form',
                        'quote': quote}]}
    pay = [_row('Return zoo field trip payment', date='2026-10-06',
                kind='action')]
    g = od.grade_judged_letter(raw, pay, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1
    slip = [_row('Return zoo permission slip', date='2026-10-06',
                 kind='action')]
    g = od.grade_judged_letter(raw, slip, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert g['missing'] == []


def test_the_trip_and_its_form_are_two_missing_items_from_one_sentence():
    quote = ('Return the zoo permission form by October 6 for the zoo field '
             'trip on October 10')
    raw = {'missing': [
        {'email': 1, 'what': 'Zoo field trip', 'quote': quote},
        {'email': 1, 'what': 'Zoo field trip permission form',
         'quote': quote},
        # The same form said again is still one item.
        {'email': 1, 'what': 'Permission form for the zoo trip',
         'quote': quote}]}
    g = od.grade_judged_letter(raw, [_row('Soccer')], _entries([ZOO_FORM]),
                               TODAY, 0, KIDS)
    assert [m['what'] for m in g['missing']] == [
        'Zoo field trip', 'Zoo field trip permission form']
    # Two different tasks for the same trip stay two.
    assert not od._same_missing(
        {'what': 'Return zoo field trip permission form', 'quote': quote},
        {'what': 'Return zoo field trip payment', 'quote': quote})


def test_astras_lunch_order_and_trip_fee_cases():
    lunch = [_row('Return zoo field trip lunch order', date='2026-10-06',
                  kind='action')]
    quote = ('Return the zoo permission form by October 6 for the zoo field '
             'trip on October 10')
    raw = {'missing': [{'email': 1,
                        'what': 'Return zoo field trip permission form',
                        'quote': quote}]}
    g = od.grade_judged_letter(raw, lunch, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1
    both = _email(1, subject='Zoo trip', body=(
        'Return the zoo permission form and pay the trip fee by October 6.'),
        sent='Thu, 01 Oct 2026 09:00:00 -0400')
    q = 'Return the zoo permission form and pay the trip fee by October 6'
    raw = {'missing': [
        {'email': 1, 'what': 'Return zoo permission form', 'quote': q},
        {'email': 1, 'what': 'Pay zoo trip fee', 'quote': q}]}
    g = od.grade_judged_letter(raw, [_row('Soccer')], _entries([both]),
                               TODAY, 0, KIDS)
    assert [m['what'] for m in g['missing']] == [
        'Return zoo permission form', 'Pay zoo trip fee']



# --- round 5 (Astra, 2026-10-17) -------------------------------------------

TWO_FORMS = _email(1, subject='Zoo trip', body=(
    'Return the zoo permission form and the zoo medical form by October 6.'),
    sent='Thu, 01 Oct 2026 09:00:00 -0400')
TWO_FORMS_Q = ('Return the zoo permission form and the zoo medical form by '
               'October 6')


def test_a_medical_form_does_not_cover_the_missing_permission_form():
    raw = {'missing': [{'email': 1,
                        'what': 'Return zoo field trip permission form',
                        'quote': TWO_FORMS_Q}]}
    med = [_row('Return zoo field trip medical form', date='2026-10-06',
                kind='action')]
    g = od.grade_judged_letter(raw, med, _entries([TWO_FORMS]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1
    # Still covered: a permission slip, and an event whose detail asks.
    for rows in ([_row('Zoo permission slip', date='2026-10-06',
                       kind='action')],
                 [_row('Zoo field trip', date='2026-10-10',
                       detail='Return the permission form by Oct 6')]):
        g = od.grade_judged_letter(raw, rows, _entries([TWO_FORMS]), TODAY,
                                   0, KIDS)
        assert g['missing'] == [], rows[0]['title']


def test_two_different_forms_from_one_email_are_two_omissions():
    raw = {'missing': [
        {'email': 1, 'what': 'Return zoo permission form',
         'quote': TWO_FORMS_Q},
        {'email': 1, 'what': 'Return zoo medical form', 'quote': TWO_FORMS_Q},
        # The same permission form said again counts once.
        {'email': 1, 'what': 'Permission slip for the zoo trip',
         'quote': TWO_FORMS_Q}]}
    g = od.grade_judged_letter(raw, [_row('Soccer')], _entries([TWO_FORMS]),
                               TODAY, 0, KIDS)
    assert [m['what'] for m in g['missing']] == [
        'Return zoo permission form', 'Return zoo medical form']


def test_task_identity_reads_kind_and_which_one():
    ti = od._task_identities
    assert ti('Return zoo field trip permission form') == {
        ('form', 'permission')}
    assert ti('Zoo permission slip') == {('form', 'permission')}
    assert ti('Return zoo field trip medical form') == {('form', 'medical')}
    assert ti('Pay the zoo trip fee') == {('money', '')}
    assert ti('Pay fee for zoo trip') == {('money', '')}
    assert ti('Soccer registration form') == {('form', 'registration')}
    assert not od._same_task('Zoo permission form', 'Zoo medical form')
    assert od._same_task('Zoo permission form', 'Permission slip')
    assert not od._same_missing(
        {'what': 'Zoo permission form', 'quote': ''},
        {'what': 'Museum permission form', 'quote': ''})



# --- round 7 (Astra, 2026-10-17) -------------------------------------------

FEE = _email(1, subject='Zoo trip', body='Pay the zoo trip fee by October 6.',
             sent='Thu, 01 Oct 2026 09:00:00 -0400')


def test_the_same_task_in_other_words_is_covered_and_counted_once():
    raw = {'missing': [{'email': 1, 'what': 'Pay zoo trip fee',
                        'quote': 'Pay the zoo trip fee by October 6'}]}
    rows = [_row('Pay fee for zoo trip', date='2026-10-06', kind='action')]
    g = od.grade_judged_letter(raw, rows, _entries([FEE]), TODAY, 0, KIDS)
    assert g['missing'] == []
    raw['missing'].append({'email': 1, 'what': 'Pay fee for zoo trip',
                           'quote': 'Pay the zoo trip fee by October 6'})
    g = od.grade_judged_letter(raw, [_row('Soccer')], _entries([FEE]), TODAY,
                               0, KIDS)
    assert [m['what'] for m in g['missing']] == ['Pay zoo trip fee']


def test_the_zoo_and_the_museum_forms_of_one_type_stay_two():
    q = ('Return the zoo medical form and the museum medical form by '
         'October 6')
    em = _email(1, subject='Trips', body=q + '.',
                sent='Thu, 01 Oct 2026 09:00:00 -0400')
    raw = {'missing': [
        {'email': 1, 'what': 'Zoo medical form', 'quote': q},
        {'email': 1, 'what': 'Museum medical form', 'quote': q}]}
    g = od.grade_judged_letter(raw, [_row('Soccer')], _entries([em]), TODAY,
                               0, KIDS)
    assert len(g['missing']) == 2
    # Nor does the museum's form cover the zoo's.
    museum = [_row('Return museum medical form', date='2026-10-06',
                   kind='action')]
    g = od.grade_judged_letter({'missing': raw['missing'][:1]}, museum,
                               _entries([em]), TODAY, 0, KIDS)
    assert len(g['missing']) == 1
    assert not od._same_task('Zoo field trip permission form',
                             'Museum field trip permission form')
    assert od._same_task('Zoo field trip permission form',
                         'Permission slip for the zoo')



# --- round 8 (Astra, 2026-10-17) -------------------------------------------

def test_a_shared_instruction_word_never_joins_two_outings():
    q = ('Return the signed zoo medical form and the signed museum medical '
         'form by October 6')
    em = _email(1, subject='Trips', body=q + '.',
                sent='Thu, 01 Oct 2026 09:00:00 -0400')
    raw = {'missing': [
        {'email': 1, 'what': 'Return signed zoo medical form', 'quote': q},
        {'email': 1, 'what': 'Return signed museum medical form',
         'quote': q}]}
    g = od.grade_judged_letter(raw, [_row('Soccer')], _entries([em]), TODAY,
                               0, KIDS)
    assert len(g['missing']) == 2
    museum = [_row('Return signed museum medical form', date='2026-10-06',
                   kind='action')]
    g = od.grade_judged_letter({'missing': raw['missing'][:1]}, museum,
                               _entries([em]), TODAY, 0, KIDS)
    assert len(g['missing']) == 1
    assert not od._same_task('Zoo trip form, signed', 'Museum trip form, signed')
    assert od._same_task('Zoo medical form', 'Bronx Zoo medical form')


def test_a_row_naming_no_outing_covers_the_form_from_its_own_email():
    raw = {'missing': [{'email': 1, 'what': 'Zoo permission form',
                        'quote': ('Return the zoo permission form by October 6 '
                                  'for the zoo field trip')}]}
    same_email = [_row('Return permission slip', date='2026-10-06',
                       kind='action', source_id='g1')]
    g = od.grade_judged_letter(raw, same_email, _entries([ZOO_FORM]), TODAY,
                               0, KIDS)
    assert g['missing'] == []
    # From another email (or none), the bare slip proves nothing.
    for sid in ('g9', ''):
        other = [_row('Return permission slip', date='2026-10-06',
                      kind='action', source_id=sid)]
        g = od.grade_judged_letter(raw, other, _entries([ZOO_FORM]), TODAY,
                                   0, KIDS)
        assert len(g['missing']) == 1, sid
    # A row that names a different outing never covers it.
    museum = [_row('Return museum permission slip', date='2026-10-06',
                   kind='action', source_id='g1')]
    g = od.grade_judged_letter(raw, museum, _entries([ZOO_FORM]), TODAY, 0,
                               KIDS)
    assert len(g['missing']) == 1


# --- wrong_time and missing_fact (Astra, PR 700) -------------------------

CONCERT_EMAIL = _email(1, subject='Spring concert', body=(
    'Doors open at 6:30 PM. The spring concert begins at 7:00 PM in the '
    'gym on Saturday, October 10.'))


def _wt(row=1, **over):
    f = {'row': row, 'email': 1,
         'quote': 'The spring concert begins at 7:00 PM in the gym',
         'letter_time': '6:30 PM', 'email_time': '7:00 PM'}
    f.update(over)
    return f


def _grade_new(raw, rows, email=CONCERT_EMAIL):
    return od.grade_judged_letter(raw, rows, _entries([email]), TODAY, 0, KIDS)


def test_a_wrong_time_is_verified_by_a_quote_about_that_row():
    rows = [_row('Spring concert', time='6:30 PM')]
    g = _grade_new({'wrong_time': [_wt()]}, rows)
    assert [(f['letter_time'], f['email_time']) for f in g['wrong_time']] == [
        ('6:30 PM', '7:00 PM')]
    assert g['unverified']['wrong_time'] == 0


def test_a_wrong_time_claim_code_cannot_prove_is_dropped():
    rows = [_row('Spring concert', time='6:30 PM')]
    cases = {
        'made-up quote': _wt(quote='The concert starts at 7:00 PM sharp'),
        'quote states the row\'s own clock too': _wt(
            quote='Doors open at 6:30 PM. The spring concert begins at '
                  '7:00 PM'),
        'the quote never states the email time': _wt(
            quote='Doors open at 6:30 PM in the gym', email_time='7:00 PM'),
        'same time': _wt(email_time='6:30 PM'),
        'the row shows another time': _wt(letter_time='5:00 PM'),
    }
    for why, f in cases.items():
        g = _grade_new({'wrong_time': [f]}, rows)
        assert g['wrong_time'] == [] and g['unverified']['wrong_time'] == 1, why
    # A row that shows no time cannot be wrong about it.
    g = _grade_new({'wrong_time': [_wt()]}, [_row('Spring concert')])
    assert g['wrong_time'] == []


def test_a_converted_time_zone_is_not_a_wrong_time():
    email = _email(1, subject='Parent webinar', body=(
        'The parent webinar is Thursday, October 29 at 4:00 PM PST.'))
    rows = [_row('Parent webinar', date='2026-10-29', time='7:00 PM')]
    f = _wt(quote='The parent webinar is Thursday, October 29 at 4:00 PM PST',
            letter_time='7:00 PM', email_time='4:00 PM')
    assert _grade_new({'wrong_time': [f]}, rows, email)['wrong_time'] == []


def _mf(field='date', value='2026-10-10', row=1, **over):
    f = {'row': row, 'email': 1, 'field': field, 'value': value,
         'quote': 'The spring concert begins at 7:00 PM in the gym on '
                  'Saturday, October 10'}
    f.update(over)
    return f


def test_a_row_that_shows_nothing_the_email_states_is_a_missing_fact():
    rows = [_row('Spring concert', date='')]
    g = _grade_new({'missing_fact': [
        _mf('date', '2026-10-10'), _mf('time', '7:00 PM'),
        _mf('place', 'the gym')]}, rows)
    assert sorted(f['field'] for f in g['missing_fact']) == [
        'date', 'place', 'time']
    assert g['unverified']['missing_fact'] == 0
    # Reported twice for the same row and field: counted once.
    g = _grade_new({'missing_fact': [_mf(), _mf()]}, rows)
    assert len(g['missing_fact']) == 1


def test_a_missing_fact_the_row_already_shows_or_the_email_never_states_is_dropped():
    cases = {
        'row shows the date': (_row('Spring concert', date='2026-10-10'),
                               _mf('date')),
        'row shows a time': (_row('Spring concert', date='', time='7:00 PM'),
                             _mf('time', '7:00 PM')),
        'row shows the place': (_row('Spring concert', date='',
                                     detail='In the gym'),
                                _mf('place', 'the gym')),
        'date not in the quote': (_row('Spring concert', date=''),
                                  _mf('date', '2026-10-11')),
        'made-up quote': (_row('Spring concert', date=''),
                          _mf(quote='The concert is on October 10 at noon')),
        'quote about another thing': (_row('Piano lesson', date=''),
                                      _mf()),
    }
    for why, (row, f) in cases.items():
        g = _grade_new({'missing_fact': [f]}, [row])
        assert g['missing_fact'] == [], why
    # A date that is already past is not "missing".
    past = _email(1, subject='Concert', body=(
        'The spring concert was on Saturday, September 26.'),
        sent='Fri, 25 Sep 2026 10:00:00 -0400')
    g = _grade_new({'missing_fact': [_mf(
        value='2026-09-26',
        quote='The spring concert was on Saturday, September 26')]},
        [_row('Spring concert', date='')], past)
    assert g['missing_fact'] == []
    # A booking day is not the day the thing happens.
    booked = _email(1, subject='Concert', body=(
        'Tickets for the spring concert were booked on Saturday, '
        'October 10.'))
    g = _grade_new({'missing_fact': [_mf(
        quote='Tickets for the spring concert were booked on Saturday, '
              'October 10')]}, [_row('Spring concert', date='')], booked)
    assert g['missing_fact'] == []


def test_a_letter_that_blanks_every_date_cannot_beat_one_wrong_date():
    grades = {'grok-4.6:final': _g(wrong_date=1),
              'blank:final': _g(missing_fact=3)}
    gates = od.bakeoff_gate_compare(grades)
    assert gates['blank:final'] == {'passes_vs_baseline': False,
                                    'first_failed_gate': 'missing_fact'}
    assert od.bakeoff_gate_winner(grades) == 'grok-4.6:final'
    # A wrong time is counted the same way.
    grades = {'grok-4.6:final': _g(), 'late:final': _g(wrong_time=1)}
    assert od.bakeoff_gate_compare(grades)['late:final'][
        'first_failed_gate'] == 'wrong_time'
    # Fixing the one wrong date without losing a fact still passes.
    ok = od.bakeoff_gate_compare({'grok-4.6:final': _g(wrong_date=1),
                                  'fixed:final': _g()})
    assert ok['fixed:final']['passes_vs_baseline'] is True


def test_the_judge_finds_a_blanked_date_in_the_final_but_not_the_draft():
    """Draft vs final: the check blanked a date the email states."""
    letters = {
        'grok-4.6:final': [_row('Spring concert', date='2026-10-10',
                                source_id='g1')],
        'simple:draft': [_row('Spring concert', date='2026-10-10',
                              source_id='g1')],
        'simple:final': [_row('Spring concert', date='', source_id='g1')]}
    names = list(letters)
    orders = od._shuffle_orders(names, [4, 9])

    def reply_for(order):
        graded = {}
        label = 'ABC'[order.index('simple:final')]
        graded[label] = {'missing_fact': [_mf()]}
        return _reply(graded, labels='ABC')

    judge = _FakeJudge(reply_for(orders[0][1]), reply_for(orders[1][1]))
    out = od.bakeoff_judge('a@b.com', [CONCERT_EMAIL], KIDS, letters,
                           today_iso=TODAY, vendor='anthropic',
                           client_for=lambda v: judge, seeds=[4, 9])
    for shuffle in out['shuffles']:
        grades = shuffle['grades']
        assert len(grades['simple:final']['missing_fact']) == 1
        assert grades['simple:draft']['missing_fact'] == []
    assert out['verdict'] == 'complete'
    assert out['passes']['simple:draft'] is True
    assert out['passes']['simple:final'] is False
    assert out['gates']['simple:final']['first_failed_gate'] == 'missing_fact'


# --- an incomplete verdict is explicit and never a pass -------------------

def test_a_judge_failure_is_an_incomplete_verdict_that_cannot_pass():
    letters = {'grok-4.6:final': [_row('x')], 'new:final': [_row('y')]}
    judge = _FakeJudge(RuntimeError('judge down'))
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['verdict'] == 'incomplete' and out['passes'] == {}
    assert 'judge down' in out['incomplete_reason']
    # An unreadable answer is the same.
    judge = _FakeJudge('no json at all')
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['verdict'] == 'incomplete' and out['passes'] == {}
    # A reply missing one of the lists is never a clean grade.
    partial = json.dumps({'letters': {L: {
        'wrong_date': [], 'missing': [], 'wrong_kid': [], 'junk': []}
        for L in 'AB'}})
    judge = _FakeJudge(partial)
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['verdict'] == 'incomplete'
    assert 'wrong_time' in out['incomplete_reason']
    # Judge off.
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='off')
    assert out['verdict'] == 'incomplete'


def test_a_trimmed_judge_window_is_a_partial_verdict(monkeypatch):
    big = [_email(i, subject=f'Jack note {i}', body='Jack ' + 'word ' * 400)
           for i in range(1, 5)]
    monkeypatch.setattr(od, '_JUDGE_WINDOW_CHARS', 2500)
    # Every email is cited by a row, so none can be dropped as uncited:
    # the window has to shorten bodies, and a row's facts can't be checked.
    letters = {'grok-4.6:final': [_row(f'x{i}', source_id=f'g{i}')
                                  for i in range(1, 5)],
               'new:final': [_row('y', source_id='g1')]}
    judge = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge('a@b.com', big, KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['verdict'] == 'partial'
    assert 'cite mail the judge could not fully read' in out['partial_reason']
    assert 'shortened' in out['partial_reason']
    assert out['passes'] == {} and out['countable'] is False
    # Kept for diagnosis, never a pass.
    assert out['passes_if_complete']['new:final'] is True
    # Rows whose email was shortened are ungraded; the rest are graded.
    assert out['ungraded']['rows'] >= 1
    assert out['ungraded']['rows'] + out['graded']['rows'] == 5
    assert {r['why'] for r in out['ungraded']['row_list']} == {
        'cited email not in the judge window'}
    assert out['window']['cited_dropped'] == 3
    assert od.bakeoff_pass_rule([dict(out, family='f')]) == {}


def test_dropping_uncited_mail_makes_the_night_partial_not_a_win(monkeypatch):
    """Oct 20's judge windows each dropped 44-76 uncited emails to fit.
    That is mail no letter cited, so a missing item in it could not be
    found: recall is unmeasured. The grade is kept for diagnosis with the
    dropped list, and it can never count as a pass (4e11d7b treated it as
    coverage only; a partially observed comparison is not a checked win)."""
    big = [_email(i, subject=f'Jack note {i}', body='Jack ' + 'word ' * 60)
           for i in range(1, 9)]
    one = od._judge_window_total([od._judge_entry(big[0])])
    monkeypatch.setattr(od, '_JUDGE_WINDOW_CHARS', one * 3 + 10)
    letters = {'grok-4.6:final': [_row('x')], 'new:final': [_row('y')]}
    judge = _FakeJudge(_empty_reply())
    out = od.bakeoff_judge('a@b.com', big, KIDS, letters, today_iso=TODAY,
                           vendor='anthropic', client_for=lambda v: judge)
    assert out['window']['dropped'] > 0
    assert out['window']['cited_dropped'] == 0
    assert out['window']['trimmed_to'] is None
    assert out['verdict'] == 'partial'
    assert 'uncited email(s) dropped for room' in out['partial_reason']
    assert out['ungraded']['uncited_dropped'] == out['window']['dropped']
    assert len(out['ungraded']['dropped_subjects']) == min(
        60, out['window']['dropped'])
    assert out['coverage']['uncited_dropped'] == out['window']['dropped']
    assert out['passes'] == {} and out['passes_if_complete']
    assert od.bakeoff_pass_rule([dict(out, family='f')]) == {}


def test_a_complete_verdict_says_so():
    letters = {'grok-4.6:final': [_row('x')], 'new:final': [_row('y')]}
    out = od.bakeoff_judge('a@b.com', [], KIDS, letters, today_iso=TODAY,
                           vendor='anthropic',
                           client_for=lambda v: _FakeJudge(_empty_reply()))
    assert out['verdict'] == 'complete' and out['incomplete_reason'] == ''
    assert out['passes'] == {'grok-4.6:final': True, 'new:final': True}


def test_the_pass_rule_never_counts_an_incomplete_verdict():
    nights = [_verdict(f'f{i}', f'2026-10-{d:02d}', new=True)
              for i in range(3) for d in (1, 2, 3)]
    assert od.bakeoff_pass_rule(nights)['new'] is True
    only_incomplete = [dict(v, verdict='incomplete') for v in nights]
    assert od.bakeoff_pass_rule(only_incomplete) == {}
    # One incomplete night among complete ones adds nothing to the count.
    detail = od.bakeoff_pass_detail(
        [dict(nights[0], verdict='incomplete')] + nights[1:])
    assert detail['new']['families'] == 3
    short = od.bakeoff_pass_detail(
        [dict(v, verdict='incomplete') if v['family'] == 'f2' else v
         for v in nights])
    assert short['new']['passes'] is False


# --- Astra's second review: honest coverage, eligibility, instants -------

def _judge(letters, emails, **kw):
    return od.bakeoff_judge(
        'a@b.com', emails, KIDS, letters, today_iso=TODAY,
        vendor='anthropic',
        client_for=lambda v: _FakeJudge(_empty_reply()), **kw)


def test_a_row_citing_mail_with_failed_attachments_is_ungraded_and_partial():
    flyer = dict(_email(1, subject='Flyer', body='See the flyer'),
                 pdf_extraction_failed=True)
    fine = _email(2, subject='Note', body='Soccer Saturday')
    letters = {'grok-4.6:final': [_row('Flyer thing', source_id='g1'),
                                  _row('Soccer', source_id='g2')],
               'new:final': [_row('Soccer', source_id='g2')]}
    out = _judge(letters, [flyer, fine])
    assert out['verdict'] == 'partial'
    assert out['ungraded']['rows'] == 1 and out['graded']['rows'] == 2
    row = out['ungraded']['row_list'][0]
    assert (row['letter'], row['row'], row['source_id']) == (
        'grok-4.6:final', 1, 'g1')
    assert 'attachment: pdf_extraction_failed' in row['why']
    assert out['ungraded']['emails'] == 1 and out['graded']['emails'] == 1
    assert out['passes'] == {} and out['passes_if_complete']
    assert out['countable'] is False


def test_unknown_evidence_is_not_graded_as_if_it_were_complete():
    bare = _email(1, subject='Note', body='Soccer Saturday', status=None)
    letters = {'grok-4.6:final': [_row('Soccer', source_id='g1')],
               'new:final': [_row('Soccer', source_id='g1')]}
    out = _judge(letters, [bare])
    assert out['verdict'] == 'partial'
    assert 'extraction status unknown' in out['ungraded']['row_list'][0]['why']


def test_remembered_mail_is_graded_with_the_bodies_the_writer_read():
    """The simple letter read an email the window lacks. Handed over as
    `extra_emails`, it is in the judge's window (not fetched again) and the
    rows citing it are graded."""
    remembered = _email(9, subject='Older invite', gid='old9',
                        body='Party Saturday, October 10 at noon')
    letters = {'grok-4.6:final': [_row('Party', source_id='old9')],
               'simple:final': [_row('Party', source_id='old9')]}
    fetched = []
    out = od.bakeoff_judge(
        'a@b.com', [_email(1)], KIDS, letters, today_iso=TODAY,
        vendor='anthropic', client_for=lambda v: _FakeJudge(_empty_reply()),
        extra_emails=[remembered],
        fetch_original=lambda u, g: fetched.append(g))
    assert fetched == []
    assert out['verdict'] == 'complete'
    assert out['ungraded']['rows'] == 0 and out['graded']['rows'] == 2
    assert out['window']['extra'] == 1
    prompt = _FakeJudge(_empty_reply())
    entries, _d, _w = od.build_judge_window(
        [_email(1)], KIDS, ['old9'], extra_emails=[remembered])
    block = od._judge_email_block(entries)
    assert 'Party Saturday, October 10 at noon' in block
    assert '[older mail some row was carried from]' in block
    del prompt


def test_a_cited_email_the_window_lacks_is_ungraded():
    letters = {'grok-4.6:final': [_row('Ghost', source_id='nowhere')],
               'new:final': [_row('Soccer')]}
    out = _judge(letters, [_email(1)], fetch_original=lambda u, g: None)
    assert out['verdict'] == 'partial'
    assert out['ungraded']['row_list'][0]['why'] == (
        'cited email not in the judge window')


def test_graded_and_ungraded_counts_ride_every_verdict():
    letters = {'grok-4.6:final': [_row('x')], 'new:final': [_row('y')]}
    ok = _judge(letters, [_email(1)])
    assert ok['verdict'] == 'complete'
    # Rows that name no email are counted apart, never as graded.
    assert ok['graded'] == {'rows': 0, 'emails': 1}
    assert ok['ungraded']['unsourced_rows'] == 2
    assert ok['ungraded']['rows'] == 0 and ok['ungraded']['emails'] == 0
    failed = od.bakeoff_judge(
        'a@b.com', [_email(1)], KIDS, letters, today_iso=TODAY,
        vendor='anthropic',
        client_for=lambda v: _FakeJudge(RuntimeError('judge down')))
    assert failed['verdict'] == 'incomplete'
    assert failed['graded'] == {'rows': 0, 'emails': 1}
    assert 'ungraded' in failed


def test_the_verdict_log_carries_the_counts_and_the_partial_reason():
    flyer = dict(_email(1, subject='Flyer', body='See'),
                 attachment_extraction_status='pending')
    letters = {'grok-4.6:final': [_row('x', source_id='g1')],
               'new:final': [_row('y')]}
    out = _judge(letters, [flyer])
    line = od.bakeoff_verdict_log(out)
    assert line['verdict'] == 'partial' and line['partial_reason']
    assert line['graded']['rows'] == 0
    assert line['ungraded']['rows'] == 1
    assert line['ungraded']['unsourced_rows'] == 1
    assert 'row_list' not in line['ungraded']


# --- eligibility: an ineligible writer is graded and never passes ---------

def test_an_ineligible_writer_is_graded_for_the_record_and_never_passes():
    letters = {'grok-4.6:final': [_row('Soccer')],
               'simple:final': [_row('Soccer', source_id='g1')],
               'simple:draft': [_row('Soccer', source_id='g1')]}
    elig = {'simple:final': {'eligible': False,
                             'reasons': ['audit_error']},
            'simple:draft': {'eligible': False, 'reasons': ['audit_error']}}
    out = _judge(letters, [_email(1)], eligibility=elig)
    assert out['verdict'] == 'complete'
    assert out['ineligible'] == {'simple:final': ['audit_error'],
                                 'simple:draft': ['audit_error']}
    assert out['passes']['simple:final'] is False
    assert out['passes']['simple:draft'] is False
    assert out['passes']['grok-4.6:final'] is True
    assert out['gates']['simple:final']['first_failed_gate'] == 'ineligible'
    # Graded all the same, and never the winner.
    assert out['shuffles'][0]['grades']['simple:final']['repeats'] == 0
    assert all(s['winner'] == 'grok-4.6:final' for s in out['shuffles'])
    # Across nights it can never become a pass.
    nights = [dict(out, family=f, night=n) for f in ('a', 'b', 'c')
              for n in ('2026-10-05', '2026-10-06')]
    assert od.bakeoff_pass_rule(nights)['simple:final'] is False


def test_an_eligible_writer_is_unaffected():
    letters = {'grok-4.6:final': [_row('Soccer')],
               'simple:final': [_row('Soccer', source_id='g1')]}
    out = _judge(letters, [_email(1)], eligibility={
        'simple:final': {'eligible': True, 'reasons': []}})
    assert 'ineligible' not in out
    assert out['passes']['simple:final'] is True


def test_partial_and_incomplete_nights_are_ignored_and_counted_by_the_rule():
    nights = [dict(_verdict(f'f{i}', f'2026-10-{d:02d}', new=True),
                   verdict='complete', gates={'new': {}})
              for i in range(3) for d in (1, 2, 3)]
    assert od.bakeoff_pass_rule(nights) == {'new': True}
    partial = dict(nights[0], verdict='partial', passes={},
                   passes_if_complete={'new': True})
    detail = od.bakeoff_pass_detail([partial] + nights)['new']
    assert detail['partial_nights'] == 1 and detail['passes'] is True
    # Partial nights alone are never a pass.
    assert od.bakeoff_pass_rule([dict(n, verdict='partial', passes={},
                                      passes_if_complete={'new': True})
                                 for n in nights]) == {}


# --- E. instants: the family's zone and the event's date -------------------

PACIFIC_EMAIL = _email(1, subject='Parent webinar', body=(
    'The parent webinar is Thursday, October 29 at 7:00 PM Pacific.'))
PACIFIC_QUOTE = 'The parent webinar is Thursday, October 29 at 7:00 PM Pacific'


def _zoned(letter_time, tz='America/New_York'):
    rows = [_row('Parent webinar', date='2026-10-29', time=letter_time)]
    f = {'row': 1, 'email': 1, 'quote': PACIFIC_QUOTE,
         'letter_time': letter_time, 'email_time': '7:00 PM'}
    return od.grade_judged_letter(
        {'wrong_time': [f]}, rows, _entries([PACIFIC_EMAIL]), TODAY, 0, KIDS,
        tz=tz)


def test_seven_pm_pacific_is_ten_pm_for_a_new_york_family():
    wrong = _zoned('8:00 PM')
    assert [(f['letter_time'], f['email_time']) for f in wrong['wrong_time']
            ] == [('8:00 PM', '10:00 PM')]
    assert wrong['wrong_time'][0]['converted'] is True
    assert _zoned('10:00 PM')['wrong_time'] == []
    assert _zoned('10:00 PM')['unverified']['wrong_time'] == 1
    assert _zoned('10:00 PM')['ungraded'] == []


def test_the_same_pacific_time_is_a_different_clock_in_chicago():
    # 7 PM Pacific is 9 PM Central: 10 PM is wrong there, 9 PM right.
    assert _zoned('9:00 PM', 'America/Chicago')['wrong_time'] == []
    wrong = _zoned('10:00 PM', 'America/Chicago')['wrong_time']
    assert [f['email_time'] for f in wrong] == ['9:00 PM']


def test_an_instant_that_cannot_be_computed_is_ungraded_not_silently_zero():
    g = _zoned('8:00 PM', tz=None)
    assert g['wrong_time'] == []
    assert g['ungraded'] == [{'row': 1, 'dimension': 'time',
                              'why': 'time zone instant not computable'}]
    out = od.bakeoff_judge(
        'a@b.com', [PACIFIC_EMAIL], KIDS,
        {'grok-4.6:final': [_row('Parent webinar', date='2026-10-29',
                                 time='8:00 PM', source_id='g1')],
         'new:final': [_row('Soccer')]},
        today_iso=TODAY, vendor='anthropic',
        client_for=lambda v: _FakeJudge(json.dumps({'letters': {
            L: _full(wrong_time=[{'row': 1, 'email': 1,
                                  'quote': PACIFIC_QUOTE,
                                  'letter_time': '8:00 PM',
                                  'email_time': '7:00 PM'}])
            for L in 'AB'}})))
    assert out['verdict'] == 'partial'
    assert out['ungraded']['time_dimensions'] >= 1
    assert out['passes'] == {}


def test_a_zoned_missing_time_is_filled_with_the_converted_clock():
    rows = [_row('Parent webinar', date='2026-10-29', time='')]
    f = {'row': 1, 'email': 1, 'field': 'time', 'value': '7:00 PM',
         'quote': PACIFIC_QUOTE}
    g = od.grade_judged_letter({'missing_fact': [f]}, rows,
                               _entries([PACIFIC_EMAIL]), TODAY, 0, KIDS,
                               tz='America/New_York')
    assert [(x['field'], x['value']) for x in g['missing_fact']] == [
        ('time', '10:00 PM')]
    none = od.grade_judged_letter({'missing_fact': [f]}, rows,
                                  _entries([PACIFIC_EMAIL]), TODAY, 0, KIDS)
    assert none['missing_fact'] == [] and none['ungraded']


# --- end to end: the simple letter through the bake-off --------------------

def test_an_audit_that_raises_means_the_simple_letter_is_not_a_pass(
        monkeypatch):
    import simple_letter as sl
    # Keep the concert current so this tests audit failure, not past-row removal.
    monkeypatch.setattr(od, '_family_today_iso', lambda user: '2026-10-28')

    class DB:
        def get_user(self, uid):
            return {'id': uid, 'timezone': 'America/New_York'}

        def get_user_children(self, uid):
            return [{'name': 'Lucie', 'grade': '2', 'school': 'ECFS'}]

        def get_user_digest_history(self, uid, limit=1):
            return []

    # The concert is always a week out, so the letter never drops it as
    # already past (a fixed Oct 29 date started failing on Oct 30).
    import datetime as _dt
    day = _dt.date.today() + _dt.timedelta(days=7)
    sent_day = _dt.date.today() - _dt.timedelta(days=2)
    spoken = '%s, %s %d' % (day.strftime('%A'), day.strftime('%b'), day.day)
    concert = _email(1, subject='Fall concert', body=(
        'The fall concert is %s at 7:00 PM in the Auditorium.' % spoken),
        sent=sent_day.strftime('%a, %d %b %Y 11:00:00 -0400'))
    reply = json.dumps({'items': [{
        'kind': 'event', 'title': 'Fall Concert', 'kid': 'Lucie',
        'date': day.isoformat(), 'time': '7:00 PM', 'place': 'Auditorium',
        'note': '', 'email': 1, 'role': 'event_day', 'status': 'current',
        'date_quote': 'The fall concert is %s at 7:00 PM' % spoken}]})
    monkeypatch.setattr(od, '_oneshot_client', lambda m: _FakeJudge(reply))
    monkeypatch.setattr(od, '_oneshot_model', lambda m: 'fake')
    monkeypatch.setattr(od, '_messages_create',
                        lambda client, **kw: client.create(**kw))
    monkeypatch.setattr(od, '_response_text', lambda r: r.content[0].text)
    import llm_client
    monkeypatch.setattr(llm_client, 'response_text',
                        lambda r: r.content[0].text)
    monkeypatch.setattr(od, 'save_shadow_artifact', lambda *a, **k: 'p')
    monkeypatch.setattr(sl, 'save_run', lambda *a, **k: 'p')
    monkeypatch.setattr(sl, 'load_previous_run', lambda *a, **k: None)
    monkeypatch.setattr(sl, 'parent_actions', lambda *a, **k: [])
    monkeypatch.setattr(sl, 'memory_source',
                        lambda *a, **k: ({}, 'none', []))
    monkeypatch.setattr(
        od, 'send_shadow_digest',
        lambda *a, **k: {'_shadow_html': '<html/>', 'events': [],
                         'action_items': [], '_email_count': 1})
    monkeypatch.setattr(od, 'bakeoff_final_rows', lambda *a, **k: [
        _row('Fall Concert', date=day.isoformat(), time='7:00 PM',
             source_id='g1')])
    monkeypatch.setattr(od, 'bakeoff_rows', lambda html: [
        {'title': 'Fall Concert', 'child': '', 'time': '7:00 PM',
         'kind': 'event', 'dated': True, 'day': 'Thu', '_raw': {}}])
    verdicts = []
    monkeypatch.setattr(od, 'save_bakeoff_verdict',
                        lambda email, v: verdicts.append(v))
    monkeypatch.setattr(
        od, '_judge_client_for', lambda vendor: _FakeJudge(_empty_reply()))
    monkeypatch.setattr(sl, 'audit_render',
                        lambda *a, **k: (_ for _ in ()).throw(KeyError('x')))
    # Let the baseline writer stand beside it.
    od.run_writer_bakeoff(DB(), 'u1', 'a@b.com', models=['simple', 'grok-4.6'],
                          emails=[concert], judge='anthropic')
    verdict = verdicts[0]
    assert verdict['ineligible']['simple:final'] == ['audit_error']
    assert verdict['verdict'] in ('complete', 'partial')
    assert not verdict['passes'].get('simple:final')
    assert od.bakeoff_pass_rule([dict(verdict, family='f')]).get(
        'simple:final') is not True


# --- Astra's third review: citations, manifest, zoned clocks ---------------

def test_an_unchanged_foreign_clock_is_a_wrong_time():
    """7:00 PM Pacific shown as 7:00 PM for an Eastern family is wrong (10
    PM is right), even though the judge's two clocks are equal and the
    quote states the row's raw clock."""
    rows = [_row('Parent webinar', date='2026-10-29', time='7:00 PM')]
    f = {'row': 1, 'email': 1, 'quote': PACIFIC_QUOTE,
         'letter_time': '7:00 PM', 'email_time': '7:00 PM'}
    g = od.grade_judged_letter(
        {'wrong_time': [f]}, rows, _entries([PACIFIC_EMAIL]), TODAY, 0, KIDS,
        tz='America/New_York')
    assert [(x['letter_time'], x['email_time']) for x in g['wrong_time']
            ] == [('7:00 PM', '10:00 PM')]
    # Wrong conversion and right conversion still behave the same.
    assert [x['email_time'] for x in _zoned('8:00 PM')['wrong_time']] == [
        '10:00 PM']
    assert _zoned('10:00 PM')['wrong_time'] == []


def test_a_same_zone_equal_clock_is_still_not_a_finding():
    rows = [_row('Soccer', date='2026-10-10', time='9:00 AM')]
    em = _email(1, subject='Soccer', body='Soccer Saturday at 9:00 AM')
    f = {'row': 1, 'email': 1, 'quote': 'Soccer Saturday at 9:00 AM',
         'letter_time': '9:00 AM', 'email_time': '9:00 AM'}
    g = od.grade_judged_letter({'wrong_time': [f]}, rows, _entries([em]),
                               TODAY, 0, KIDS, tz='America/New_York')
    assert g['wrong_time'] == []


def test_a_contract_letter_row_that_names_no_email_is_never_a_pass():
    """The candidate's invented 'Register for robotics club' cites nothing:
    with clean judge replies the letter is still ineligible and passes
    nothing."""
    concert = _email(1, subject='Concert', body='Concert Oct 29 at 7 PM')
    letters = {'grok-4.6:final': [_row('Concert', source_id='g1')],
               'simple:final': [_row('Concert', source_id='g1'),
                                _row('Register for robotics club',
                                     kind='todo')]}
    out = _judge(letters, [concert],
                 eligibility={'simple:final': {'eligible': True,
                                               'reasons': []}})
    assert out['ineligible']['simple:final'] == ['unsourced_row']
    assert out['gates']['simple:final']['passes_vs_baseline'] is not True
    assert out['passes'].get('simple:final') is not True
    assert out['ungraded']['unsourced_rows'] == 1


def test_an_unreadable_uncited_flyer_makes_the_night_partial():
    """A complete concert email and an uncited flyer whose PDF failed: no
    row cites the flyer, but an obligation in it could be missing from
    both letters, so recall is unmeasured."""
    concert = _email(1, subject='Concert', body='Concert Oct 29 at 7 PM')
    flyer = dict(_email(2, subject='Flyer', body='See the attached flyer'),
                 pdf_extraction_failed=True)
    letters = {'grok-4.6:final': [_row('Concert', source_id='g1')],
               'new:final': [_row('Concert', source_id='g1')]}
    out = _judge(letters, [concert, flyer])
    assert out['ungraded']['rows'] == 0
    assert out['ungraded']['emails'] == 1
    assert out['verdict'] == 'partial'
    assert 'not fully readable' in out['partial_reason']
    assert out['passes'] == {} and out['countable'] is False


def test_a_writer_that_could_not_read_its_memory_makes_the_night_partial():
    concert = _email(1, subject='Concert', body='Concert Oct 29 at 7 PM')
    letters = {'grok-4.6:final': [_row('Concert', source_id='g1')],
               'simple:final': [_row('Concert', source_id='g1')]}
    out = _judge(letters, [concert], eligibility={'simple:final': {
        'eligible': False, 'reasons': ['memory_unavailable: 1']}})
    assert out['verdict'] == 'partial'
    assert 'memory_unavailable: 1' in out['partial_reason']
    assert out['passes'] == {}
