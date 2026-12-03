"""The writer benchmark's production path (writer_path_bench.py).

Everything here is offline: the writer and the checker are fakes that answer
through the real engine (the writer through oneshot_digest._messages_create),
and every test blocks the network and fails if anything tried to connect.
"""
import copy
import json
import os
import socket
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import llm_client  # noqa: E402
import model_cost_bench as bench  # noqa: E402
import oneshot_xai_compare as cmp  # noqa: E402
import writer_path_bench as wpb  # noqa: E402

NEUTRAL_CHECK_REPLY = '{"rows": [], "pairs": []}'
MARKER = 'zzqxmarker'


def _event(title, date, child, quote, num, time='', description='',
           layer='must_know', subject=''):
    return {'title': title, 'date': date, 'time': time, 'child': child,
            'location': '', 'description': description, 'layer': layer,
            'source_subject': subject, 'source_email_num': num,
            'source_quote': quote}


def _todo(task, child, quote, num, subject='', layer='must_know',
          deadline=None, **extra):
    row = {'task': task, 'deadline': deadline, 'child': child,
           'urgency': 'medium', 'layer': layer, 'source_subject': subject,
           'source_email_num': num, 'source_quote': quote, 'description': ''}
    row.update(extra)
    return row


PRACTICE = 'Fall After School Practice starts September 2'
PICNIC = 'Pre-K Welcome Picnic and Orientation'
CHESS = 'Thursday chess lessons begin September 10'


def writer_payload(handbook_child='Lucie', rsvp_deadline=None,
                   practice_child='Jack'):
    """What a writer that follows today's rules returns for the pack: six
    real to-dos, undated RSVP, handbook labelled Lucie."""
    return {
        'summary': 'Baseball starts Sept 2 and the picnic is Sept 8.',
        'events': [
            _event('New York Empire Baseball: Fall After School Practice',
                   '2026-09-02', practice_child,
                   'First practice is Wednesday, September 2 at 3:30 PM', 1,
                   time='3:30 PM', description='First practice',
                   subject=PRACTICE),
            _event('ECFS Welcome Picnic', '2026-09-08', 'Lucie',
                   'Lucie is invited to the ECFS Welcome Picnic on Tuesday, '
                   'September 8', 2, subject=PICNIC),
            _event('ECFS Pre-K Orientation for parents', '2026-09-09',
                   'Lucie', 'Pre-K Orientation for parents is Wednesday, '
                   'September 9 at 9:00 AM', 2, time='9:00 AM',
                   subject=PICNIC),
            _event('ECFS: first day of 1st grade', '2026-09-10', 'Jack',
                   'First day of school for 1st grade (Jack) is Thursday, '
                   'September 10 at 8:45 AM', 2, time='8:45 AM',
                   subject=PICNIC),
            _event('ECFS Chess: Thursday lessons begin', '2026-09-10', 'Jack',
                   "Jack's chess lessons begin Thursday, September 10", 3,
                   description='Meets every Thursday', layer='worth_knowing',
                   subject=CHESS),
        ],
        'action_items': [
            _todo('Register Jack for Soccer Stars fall league if you have '
                  'not', 'Jack', 'Register separately for Soccer Stars fall '
                  'league if you have not', 1, subject=PRACTICE,
                  layer='worth_knowing'),
            _todo('RSVP for the ECFS Welcome Picnic', 'Lucie', 'Please RSVP',
                  2, subject=PICNIC, deadline=rsvp_deadline,
                  related_event_title='ECFS Welcome Picnic',
                  related_event_date='2026-09-08'),
            _todo("Upload Jack's OTC Medication Form to Magnus Health",
                  'Jack', "Upload Jack's OTC Medication Form to Magnus "
                  'Health', 2, subject=PICNIC),
            _todo("Upload Lucie's immunization records to Magnus Health",
                  'Lucie', "Lucie's immunization records and sign the ECFS "
                  'Handbook', 2, subject=PICNIC),
            _todo('Sign the ECFS Handbook Attestation in Magnus Health',
                  handbook_child, 'sign the ECFS Handbook Attestation in '
                  'Magnus Health', 2, subject=PICNIC),
            _todo('Register Jack for chess in Sawyer if he is not already '
                  'on the list', 'Jack', 'Register in Sawyer if he is not '
                  'already on the list', 3, subject=CHESS,
                  layer='worth_knowing'),
        ],
    }


def _message(text, model='fake-model', input_tokens=1000, output_tokens=500):
    return types.SimpleNamespace(
        content=[types.SimpleNamespace(type='text', text=text)],
        usage=types.SimpleNamespace(input_tokens=input_tokens,
                                    output_tokens=output_tokens),
        stop_reason='end_turn', model=model)


class FakeWriter:
    """An Anthropic-shaped client. `payload` is JSON-encoded on every call;
    `text` overrides it with raw text; `on_call` runs inside create()."""

    def __init__(self, payload=None, text=None, on_call=None):
        self.payload = payload
        self.text = text
        self.on_call = on_call
        self.calls = []
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.calls.append(kw)
        if self.on_call:
            self.on_call()
        body = self.text if self.text is not None else json.dumps(
            self.payload)
        return _message(body, model='fake-writer')


class FakeChecker:
    def __init__(self, state):
        self.state = state
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.state.calls.append(kw)
        return _message(NEUTRAL_CHECK_REPLY, model='fake-checker',
                        input_tokens=2000, output_tokens=100)


class CheckerState:
    def __init__(self):
        self.builds = 0
        self.calls = []


SUITE_SWITCHES = (
    'SAME_FACT_JUDGE_ENABLED', 'DATE_SECOND_READ', 'CLEAN_LETTER',
    'SINCE_YESTERDAY', 'TOMORROW_PREP', 'REMINDER_MEMORY_ENABLED',
    'SOURCE_CORRECTION_SKIP', 'EMPTY_LETTER_RETRY_LIMITS',
    'OCR_SKIP_SIGNATURE_IMAGES', 'ATTACHMENT_TRANSCRIPT_REUSE_ENABLED',
)


@pytest.fixture(autouse=True)
def offline(monkeypatch, _clean_letter_off_unless_asked):
    """No network (anything that tries to connect fails the test), a fake
    checker behind all three of the real checker builders, and the switches
    the shared test setup turns off put back to their code defaults, which is
    what the benchmark runs at."""
    for name in SUITE_SWITCHES:
        monkeypatch.delenv(name, raising=False)
    attempts = []

    def refuse(self, address, *a, **k):
        attempts.append(address)
        raise OSError('the network is blocked in this test')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    state = CheckerState()

    def build(*_a, **_k):
        state.builds += 1
        return FakeChecker(state)

    for name in ('make_check_client', 'make_openai_check_client',
                 'make_anthropic_check_client'):
        monkeypatch.setattr(llm_client, name, build)
    for name in (llm_client.WRITER_MODEL_ENV, 'IMAGE_OCR_MODEL'):
        monkeypatch.setenv(name, os.environ.get(name, ''))
    yield state
    assert attempts == [], f'something tried to connect: {attempts}'


@pytest.fixture
def checker(offline):
    return offline


def run(writer, **kw):
    return wpb.run_production_letter(writer, **kw)


def summary(result):
    return cmp.summarize_run(result['printed'])


def printed_todos(result):
    return result['printed']['action_items']


def _row(result, key, needle):
    rows = result['printed'][key]
    found = [r for r in rows if needle in (r.get('task') or r.get('title')
                                           or '').lower()]
    assert len(found) == 1, (needle, [r.get('task') or r.get('title')
                                      for r in rows])
    return found[0]


# a. a rule following writer passes the checklist on the production path

def test_a_rule_following_writer_passes_all_ten_rows(checker):
    res = run(FakeWriter(writer_payload()))
    s = summary(res)
    assert res['error'] == ''
    assert s['keep']['missed'] == [] and s['keep']['kept'] == 10
    assert s['junk']['hits'] == [] and s['pass'] is True
    exact = cmp.summarize_run(res['printed'], exact_kid=True)
    assert exact['keep']['missed'] == [] and exact['pass'] is True
    assert res['one_brain'] is True
    assert res['problems'] == []
    assert res['path'] == wpb.PATH_PRODUCTION


def test_the_to_do_cap_of_five_does_not_exist_on_this_path(checker):
    res = run(FakeWriter(writer_payload()))
    assert len(printed_todos(res)) == 6
    assert res['printed_counts']['todos'] == 6
    assert res['engine_counts']['todos'] == 6
    assert res['todos_not_printed'] == 0


# b. the older path prints five to-dos for the same writer output

def test_the_older_path_prints_five_to_dos_for_the_same_writer_output(
        checker):
    """The reason for this change: the two paths differ on this pack. The
    older mode caps undated to-dos at five in the engine; the production
    path prints all six."""
    payload = writer_payload()
    older = cmp._run_brief(cmp.KEEP_EMAILS + cmp.JUNK_EMAILS,
                           FakeWriter(payload))
    production = run(FakeWriter(payload))
    assert older['_actions_before_cap'] == 6
    assert len(older['action_items']) == 5
    assert len(printed_todos(production)) == 6
    assert len(older['action_items']) != len(printed_todos(production))


# c. kid label clean-up is the production one

def test_a_family_label_on_the_handbook_prints_no_pill_and_passes(checker):
    res = run(FakeWriter(writer_payload(handbook_child='Family')))
    handbook = _row(res, 'action_items', 'handbook')
    assert handbook['child'] == 'Unknown'
    assert summary(res)['keep']['missed'] == []


def test_a_lucie_label_on_the_handbook_prints_lucie_and_passes(checker):
    res = run(FakeWriter(writer_payload(handbook_child='Lucie')))
    assert _row(res, 'action_items', 'handbook')['child'] == 'Lucie'
    assert summary(res)['keep']['missed'] == []


def test_the_older_path_keeps_family_on_the_handbook_and_misses_the_row(
        checker):
    """Family is not an accepted handbook label. The older path lets it
    stand (and misses the row); the production path cannot print it."""
    older = cmp._run_brief(
        cmp.KEEP_EMAILS + cmp.JUNK_EMAILS,
        FakeWriter(writer_payload(handbook_child='Family')))
    handbook = [a for a in older['action_items']
                if 'handbook' in a['task'].lower()]
    assert handbook and handbook[0]['child'] == 'Family'
    missed = cmp.score_keep(older)['missed']
    assert any(m['needles'] == ('handbook',) for m in missed)


# d. a wrong kid on an event the row's own evidence does not support

def test_a_wrong_kid_on_the_baseball_event_is_blanked_and_scored_on_the_pill(
        checker):
    """The writer labels Jack's baseball practice Lucie. Production does not
    guess the right kid: the kid tag rule (kid_tag.decide) keeps a single
    name only when the row's own evidence names that kid, and nothing in
    this row's title, detail or cited quote names Lucie, so the pill is
    blanked and never filled in. The row prints with no pill, and the
    checklist (which wants Jack) reads the printed pill, so it reports the
    row as missed."""
    res = run(FakeWriter(writer_payload(practice_child='Lucie')))
    practice = _row(res, 'events', 'baseball')
    assert practice['child'] == 'Unknown'
    missed = summary(res)['keep']['missed']
    assert [m['needles'] for m in missed] == [('empire', 'baseball')]
    assert 'child is Unknown' in missed[0]['why']
    assert res['problems'] == []


# e. an RSVP dated with the picnic day

def test_an_rsvp_dated_with_the_picnic_day_fails_the_undated_row(checker):
    """Production does not strip it. The date checks only prove a date
    against the email's own words, and the picnic day is stated in that
    email, so the date stays and prints. Only the writer's own rule (an RSVP
    with no stated due date has no deadline) keeps the row undated; the
    checklist row catches a writer that breaks it."""
    res = run(FakeWriter(writer_payload(rsvp_deadline='2026-09-08')))
    rsvp = _row(res, 'action_items', 'rsvp')
    assert rsvp['deadline'] == '2026-09-08'
    missed = summary(res)['keep']['missed']
    assert [m['needles'] for m in missed] == [('rsvp', 'picnic')]
    assert missed[0]['undated'] is True


# f. junk

def _ticketmaster_todo():
    return _todo('Buy Gabriel Iglesias tickets', '',
                 'Gabriel Iglesias added extra comedy dates this fall', 6,
                 subject='Gabriel Iglesias \u2013 extra dates',
                 layer='worth_knowing')


def test_a_junk_to_do_the_writer_keeps_prints_and_is_a_junk_hit(checker):
    """The frozen junk needle list hides rows in the older letter mode. On
    the one-brain path it does not run: the writer is the only editor, so a
    Ticketmaster row the writer keeps is printed, not hidden, and the
    benchmark counts it as a junk hit."""
    payload = writer_payload()
    payload['action_items'].append(_ticketmaster_todo())
    res = run(FakeWriter(payload))
    assert res['printed_counts']['hidden'] == 0
    assert _row(res, 'action_items', 'gabriel')
    hits = summary(res)['junk']['hits']
    assert len(hits) == 1 and hits[0]['needle'] == 'gabriel iglesias'
    assert summary(res)['pass'] is False


def test_a_junk_event_dated_beyond_the_render_window_never_prints(checker):
    """Not a clean bill for the writer: the renderer's date window (30 days
    when the letter already has ten rows inside it) leaves a far dated row
    out of the print, so the junk check cannot see it. Undated, the same
    row prints and is a hit."""
    junk = _event('Gabriel Iglesias extra comedy dates', '2026-10-10', '',
                  'Gabriel Iglesias added extra comedy dates this fall', 6,
                  layer='worth_knowing')
    far = writer_payload()
    far['events'].append(junk)
    res = run(FakeWriter(far))
    assert res['engine_counts']['events'] == 6
    assert res['printed_counts']['events'] == 5
    assert summary(res)['junk']['hits'] == []
    undated = writer_payload()
    undated['events'].append(dict(junk, date=''))
    res = run(FakeWriter(undated))
    assert len(summary(res)['junk']['hits']) == 1


# g. second readers

def test_both_second_readers_run_and_are_counted(checker):
    res = run(FakeWriter(writer_payload()))
    sr = res['second_readers']
    assert sr['enabled'] is True
    assert sr['date_second_read']['reads'] >= 1
    assert sr['date_second_read']['asked'] >= 1
    assert sr['date_second_read']['mode'] == 'act'
    assert sr['date_second_read']['errors'] == []
    assert sr['same_fact_judge']['scope'] == 'fleet'
    assert sr['same_fact_judge']['judge_calls'] >= 1
    assert sr['same_fact_judge']['judge_failures'] == 0
    assert sr['client_build_failures'] == []
    steps = {c['step'] for c in sr['calls']}
    assert steps == {'date_second_read', 'same_fact_judge'}
    assert sr['usage']['calls'] == len(sr['calls']) == len(checker.calls)
    assert sr['usage']['errors'] == 0
    assert sr['usage']['input_tokens'] == 2000 * sr['usage']['calls']
    assert sr['usage']['served_models'] == ['fake-checker']
    assert res['problems'] == []


def test_the_second_reader_accounting_holds_counts_not_letter_text(checker):
    res = run(FakeWriter(writer_payload()))
    blob = json.dumps(res['second_readers'])
    for word in ('Magnus', 'Picnic', 'Empire', 'Soccer', 'chess'):
        assert word not in blob


def test_one_checker_build_is_counted_once_per_reader(checker):
    res = run(FakeWriter(writer_payload()))
    assert checker.builds == len(res['second_readers']['calls'])


def test_a_missing_checker_key_is_a_problem_and_the_run_does_not_pass(
        monkeypatch, checker):
    def no_key(*_a, **_k):
        raise RuntimeError('the letter double-check needs OPENAI_API_KEY')
    for name in ('make_check_client', 'make_openai_check_client',
                 'make_anthropic_check_client'):
        monkeypatch.setattr(llm_client, name, no_key)
    res = run(FakeWriter(writer_payload()))
    sr = res['second_readers']
    assert {f['step'] for f in sr['client_build_failures']} == {
        'date_second_read', 'same_fact_judge'}
    assert all(f['error'] == 'RuntimeError'
               for f in sr['client_build_failures'])
    assert any('checker client could not be built' in p
               for p in res['problems'])
    out = _bench_production(monkeypatch, FakeWriter(writer_payload()))
    assert out['runs'][0]['pass'] is False
    assert out['runs'][0]['problems']
    assert out['pass_all'] is False


def test_switching_the_second_readers_off_builds_no_checker(checker):
    res = run(FakeWriter(writer_payload()), second_readers=False)
    assert checker.builds == 0 and checker.calls == []
    sr = res['second_readers']
    assert sr['enabled'] is False
    assert sr['date_second_read']['reads'] == 0
    assert sr['same_fact_judge']['applies'] == 0
    assert sr['usage']['calls'] == 0
    assert res['problems'] == []
    assert summary(res)['pass'] is True


def test_a_second_reader_error_summary_is_a_problem(monkeypatch, checker):
    import date_second_read
    real = date_second_read.read_letter

    def failing(*a, **k):
        out = real(*a, **k)
        out['error'] = 'unreadable answer'
        return out
    monkeypatch.setattr(date_second_read, 'read_letter', failing)
    res = run(FakeWriter(writer_payload()))
    reads = res['second_readers']['date_second_read']
    assert reads['errors'] == ['unreadable answer'] * reads['reads']
    assert reads['reads'] >= 1
    assert any('date second read reported an error' in p
               for p in res['problems'])


def test_a_judge_that_fails_every_attempt_is_a_problem(monkeypatch, checker):
    import same_fact_judge

    def failing(*a, **k):
        raise ValueError('same-fact judge: unreadable answer')
    monkeypatch.setattr(same_fact_judge, 'judge', failing)
    res = run(FakeWriter(writer_payload()))
    assert res['second_readers']['same_fact_judge']['judge_failures'] >= 1
    assert any('same-fact judge was asked and every attempt failed' in p
               for p in res['problems'])


# h. safety

def test_a_clean_run_never_asks_for_credentials_or_sends(monkeypatch,
                                                         checker):
    import auth
    import email_service
    real_calls = []
    monkeypatch.setattr(auth, 'get_user_credentials',
                        lambda *a, **k: real_calls.append('creds'))
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: real_calls.append('send'))
    res = run(FakeWriter(writer_payload()))
    assert real_calls == []
    assert res['problems'] == []


def test_a_send_or_a_mailbox_request_inside_the_run_is_a_problem(
        monkeypatch, checker):
    import auth
    import email_service
    real_calls = []
    monkeypatch.setattr(email_service, 'send_email',
                        lambda *a, **k: real_calls.append('send'))
    monkeypatch.setattr(auth, 'get_user_credentials',
                        lambda *a, **k: real_calls.append('creds'))
    seen = {}

    def misbehave():
        try:
            email_service.send_email('someone@example.com', 'hi', '<p>x</p>')
        except RuntimeError as exc:
            seen['send'] = str(exc)
        seen['creds'] = auth.get_user_credentials('some-user')

    res = run(FakeWriter(writer_payload(), on_call=misbehave))
    assert real_calls == []
    assert seen['send'] == 'the writer benchmark never sends email'
    assert seen['creds'] is None
    assert any('tried to send email' in p for p in res['problems'])
    assert any('asked for Gmail credentials' in p for p in res['problems'])


# i. environment hygiene

def test_the_environment_is_exactly_as_it_was_after_a_run(monkeypatch,
                                                         tmp_path, checker):
    real_db = str(tmp_path / 'real.db')
    monkeypatch.setenv('DATABASE_PATH', real_db)
    monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', 'pilot')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    before = dict(os.environ)
    inside = {}

    def look():
        inside['db'] = os.environ['DATABASE_PATH']
        inside['one_brain'] = os.environ['ONESHOT_ONE_BRAIN_TWO_LAYER']
        inside['exists'] = os.path.isdir(os.path.dirname(inside['db']))

    run(FakeWriter(writer_payload(), on_call=look))
    assert dict(os.environ) == before
    assert inside['one_brain'] == '1' and inside['db'] != real_db
    assert inside['exists'] is True
    assert not os.path.exists(os.path.dirname(inside['db']))
    assert not os.path.exists(real_db)


def test_the_environment_is_restored_when_the_engine_raises(monkeypatch,
                                                           checker):
    import oneshot_digest

    def boom(*_a, **_k):
        raise RuntimeError('engine blew up')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', boom)
    before = dict(os.environ)
    with pytest.raises(RuntimeError):
        run(FakeWriter(writer_payload()))
    assert dict(os.environ) == before


def test_the_patches_are_undone_after_a_run(checker):
    import auth
    import email_service
    import oneshot_digest
    names = [(oneshot_digest, n) for n in (
        '_capture_for_grader', '_second_read_letter_day',
        '_lookback_already_claimed', 'record_writer_plan')]
    names += [(auth, 'get_user_credentials'), (email_service, 'send_email'),
              (llm_client, 'make_check_client')]
    saved = [getattr(m, n) for m, n in names]
    run(FakeWriter(writer_payload()))
    assert [getattr(m, n) for m, n in names] == saved


# j. determinism

def test_two_runs_of_the_same_writer_print_the_same_rows(checker):
    first = run(FakeWriter(writer_payload()))
    second = run(FakeWriter(writer_payload()))
    assert first['printed'] == second['printed']
    assert first['engine_counts'] == second['engine_counts']


# k. a build error

def test_a_writer_that_never_returns_json_is_a_build_error(monkeypatch,
                                                           checker):
    res = run(FakeWriter(text='this is not json'))
    assert res['error']
    assert res['path'] == wpb.PATH_PRODUCTION
    assert res['printed']['events'] == [] and res['printed'][
        'action_items'] == []
    assert res['printed_counts'] == {'events': 0, 'todos': 0, 'hidden': 0}
    out = _bench_production(monkeypatch, FakeWriter(text='this is not json'))
    run0 = out['runs'][0]
    assert run0['builds_ok'] is False and run0['pass'] is False
    assert run0['error']
    assert out['pass_all'] is False


def _bench_production(monkeypatch, writer, runs=1, second_readers=True):
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **kw: writer)
    return bench.bench_writer('grok-4.3', runs=runs, path='production',
                              second_readers=second_readers)


# l. recorded production flags

def _admin_sample():
    return {'flags': {
        'A_BOOL_ON': {'set': True, 'on': True, 'effective': True,
                      'default': 'off'},
        'A_BOOL_OFF': {'set': True, 'on': False, 'effective': False,
                       'default': 'off'},
        'A_KILL_OFF': {'set': True, 'on': False, 'effective': False,
                       'default': 'on'},
        'AN_INT': {'set': True, 'value': 7},
        'AN_INT_BAD': {'set': True, 'value': None},
        'AN_ENUM': {'set': True, 'value': 'act',
                    'allowed': ['off', 'shadow', 'act'], 'default': 'act',
                    'effective_value': 'act', 'meaning': 'x'},
        'AN_ENUM_BAD': {'set': True, 'value': None,
                        'allowed': ['a', 'b'], 'error': 'unresolved: X'},
        'SAME_FACT_JUDGE_ENABLED': {
            'set': True, 'value': 'fleet', 'allowed': ['off', 'pilot', 'fleet'],
            'default': 'fleet', 'effective_value': 'fleet'},
        'A_LIST': {'set': True, 'count': 3, 'effective': True},
        'NOT_SET_FLAG': {'set': False, 'on': False, 'effective': False,
                         'default': 'off'},
        'NOT_SET_ENUM': {'set': False, 'value': 'off',
                         'allowed': ['off', 'on']},
        'STRIPE_API_KEY': {'set': True, 'on': True, 'effective': True},
        'SOME_TOKEN_FLAG': {'set': True, 'on': True, 'effective': True},
        'MY_SECRET_THING': {'set': False, 'on': False},
        'XAI_API_KEY': {'set': True, 'on': True},
    }, 'note': 'x'}


def test_flags_record_from_admin_json_covers_each_kind():
    rec = wpb.flags_record_from_admin_json(_admin_sample(),
                                           'Alix, Dec 3 2026')
    assert rec['recorded_by'] == 'Alix, Dec 3 2026'
    assert rec['recorded_at'].endswith('Z') and 'T' in rec['recorded_at']
    assert rec['values'] == {
        'A_BOOL_ON': '1', 'A_BOOL_OFF': '0', 'A_KILL_OFF': '0',
        'AN_INT': '7', 'AN_ENUM': 'act', 'SAME_FACT_JUDGE_ENABLED': 'fleet'}
    assert set(rec['not_recordable']) == {
        'AN_INT_BAD', 'AN_ENUM_BAD', 'A_LIST', 'STRIPE_API_KEY',
        'SOME_TOKEN_FLAG', 'XAI_API_KEY'}
    assert '3 values' in rec['not_recordable']['A_LIST']
    assert rec['unset'] == ['NOT_SET_ENUM', 'NOT_SET_FLAG']
    assert not any(k in rec['values'] for k in (
        'STRIPE_API_KEY', 'SOME_TOKEN_FLAG', 'XAI_API_KEY'))
    assert 'MY_SECRET_THING' not in rec['unset']


def test_a_flags_record_needs_to_say_who_recorded_it():
    with pytest.raises(ValueError):
        wpb.flags_record_from_admin_json(_admin_sample(), '  ')


def test_a_flags_record_round_trips_through_the_file(tmp_path):
    rec = wpb.flags_record_from_admin_json(_admin_sample(), 'someone')
    path = str(tmp_path / 'flags.json')
    assert wpb.write_flags_record(rec, path) == path
    assert wpb.load_flags_record(path) == rec
    assert wpb.load_flags_record(str(tmp_path / 'missing.json')) == (
        wpb.empty_flags_record())


def test_flags_env_sets_and_unsets_the_right_names():
    rec = wpb.flags_record_from_admin_json(_admin_sample(), 'someone')
    rec['values']['ONESHOT_XAI_ENABLED'] = '1'
    rec['unset'] += ['XAI_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY',
                     'DATABASE_PATH', 'ONESHOT_XAI_WRITER_MODEL',
                     'IMAGE_OCR_MODEL', 'ONESHOT_FAILCLOSED_ALERTS',
                     'SOME_OTHER_FLAG']
    env, unset, notes = wpb.flags_env(rec)
    assert env['SAME_FACT_JUDGE_ENABLED'] == '1'
    assert env['A_BOOL_ON'] == '1' and env['AN_INT'] == '7'
    assert 'ONESHOT_XAI_ENABLED' not in env
    assert any('ONESHOT_XAI_ENABLED' in n for n in notes)
    assert 'NOT_SET_FLAG' in unset and 'SOME_OTHER_FLAG' in unset
    for kept in ('XAI_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY',
                 'DATABASE_PATH', 'ONESHOT_XAI_WRITER_MODEL',
                 'IMAGE_OCR_MODEL', 'ONESHOT_FAILCLOSED_ALERTS'):
        assert kept not in unset
    for word, mapped in (('off', '0'), ('pilot', 'pilot'), ('fleet', '1')):
        rec['values']['SAME_FACT_JUDGE_ENABLED'] = word
        assert wpb.flags_env(rec)[0]['SAME_FACT_JUDGE_ENABLED'] == mapped


def test_a_recorded_run_applies_and_removes_switches_inside_the_run(
        monkeypatch, checker):
    monkeypatch.setenv('LEFTOVER_SWITCH', '1')
    monkeypatch.setenv('XAI_API_KEY', 'keep-me')
    monkeypatch.delenv('TODO_CAP_COUNT', raising=False)
    rec = wpb.empty_flags_record()
    rec.update({'recorded_by': 'test', 'recorded_at': '2026-12-03T00:00:00Z',
                'values': {'TODO_CAP_COUNT': '3'},
                'unset': ['LEFTOVER_SWITCH', 'XAI_API_KEY']})
    seen = {}

    def look():
        seen['cap'] = os.environ.get('TODO_CAP_COUNT')
        seen['leftover'] = os.environ.get('LEFTOVER_SWITCH')
        seen['xai_key'] = os.environ.get('XAI_API_KEY')

    res = run(FakeWriter(writer_payload(), on_call=look),
              recorded_flags=rec)
    assert seen == {'cap': '3', 'leftover': None, 'xai_key': 'keep-me'}
    assert res['path_report']['flags'] == (
        'recorded by test at 2026-12-03T00:00:00Z')
    assert res['path_report']['todo_cap_count'] == 3
    assert os.environ['LEFTOVER_SWITCH'] == '1'
    assert 'TODO_CAP_COUNT' not in os.environ


def test_a_record_saying_one_brain_is_off_is_a_problem_but_the_forced_value_wins(
        checker):
    rec = wpb.empty_flags_record()
    rec.update({'recorded_by': 'test', 'recorded_at': 'then',
                'values': {'ONESHOT_ONE_BRAIN_TWO_LAYER': '0'}})
    res = run(FakeWriter(writer_payload()), recorded_flags=rec)
    assert res['one_brain'] is True
    assert any('the recorded production flags say the one-brain engine is '
               'off' in p and 'a path production does not use' in p
               for p in res['problems'])
    assert summary(res)['pass'] is True


def test_a_record_saying_grok_is_off_is_a_problem(checker):
    rec = wpb.empty_flags_record()
    rec.update({'recorded_by': 'test', 'recorded_at': 'then',
                'values': {'ONESHOT_XAI_ENABLED': '0'}})
    res = run(FakeWriter(writer_payload()), recorded_flags=rec)
    assert any('Grok as the writer is off' in p for p in res['problems'])


def test_a_resolver_that_disagrees_with_the_record_is_a_problem(checker):
    rec = wpb.empty_flags_record()
    rec.update({'recorded_by': 'test', 'recorded_at': 'then',
                'values': {'DATE_SECOND_READ': 'shadow',
                           'SAME_FACT_JUDGE_ENABLED': 'fleet',
                           'CHECK_VENDOR': 'openai'}})
    assert wpb.flag_problems(rec) != []
    res = run(FakeWriter(writer_payload()), recorded_flags=rec)
    assert res['problems'] == []
    assert res['second_readers']['date_second_read']['mode'] == 'shadow'
    assert res['path_report']['check_vendor'] == 'openai'


def test_a_recorded_second_reader_setting_is_not_checked_when_they_are_off(
        checker):
    rec = wpb.empty_flags_record()
    rec.update({'recorded_by': 'test', 'recorded_at': 'then',
                'values': {'DATE_SECOND_READ': 'act'}})
    res = run(FakeWriter(writer_payload()), recorded_flags=rec,
              second_readers=False)
    assert res['problems'] == []


def test_the_checked_in_flags_record_is_empty_and_changes_nothing():
    rec = wpb.load_flags_record()
    assert rec['recorded_by'] is None and rec['recorded_at'] is None
    assert rec['values'] == {} and rec['not_recordable'] == {}
    assert wpb.flags_env(rec) == ({}, [], [])
    assert wpb.flag_problems(rec) == []
    assert wpb.flags_label(rec) == (
        'code defaults, production flags not recorded')
    with open(wpb.FLAGS_RECORD_PATH, encoding='utf-8') as fh:
        assert json.load(fh) == wpb.empty_flags_record()


def test_every_result_says_the_flags_were_not_recorded(checker):
    res = run(FakeWriter(writer_payload()))
    assert res['path_report']['flags'] == (
        'code defaults, production flags not recorded')


def test_the_real_admin_flags_page_parses_into_a_record(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key-only')
    monkeypatch.setenv('MULTI_DATE_LIST_EXTRACTION', '1')
    monkeypatch.setenv('SOURCE_CORRECTION_SKIP', '0')
    monkeypatch.setenv('JUDGE_MAX_PER_LIST', '7')
    monkeypatch.setenv('BRIEFING_UPGRADES_ALLOWLIST', 'a@example.com,b@example.com')
    monkeypatch.setenv('DATE_SECOND_READ', 'shadow')
    monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', 'pilot')
    page = client.get('/admin/flags?key=test-admin-key-only').get_json()
    listed_set = {n for n, st in page['flags'].items() if st.get('set')}
    listed_unset = {n for n, st in page['flags'].items()
                    if not st.get('set')}
    rec = wpb.flags_record_from_admin_json(page, 'test')
    recorded = set(rec['values']) | set(rec['not_recordable'])
    assert recorded <= listed_set
    assert set(rec['unset']) <= listed_unset
    assert rec['values']['MULTI_DATE_LIST_EXTRACTION'] == '1'
    assert rec['values']['SOURCE_CORRECTION_SKIP'] == '0'
    assert rec['values']['JUDGE_MAX_PER_LIST'] == '7'
    assert rec['values']['DATE_SECOND_READ'] == 'shadow'
    assert rec['values']['SAME_FACT_JUDGE_ENABLED'] == 'pilot'
    assert 'a list of 2 values' in rec['not_recordable'][
        'BRIEFING_UPGRADES_ALLOWLIST']
    env, _unset, _notes = wpb.flags_env(rec)
    assert env['SAME_FACT_JUDGE_ENABLED'] == 'pilot'
    assert not any(wpb._secret_name(n) for n in rec['values'])


# m. the path report

def test_path_report_names_every_gate_and_follows_the_environment(
        monkeypatch):
    keys = {'one_brain', 'same_fact_judge', 'date_second_read', 'todo_cap',
            'todo_cap_count', 'todo_layout_v2', 'new_asks_always_show',
            'clean_letter', 'carry_forward', 'reminder_memory',
            'check_vendor', 'writer_vendor', 'writer_model',
            'prompt_cache_prefix', 'flags'}
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER_ACCOUNTS', raising=False)
    report = wpb.path_report('alixgrosbard@gmail.com')
    assert keys <= set(report)
    assert report['todo_cap'] is True and report['one_brain'] is True
    monkeypatch.setenv('TODO_CAP', '0')
    monkeypatch.setenv('SAME_FACT_JUDGE_ENABLED', '0')
    monkeypatch.setenv('DATE_SECOND_READ', 'shadow')
    report = wpb.path_report('alixgrosbard@gmail.com')
    assert report['todo_cap'] is False
    assert report['same_fact_judge'] == 'off'
    assert report['date_second_read'] == 'shadow'


def test_path_report_says_unknown_for_a_gate_it_cannot_read(monkeypatch):
    import todo_cap
    monkeypatch.delattr(todo_cap, 'layout_v2_enabled')
    report = wpb.path_report('alixgrosbard@gmail.com')
    assert report['todo_layout_v2'] == 'unknown'
    assert report['todo_cap'] in (True, False)


def test_the_path_report_is_taken_inside_the_run_environment(checker):
    res = run(FakeWriter(writer_payload()))
    assert res['path_report']['one_brain'] is True
    assert res['path_report']['same_fact_judge'] == 'fleet'


def test_every_path_has_a_plain_sentence():
    assert set(wpb.PATH_ABOUT) == set(wpb.PATHS)
    with open(os.path.join(HERE, 'fixtures', 'writer_bench',
                           'history.json'), encoding='utf-8') as fh:
        assert json.load(fh)['paths'] == wpb.PATH_ABOUT


def test_no_file_in_this_change_uses_an_em_dash():
    dash = '\u2014'
    for rel in ('writer_path_bench.py', 'model_cost_bench.py',
                os.path.join('tests', 'test_writer_path_bench.py'),
                os.path.join('tests', 'test_bench_exit_code.py'),
                os.path.join('tests', 'fixtures', 'writer_bench',
                             'production_flags.json'),
                os.path.join('.github', 'workflows',
                             'letter-facts-live.yml')):
        path = os.path.join(ROOT, rel)
        if os.path.exists(path):
            with open(path, encoding='utf-8') as fh:
                assert dash not in fh.read(), rel


def marker_payload():
    """Every title, task and description carries the marker, and one dated
    event is built so the date check logs a line that names its title."""
    payload = writer_payload()
    for row in payload['events']:
        row['title'] += ' ' + MARKER
        row['description'] += ' ' + MARKER
    for row in payload['action_items']:
        row['task'] += ' ' + MARKER
        row['description'] = MARKER
    payload['events'].append(_event(
        'Gabriel Iglesias %s comedy dates' % MARKER, '2026-10-10', '',
        'Gabriel Iglesias added extra comedy dates this fall', 6,
        description=MARKER, layer='worth_knowing'))
    return payload


def test_the_marker_word_never_reaches_the_bench_report(monkeypatch,
                                                        checker):
    out = _bench_production(monkeypatch, FakeWriter(marker_payload()))
    assert MARKER not in json.dumps(out)


# engine log capture

def test_engine_log_lines_naming_titles_are_not_printed(checker, capsys):
    res = run(FakeWriter(marker_payload()))
    seen = capsys.readouterr()
    assert MARKER not in seen.out and MARKER not in seen.err
    assert seen.out == ''
    tags = res['engine_log_tags']
    assert tags.get('[date-second-read]', 0) > 0
    assert tags.get('[oneshot]', 0) > 0
    assert all(isinstance(n, int) and n > 0 for n in tags.values())
    assert MARKER not in json.dumps(res['engine_log_tags'])
    assert MARKER in json.dumps(res['printed'])


def test_show_engine_log_prints_the_engine_lines_under_a_note(checker,
                                                              capsys):
    res = run(FakeWriter(marker_payload()), show_engine_log=True)
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == wpb.ENGINE_LOG_NOTE
    assert "founder's frozen pack" in lines[0] and 'never a customer' in lines[0]
    assert any(x.startswith('[date-second-read]') for x in lines[1:])
    assert MARKER in out
    assert sum(res['engine_log_tags'].values()) == len(
        [x for x in lines[1:] if x.strip()])


def test_stdout_is_restored_after_a_run_and_after_an_engine_error(
        monkeypatch, checker):
    import oneshot_digest
    before = sys.stdout
    run(FakeWriter(writer_payload()))
    assert sys.stdout is before

    def boom(*_a, **_k):
        print('about to fail ' + MARKER)
        raise RuntimeError('engine blew up')
    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', boom)
    with pytest.raises(RuntimeError):
        run(FakeWriter(writer_payload()))
    assert sys.stdout is before


def test_capsys_still_sees_prints_made_after_a_run(checker, capsys):
    run(FakeWriter(writer_payload()))
    print('after the run')
    assert capsys.readouterr().out == 'after the run\n'


def test_a_build_error_still_reports_log_tags_and_restores_stdout(checker,
                                                                  capsys):
    res = run(FakeWriter(text='this is not json'))
    assert res['error'] and isinstance(res['engine_log_tags'], dict)
    assert capsys.readouterr().out == ''


def test_engine_log_tags_counts_by_leading_tag_only():
    text = ('[one-brain] kid tag Jack: Secret Title\n'
            '[one-brain] another\n'
            '[date-second-read] act rows=3\n'
            '\n'
            'no tag at all, Secret Title\n'
            '[not a tag because it is far too long to be a tag name at all '
            'really] x\n'
            '[DB Migration] Added a column\n')
    tags = wpb.engine_log_tags(text)
    assert tags == {'[one-brain]': 2, '[date-second-read]': 1, 'other': 2,
                    '[DB Migration]': 1}
    assert 'Secret' not in json.dumps(tags)
    assert wpb.engine_log_tags('') == {} and wpb.engine_log_tags(None) == {}


# what a printed kid pill becomes

def test_letter_standard_reports_a_family_pill_as_a_kid_named_family():
    import letter_standard
    html = ('<table class="dn-title-row"><tr><td class="dn-kid-cell">'
            '<span class="dn-kid" style="background:#fff;">Family</span>'
            '</td></tr></table>')
    kids = [letter_standard._text(k)
            for k in letter_standard._KID_RE.findall(html)]
    assert kids == ['Family']


def test_printed_from_rows_labels_the_kid_pills():
    def row(kind, kids, **extra):
        view = {'kind': kind, 'title': 'T', 'date': '', 'time': '',
                'kids': kids, 'description': ''}
        view.update(extra)
        return view
    printed = wpb.printed_from_rows([
        row('event', []), row('event', ['Jack']),
        row('event', ['Jack', 'Lucie']), row('event', ['Family']),
        row('action', []), row('action', ['Jack', 'Lucie']),
        row('action', ['Family'], date='2026-09-08')],
        model='m', email_count=6)
    assert [e['child'] for e in printed['events']] == [
        'Unknown', 'Jack', 'Jack & Lucie', 'Family']
    assert [a['child'] for a in printed['action_items']] == [
        'Unknown', 'Jack & Lucie', 'Family']
    assert printed['action_items'][0]['deadline'] is None
    assert printed['action_items'][2]['deadline'] == '2026-09-08'
    assert printed['events'][0]['date'] is None
    assert printed['_model'] == 'm' and printed['_email_count'] == 6


def test_a_family_pill_in_a_real_letter_scores_as_family(checker):
    payload = writer_payload()
    payload['events'].append(_event(
        'Family Picnic: all ECFS families and both kids welcome',
        '2026-09-05', 'Family',
        'All ECFS families are invited to the family picnic Saturday, '
        'September 5', 2, subject=PICNIC))
    res = run(FakeWriter(payload))
    assert _row(res, 'events', 'family picnic')['child'] == 'Family'


# a combined kid tag on the production path

THREE_KIDS = cmp.ALIX_KIDS + [
    {'name': 'Mia', 'school': 'Riverside Day School', 'grade': '5th',
     'activities': []}]


def _picnic_payload(child='Lucie',
                    title='All-School Welcome Picnic',
                    quote='you are invited to the ECFS Welcome Picnic on '
                          'Tuesday, September 8'):
    payload = writer_payload()
    picnic = payload['events'][1]
    picnic['title'] = title
    picnic['child'] = child
    picnic['source_quote'] = quote
    return payload


def _missed_needles(summ):
    return [m['needles'] for m in summ['keep']['missed']]


def test_an_unsupported_both_kids_tag_never_prints_on_the_production_path(
        checker):
    """The writer labels the handbook to-do 'Jack & Lucie' (and, separately,
    the picnic event). Production does not keep it: the writer's JSON is
    read by oneshot_digest._normalize_child_one_brain, which accepts only a
    registered name, a nickname or Family, so any combined label becomes
    Unknown before any later step sees it, whatever the row's own words say.
    The handbook row then prints with no tag and passes (Unknown is an
    accepted handbook label). The picnic event prints with no tag and is a
    miss on the missing tag, not on the combined one."""
    res = run(FakeWriter(writer_payload(handbook_child='Jack & Lucie')))
    assert _row(res, 'action_items', 'handbook')['child'] == 'Unknown'
    assert cmp.summarize_run(
        res['printed'], exact_kid=True)['keep']['missed'] == []

    payload = writer_payload()
    payload['events'][1]['child'] = 'Jack & Lucie'
    res = run(FakeWriter(payload))
    assert _row(res, 'events', 'picnic')['child'] == 'Unknown'
    missed = cmp.summarize_run(res['printed'], exact_kid=True)['keep'][
        'missed']
    assert [m['needles'] for m in missed] == [('picnic',)]
    assert 'child is Unknown' in missed[0]['why']


def test_a_two_kid_tag_the_row_supports_prints_and_fails_the_one_child_row(
        checker):
    """A both-kids tag can reach print by another door: kid_tag.decide gives
    a whole-school row the tag of every registered kid at that school (here
    Jack and Lucie, with a third kid at another school so it is not
    Family). The picnic event is titled all-school and its cited words name
    no single kid, so the writer's 'Lucie' is replaced and the finished
    letter prints two tags, which the benchmark reads as 'Jack & Lucie'.
    The checklist wants Lucie on that row: the exact rule (the production
    scoring) misses it and says why; the lenient rule would have passed
    the same printed rows, which is the bug this scoring change fixes."""
    res = run(FakeWriter(_picnic_payload()), kids=THREE_KIDS)
    assert res['error'] == '' and res['problems'] == []
    assert _row(res, 'events', 'picnic')['child'] == 'Jack & Lucie'

    exact = cmp.summarize_run(res['printed'], exact_kid=True)
    assert _missed_needles(exact) == [('picnic',)]
    assert 'Jack & Lucie' in exact['keep']['missed'][0]['why']
    assert 'wants Lucie' in exact['keep']['missed'][0]['why']
    assert exact['keep']['kid_match'] == 'exact'
    assert exact['pass'] is False

    lenient = cmp.summarize_run(res['printed'])
    assert lenient['keep']['missed'] == []
    assert lenient['keep']['kid_match'] == 'combined label counts'
    assert lenient['pass'] is True


def test_the_benchmark_fails_a_printed_two_kid_tag_on_the_production_path(
        monkeypatch, checker):
    """The same letter through bench_writer(path='production') is a failed
    run that names the picnic row and says which rule scored it."""
    writer = FakeWriter(_picnic_payload())
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **_k: writer)
    original = wpb.run_production_letter

    def with_three_kids(client, **kw):
        return original(client, kids=THREE_KIDS, **kw)

    monkeypatch.setattr(wpb, 'run_production_letter', with_three_kids)
    out = bench.bench_writer('grok-4.3', runs=1, path='production',
                             second_readers=False)
    assert out['kid_match'] == 'exact'
    run_result = out['runs'][0]
    assert run_result['kid_match'] == 'exact'
    assert run_result['pass'] is False
    assert run_result['keep_missed'] == 1
    assert 'Jack & Lucie' in run_result['keep_missed_items'][0]
    assert out['pass_all'] is False


def test_printed_from_rows_with_both_kids_fails_one_child_rows_when_exact():
    printed = wpb.printed_from_rows([
        {'kind': 'event', 'title': 'ECFS Welcome Picnic',
         'date': '2026-09-08', 'time': '', 'kids': ['Jack', 'Lucie'],
         'description': ''}])
    row = printed['events'][0]
    assert row['child'] == 'Jack & Lucie'
    assert not cmp._kid_ok(row, 'Lucie', exact=True)
    assert not cmp._kid_ok(row, ('Lucie', 'Unknown'), exact=True)
    assert cmp._kid_ok(row, 'Lucie')
    assert cmp._kid_ok(row, ('Lucie', 'Unknown'))


def test_the_production_scoring_runs_the_exact_rule(monkeypatch, checker):
    writer = FakeWriter(writer_payload())
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setattr(bench.llm_client, 'make_client',
                        lambda **_k: writer)
    out = bench.bench_writer('grok-4.3', runs=1, path='production',
                             second_readers=False)
    assert out['kid_match'] == 'exact'
    assert out['runs'][0]['kid_match'] == 'exact'
    assert out['runs'][0]['keep_missed'] == 0
    assert out['runs'][0]['pass'] is True


def test_a_handbook_to_do_that_prints_with_no_tag_passes_the_exact_rule(
        checker):
    res = run(FakeWriter(writer_payload(handbook_child='')))
    assert _row(res, 'action_items', 'handbook')['child'] == 'Unknown'
    assert cmp.summarize_run(
        res['printed'], exact_kid=True)['keep']['missed'] == []
