"""report_store: where the reports Alix reads live (R2, or a local folder).

No network: backup_service's R2 config and S3 client are replaced by a small
in-memory fake that implements only the calls the store and the backup
retention use.
"""

import datetime as _dt
import sqlite3
from datetime import datetime, timezone

import pytest

import backup_service
import report_store


class _Body:
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data


class _NoSuchKey(Exception):
    def __init__(self):
        super().__init__('NoSuchKey')
        self.response = {'Error': {'Code': 'NoSuchKey'}}


class FakeS3:
    """Just enough S3: put/get (with Range)/list (Prefix, Delimiter, paging)/
    delete, plus the paginator backup retention uses."""

    PAGE = 2

    def __init__(self):
        self.objects = {}       # key -> (bytes, content_type, LastModified)
        self.puts = []
        self.deletes = []
        self.fail = False
        self._tick = 0

    def _boom(self):
        if self.fail:
            raise RuntimeError('r2 is down')

    def put_object(self, Bucket, Key, Body, ContentType=None):
        self._boom()
        self._tick += 1
        stamp = datetime(2026, 9, 30, 12, 0, 0, tzinfo=timezone.utc) + \
            _dt.timedelta(seconds=self._tick)
        self.objects[Key] = (bytes(Body), ContentType, stamp)
        self.puts.append(Key)

    def get_object(self, Bucket, Key, Range=None):
        self._boom()
        if Key not in self.objects:
            raise _NoSuchKey()
        data = self.objects[Key][0]
        if Range:
            end = int(Range.split('-')[1])
            data = data[:end + 1]
        return {'Body': _Body(data)}

    def delete_object(self, Bucket, Key):
        self._boom()
        self.objects.pop(Key, None)
        self.deletes.append(Key)

    def list_objects_v2(self, Bucket, Prefix='', Delimiter=None,
                        ContinuationToken=None):
        self._boom()
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        if Delimiter:
            keys = [k for k in keys if Delimiter not in k[len(Prefix):]]
        start = int(ContinuationToken or 0)
        page = keys[start:start + self.PAGE]
        out = {'Contents': [
            {'Key': k, 'Size': len(self.objects[k][0]),
             'LastModified': self.objects[k][2]} for k in page]}
        if start + self.PAGE < len(keys):
            out['IsTruncated'] = True
            out['NextContinuationToken'] = str(start + self.PAGE)
        return out

    def get_paginator(self, name):
        client = self

        class _P:
            def paginate(self, Bucket, Prefix=''):
                token = None
                while True:
                    resp = client.list_objects_v2(
                        Bucket=Bucket, Prefix=Prefix, ContinuationToken=token)
                    yield resp
                    token = resp.get('NextContinuationToken')
                    if not token:
                        return
        return _P()


@pytest.fixture(autouse=True)
def _fresh_store_state(monkeypatch):
    for name in ('R2_ENDPOINT_URL', 'R2_BUCKET', 'R2_ACCESS_KEY_ID',
                 'R2_SECRET_ACCESS_KEY', 'BACKUP_ENCRYPTION_KEY'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(report_store, '_logged_backends', set())
    monkeypatch.setattr(report_store, '_client_cache',
                        {'key': None, 'client': None})


@pytest.fixture
def r2(monkeypatch):
    fake = FakeS3()
    monkeypatch.setattr(backup_service, '_r2_config', lambda: {
        'endpoint_url': 'https://r2.example', 'bucket': 'bkt',
        'access_key_id': 'id', 'secret_access_key': 'secret'})
    monkeypatch.setattr(report_store, '_s3_client', lambda: fake)
    return fake


# --------------------------------------------------------------------------
# configuration and logging
# --------------------------------------------------------------------------

def test_configured_needs_all_four_r2_values_but_not_the_backup_key(monkeypatch):
    assert report_store.configured() is False
    monkeypatch.setenv('R2_ENDPOINT_URL', 'https://r2.example')
    monkeypatch.setenv('R2_BUCKET', 'bkt')
    monkeypatch.setenv('R2_ACCESS_KEY_ID', 'id')
    assert report_store.configured() is False
    monkeypatch.setenv('R2_SECRET_ACCESS_KEY', 'secret')
    # Reports are not encrypted, so BACKUP_ENCRYPTION_KEY is not required.
    assert report_store.configured() is True


def test_backend_is_logged_once_per_process(r2, capsys):
    report_store.put('ns/a.txt', 'a')
    report_store.put('ns/b.txt', 'b')
    report_store.get('ns/a.txt')
    out = capsys.readouterr().out
    assert out.count('[report-store] backend=r2') == 1


def test_fallback_backend_is_logged_once(tmp_path, capsys):
    report_store.put('ns/a.txt', 'a', fallback_dir=tmp_path)
    report_store.put('ns/b.txt', 'b', fallback_dir=tmp_path)
    out = capsys.readouterr().out
    assert out.count('backend=local-fallback') == 1


# --------------------------------------------------------------------------
# R2 backend
# --------------------------------------------------------------------------

def test_put_get_round_trip_lives_under_the_reports_prefix(r2):
    where = report_store.put('oneshot_shadows/x.html', '<p>hi</p>',
                             'text/html; charset=utf-8')
    assert where == 'r2://bkt/reports/oneshot_shadows/x.html'
    assert list(r2.objects) == ['reports/oneshot_shadows/x.html']
    assert r2.objects['reports/oneshot_shadows/x.html'][1] == \
        'text/html; charset=utf-8'
    assert report_store.get('oneshot_shadows/x.html') == b'<p>hi</p>'
    assert report_store.get('oneshot_shadows/missing.html') is None


def test_get_can_read_only_the_start(r2):
    report_store.put('ns/big.html', 'abcdefghij')
    assert report_store.get('ns/big.html', max_bytes=4) == b'abcd'


def test_list_is_newest_first_limited_and_returns_unprefixed_keys(r2):
    for n in range(5):
        report_store.put(f'ns/{n}.txt', f'body{n}')
    items = report_store.list('ns/', limit=3)
    assert [i['key'] for i in items] == ['ns/4.txt', 'ns/3.txt', 'ns/2.txt']
    assert items[0]['bytes'] == len('body4')
    assert items[0]['mtime'] > items[1]['mtime']
    # paging: FakeS3 returns two per page, all five are still seen
    assert len(report_store.list('ns/', limit=100)) == 5


def test_list_can_be_non_recursive(r2):
    report_store.put('gate/2026-09-01.json', '{}')
    report_store.put('gate/artifacts/2026-09-01/a.html', 'x')
    report_store.put('gate/manual/2026-09-02.json', '{}')
    direct = report_store.list('gate/', recursive=False)
    assert [i['key'] for i in direct] == ['gate/2026-09-01.json']
    manual = report_store.list('gate/manual/', recursive=False)
    assert [i['key'] for i in manual] == ['gate/manual/2026-09-02.json']
    assert len(report_store.list('gate/')) == 3


def test_delete_removes_the_object(r2):
    report_store.put('ns/a.txt', 'a')
    assert report_store.delete('ns/a.txt') is True
    assert report_store.get('ns/a.txt') is None
    assert r2.deletes == ['reports/ns/a.txt']


def test_a_failing_bucket_never_raises(r2, capsys):
    r2.fail = True
    assert report_store.put('ns/a.txt', 'a') is None
    assert report_store.get('ns/a.txt') is None
    assert report_store.list('ns/') == []
    assert report_store.delete('ns/a.txt') is False
    assert 'put failed' in capsys.readouterr().out


def test_bad_keys_are_refused_everywhere(r2, tmp_path):
    for bad in ('', '/abs/x', '../x', 'ns/../x', 'ns//x', 'ns', 'a\\b/c',
                'dailynest/../../x'):
        assert report_store.put(bad, 'x', fallback_dir=tmp_path) is None
        assert report_store.get(bad, fallback_dir=tmp_path) is None
        assert report_store.delete(bad, fallback_dir=tmp_path) is False
    assert report_store.list('../', fallback_dir=tmp_path) == []
    assert report_store.list('ns', fallback_dir=tmp_path) == []   # no namespace
    assert r2.puts == [] and r2.deletes == []


def test_the_store_only_ever_touches_the_reports_prefix(r2):
    r2.objects['dailynest/dailynest-2026-09-30.db.gz.enc'] = (b'db', None, None)
    report_store.put('ns/a.txt', 'a')
    report_store.delete('ns/a.txt')
    report_store.list('ns/')
    assert all(k.startswith('reports/') for k in r2.puts + r2.deletes)
    assert 'dailynest/dailynest-2026-09-30.db.gz.enc' in r2.objects
    assert report_store.PREFIX != backup_service.KEY_PREFIX
    assert not report_store.PREFIX.startswith(backup_service.KEY_PREFIX)
    assert not backup_service.KEY_PREFIX.startswith(report_store.PREFIX)


def test_backup_retention_cannot_touch_reports(r2):
    old = 'dailynest/dailynest-2020-01-01.db.gz.enc'
    r2.objects[old] = (b'old backup', None, None)
    # A report named exactly like a backup, and dated long ago, must survive.
    report_store.put('ns/dailynest-2020-01-01.db.gz.enc', 'report')
    report_store.put('dailynest/dailynest-2020-01-01.db.gz.enc', 'report 2')
    report_store.put('ns/old.html', 'report 3')

    victims = backup_service._retention_victims(
        list(r2.objects), _dt.date(2026, 9, 30))
    assert victims == [old]

    deleted = backup_service._apply_retention(r2, 'bkt', _dt.date(2026, 9, 30))
    assert deleted == [old]
    assert old not in r2.objects
    assert sorted(k for k in r2.objects) == [
        'reports/dailynest/dailynest-2020-01-01.db.gz.enc',
        'reports/ns/dailynest-2020-01-01.db.gz.enc',
        'reports/ns/old.html']


def test_with_r2_configured_old_disk_reports_are_still_readable(r2, tmp_path):
    (tmp_path / 'old.html').write_text('from the disk', encoding='utf-8')
    assert report_store.get('ns/old.html', fallback_dir=tmp_path) == \
        b'from the disk'
    keys = [i['key'] for i in
            report_store.list('ns/', fallback_dir=tmp_path)]
    assert keys == ['ns/old.html']
    # ...and nothing new is written to the disk while R2 is configured.
    report_store.put('ns/new.html', 'n', fallback_dir=tmp_path)
    assert not (tmp_path / 'new.html').exists()
    assert 'reports/ns/new.html' in r2.objects


# --------------------------------------------------------------------------
# local fallback
# --------------------------------------------------------------------------

def test_fallback_uses_the_callers_folder_with_the_namespace_dropped(tmp_path):
    where = report_store.put('oneshot_shadows/2026.html', '<p>x</p>',
                             fallback_dir=tmp_path)
    assert where == str(tmp_path / '2026.html')
    assert (tmp_path / '2026.html').read_text(encoding='utf-8') == '<p>x</p>'
    assert not list(tmp_path.glob('*.tmp'))
    assert report_store.get('oneshot_shadows/2026.html',
                            fallback_dir=tmp_path) == b'<p>x</p>'
    assert report_store.get('oneshot_shadows/2026.html', fallback_dir=tmp_path,
                            max_bytes=3) == b'<p>'


def test_fallback_nested_keys_and_listing(tmp_path):
    report_store.put('gate/2026-09-01.json', '{}', fallback_dir=tmp_path)
    report_store.put('gate/artifacts/d/a.html', 'a', fallback_dir=tmp_path)
    report_store.put('gate/manual/2026-09-02.json', '{}', fallback_dir=tmp_path)
    (tmp_path / '.hidden_dotfile').write_text('x')       # never a report
    assert (tmp_path / 'artifacts' / 'd' / 'a.html').exists()
    assert [i['key'] for i in report_store.list(
        'gate/', fallback_dir=tmp_path, recursive=False)] == \
        ['gate/2026-09-01.json']
    assert len(report_store.list('gate/', fallback_dir=tmp_path)) == 3
    assert [i['key'] for i in report_store.list(
        'gate/manual/', fallback_dir=tmp_path)] == ['gate/manual/2026-09-02.json']
    assert report_store.delete('gate/2026-09-01.json',
                               fallback_dir=tmp_path) is True
    assert report_store.get('gate/2026-09-01.json',
                            fallback_dir=tmp_path) is None


def test_fallback_list_is_newest_first(tmp_path):
    import os
    for n, name in enumerate(('a', 'b', 'c')):
        report_store.put(f'ns/{name}.txt', name, fallback_dir=tmp_path)
        os.utime(tmp_path / f'{name}.txt', (1000 + n, 1000 + n))
    assert [i['key'] for i in report_store.list(
        'ns/', limit=2, fallback_dir=tmp_path)] == ['ns/c.txt', 'ns/b.txt']


def test_without_a_fallback_folder_nothing_is_written_or_raised():
    assert report_store.put('ns/a.txt', 'a') is None
    assert report_store.get('ns/a.txt') is None
    assert report_store.list('ns/') == []
    # deleting something that is not there leaves nothing, so it is fine
    assert report_store.delete('ns/a.txt') is True


def test_fallback_refuses_to_leave_its_folder(tmp_path):
    inner = tmp_path / 'inner'
    inner.mkdir()
    assert report_store.put('ns/../../escape.txt', 'x',
                            fallback_dir=inner) is None
    assert not (tmp_path / 'escape.txt').exists()


# --------------------------------------------------------------------------
# the moved callers, through R2
# --------------------------------------------------------------------------

def test_shadow_artifacts_round_trip_through_r2(r2, tmp_path, monkeypatch):
    import oneshot_digest
    monkeypatch.setattr(oneshot_digest, 'shadow_artifact_dir',
                        lambda: str(tmp_path / 'oneshot_shadows'))
    where = oneshot_digest.save_shadow_artifact(
        'Parent@Example.com', '[2.0 shadow] Hello', '<p>letter</p>')
    assert where.startswith('r2://bkt/reports/oneshot_shadows/')
    name = where.rsplit('/', 1)[1]
    listed = oneshot_digest.list_shadow_artifacts()
    assert [a['name'] for a in listed] == [name]
    assert listed[0]['subject'] == '[2.0 shadow] Hello'
    assert listed[0]['source'] == 'parent@example.com'
    body = oneshot_digest.read_shadow_artifact(name)
    assert body.endswith('<p>letter</p>')
    assert oneshot_digest.read_shadow_artifact('../etc/passwd') is None
    assert oneshot_digest.read_shadow_artifact('evil.html') is None
    assert not (tmp_path / 'oneshot_shadows').exists()


def test_shadow_save_still_raises_when_it_cannot_store(r2, tmp_path, monkeypatch):
    import oneshot_digest
    r2.fail = True
    with pytest.raises(OSError):
        oneshot_digest.save_shadow_artifact('a@b.com', 's', '<p/>')


def test_admin_shadow_pages_read_through_the_store(r2, monkeypatch, tmp_path):
    monkeypatch.setenv('ADMIN_KEY', 'secret')
    monkeypatch.setenv('SCHEDULER_DISABLED', '1')
    import oneshot_digest
    import web_server
    monkeypatch.setattr(oneshot_digest, 'shadow_artifact_dir',
                        lambda: str(tmp_path / 'oneshot_shadows'))
    where = oneshot_digest.save_shadow_artifact(
        'parent@example.com', 'Subject Line', '<p>the letter</p>')
    name = where.rsplit('/', 1)[1]
    client = web_server.app.test_client()
    page = client.get('/admin/oneshot-shadows?key=secret')
    assert page.status_code == 200
    assert name.encode() in page.data and b'Subject Line' in page.data
    view = client.get(f'/admin/oneshot-shadows/view?key=secret&file={name}')
    assert view.status_code == 200
    assert b'the letter' in view.data
    assert client.get(
        '/admin/oneshot-shadows/view?key=secret&file=../x.html'
    ).status_code == 404
    assert client.get(
        '/admin/oneshot-shadows/view?key=secret&file=2026-01-01T000000_nope.html'
    ).status_code == 404


def test_policy_gate_nights_and_manual_runs_stay_apart_in_r2(r2, tmp_path,
                                                             monkeypatch):
    import digest_policy_gate as gate
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    night = {'day': '2026-08-28', 'results': [{
        'email': 'Parent+Test@example.com', 'conclusive': True,
        'policies': {'as_shipped': {'html': '<p>Frozen</p>'}}}],
        'summary': {}}
    gate.save_night(night)
    gate.save_night({'day': '2026-08-29', 'results': [], 'summary': {}})
    manual_root = tmp_path / 'digest_policy_gate' / 'manual'
    gate.save_night({'day': '2026-08-30', 'results': [], 'summary': {}},
                    root=manual_root)

    assert sorted(r2.objects) == [
        'reports/digest_policy_gate/2026-08-28.json',
        'reports/digest_policy_gate/2026-08-29.json',
        'reports/digest_policy_gate/artifacts/2026-08-28/'
        '00_parent_test_example.com_as_shipped.html',
        'reports/digest_policy_gate/manual/2026-08-30.json']
    assert [n['day'] for n in gate.load_nights()] == [
        '2026-08-28', '2026-08-29']
    assert [n['day'] for n in gate.load_nights(root=manual_root)] == [
        '2026-08-30']
    first = gate.load_nights(limit=1)
    assert [n['day'] for n in first] == ['2026-08-29']
    policy = gate.load_nights()[0]['results'][0]['policies']['as_shipped']
    assert 'html' not in policy
    assert report_store.get(
        'digest_policy_gate/' + policy['artifact']) == b'<p>Frozen</p>'


def test_policy_gate_unreadable_night_is_visible_in_r2(r2, tmp_path,
                                                       monkeypatch):
    import digest_policy_gate as gate
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    report_store.put('digest_policy_gate/2026-08-28.json', '{broken')
    assert gate.load_nights() == [{
        'day': '2026-08-28', 'conclusive': False,
        'night_status': 'unreadable', 'error': 'invalid JSON'}]


def test_policy_gate_save_raises_when_the_store_fails(r2, tmp_path, monkeypatch):
    import digest_policy_gate as gate
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    r2.fail = True
    with pytest.raises(OSError):
        gate.save_night({'day': '2026-08-28', 'results': [], 'summary': {}})


# --------------------------------------------------------------------------
# letter ledger journal: working copy off the disk, copy in the store
# --------------------------------------------------------------------------

def test_journal_working_copy_is_not_on_the_persistent_disk(monkeypatch,
                                                            tmp_path):
    import tempfile
    import letter_ledger_shadow as shadow
    monkeypatch.delenv('LETTER_LEDGER_JOURNAL_DIR', raising=False)
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'var' / 'dailynest.db'))
    folder = shadow._journal_dir()
    assert str(folder).startswith(tempfile.gettempdir())
    assert folder.name == 'dailynest_ledger_journal'
    assert not str(folder).startswith(str(tmp_path / 'var'))


def _make_journal(path):
    from letter_ledger_journal import Journal
    journal = Journal(path, household_id='hh1')
    journal.close()


def test_journal_is_uploaded_and_restored_when_the_local_copy_is_gone(
        r2, tmp_path):
    import letter_ledger_shadow as shadow
    path = tmp_path / 'work' / 'hh-abc.sqlite'
    path.parent.mkdir()
    _make_journal(path)
    where = shadow._upload_journal(path)
    assert where == 'r2://bkt/reports/letter_ledger_journal/hh-abc.sqlite'
    stored = r2.objects['reports/letter_ledger_journal/hh-abc.sqlite'][0]
    assert stored.startswith(b'SQLite format 3')

    path.unlink()
    for sidecar in path.parent.glob('hh-abc.sqlite*'):
        sidecar.unlink()
    assert shadow._restore_journal(path) is True
    conn = sqlite3.connect(path)
    assert conn.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
    conn.close()
    # An existing local copy is never overwritten by the stored one.
    assert shadow._restore_journal(path) is False
    assert not list(path.parent.glob('*.tmp'))


def test_journal_restore_with_nothing_stored_just_starts_over(r2, tmp_path):
    import letter_ledger_shadow as shadow
    assert shadow._restore_journal(tmp_path / 'hh-new.sqlite') is False
    assert not (tmp_path / 'hh-new.sqlite').exists()


def test_journal_upload_failure_never_raises(r2, tmp_path):
    import letter_ledger_shadow as shadow
    path = tmp_path / 'hh.sqlite'
    _make_journal(path)
    r2.fail = True
    assert shadow._upload_journal(path) is None
    assert shadow._upload_journal(tmp_path / 'missing.sqlite') is None


def test_journal_uses_the_local_fallback_folder_without_r2(tmp_path,
                                                           monkeypatch):
    import letter_ledger_shadow as shadow
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    path = tmp_path / 'work' / 'hh-abc.sqlite'
    path.parent.mkdir()
    _make_journal(path)
    shadow._upload_journal(path)
    assert (tmp_path / 'letter_ledger' / 'journal_store' /
            'hh-abc.sqlite').exists()
    path.unlink()
    assert shadow._restore_journal(path) is True


@pytest.mark.sqlite_only("the Ledger shadow reads a standalone SQLite customer file named by DATABASE_PATH")
def test_a_full_shadow_run_survives_a_wiped_temp_folder(r2, tmp_path,
                                                        monkeypatch):
    import shutil
    from letter_ledger_shadow import run_application_shadow, _household_key

    customer = tmp_path / 'dailynest.db'
    connection = sqlite3.connect(customer)
    connection.execute(
        'CREATE TABLE users (id TEXT, email TEXT, household_id TEXT)')
    connection.execute(
        "INSERT INTO users VALUES ('u1', 'parent@example.com', 'hh1')")
    connection.commit()
    connection.close()
    work = tmp_path / 'tmpwork'
    monkeypatch.setenv('DATABASE_PATH', str(customer))
    monkeypatch.setenv('LETTER_LEDGER_JOURNAL_DIR', str(work))

    class Mailbox:
        def iter_email_details(self, since, include_source_parts):
            yield {'id': 'm1', 'threadId': 't1', 'subject': 'Field Day',
                   'sender': 'school@example.org',
                   'date': 'Sun, 07 Sep 2026 12:00:00 +0000',
                   'source_body': 'Field Day is September 15',
                   'body': 'Field Day is September 15', 'source_parts': []}

    def writer(batch, graph):
        item = batch[0]
        return [{
            'operation': 'add_fact', 'source_ids': [item.source_id],
            'evidence_quotes': {'title': 'Field Day', 'date': 'September 15'},
            'fact': {'fact_type': 'event', 'title': 'Field Day', 'child': None},
            'occurrences': [{'date': '2026-09-15', 'time': None,
                             'location': None}],
            'source_complete': True,
        }], {'model': 'fixture', 'prompt_version': 'p1', 'schema_version': 's1'}

    kwargs = dict(day='2026-09-07',
                  now=datetime(2026, 9, 7, 12, tzinfo=timezone.utc),
                  gmail_factory=lambda member: Mailbox(),
                  calendar_factory=lambda member: None, writer=writer)
    report = run_application_shadow('u1', 'parent@example.com', **kwargs)
    assert report['ok'] is True, report

    name = f"{_household_key('hh1')}.sqlite"
    assert (work / name).exists()
    assert f'reports/letter_ledger_journal/{name}' in r2.objects
    run_keys = [k for k in r2.objects if k.startswith('reports/letter_ledger_runs/')]
    assert {k.rsplit('.', 1)[1] for k in run_keys} == {'html', 'txt', 'json'}
    assert report['json_path'].startswith('r2://bkt/reports/letter_ledger_runs/')
    assert not (tmp_path / 'letter_ledger').exists()      # nothing on the disk

    # A deploy: the temp folder is gone. The next run restores the journal
    # from the store and sees what the first run learned and claimed.
    shutil.rmtree(work)
    again = run_application_shadow('u1', 'parent@example.com', **kwargs)
    assert (work / name).exists()
    conn = sqlite3.connect(work / name)
    titles = [r[0] for r in conn.execute('SELECT title FROM facts')]
    runs = conn.execute('SELECT COUNT(*) FROM runs').fetchone()[0]
    conn.close()
    assert again['claim_consumed'] is True
    assert 'Field Day' in titles
    assert runs == 2          # run 1 came back from the store; run 2 is new


def test_the_other_moved_reports_use_the_same_store(r2, tmp_path, monkeypatch):
    """The two benches write through save_shadow_artifact, so they follow."""
    import oneshot_digest
    monkeypatch.setattr(oneshot_digest, 'shadow_artifact_dir',
                        lambda: str(tmp_path))
    oneshot_digest.save_shadow_artifact(
        oneshot_digest.FOUNDER_SHADOW_TO, '[prompt cache bench] ok',
        '<pre>{}</pre>')
    assert any(k.startswith('reports/oneshot_shadows/') for k in r2.objects)
