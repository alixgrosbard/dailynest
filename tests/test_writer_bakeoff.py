"""Writer bake-off (founder 2026-10-02): same inbox, three writers
(today's Grok, the newest Grok, ChatGPT Sol), three letters to the
founder only. Every test is mocked. No real API call, ever."""
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm_client
import oneshot_digest


def test_trial_names_and_aliases():
    assert oneshot_digest.resolve_oneshot_model('sol') == 'gpt-6.1-sol'
    assert oneshot_digest.resolve_oneshot_model('grok-latest') == 'grok-4.7'
    assert oneshot_digest.resolve_oneshot_model('grok-4.6') == 'grok-4.6'
    assert oneshot_digest.WRITER_BAKEOFF_MODELS == (
        'grok-4.6', 'grok-4.7', 'gpt-6.1-sol')


def test_sol_is_not_remapped_to_grok(monkeypatch):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.delenv('ONESHOT_XAI_MODEL', raising=False)
    assert oneshot_digest._oneshot_model('gpt-6.1-sol') == 'gpt-6.1-sol'
    assert oneshot_digest._oneshot_model('gpt-5.6-sol') == 'gpt-5.6-sol'
    assert oneshot_digest._oneshot_model('grok-4.7') == 'grok-4.7'
    # The live path (no trial id) is untouched.
    assert oneshot_digest._oneshot_model(None) == 'grok-4.6'


def test_sol_writer_client_is_openai_with_room_for_a_whole_letter(
        monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    calls = []

    class _Completions:
        def create(self, **kw):
            calls.append(kw)
            return SimpleNamespace(
                choices=[SimpleNamespace(
                    message=SimpleNamespace(content='{"events": []}'))],
                model='gpt-6.1-sol', usage=None)

    class _FakeOpenAI:
        def __init__(self, **kw):
            self.init = kw
            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(sys.modules['openai'], 'OpenAI', _FakeOpenAI,
                        raising=False)
    client = oneshot_digest._oneshot_client('gpt-6.1-sol')
    assert client._inner.init['max_retries'] == 0
    kw = oneshot_digest._oneshot_create_kwargs('gpt-6.1-sol', 'hello')
    reply = client.messages.create(**kw)
    sent = calls[0]
    assert sent['model'] == 'gpt-6.1-sol'
    assert sent['max_completion_tokens'] >= 32000
    assert 'temperature' not in sent
    assert sent['reasoning_effort'] == 'high'
    assert llm_client.response_text(reply) == '{"events": []}'


def test_bakeoff_reads_the_inbox_once_and_writes_one_letter_per_model(
        monkeypatch):
    fetched = []
    monkeypatch.setattr(
        oneshot_digest, '_fetch_window_emails',
        lambda *a, **k: fetched.append(1) or [{'id': 'm1'}, {'id': 'm2'}])
    monkeypatch.setattr(oneshot_digest, '_augment_gathered_emails',
                        lambda emails, **k: emails)
    seen = []

    def _fake_send(db, uid, email, emails=None, days=2, base_url='',
                   model=None, send=True):
        seen.append((model, [e['id'] for e in emails], send))
        return {'_shadow_html': '', 'events': [], 'action_items': []}

    monkeypatch.setattr(oneshot_digest, 'send_shadow_digest', _fake_send)

    class _DB:
        def get_user_children(self, uid):
            return [{'name': 'Jack'}]

        def get_user_digest_history(self, uid, limit=1):
            return []

    rows = oneshot_digest.run_writer_bakeoff(_DB(), 'u1', 'a@b.com')
    assert fetched == [1]
    assert [m for m, _, _ in seen] == list(
        oneshot_digest.WRITER_BAKEOFF_MODELS)
    assert all(ids == ['m1', 'm2'] for _, ids, _ in seen)
    # Founder 2026-10-02: nothing from the bake-off is ever mailed.
    assert all(send is False for _, _, send in seen)
    assert [r['error'] for r in rows] == [None, None, None]
    assert all('titles' in r for r in rows)


def test_report_compares_against_what_she_actually_got():
    delivered = [{'title': 'ECFS Homecoming', 'child': '', 'time': '11:30 AM',
                  'kind': 'event', 'dated': True, '_raw': {}},
                 {'title': 'Return library books', 'child': 'Jack', 'time': '',
                  'kind': 'action', 'dated': False, '_raw': {}}]
    rows = [{'title': 'ECFS Homecoming', 'child': '', 'time': '11:30 AM',
             'kind': 'event', 'dated': True, '_raw': {}},
            {'title': 'Lucie picture day', 'child': 'Lucie', 'time': '',
             'kind': 'event', 'dated': True, '_raw': {}}]
    rep = oneshot_digest.bakeoff_letter_report(
        'alixgrosbard@gmail.com', 'gpt-6.1-sol', rows, delivered,
        [{'name': 'Jack'}, {'name': 'Lucie'}], show_titles=True)
    assert rep['rows'] == 2 and rep['with_kid'] == 1
    assert rep['not_in_delivered_titles'] == ['Lucie picture day [Lucie]']
    assert rep['delivered_missing_titles'] == ['Return library books [Jack]']


def test_route_needs_key_and_dry_run_spawns_nothing(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    assert client.get('/admin/writer-bakeoff?user=x').status_code == 404
    r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                   '&user=eve@evil.com&execute=1')
    assert r.status_code == 400
    r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                   '&user=alixgrosbard@gmail.com&models=gpt-4')
    assert r.status_code == 400
    with patch.object(oneshot_digest, 'spawn_writer_bakeoff') as spawn:
        r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                       '&user=alixgrosbard@gmail.com')
    d = r.get_json()
    assert d['execute'] is False and d['persist'] is False
    assert d['models'] == list(oneshot_digest.WRITER_BAKEOFF_MODELS)
    spawn.assert_not_called()


def test_route_says_what_is_missing(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    monkeypatch.delenv('OPENAI_API_KEY', raising=False)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: True)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: 0)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: 0)
    with patch.object(oneshot_digest, 'spawn_writer_bakeoff') as spawn:
        r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                       '&user=alixgrosbard@gmail.com&execute=1')
    d = r.get_json()
    assert len(d['problems']) == 3
    spawn.assert_not_called()


def test_sol_6_1_counts_as_a_thinking_model():
    assert llm_client._is_reasoning_model('gpt-6.1-sol')
    assert llm_client._is_reasoning_model('gpt-5.6-sol')
    assert not llm_client._is_reasoning_model('gpt-4o')
    assert oneshot_digest._model_rejects_temperature('gpt-6.1-sol')


def test_new_writers_think_hard_and_todays_writer_is_untouched():
    grok = oneshot_digest._oneshot_create_kwargs('grok-4.7', 'hello')
    assert grok['extra_body'] == {'reasoning_effort': 'high'}
    assert grok['max_tokens'] >= 40000
    assert 'temperature' not in grok
    sol = oneshot_digest._oneshot_create_kwargs('gpt-6.1-sol', 'hello')
    assert sol['reasoning_effort'] == 'high'
    today = oneshot_digest._oneshot_create_kwargs('grok-4.6', 'hello')
    assert 'extra_body' not in today and 'reasoning_effort' not in today


def test_a_refused_thinking_setting_still_writes_the_letter():
    calls = []

    class _Msgs:
        def create(self, **kw):
            calls.append(dict(kw))
            if 'extra_body' in kw:
                raise RuntimeError('400 unknown parameter: reasoning_effort')
            return 'ok'

    client = SimpleNamespace(messages=_Msgs())
    kw = oneshot_digest._oneshot_create_kwargs('grok-4.7', 'hello')
    assert oneshot_digest._messages_create(client, **kw) == 'ok'
    assert len(calls) == 2 and 'extra_body' not in calls[1]


def test_other_errors_are_not_swallowed():
    class _Msgs:
        def create(self, **kw):
            raise RuntimeError('500 server error')

    kw = oneshot_digest._oneshot_create_kwargs('grok-4.7', 'hello')
    try:
        oneshot_digest._messages_create(SimpleNamespace(messages=_Msgs()), **kw)
    except RuntimeError as e:
        assert '500' in str(e)
    else:
        raise AssertionError('should have raised')


def test_route_all_runs_every_test_family_one_after_another(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    import web_server

    class _DB:
        def get_user_by_email(self, addr):
            return {'id': 'id-' + addr}

    monkeypatch.setattr(web_server, 'Database', lambda: _DB())
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: True)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: 0)
    with patch.object(oneshot_digest, 'spawn_writer_bakeoff') as spawn:
        r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                       '&user=all&execute=1')
    d = r.get_json()
    assert d['emailed'] is False
    assert 'alixgrosbard@gmail.com' in d['families']
    assert len(d['families']) > 1
    spawn.assert_called_once()
    assert len(spawn.call_args.kwargs['families']) == len(d['families'])



# --- 2026-10-03: a fair grade, one run at a time, quiet hours only -------

def _row(title, day='Sat, Oct 4', kind='event', child='', time=''):
    return {'title': title, 'day': day, 'kind': kind, 'child': child,
            'time': time, 'dated': day != 'no date', '_raw': {}}


class _FakeJudge:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []
        self.messages = self

    def create(self, **kw):
        self.prompts.append(kw['messages'][0]['content'])
        block = type('B', (), {'text': self.reply})()
        return type('R', (), {'content': [block]})()


def test_judge_is_blind_and_maps_grades_back_to_each_writer():
    import random
    letters = {'grok-4.6': [_row('Soccer game'), _row('Picture day')],
               'gpt-6.1-sol': [_row('Piano', day='no date')]}
    rng = random.Random(7)
    order = list(letters)
    random.Random(7).shuffle(order)
    sol_label = 'AB'[order.index('gpt-6.1-sol')]
    reply = json.dumps({
        'letters': {
            'A': {'wrong_date': [], 'wrong_kid': [], 'missed': [],
                  'repeats': [], 'junk': []},
            'B': {'wrong_date': [], 'wrong_kid': [], 'missed': [],
                  'repeats': [], 'junk': []},
            sol_label: {
                'wrong_date': [{'row': 'Piano', 'quote': 'piano at 3:30'}],
                'wrong_kid': [], 'missed': [], 'repeats': [], 'junk': []}}})
    judge = _FakeJudge(reply)
    out = oneshot_digest.bakeoff_judge(
        'a@b.com',
        [{'subject': 'Piano', 'body': 'Jack has piano at 3:30 on Friday'}],
        [{'name': 'Jack', 'grade': '2'}], letters, client=judge, rng=rng,
        today_iso='2026-10-05')
    prompt = judge.prompts[0]
    # Blind: no writer name reaches the grader.
    for name in ('grok', 'sol', 'gpt', 'delivered'):
        assert name not in prompt.lower()
    assert 'Jack' in prompt
    assert 'Monday, October 5, 2026' in prompt
    assert out['grades']['gpt-6.1-sol']['wrong_date'] == [
        {'row': 'Piano', 'quote': 'piano at 3:30'}]
    assert out['counts']['gpt-6.1-sol']['wrong_date'] == 1
    assert 'best' not in out
    assert sorted(out['key'].values()) == sorted(letters)


def test_judge_failure_is_reported_not_raised():
    out = oneshot_digest.bakeoff_judge(
        'a@b.com', [], [], {'x': [_row('a')], 'y': [_row('b')]},
        client=_FakeJudge('no json here'))
    assert 'error' in out and 'grades' not in out


def test_bakeoff_runs_the_judge_on_the_letters_it_wrote(monkeypatch):
    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails',
                        lambda *a, **k: [{'id': 'm1'}])
    monkeypatch.setattr(oneshot_digest, '_augment_gathered_emails',
                        lambda emails, **k: emails)
    monkeypatch.setattr(
        oneshot_digest, 'send_shadow_digest',
        lambda *a, **k: {
            '_shadow_html': 'x', 'events': [],
            '_writer_draft': {'events': [
                {'title': 'Soccer game', 'date': '2026-10-09'}]}})
    monkeypatch.setattr(oneshot_digest, 'bakeoff_rows',
                        lambda html: [_row('Soccer game')] if html else [])
    calls = []

    def _judge(email, emails, children, letters, **kw):
        calls.append((sorted(letters), kw.get('stage')))
        return {'ok': 1}

    monkeypatch.setattr(oneshot_digest, 'bakeoff_judge', _judge)

    class _DB:
        def get_user_children(self, uid):
            return []

        def get_user_digest_history(self, uid, limit=1):
            return [{'digest_content': 'x'}]

    oneshot_digest.run_writer_bakeoff(_DB(), 'u1', 'a@b.com')
    # The old delivered letter is logged, never graded against this mail.
    assert [stage for _names, stage in calls] == ['draft', 'finished']
    for names, _stage in calls:
        assert 'delivered' not in names
        assert names == sorted(oneshot_digest.WRITER_BAKEOFF_MODELS)


def test_quiet_hours_are_overnight_eastern():
    from datetime import datetime, timezone
    at = lambda h: datetime(2026, 10, 3, h, 30, tzinfo=timezone.utc)
    assert oneshot_digest.bakeoff_quiet_now(at(2))      # 10:30pm EDT
    assert oneshot_digest.bakeoff_quiet_now(at(9))      # 5:30am EDT
    assert not oneshot_digest.bakeoff_quiet_now(at(10))  # 6:30am EDT
    assert not oneshot_digest.bakeoff_quiet_now(at(12))  # 8:30am EDT
    assert not oneshot_digest.bakeoff_quiet_now(at(16))  # 12:30pm EDT
    assert oneshot_digest.bakeoff_quiet_now(at(18))     # 2:30pm EDT
    assert oneshot_digest.bakeoff_quiet_now(at(21))     # 5:30pm EDT
    assert not oneshot_digest.bakeoff_quiet_now(at(22))  # 6:30pm EDT
    assert not oneshot_digest.bakeoff_quiet_now(at(23))  # 7:30pm EDT


def test_only_one_bakeoff_runs_at_a_time(monkeypatch):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(oneshot_digest, 'run_writer_bakeoff',
                        lambda *a, **k: gate.wait(5))
    first = oneshot_digest.spawn_writer_bakeoff(
        None, None, families=[('u1', 'a@b.com')], quiet_only=False)
    try:
        assert first is not None
        assert oneshot_digest.bakeoff_running()
        second = oneshot_digest.spawn_writer_bakeoff(
            None, None, families=[('u2', 'c@d.com')], quiet_only=False)
        assert second is None
    finally:
        gate.set()
        first.join(5)
    assert not oneshot_digest.bakeoff_running()


def test_bakeoff_stops_before_a_family_outside_quiet_hours(monkeypatch):
    ran = []
    monkeypatch.setattr(oneshot_digest, 'run_writer_bakeoff',
                        lambda db, uid, email, **k: ran.append(email))
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: False)
    t = oneshot_digest.spawn_writer_bakeoff(
        None, None, families=[('u1', 'a@b.com')])
    t.join(5)
    assert ran == []


def test_route_refuses_outside_quiet_hours_and_takes_a_list(client,
                                                            monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    import web_server

    class _DB:
        def get_user_by_email(self, addr):
            return {'id': 'id-' + addr}

    monkeypatch.setattr(web_server, 'Database', lambda: _DB())
    monkeypatch.setattr(oneshot_digest, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: 0)
    url = ('/admin/writer-bakeoff?key=test-admin-key-only&execute=1'
           '&user=alixgrosbard@gmail.com,beckykatzdavis@gmail.com')
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: False)
    with patch.object(oneshot_digest, 'spawn_writer_bakeoff') as spawn:
        d = client.get(url).get_json()
    spawn.assert_not_called()
    assert any('1pm' in p for p in d['problems'])
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: True)
    with patch.object(oneshot_digest, 'spawn_writer_bakeoff') as spawn:
        d = client.get(url).get_json()
    assert d['families'] == ['alixgrosbard@gmail.com',
                             'beckykatzdavis@gmail.com']
    spawn.assert_called_once()
    r = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                   '&user=alixgrosbard@gmail.com,eve@evil.com')
    assert r.status_code == 400


def test_route_refuses_while_a_letter_is_being_written(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('OPENAI_API_KEY', 'sk-proj-test')
    import web_server

    class _DB:
        def get_user_by_email(self, addr):
            return {'id': 'id-' + addr}

    monkeypatch.setattr(web_server, 'Database', lambda: _DB())
    monkeypatch.setattr(oneshot_digest, 'bakeoff_running', lambda: False)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: True)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: 2)
    with patch.object(oneshot_digest, 'spawn_writer_bakeoff') as spawn:
        d = client.get('/admin/writer-bakeoff?key=test-admin-key-only'
                       '&user=alixgrosbard@gmail.com&execute=1').get_json()
    spawn.assert_not_called()
    assert any('being written' in p for p in d['problems'])


def test_bakeoff_waits_for_a_letter_to_finish(monkeypatch):
    counts = iter([1, 1, 0])
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: next(counts, 0))
    monkeypatch.setattr(oneshot_digest, 'BAKEOFF_WAIT_SECONDS', 0)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: True)
    ran = []
    monkeypatch.setattr(oneshot_digest, 'run_writer_bakeoff',
                        lambda db, uid, email, **k: ran.append(email))
    t = oneshot_digest.spawn_writer_bakeoff(
        None, None, families=[('u1', 'a@b.com')])
    t.join(5)
    assert ran == ['a@b.com']


def test_bakeoff_gives_up_if_letters_never_stop(monkeypatch):
    monkeypatch.setattr(oneshot_digest, 'bakeoff_letters_in_flight',
                        lambda: 1)
    monkeypatch.setattr(oneshot_digest, 'BAKEOFF_WAIT_SECONDS', 0)
    monkeypatch.setattr(oneshot_digest, 'BAKEOFF_MAX_WAITS', 2)
    monkeypatch.setattr(oneshot_digest, 'bakeoff_quiet_now', lambda: True)
    ran = []
    monkeypatch.setattr(oneshot_digest, 'run_writer_bakeoff',
                        lambda db, uid, email, **k: ran.append(email))
    t = oneshot_digest.spawn_writer_bakeoff(
        None, None, families=[('u1', 'a@b.com')])
    t.join(5)
    assert ran == []


def test_a_mistake_counts_only_when_the_quote_is_in_the_email():
    emails = [{'subject': 'Picture day',
               'body': 'Picture Day is Friday October 9 for Jack'}]
    letters = {'grok-4.6': [_row('Picture day', day='Oct 2', child='Lucie')]}
    reply = json.dumps({'letters': {'A': {
        'wrong_date': [{'row': 'Picture day', 'quote': 'Friday October 9'}],
        'wrong_kid': [{'row': 'Picture day', 'quote': 'not in the mail'}],
        'missed': [{'item': 'Soccer', 'quote': ''}],
        'repeats': [], 'junk': []}}})
    out = oneshot_digest.bakeoff_judge(
        'a@b.com', emails, [{'name': 'Jack'}], letters,
        client=_FakeJudge(reply), today_iso='2026-10-05')
    grade = out['grades']['grok-4.6']
    assert grade['wrong_date'] == [
        {'row': 'Picture day', 'quote': 'Friday October 9'}]
    assert grade['wrong_kid'] == []
    assert grade['missed'] == []
    assert out['counts']['grok-4.6'] == {
        'wrong_date': 1, 'wrong_kid': 0, 'missed': 0}
    kinds = {item['kind'] for item in grade['unverified']}
    assert kinds == {'wrong_kid', 'missed'}


def test_judge_sees_the_end_of_a_long_email_and_todays_date():
    body = ('hello ' * 400) + ' UNIQUE_SPRING_FACT soccer on May 2'
    judge = _FakeJudge(json.dumps({'letters': {'A': {
        'wrong_date': [], 'wrong_kid': [], 'missed': [],
        'repeats': [], 'junk': []}}}))
    oneshot_digest.bakeoff_judge(
        'a@b.com', [{'subject': 'Spring', 'body': body}],
        [{'name': 'Jack'}],
        {'grok-4.6': [_row('Soccer')]},
        client=judge, today_iso='2026-10-05')
    prompt = judge.prompts[0]
    assert 'UNIQUE_SPRING_FACT' in prompt
    assert 'TODAY IS Monday, October 5, 2026' in prompt
    assert 'first draft' not in prompt
    assert 'finished letter' in prompt


def test_draft_prompt_says_it_is_the_first_draft():
    judge = _FakeJudge(json.dumps({'letters': {'A': {}}}))
    oneshot_digest.bakeoff_judge(
        'a@b.com', [{'subject': 's', 'body': 'soccer Friday'}],
        [], {'grok-4.6': [_row('Soccer')]},
        client=judge, today_iso='2026-10-05', stage='draft')
    assert 'first draft' in judge.prompts[0]


def test_writer_draft_is_a_private_copy():
    parsed = {'events': [{'title': 'Soccer', 'date': '2026-10-09',
                          'description': 'at the park'}],
              'action_items': []}
    snap = oneshot_digest._snapshot_writer_rows(parsed)
    parsed['events'][0]['title'] = 'Changed'
    parsed['events'].append({'title': 'Extra'})
    assert snap['events'][0]['title'] == 'Soccer'
    assert len(snap['events']) == 1
    rows = oneshot_digest.bakeoff_draft_rows(snap)
    assert rows[0]['title'] == 'Soccer'
    assert rows[0]['day'] == '2026-10-09'
    assert 'park' in rows[0]['detail']


def test_judge_asks_chatgpt_before_claude(monkeypatch):
    created = {}

    def _make(**kw):
        created['kw'] = kw
        return _FakeJudge(json.dumps({'letters': {'A': {
            'wrong_date': [], 'wrong_kid': [], 'missed': [],
            'repeats': [], 'junk': []}}}))

    monkeypatch.setattr(llm_client, 'make_openai_check_client', _make)
    monkeypatch.setattr(llm_client, 'check_openai_model',
                        lambda: 'gpt-5.6-sol')
    claude = []
    monkeypatch.setattr(oneshot_digest, '_judge_client',
                        lambda: claude.append(1))
    out = oneshot_digest.bakeoff_judge(
        'a@b.com', [{'subject': 's', 'body': 'soccer Friday'}],
        [], {'grok-4.6': [_row('Soccer')]}, today_iso='2026-10-05')
    assert created['kw']['timeout'] == 600.0
    assert claude == []
    assert out['judge'] == 'gpt-5.6-sol'
    assert 'error' not in out


def test_judge_falls_back_to_claude_when_chatgpt_is_down(monkeypatch):
    def _boom(**kw):
        raise RuntimeError('no key')

    monkeypatch.setattr(llm_client, 'make_openai_check_client', _boom)
    monkeypatch.setattr(
        oneshot_digest, '_judge_client',
        lambda: _FakeJudge(json.dumps({'letters': {'A': {}}})))
    out = oneshot_digest.bakeoff_judge(
        'a@b.com', [{'subject': 's', 'body': 'soccer Friday'}],
        [], {'grok-4.6': [_row('Soccer')]}, today_iso='2026-10-05')
    assert out['judge'] == oneshot_digest.WRITER_JUDGE_MODEL
    assert 'error' not in out


def _night(family, night, model, wrong_date=0, wrong_kid=0, missed=0):
    return {'family': family, 'night': night, 'model': model,
            'stage': 'finished', 'wrong_date': wrong_date,
            'wrong_kid': wrong_kid, 'missed': missed}


def test_a_new_writer_wins_only_on_dates_then_kids_then_misses():
    families = ('a', 'b', 'c')
    nights = ('2026-10-01', '2026-10-02', '2026-10-03')
    rows = []
    for family in families:
        for night in nights:
            rows.append(_night(family, night, 'grok-4.6', wrong_date=1))
            # Fewer wrong dates, even with more misses: this one wins.
            rows.append(_night(family, night, 'grok-4.7', missed=4))
            # Fewer misses, but more wrong dates: this one loses.
            rows.append(_night(family, night, 'gpt-6.1-sol',
                               wrong_date=2))
    verdict = oneshot_digest.bakeoff_campaign(rows)
    assert verdict['ready'] is True
    assert verdict['winner'] == 'grok-4.7'


def test_a_tie_with_todays_writer_is_not_a_win():
    rows = []
    for family in ('a', 'b', 'c'):
        for night in ('2026-10-01', '2026-10-02', '2026-10-03'):
            rows.append(_night(family, night, 'grok-4.6', missed=1))
            rows.append(_night(family, night, 'grok-4.7', missed=1))
    verdict = oneshot_digest.bakeoff_campaign(rows)
    assert verdict['ready'] is True
    assert verdict['winner'] is None


def test_campaign_waits_for_three_families_and_three_nights():
    rows = [
        _night('a', '2026-10-01', 'grok-4.6', wrong_date=2),
        _night('a', '2026-10-01', 'grok-4.7'),
        _night('b', '2026-10-02', 'grok-4.6', wrong_date=2),
        _night('b', '2026-10-02', 'grok-4.7'),
    ]
    verdict = oneshot_digest.bakeoff_campaign(rows)
    assert verdict['ready'] is False
    assert verdict['winner'] is None
    # Draft grades never decide the winner.
    rows.append(_night('c', '2026-10-03', 'grok-4.6', wrong_date=2))
    rows.append({**_night('c', '2026-10-03', 'grok-4.7'), 'stage': 'draft'})
    assert oneshot_digest.bakeoff_campaign(rows)['ready'] is False


def test_equal_dates_then_a_wrong_kid_loses():
    rows = []
    for family in ('a', 'b', 'c'):
        for night in ('2026-10-01', '2026-10-02', '2026-10-03'):
            rows.append(_night(family, night, 'grok-4.6',
                               wrong_date=1, wrong_kid=0, missed=3))
            rows.append(_night(family, night, 'grok-4.7',
                               wrong_date=1, wrong_kid=1, missed=0))
    verdict = oneshot_digest.bakeoff_campaign(rows)
    assert verdict['ready'] is True
    assert verdict['winner'] is None
