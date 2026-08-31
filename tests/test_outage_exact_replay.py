"""Exact-ID recovery for the 2026-08-26 outage manifest."""
import os
import threading
import time
from unittest.mock import MagicMock

import pytest

import outage_exact_replay as exact

HEATHER = 'carraway.heather@gmail.com'
SKIPPED = 'alixanfang@gmail.com'
HELD = 'jkorver79@gmail.com'
STRANGER = 'not-in-manifest@example.com'


class _FakeHttpError(Exception):
    def __init__(self, status):
        self.resp = type('R', (), {'status': status})()


class _Parser:
    def __init__(self, dropped=None, events=None, actions=None):
        self._dropped_email_ids = list(dropped or [])
        self._events = events
        self._actions = actions or []
        self.seen = []

    def parse_emails(self, emails):
        self.seen = [e.get('id') for e in emails]
        if self._events is not None:
            events = self._events
        else:
            events = [{
                'title': 'Field trip',
                'date': '2099-09-15',
                'gmail_id': emails[0]['id'],
                'child': 'Kid',
            }] if emails else []
        return {'events': events, 'action_items': self._actions}


class _DB:
    def __init__(self, email=HEATHER):
        self.email = email
        self.marked = []
        self.jobs = {}

    def get_user_by_email_ci(self, email):
        if email != self.email:
            return None
        return {
            'id': 'u-heather',
            'email': email,
            'timezone': 'America/New_York',
            'display_name': 'Heather',
        }

    def get_user_priorities(self, user_id):
        return {}

    def get_user_children(self, user_id):
        return []

    def mark_email_processed(self, **kwargs):
        self.marked.append(kwargs.get('email_id'))

    def create_scan_job(self, user_id):
        job_id = 'job-%s' % len(self.jobs)
        self.jobs[job_id] = {'user_id': user_id, 'status': 'pending'}
        return job_id

    def update_scan_job(self, job_id, status, results=None, error=None):
        self.jobs[job_id] = {
            'id': job_id, 'status': status, 'results': results, 'error': error}

    def get_scan_job(self, job_id):
        return self.jobs.get(job_id)


def _persist_ok(db, user_id, parsed, user_tz, log_prefix=''):
    events = parsed.get('events') or []
    actions = parsed.get('action_items') or []
    return {
        'events_persisted': len(events),
        'action_items_persisted': len(actions),
        'events_added': len(events),
        'events_deduped': 0,
        'actions_added': len(actions),
        'actions_deduped': 0,
        'persist_errors': [],
    }


def _fetch_map(mapping):
    def _fn(gid):
        return mapping.get(gid, ('failed', None))
    return _fn


def test_only_manifest_ids_and_users():
    assert exact.ids_for_email(STRANGER) is None
    ids = exact.ids_for_email(HEATHER)
    assert ids and len(ids) == 380
    chunk = exact.chunk_ids(ids, 1)
    assert len(chunk) == 25
    assert all(i in ids for i in chunk)


def test_blocked_addresses_are_hard_refused():
    assert 'permanently skipped' in exact.refuse_address(SKIPPED)
    assert 'on hold' in exact.refuse_address(HELD)
    assert exact.refuse_address(HEATHER) is None
    with pytest.raises(ValueError, match='permanently skipped'):
        exact.run_chunk(SKIPPED, chunk=1, db=_DB(SKIPPED))
    with pytest.raises(ValueError, match='on hold'):
        exact.run_chunk(HELD, chunk=1, db=_DB(HELD))


def test_fetch_does_not_list_or_honor_scan_cap(monkeypatch):
    monkeypatch.setenv('SCAN_MAX_FETCH', '1')
    listed = []
    got = []

    class Svc:
        def users(self):
            return self

        def messages(self):
            return self

        def list(self, **kwargs):
            listed.append(kwargs)
            return self

        def get(self, **kwargs):
            got.append(kwargs['id'])
            return self

        def execute(self):
            return {'id': got[-1]}

    gmail = MagicMock()
    gmail.service = Svc()
    gmail._get_email_details = lambda gid: {
        'id': gid, 'subject': 's', 'sender': 'school@edu', 'body': 'b'}

    for gid in ('a', 'b', 'c'):
        status, data = exact.fetch_one_exact(gmail, gid)
        assert status == 'fetched'
        assert data['id'] == gid
    assert got == ['a', 'b', 'c']
    assert listed == []


def test_module_never_sends_a_letter():
    src = open(exact.__file__, encoding='utf-8').read()
    assert 'send_email' not in src
    assert 'digest_sender' not in src
    assert 'run_digest_for_user' not in src
    assert 'send_digest' not in src


def test_run_chunk_is_durable_and_async(monkeypatch):
    exact.reset_inflight()
    db = _DB()
    started = threading.Event()
    release = threading.Event()

    def runner(*args, **kwargs):
        started.set()
        release.wait(timeout=2)
        return exact.empty_result(['x'], 1, HEATHER)

    job_id, err = exact.start_job(HEATHER, chunk=1, db=db, runner=runner)
    assert err == ''
    assert job_id
    assert db.jobs[job_id]['status'] == 'running'
    assert started.wait(timeout=2)
    status = exact.job_status(job_id, db=db)
    assert status['status'] == 'running'
    assert status['status_url'].endswith(job_id)
    release.set()
    for _ in range(50):
        if db.jobs[job_id]['status'] != 'running':
            break
        time.sleep(0.05)
    assert db.jobs[job_id]['status'] in ('complete', 'failed')


def test_fetch_failure_is_listed_and_retryable():
    ids = exact.chunk_ids(exact.ids_for_email(HEATHER), 1)
    target = ids[0]
    mapping = {gid: ('fetched', {'id': gid, 'body': 'ok'}) for gid in ids}
    mapping[target] = ('failed', None)
    result = exact.run_chunk(
        HEATHER, chunk=1, db=_DB(), gmail=MagicMock(),
        parser=_Parser(), fetch_one=_fetch_map(mapping),
        persist_fn=_persist_ok)
    assert target in result['failed_ids']
    assert target not in result['parsed_success_ids']
    assert result['reconciles']
    assert result['ids_requested'] == 25


def test_parser_drop_is_listed_and_retryable():
    ids = exact.chunk_ids(exact.ids_for_email(HEATHER), 1)
    dropped = ids[3]
    mapping = {gid: ('fetched', {'id': gid, 'body': 'ok'}) for gid in ids}
    result = exact.run_chunk(
        HEATHER, chunk=1, db=_DB(), gmail=MagicMock(),
        parser=_Parser(dropped=[dropped]), fetch_one=_fetch_map(mapping),
        persist_fn=_persist_ok)
    assert dropped in result['parser_dropped_ids']
    assert dropped in result['failed_ids']
    assert dropped not in result['parsed_success_ids']
    assert result['reconciles']


def test_success_requires_every_id_accounted():
    ids = exact.chunk_ids(exact.ids_for_email(HEATHER), 1)
    mapping = {gid: ('fetched', {'id': gid, 'body': 'ok'}) for gid in ids[:-1]}
    result = exact.run_chunk(
        HEATHER, chunk=1, db=_DB(), gmail=MagicMock(),
        parser=_Parser(), fetch_one=_fetch_map(mapping),
        persist_fn=_persist_ok)
    missing = ids[-1]
    assert missing in result['failed_ids'] or missing in result['unaccounted_ids']
    # Default fetch_map returns failed for unknown — accounted as failed.
    assert missing in result['failed_ids']
    assert result['reconciles']
    assert result['ids_requested'] == (
        len(result['parsed_success_ids'])
        + len(result['unavailable_ids'])
        + len(result['failed_ids']))


def test_unavailable_404_is_named():
    gmail = MagicMock()

    class Svc:
        def users(self):
            return self

        def messages(self):
            return self

        def get(self, **kwargs):
            raise _FakeHttpError(404)

    gmail.service = Svc()
    status, data = exact.fetch_one_exact(gmail, 'gone')
    assert status == 'unavailable'
    assert data is None


def test_rerun_reports_dedup_not_new_rows():
    ids = exact.chunk_ids(exact.ids_for_email(HEATHER), 1)
    mapping = {gid: ('fetched', {'id': gid, 'body': 'ok'}) for gid in ids}

    def persist_dedup(db, user_id, parsed, user_tz, log_prefix=''):
        n = len(parsed.get('events') or [])
        return {
            'events_persisted': n, 'action_items_persisted': 0,
            'events_added': 0, 'events_deduped': n,
            'actions_added': 0, 'actions_deduped': 0,
            'persist_errors': [],
        }

    result = exact.run_chunk(
        HEATHER, chunk=1, db=_DB(), gmail=MagicMock(),
        parser=_Parser(), fetch_one=_fetch_map(mapping),
        persist_fn=persist_dedup)
    assert result['events_added'] == 0
    assert result['events_deduped'] >= 1
    assert result['sent_customer_email'] is False


def test_chunk_result_never_claims_a_send():
    ids = exact.chunk_ids(exact.ids_for_email(HEATHER), 1)
    mapping = {gid: ('fetched', {'id': gid, 'body': 'ok'}) for gid in ids}
    result = exact.run_chunk(
        HEATHER, chunk=1, db=_DB(), gmail=MagicMock(),
        parser=_Parser(), fetch_one=_fetch_map(mapping),
        persist_fn=_persist_ok)
    assert result['sent_customer_email'] is False


def test_old_dry_report_stays_read_only():
    src = open(os.path.join(os.path.dirname(exact.__file__), 'web_server.py'),
               encoding='utf-8').read()
    start = src.index('def admin_outage_replay()')
    end = src.index('def admin_outage_replay_exact()')
    body = src[start:end]
    assert 'forget_processed_email_ids' not in body
    assert 'execute=1 here is refused' in body or 'forget-only execute is retired' in body


def test_exact_route_refuses_all_and_caller_ids(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    r = client.get('/admin/outage-replay/exact?key=k&all=1&execute=exact-replay')
    assert r.status_code == 400
    r = client.get(
        '/admin/outage-replay/exact?key=k&user=%s&ids=abc&dry=1' % HEATHER)
    assert r.status_code == 400


def test_exact_route_refuses_skipped_and_strangers(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    r = client.get(
        '/admin/outage-replay/exact?key=k&user=%s&dry=1' % SKIPPED)
    assert r.status_code == 403
    r = client.get(
        '/admin/outage-replay/exact?key=k&user=%s&dry=1' % STRANGER)
    assert r.status_code == 404


def test_exact_dry_does_not_start_a_job(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    r = client.get(
        '/admin/outage-replay/exact?key=k&user=%s&chunk=1&dry=1' % HEATHER)
    assert r.status_code == 200
    data = r.get_json()
    assert data['ids_requested'] == 25
    assert data['mode'] == 'dry'
    assert 'job_id' not in data
    assert data['sent_customer_email'] is False


def test_old_execute_is_refused(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    r = client.get(
        '/admin/outage-replay?key=k&user=%s&execute=1' % HEATHER)
    assert r.status_code == 400
    assert 'retired' in r.get_json()['error']


def test_execute_1_is_not_the_exact_word(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    r = client.get(
        '/admin/outage-replay/exact?key=k&user=%s&execute=1' % HEATHER)
    assert r.status_code == 400


def test_quiet_window_blocks_execute_without_force(client, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k')
    monkeypatch.setattr('digest_qa.quiet_window_state',
                        lambda now_utc=None: (False, 'send window'))
    r = client.get(
        '/admin/outage-replay/exact?key=k&user=%s&chunk=1'
        '&execute=exact-replay' % HEATHER)
    assert r.status_code == 409
