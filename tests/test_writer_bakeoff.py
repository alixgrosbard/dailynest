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
    letters = {'delivered': [_row('Soccer game')],
               'grok-4.6': [_row('Soccer game'), _row('Picture day')],
               'gpt-6.1-sol': [_row('Piano 3:30 AM', day='no date')]}
    rng = random.Random(7)
    order = list(letters)
    random.Random(7).shuffle(order)
    sol_label = 'ABC'[order.index('gpt-6.1-sol')]
    reply = json.dumps({
        'letters': {
            'A': {'missed': [], 'wrong': [], 'junk': [], 'repeats': [],
                  'score': 5},
            'B': {'missed': [], 'wrong': [], 'junk': [], 'repeats': [],
                  'score': 6},
            'C': {'missed': [], 'wrong': [], 'junk': [], 'repeats': [],
                  'score': 7},
            sol_label: {'missed': ['Picture day'], 'wrong': ['Piano 3:30 AM'],
                        'junk': [], 'repeats': [], 'score': 2}},
        'best': 'ABC'[order.index('grok-4.6')], 'why': 'complete'})
    judge = _FakeJudge(reply)
    out = oneshot_digest.bakeoff_judge(
        'a@b.com', [{'subject': 'Picture day Oct 4', 'body': 'Picture day'}],
        [{'name': 'Jack', 'grade': '2'}], letters, client=judge, rng=rng)
    prompt = judge.prompts[0]
    # Blind: no writer name reaches the grader.
    for name in ('grok', 'sol', 'gpt', 'delivered'):
        assert name not in prompt.lower()
    assert 'Picture day Oct 4' in prompt and 'Jack' in prompt
    assert out['best'] == 'grok-4.6'
    assert out['grades']['gpt-6.1-sol']['score'] == 2
    assert out['grades']['gpt-6.1-sol']['wrong'] == ['Piano 3:30 AM']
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
        lambda *a, **k: {'_shadow_html': 'x', 'events': []})
    monkeypatch.setattr(oneshot_digest, 'bakeoff_rows',
                        lambda html: [_row('Soccer game')] if html else [])
    seen = {}
    monkeypatch.setattr(
        oneshot_digest, 'bakeoff_judge',
        lambda email, emails, children, letters: seen.setdefault(
            'letters', sorted(letters)) and {'ok': 1})

    class _DB:
        def get_user_children(self, uid):
            return []

        def get_user_digest_history(self, uid, limit=1):
            return [{'digest_content': 'x'}]

    oneshot_digest.run_writer_bakeoff(_DB(), 'u1', 'a@b.com')
    assert seen['letters'] == sorted(
        ['delivered'] + list(oneshot_digest.WRITER_BAKEOFF_MODELS))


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


def test_a_failed_practice_copy_never_emails_the_founder(monkeypatch):
    """Founder 2026-10-05: a ChatGPT 500 inside the bake-off sent an
    alert saying Jordan got no briefing. A shadow is a practice copy;
    its failure logs and never reaches the alert or the outage pager."""
    alerts = []
    monkeypatch.setattr(oneshot_digest, 'maybe_alert_failclosed',
                        lambda *a, **k: alerts.append(a) or True)
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest',
        lambda *a, **k: {'error': 'brief_chunks chunk 4 failed: Error '
                                  'code: 500 server_error'})
    parsed = oneshot_digest.send_shadow_digest(
        None, 1, 'family@example.com', model='gpt-6.1-sol', send=False)
    assert parsed.get('error')
    assert alerts == []
