"""Founder-only live letter ledger coordinator.

The coordinator has one job: advance the durable fact list, then hand the
complete chronological due set to the existing one-brain renderer. It never
sends mail.
"""

import copy
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, call

import pytest

import letter_ledger_engine as engine
import letter_ledger_live as live
import main
from database import Database
from digest_sender import (
    signed_ledger_dismiss_url, signed_ledger_undismiss_url,
)


FOUNDER = 'alixgrosbard@gmail.com'
DAY = '2026-09-01'


@pytest.fixture(autouse=True)
def _scope(monkeypatch, tmp_path):
    monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_DIGEST_ENABLED', '1')
    monkeypatch.setenv('ONESHOT_ONE_BRAIN_TWO_LAYER', '1')
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ACCOUNTS', raising=False)
    monkeypatch.setattr(live, 'live_dir', lambda: str(tmp_path / 'live'))


@pytest.fixture
def db(tmp_path):
    store = Database(db_path=str(tmp_path / 'live.db'))
    uid = store.create_user(FOUNDER, 'g-founder', 'Alix Grosbard')
    store.add_child(uid, 'Lucie')
    return store, uid


def _mail(body, gid, subject='School update', sender='office@school.org'):
    return {
        'gmail_id': gid, 'subject': subject, 'sender': sender,
        'date': DAY, 'body': body,
    }


def test_flag_is_default_off_and_founder_only(monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ENABLED', raising=False)
    assert live.enabled_for(FOUNDER) is False

    monkeypatch.setenv('LETTER_LEDGER_LIVE_ENABLED', '1')
    assert live.enabled_for(FOUNDER) is True
    assert live.enabled_for('customer@example.com') is False


def test_live_flag_requires_the_one_brain_writer(monkeypatch):
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    assert live.enabled_for(FOUNDER) is False




def test_live_flag_excludes_multi_slot_accounts_until_snapshots_are_per_slot(
        db):
    store, uid = db
    store.update_user(uid, digest_time='07:00,19:00')
    user = store.get_user(uid)

    assert live.enabled_for(FOUNDER, user=user, db=store) is False


def test_live_flag_is_reported_by_the_admin_registry():
    from web_server import _KNOWN_FLAGS

    assert ('LETTER_LEDGER_LIVE_ENABLED', 'bool',
            'ONESHOT_ONE_BRAIN_TWO_LAYER') in _KNOWN_FLAGS
    assert ('FREEZE_LEAD_HOURS', 'int', None) in _KNOWN_FLAGS


def test_account_env_can_narrow_and_never_widen(monkeypatch):
    monkeypatch.setenv(
        'LETTER_LEDGER_LIVE_ACCOUNTS',
        'customer@example.com,' + FOUNDER)
    assert live.scope() == frozenset({FOUNDER})

    monkeypatch.setenv('LETTER_LEDGER_LIVE_ACCOUNTS', 'customer@example.com')
    assert live.scope() == frozenset()


def test_live_state_paths_do_not_collide_across_email_domains():
    assert live.state_path('parent@example.com') != live.state_path(
        'parent@example.org')


def test_default_ledger_day_is_the_upcoming_send_day_in_family_timezone(db):
    store, uid = db
    store.update_user(
        uid, timezone='America/Los_Angeles', digest_time='20:00')
    # 01:00 UTC is still 18:00 on September 1 in Los Angeles. The 8pm
    # letter is for September 1, not the server's September 2.
    now = datetime(2026, 9, 2, 1, 0, tzinfo=timezone.utc)

    parsed = live.build_letter(
        store, uid, FOUNDER, now=now, emails=[],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error')
    state = live._load_live_state(FOUNDER, live.state_path(FOUNDER))
    assert state['initialized_at'] == '2026-09-01'
    assert state['history'][-1]['day'] == '2026-09-01'


def test_parent_action_does_not_shrink_the_unread_mail_outage_window():
    state = engine.blank_state(FOUNDER)
    state['initialized_at'] = '2026-08-01'
    state['history'] = [
        {'day': '2026-08-20', 'mode': 'ops', 'new_mail': 3},
        {'day': '2026-09-01', 'mode': 'parent_dismiss', 'row_id': 'r1'},
    ]

    assert live._incremental_fetch_days(
        state, '2026-09-01', minimum=7) == 14


def test_parent_dismiss_route_changes_only_the_signed_users_ledger(
        db, monkeypatch):
    import web_server
    from urllib.parse import urlsplit

    store, uid = db
    monkeypatch.setenv('SECRET_KEY', 'ledger-route-test')
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ENABLED', raising=False)
    monkeypatch.delenv('ONESHOT_ONE_BRAIN_TWO_LAYER', raising=False)
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: store)
    state = engine.blank_state(FOUNDER)
    state['rows']['r1'] = engine.new_row(
        'r1', {'kind': 'action', 'task': 'Return the medical form'}, DAY)
    engine.save_state(state, FOUNDER, path=live.state_path(FOUNDER))

    dismiss = urlsplit(signed_ledger_dismiss_url(
        'https://dailynest.io', uid, 'r1'))
    with web_server.app.test_client() as client:
        response = client.get(dismiss.path + '?' + dismiss.query)

    assert response.status_code == 200
    changed = live._load_live_state(FOUNDER, live.state_path(FOUNDER))
    assert changed['rows']['r1']['status'] == 'dismissed'
    assert changed['rows']['r1']['dismissed_by'] == 'parent'

    undo = urlsplit(signed_ledger_undismiss_url(
        'https://dailynest.io', uid, 'r1'))
    with web_server.app.test_client() as client:
        restored = client.get(undo.path + '?' + undo.query)

    assert restored.status_code == 200
    final = live._load_live_state(FOUNDER, live.state_path(FOUNDER))
    assert final['rows']['r1']['status'] == 'open'


def test_parent_dismiss_route_rejects_a_forged_token(db, monkeypatch):
    import web_server

    store, _uid = db
    monkeypatch.setenv('SECRET_KEY', 'ledger-route-test')
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: store)
    with web_server.app.test_client() as client:
        response = client.get(
            '/letter-ledger/r1/dismiss?u=wrong-user&t=forged')
    assert response.status_code == 404


def test_repeated_parent_action_is_idempotent():
    state = engine.blank_state(FOUNDER)
    state['version'] = 4
    state['rows']['r1'] = engine.new_row(
        'r1', {'kind': 'action', 'task': 'Return the medical form'}, DAY)
    engine.save_state(state, FOUNDER, path=live.state_path(FOUNDER))

    first = live.dismiss_row(FOUNDER, 'r1', day=DAY)
    second = live.dismiss_row(FOUNDER, 'r1', day=DAY)

    assert first['ok'] is True and second['ok'] is True
    saved = live._load_live_state(FOUNDER, live.state_path(FOUNDER))
    assert saved['version'] == 5
    assert [row['mode'] for row in saved['history']] == ['parent_dismiss']


def test_parent_action_busy_during_build_is_durable_and_applies_next_build(
        db, monkeypatch):
    import contextlib

    store, uid = db
    state = engine.blank_state(FOUNDER)
    state['initialized_at'] = DAY
    state['rows']['r1'] = engine.new_row(
        'r1', {'kind': 'action', 'task': 'Return the medical form'}, DAY)
    engine.save_state(state, FOUNDER, path=live.state_path(FOUNDER))

    @contextlib.contextmanager
    def busy(_address):
        raise live.LedgerBusyError('build owns the ledger')
        yield

    original_lock = live._build_lock
    monkeypatch.setattr(live, '_build_lock', busy)
    queued = live.dismiss_row(FOUNDER, 'r1', day=DAY)

    assert queued['ok'] is True
    assert queued['queued'] is True
    assert engine.load_state(
        FOUNDER, path=live.state_path(FOUNDER))['rows']['r1']['status'] == 'open'

    monkeypatch.setattr(live, '_build_lock', original_lock)
    built = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02', emails=[],
        request_ops_fn=lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('parent action called the model')))

    assert not built.get('error'), built
    saved = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert saved['rows']['r1']['status'] == 'dismissed'
    assert saved['rows']['r1']['dismissed_by'] == 'parent'
    assert not __import__('pathlib').Path(
        live.parent_action_path(FOUNDER)).read_text(encoding='utf-8').strip()


def test_undo_after_queued_hide_preserves_parent_order(monkeypatch):
    import contextlib

    state = engine.blank_state(FOUNDER)
    state['initialized_at'] = DAY
    state['rows']['r1'] = engine.new_row(
        'r1', {'kind': 'action', 'task': 'Return the medical form'}, DAY)
    engine.save_state(state, FOUNDER, path=live.state_path(FOUNDER))

    @contextlib.contextmanager
    def busy(_address):
        raise live.LedgerBusyError('build owns the ledger')
        yield

    original_lock = live._build_lock
    monkeypatch.setattr(live, '_build_lock', busy)
    assert live.dismiss_row(FOUNDER, 'r1', day=DAY)['queued'] is True

    monkeypatch.setattr(live, '_build_lock', original_lock)
    undone = live.undismiss_row(FOUNDER, 'r1', day=DAY)

    assert undone['ok'] is True
    saved = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert saved['rows']['r1']['status'] == 'open'
    assert [row['mode'] for row in saved['history']] == [
        'parent_dismiss', 'parent_undismiss']
    assert not __import__('pathlib').Path(
        live.parent_action_path(FOUNDER)).read_text(encoding='utf-8').strip()


def test_first_build_seeds_once_then_later_build_uses_ops(db):
    store, uid = db
    calls = {'brief': 0, 'ops': 0}

    def brief():
        calls['brief'] += 1
        return {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'First day of school', 'date': '2026-09-08',
                'child': 'Lucie', 'gmail_id': 'g1',
            }],
            'action_items': [],
        }

    first = live.build_letter(
        store, uid, FOUNDER, day=DAY,
        emails=[_mail('First day is September 8.', 'g1')],
        full_brief=brief)
    assert not first.get('error')
    assert calls == {'brief': 1, 'ops': 0}

    def ops(children, rows, emails, today_iso, **_kwargs):
        calls['ops'] += 1
        assert [row['title'] for row in rows] == ['First day of school']
        assert [email['gmail_id'] for email in emails] == ['g2']
        return ([{
            'op': 'add', 'kind': 'event', 'title': 'Field Day',
            'date': '2026-09-18', 'child': '', 'email': 1,
            'quote': 'Field Day is September 18',
        }], {'model': 'test'})

    second = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02',
        emails=[_mail('First day is September 8.', 'g1'),
                _mail('Field Day is September 18.', 'g2')],
        full_brief=lambda: (_ for _ in ()).throw(
            AssertionError('the full writer ran twice')),
        request_ops_fn=ops)

    assert not second.get('error')
    assert calls == {'brief': 1, 'ops': 1}
    assert first['_letter_ledger_version'] == 1
    assert second['_letter_ledger_version'] == 2
    assert [row['title'] for row in second['events']] == [
        'First day of school', 'Field Day']


def test_quiet_build_keeps_the_same_fact_bytes_without_a_model_call(db):
    store, uid = db
    mail = _mail('Picture retake is September 21.', 'g1')
    first = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[mail],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
                'events': [{
                    'title': 'Picture retake', 'date': '2026-09-21',
                    'time': '9:00 AM', 'child': 'Lucie', 'gmail_id': 'g1',
                }],
            'action_items': [],
        })
    before = copy.deepcopy(first['events'])

    second = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02', emails=[mail],
        full_brief=lambda: (_ for _ in ()).throw(
            AssertionError('full writer ran on a quiet day')),
        request_ops_fn=lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('ops writer ran on a quiet day')))

    assert not second.get('error'), second
    assert second['events'] == before
    assert second['_letter_ledger_mode'] == 'quiet'


def test_source_failure_does_not_overwrite_prior_state(db):
    store, uid = db
    live.build_letter(
        store, uid, FOUNDER, day=DAY,
        emails=[_mail('MEA is October 15.', 'g1')],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'MEA', 'date': '2026-10-15', 'gmail_id': 'g1',
            }],
            'action_items': [],
        })
    path = live.state_path(FOUNDER)
    before = engine.load_state(FOUNDER, path=path)

    failed = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02', emails=None,
        fetch_emails=lambda: (_ for _ in ()).throw(RuntimeError('Gmail down')))

    assert 'Gmail down' in failed['error']
    assert engine.load_state(FOUNDER, path=path) == before


@pytest.mark.parametrize('response_text,stop_reason', [
    ('{"ops": [', 'max_tokens'),
    ('this was not JSON', 'end_turn'),
])
def test_failed_ops_response_does_not_consume_mail_or_save_state(
        db, monkeypatch, response_text, stop_reason):
    store, uid = db
    first_mail = _mail('MEA is October 15.', 'g1')
    live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[first_mail],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'MEA', 'date': '2026-10-15', 'gmail_id': 'g1',
            }],
            'action_items': [],
        })
    path = live.state_path(FOUNDER)
    before = engine.load_state(FOUNDER, path=path)

    block = MagicMock()
    block.text = response_text
    response = MagicMock()
    response.content = [block]
    response.stop_reason = stop_reason
    response.usage.input_tokens = 10
    response.usage.output_tokens = 10
    client = MagicMock()
    client.messages.create.return_value = response
    monkeypatch.setattr(
        'oneshot_digest._log_oneshot_call', lambda *_a, **_k: None)

    failed = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02',
        emails=[first_mail, _mail('Field Day is September 18.', 'g2')],
        client=client, model='claude-test')

    assert failed.get('error')
    assert engine.load_state(FOUNDER, path=path) == before
    assert 'g2' not in before['seen_gmail_ids']


@pytest.mark.parametrize('bad_ops', [
    ['garbage'],
    [{'op': 'invent', 'email': 'g2'}],
])
def test_structurally_garbled_ops_do_not_consume_mail_or_save_state(
        db, bad_ops):
    store, uid = db
    first_mail = _mail('MEA is October 15.', 'g1')
    live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[first_mail],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'MEA', 'date': '2026-10-15', 'gmail_id': 'g1',
            }],
            'action_items': [],
        })
    path = live.state_path(FOUNDER)
    before = engine.load_state(FOUNDER, path=path)

    failed = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02',
        emails=[first_mail, _mail('Field Day is September 18.', 'g2')],
        request_ops_fn=lambda *_a, **_k: (
            bad_ops,
            {'model': 'test'}))

    assert 'structurally invalid' in failed.get('error', '')
    assert engine.load_state(FOUNDER, path=path) == before
    assert 'g2' not in before['seen_gmail_ids']


def test_structurally_valid_but_unproved_op_does_not_consume_mail(db):
    store, uid = db
    first_mail = _mail('MEA is October 15.', 'g1')
    live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[first_mail],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'MEA', 'date': '2026-10-15', 'gmail_id': 'g1',
            }],
            'action_items': [],
        })

    path = live.state_path(FOUNDER)
    before = engine.load_state(FOUNDER, path=path)

    parsed = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02',
        emails=[first_mail, _mail('Field Day is September 18.', 'g2')],
        request_ops_fn=lambda *_a, **_k: ([{
            'op': 'add', 'kind': 'event', 'title': 'Field Day',
            'date': '2026-09-18', 'email': 1,
            'quote': 'words that are not in the cited mail',
        }], {'model': 'test'}))

    assert 'evidence decision 1 was refused' in parsed.get('error', '')
    assert engine.load_state(FOUNDER, path=path) == before


def test_corrupt_live_memory_fails_closed_instead_of_starting_over(db):
    store, uid = db
    path = live.state_path(FOUNDER)
    __import__('pathlib').Path(path).parent.mkdir(parents=True, exist_ok=True)
    __import__('pathlib').Path(path).write_text('{broken', encoding='utf-8')

    failed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[],
        full_brief=lambda: (_ for _ in ()).throw(
            AssertionError('corrupt memory triggered a replacement seed')))

    assert 'live ledger state is unreadable' in failed['error']
    assert __import__('pathlib').Path(path).read_text(
        encoding='utf-8') == '{broken'


def test_published_source_failure_does_not_overwrite_prior_state(
        db, monkeypatch):
    store, uid = db
    live.build_letter(
        store, uid, FOUNDER, day=DAY,
        emails=[_mail('MEA is October 15.', 'g1')],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'MEA', 'date': '2026-10-15', 'gmail_id': 'g1',
            }],
            'action_items': [],
        })
    path = live.state_path(FOUNDER)
    before = engine.load_state(FOUNDER, path=path)
    monkeypatch.setattr(
        store, 'get_school_calendar_events_for_user',
        lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError('school source down')))

    failed = live.build_letter(
        store, uid, FOUNDER, day='2026-09-02',
        emails=[_mail('MEA is October 15.', 'g1')],
        request_ops_fn=lambda *_a, **_k: ([], {'model': 'test'}))

    assert 'school source down' in failed['error']
    assert engine.load_state(FOUNDER, path=path) == before


def test_advance_build_refreshes_mapped_sources_before_writing(
        db, monkeypatch):
    import school_calendar

    store, uid = db
    order = []
    monkeypatch.setattr(
        school_calendar, 'refresh_for_user',
        lambda got_db, got_uid, as_of=None: order.append(
            ('refresh', got_db is store, got_uid, as_of)) or {
                'refreshed': 1, 'skipped': 0, 'errors': 0,
            })

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[],
        full_brief=lambda: order.append(('writer',)) or {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    assert order == [
        ('refresh', True, uid, DAY),
        ('writer',),
    ]


def test_mapped_source_refresh_failure_cannot_build_a_partial_letter(
        db, monkeypatch):
    import school_calendar

    store, uid = db
    monkeypatch.setattr(
        school_calendar, 'refresh_for_user',
        lambda *_a, **_k: {
            'refreshed': 0, 'skipped': 0, 'errors': 1,
        })

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[],
        full_brief=lambda: (_ for _ in ()).throw(
            AssertionError('writer ran after a source failed')))

    assert 'published source refresh failed' in parsed.get('error', '')
    assert not __import__('pathlib').Path(live.state_path(FOUNDER)).exists()


def test_opening_writer_is_the_only_editor_for_complete_school_source(
        db, monkeypatch):
    import school_calendar

    store, uid = db
    store.add_child(uid, 'Mecca', school='Northstar Academy')
    school_calendar.apply_dates(
        store, 'Northstar Academy', 'Northstar Academy', [
            {
                'date': '2026-09-25', 'title': 'Eisenhower Field Day',
                'kind': 'event', 'raw_uid': 'field-day',
            },
            {
                'date': '2026-09-28',
                'title': 'Prospective Family School Tour',
                'kind': 'event', 'raw_uid': 'school-tour',
            },
        ], source='web', feed_url='')
    captured = {}

    def opening_writer(_db, _uid, evidence, *_args, **_kwargs):
        captured['titles'] = [
            item['_ledger_direct_source']['title'] for item in evidence
            if item.get('_ledger_direct_source')]
        return {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'Eisenhower: Field Day',
                'date': '2026-09-25', 'source_email_num': 1,
            }],
            'action_items': [],
            '_ignored_source_email_nums': [2],
        }

    monkeypatch.setattr(live, '_default_seed', opening_writer)

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[])

    assert not parsed.get('error'), parsed
    assert captured['titles'] == [
        'Eisenhower Field Day', 'Prospective Family School Tour']
    assert [row['title'] for row in parsed['events']] == [
        'Eisenhower: Field Day']
    row = parsed['events'][0]
    assert row['source_kind'] == 'school_calendar'
    assert row['gmail_id'] == ''
    state = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert [item['title'] for item in state['source_decisions']] == [
        'Prospective Family School Tour']


def test_source_history_counts_only_direct_source_decisions():
    evidence = [
        _mail('Soccer practice is September 10.', 'mail-1'),
        {
            'gmail_id': 'direct-source:field-day',
            '_ledger_direct_source': {
                'title': 'Field Day', 'date': '2026-09-25',
                'source_uid': 'school|field-day',
            },
        },
    ]
    ops = [
        {'op': 'add', 'email': 1},
        {'op': 'add', 'email': 2},
    ]
    log = [
        {'verdict': 'applied'},
        {'verdict': 'applied'},
    ]

    assert live._applied_direct_source_count(ops, log, evidence) == 1


def test_partial_school_rows_do_not_suppress_source_discovery(
        db, monkeypatch):
    import school_calendar

    store, uid = db
    store.add_child(uid, 'Mecca', school='Eisenhower')
    school_calendar.apply_dates(
        store, 'Eisenhower', 'Eisenhower', [{
            'date': '2026-09-01', 'title': 'First day',
            'kind': 'first_last_day', 'raw_uid': 'partial-first-day',
        }], source='web', feed_url='')
    calls = []
    monkeypatch.setattr(
        school_calendar, 'refresh_for_user',
        lambda *_a, **_k: {'refreshed': 0, 'skipped': 1, 'errors': 0})
    monkeypatch.setattr(
        school_calendar, 'discover_school',
        lambda _db, school, **_kwargs: calls.append(school) or {
            'stored': True,
        })

    result = live._refresh_published_sources(
        store, uid, DAY, children=store.get_user_children(uid))

    assert calls == ['Eisenhower']
    assert result['discovery_attempted'] == 1
    assert result['complete_schools'] == 1


def test_seed_writer_never_receives_machine_roundup_mail(
        db, monkeypatch):
    store, uid = db
    captured = {}
    monkeypatch.setattr(
        engine, 'is_primary',
        lambda item, _self='', strict=False:
        item.get('gmail_id') != 'roundup')

    def seed(_db, _uid, emails, *_args, **_kwargs):
        captured['ids'] = [item['gmail_id'] for item in emails]
        return {
            '_one_brain_two_layer': True,
            'events': [{
                'title': 'Field Day', 'date': '2026-09-18',
                'gmail_id': 'primary',
            }],
            'action_items': [],
        }

    monkeypatch.setattr(live, '_default_seed', seed)

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY,
        emails=[
            _mail('A real field day is September 18.', 'primary'),
            _mail('Google summary of your week.', 'roundup'),
        ])

    assert not parsed.get('error'), parsed
    assert captured['ids'] == ['primary']


def test_live_build_fails_closed_when_roundup_detection_is_unavailable(
        db, monkeypatch):
    import roundup_source

    store, uid = db
    monkeypatch.setattr(
        roundup_source, 'is_roundup',
        lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError('roundup detector unavailable')))

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY,
        emails=[_mail('Field Day is September 18.', 'g1')],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert 'roundup detector unavailable' in parsed['error']
    assert not __import__('pathlib').Path(live.state_path(FOUNDER)).exists()


def test_first_ledger_build_uses_the_full_opening_lookback(db, monkeypatch):
    store, uid = db
    calls = []
    monkeypatch.setattr(
        live, '_default_initial_fetch',
        lambda got_uid, got_day: calls.append(
            ('opening', got_uid, got_day)) or [])
    monkeypatch.setattr(
        live, '_default_fetch',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('short daily window seeded the permanent ledger')))

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=None,
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    assert calls == [('opening', uid, DAY)]


def test_live_opening_writer_does_not_receive_legacy_stored_rows(
        db, monkeypatch):
    import oneshot_digest

    store, uid = db
    captured = {}

    def fake_run(*_args, **kwargs):
        captured['remember_override'] = kwargs.get('remember_override')
        return {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
            '_empty_proven': True,
        }

    monkeypatch.setattr(oneshot_digest, 'run_oneshot_digest', fake_run)

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[])

    assert not parsed.get('error'), parsed
    assert captured['remember_override'] == ''


def test_incremental_fetch_reaches_back_to_the_last_successful_build(
        db, monkeypatch):
    store, uid = db
    live.build_letter(
        store, uid, FOUNDER, day='2026-08-20', emails=[],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })
    calls = []
    monkeypatch.setattr(
        live, '_default_fetch',
        lambda got_uid, got_days, user_email='': calls.append(
            (got_uid, got_days, user_email)) or [])

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=None,
        request_ops_fn=lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('an empty catch-up window called the model')))

    assert not parsed.get('error'), parsed
    assert calls[0][0] == uid
    assert calls[0][1] >= 13
    assert calls[0][2] == FOUNDER


def test_completed_empty_read_produces_visible_proven_copy(db, monkeypatch):
    store, uid = db
    monkeypatch.setenv('NEVER_CLAIM_DAY_CLEAR', '1')
    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert parsed['_empty_proven'] is True
    assert parsed['_empty_explanation']
    html, text, _subject = __import__('oneshot_digest').render_oneshot_html(
        store, uid, parsed)
    assert parsed['_empty_explanation'] in html
    assert parsed['_empty_explanation'] in text


def test_calendar_notification_is_a_direct_source_not_an_ops_guess(db):
    store, uid = db
    calendar = _mail(
        '', 'cal-1',
        subject=('Lucie Soccer Practice @ Weekly from 5:05pm to 6:05pm '
                 'on Tuesday'),
        sender='calendar-notification@google.com')
    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        },
        request_ops_fn=lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('calendar notification reached ops writer')))

    assert [row['title'] for row in parsed['events']] == [
        'Lucie Soccer Practice']
    assert parsed['events'][0]['gmail_id'] == 'cal-1'


def test_kid_calendar_notice_bypasses_mailbox_roundup_exclusion(
        db, monkeypatch):
    store, uid = db
    calendar = _mail(
        '', 'cal-direct',
        subject='Lucie Field Day @ Fri Sep 18, 2026 9:00am',
        sender='calendar-notification@google.com')
    monkeypatch.setattr(
        engine, 'is_primary',
        lambda *_a, **_k: False)

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert [row['title'] for row in parsed['events']] == ['Lucie Field Day']
    assert parsed['events'][0]['gmail_id'] == 'cal-direct'


def test_calendar_parser_exception_degrades_to_an_undated_source_row(
        db, monkeypatch):
    store, uid = db
    calendar = _mail(
        '', 'cal-broken', subject='Updated invitation: Lucie Field Day',
        sender='calendar-notification@google.com')
    monkeypatch.setattr(
        'calendar_alert.extract_kid_events',
        lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError('calendar parser down')))

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    assert [row['title'] for row in parsed['events']] == ['Lucie Field Day']
    assert parsed['events'][0]['date'] == ''
    state = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert 'cal-broken' in state['seen_gmail_ids']


def test_unparseable_calendar_when_still_admits_the_proven_title(db):
    store, uid = db
    calendar = _mail(
        '', 'cal-odd-when',
        subject='Lucie Field Day @ sometime after the big assembly',
        sender='calendar-notification@google.com')

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    assert [row['title'] for row in parsed['events']] == ['Lucie Field Day']
    assert parsed['events'][0]['date'] == ''
    state = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert state['seen_gmail_ids'] == ['cal-odd-when']


def test_calendar_parser_exception_preserves_a_cancellation_notice(
        db, monkeypatch):
    store, uid = db
    calendar = _mail(
        '', 'cal-canceled',
        subject='Canceled event: Lucie Soccer Practice',
        sender='calendar-notification@google.com')
    monkeypatch.setattr(
        'calendar_alert.extract_kid_events',
        lambda *_a, **_k: (_ for _ in ()).throw(
            RuntimeError('calendar parser down')))

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    assert [row['title'] for row in parsed['events']] == [
        'Canceled: Lucie Soccer Practice']
    state = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert state['rows']['r1']['canceled'] is True
    assert state['seen_gmail_ids'] == ['cal-canceled']


def test_calendar_extractor_intentionally_returning_empty_does_not_fallback(
        db, monkeypatch):
    store, uid = db
    calendar = _mail(
        '', 'cal-deliberate-empty', subject='Lucie Field Day',
        sender='calendar-notification@google.com')
    monkeypatch.setattr('calendar_alert.extract_kid_events',
                        lambda *_a, **_k: [])
    monkeypatch.setattr(
        'calendar_alert.fallback_kid_events',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('fallback is only for a parser exception')))

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    assert parsed['events'] == []
    state = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert 'cal-deliberate-empty' not in state['seen_gmail_ids']


def test_calendar_notice_is_consumed_after_deterministic_admission(db):
    store, uid = db
    calendar = _mail(
        '', 'cal-good',
        subject='Lucie Soccer Practice @ Tue Sep 8, 2026 5:05pm',
        sender='calendar-notification@google.com')

    parsed = live.build_letter(
        store, uid, FOUNDER, day=DAY, emails=[calendar],
        full_brief=lambda: {
            '_one_brain_two_layer': True,
            'events': [], 'action_items': [],
        })

    assert not parsed.get('error'), parsed
    state = engine.load_state(FOUNDER, path=live.state_path(FOUNDER))
    assert state['seen_gmail_ids'] == ['cal-good']


def test_only_an_advance_build_job_may_write_the_live_letter(db):
    store, uid = db
    advance = store.create_digest_job(uid, trigger_source='freeze_build')
    scheduled = store.create_digest_job(uid, trigger_source='scheduled')

    assert live.is_advance_build_job(store, advance) is True
    assert live.is_advance_build_job(store, scheduled) is False
    assert live.is_advance_build_job(store, None) is False




def test_main_live_path_uses_ledger_and_requires_a_park(monkeypatch):
    calls = []
    db = MagicMock()
    db.get_digest_job.return_value = {'trigger_source': 'freeze_build'}
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    parsed = {
        '_one_brain_two_layer': True,
        '_letter_ledger_live': True,
        '_letter_ledger_due_ids': ['r1'],
        '_email_count': 1,
        'events': [{
            'title': 'Field Day', 'date': '2026-09-18', '_ledger_id': 'r1',
        }],
        'action_items': [],
    }
    monkeypatch.setattr(live, 'build_letter',
                        lambda *a, **k: calls.append('ledger') or parsed)
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())
    monkeypatch.setattr(main, '_already_sent_recently',
                        lambda *a, **k: False)
    monkeypatch.setattr(
        'first_letter_freeze.require_advance_build_context',
        lambda *_a, **_k: {
            'delivery_day': DAY,
            'slot_at': '2099-09-01T11:00:00+00:00',
            'release_at': '2099-09-01T11:01:00+00:00',
            'job_id': 'job1',
        })

    class Sender:
        def __init__(self, *_a, **_k):
            self._freeze_park = None
            self._freeze_parked = False

        def generate_and_send(self, recipients, got, count):
            assert self._freeze_park
            assert got is parsed
            calls.append('park')
            self._freeze_parked = True
            return True

    monkeypatch.setattr(main, 'DigestSender', Sender)
    monkeypatch.setattr(
        main, '_served_slot_iso',
        lambda _user: '2026-09-18T11:00:00+00:00')
    monkeypatch.setattr(
        'first_letter_freeze.maybe_mark_advance_sender',
        lambda sender, *_a, **_k: setattr(
            sender, '_freeze_park', {
                'release_at': 'later',
                'automatic_advance_snapshot': True,
            }) or True)
    monkeypatch.setattr('oneshot_format.stamp_live_format', lambda _s: None)
    monkeypatch.setattr(
        'oneshot_digest.run_oneshot_digest',
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError('the nightly full writer ran')))

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job1', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is parsed
    assert calls == ['ledger', 'park']


def test_scheduled_live_job_cannot_rebuild_at_send_time(monkeypatch):
    db = MagicMock()
    db.get_digest_job.return_value = {'trigger_source': 'scheduled'}
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())
    monkeypatch.setattr(main, '_already_sent_recently',
                        lambda *a, **k: False)
    alerts = []
    monkeypatch.setattr(
        'first_letter_freeze.alert_advance_failure',
        lambda *args, **kwargs: alerts.append((args, kwargs)))
    monkeypatch.setattr(
        live, 'build_letter',
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError('scheduled job invoked the ledger writer')))

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job1', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is None
    assert db.complete_digest_job.call_args.kwargs['status'] == 'failed'
    assert 'advance snapshot' in db.complete_digest_job.call_args.kwargs['error']
    assert len(alerts) == 1


def test_scheduled_live_job_stops_quietly_after_horizon_empty_slot_proof(
        monkeypatch):
    db = MagicMock()
    db.get_digest_job.return_value = {
        'trigger_source': 'scheduled', 'status': 'running'}
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())
    monkeypatch.setattr(main, '_already_sent_recently',
                        lambda *a, **k: False)
    monkeypatch.setattr(
        main, '_horizon_empty_served_for_slot',
        lambda *a, **k: True, raising=False)
    alerts = []
    monkeypatch.setattr(
        'first_letter_freeze.alert_advance_failure',
        lambda *args, **kwargs: alerts.append((args, kwargs)))
    monkeypatch.setattr(
        live, 'build_letter',
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError('served no-send slot rebuilt the ledger')))

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job-delayed', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is None
    assert alerts == []
    db.complete_digest_job.assert_called_once_with(
        'job-delayed', status='skipped_duplicate',
        error='horizon-empty slot already served without email')


def test_delayed_automatic_caller_requires_exact_multi_slot_proof(temp_db):
    uid = temp_db.create_user(
        'two-slot-live@example.com', 'g-two-slot-live', 'Two Slot')
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET timezone = 'UTC', digest_time = '07:00,11:00' "
            "WHERE id = ?", (uid,))
    user = temp_db.get_user(uid)
    today = datetime.now(timezone.utc).date()
    seven = datetime.combine(today, datetime.min.time(), tzinfo=timezone.utc) \
        + timedelta(hours=7)
    job_id = temp_db.create_digest_job(uid, trigger_source='scheduled')
    temp_db.record_horizon_empty_proof(
        uid, proof_key='first-slot', intended_slot=seven.isoformat())

    assert main._horizon_empty_served_for_slot(
        temp_db, user, job_id, now=seven + timedelta(minutes=30)) is True
    assert main._horizon_empty_served_for_slot(
        temp_db, user, job_id,
        now=seven + timedelta(hours=4, minutes=30)) is False


def test_scheduled_job_after_snapshot_delivery_is_skipped_not_failed(
        monkeypatch):
    db = MagicMock()
    db.get_digest_job.return_value = {'trigger_source': 'scheduled'}
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())
    duplicate_checks = []
    monkeypatch.setattr(
        main, '_already_sent_recently',
        lambda *a, **k: duplicate_checks.append(True) or True)
    monkeypatch.setattr(
        live, 'build_letter',
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError('delivered snapshot triggered another build')))

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job1', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is None
    assert duplicate_checks == [True]
    db.complete_digest_job.assert_not_called()


def test_horizon_empty_normal_build_closes_as_skipped(monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ENABLED', raising=False)
    db = MagicMock()
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    parsed = {
        '_one_brain_two_layer': True, '_email_count': 1,
        'events': [{'title': 'Next summer', 'date': '2027-06-28'}],
        'action_items': [],
    }
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())
    monkeypatch.setattr(main, '_already_sent_recently',
                        lambda *a, **k: False)
    monkeypatch.setattr('oneshot_digest.first_letter_may1_enabled',
                        lambda: False)
    monkeypatch.setattr('oneshot_digest.maybe_spawn_cutover_deep_scan',
                        lambda *_a, **_k: None)
    monkeypatch.setattr('oneshot_digest.run_oneshot_digest',
                        lambda *a, **k: parsed)

    class Sender:
        _quiet_start_took_over = False
        _horizon_empty_skipped = True

        def __init__(self, *_a, **_k):
            pass

        def generate_and_send(self, *_a, **_k):
            return True

    monkeypatch.setattr(main, 'DigestSender', Sender)
    monkeypatch.setattr('first_letter_freeze.arm_sender_for_job',
                        lambda *_a, **_k: False)
    monkeypatch.setattr('oneshot_format.stamp_live_format', lambda _s: None)
    # The served slot is today's 7am; pin it so the assertion below does not
    # depend on the day the suite runs (it was hard-coded to Sept 18).
    monkeypatch.setattr(main, '_served_slot_iso',
                        lambda _user: '2026-09-18T11:00:00+00:00')

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job-future', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is parsed
    assert db.complete_digest_job.call_args_list[0] == call(
        'job-future', status='skipped',
        error='skipped: every visible row is beyond the 90-day digest horizon')
    db.record_horizon_empty_proof.assert_called_once_with(
        'u1', proof_key='job-job-future',
        intended_slot='2026-09-18T11:00:00+00:00',
        parent_job_id='job-future')
    assert len(db.complete_digest_job.call_args_list) == 1


def test_flag_off_keeps_the_existing_live_writer_path(monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ENABLED', raising=False)
    calls = []
    db = MagicMock()
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    parsed = {
        '_one_brain_two_layer': True, '_email_count': 1,
        'events': [{'title': 'Existing path row'}], 'action_items': [],
    }
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())
    monkeypatch.setattr(main, '_already_sent_recently',
                        lambda *a, **k: False)
    monkeypatch.setattr('oneshot_digest.first_letter_may1_enabled',
                        lambda: False)
    monkeypatch.setattr('oneshot_digest.maybe_spawn_cutover_deep_scan',
                        lambda *_a, **_k: None)
    monkeypatch.setattr(
        'oneshot_digest.run_oneshot_digest',
        lambda *a, **k: calls.append('existing-writer') or parsed)
    monkeypatch.setattr(
        live, 'build_letter',
        lambda *_a, **_k: (_ for _ in ()).throw(
            AssertionError('flag-off path called the ledger')))

    class Sender:
        _quiet_start_took_over = False

        def __init__(self, *_a, **_k):
            pass

        def generate_and_send(self, recipients, got, count):
            assert got is parsed
            calls.append('send')
            return True

    monkeypatch.setattr(main, 'DigestSender', Sender)
    monkeypatch.setattr('first_letter_freeze.maybe_mark_sender',
                        lambda *_a, **_k: False)
    monkeypatch.setattr('oneshot_format.stamp_live_format', lambda _s: None)

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job1', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is parsed
    assert calls == ['existing-writer', 'send']


def test_flag_off_rechecks_duplicate_after_the_writer_before_send(
        monkeypatch):
    monkeypatch.delenv('LETTER_LEDGER_LIVE_ENABLED', raising=False)
    calls = []
    checks = []
    db = MagicMock()
    db.get_digest_job.return_value = {
        'trigger_source': 'scheduled', 'status': 'running',
    }
    user = {'id': 'u1', 'email': FOUNDER, 'digest_time': '07:00'}
    parsed = {
        '_one_brain_two_layer': True, '_email_count': 1,
        'events': [{'title': 'Existing path row'}], 'action_items': [],
    }
    monkeypatch.setattr('auth.get_user_credentials', lambda _uid: object())
    monkeypatch.setattr(main, '_build_gmail_client_from_creds',
                        lambda _creds: object())

    def duplicate_check(*_args, **_kwargs):
        checks.append('check')
        return len(checks) == 2

    monkeypatch.setattr(main, '_already_sent_recently', duplicate_check)
    monkeypatch.setattr('oneshot_digest.first_letter_may1_enabled',
                        lambda: False)
    monkeypatch.setattr('oneshot_digest.maybe_spawn_cutover_deep_scan',
                        lambda *_a, **_k: None)
    monkeypatch.setattr(
        'oneshot_digest.run_oneshot_digest',
        lambda *a, **k: calls.append('existing-writer') or parsed)

    class Sender:
        _quiet_start_took_over = False

        def __init__(self, *_a, **_k):
            pass

        def generate_and_send(self, *_a, **_k):
            calls.append('send')
            return True

    monkeypatch.setattr(main, 'DigestSender', Sender)
    monkeypatch.setattr('first_letter_freeze.arm_sender_for_job',
                        lambda *_a, **_k: False)
    monkeypatch.setattr('oneshot_format.stamp_live_format', lambda _s: None)

    out = main._run_oneshot_live_digest(
        db, user, 'u1', FOUNDER, 'job2', [FOUNDER],
        {'web_server': {'base_url': 'https://dailynest.io'}})

    assert out is None
    assert checks == ['check', 'check']
    assert calls == ['existing-writer']
