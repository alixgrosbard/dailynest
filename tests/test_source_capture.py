"""Complete source capture (source_capture.py, letter-accuracy slice 1).

What these tests hold:
  * isolation: one family's stored sources and inventories can never be
    read under another family's id, paired households included;
  * encryption at rest: no body, attachment byte or inventory word sits in
    the database in the clear, and a row moved to another account will not
    open;
  * immutability: a stored source is never rewritten;
  * no silent cut: a capped gather records every message it did not read,
    the result pages it never reached, and every writer-side drop;
  * switch OFF: the engine is a straight call and the gather returns the
    very same emails, with nothing written.
"""

import base64
import hashlib
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

import oneshot_digest
import source_capture
from database import Database


class _AccountCipher:
    """Stand-in for the per-account Fernet in THIS process (conftest swaps
    the real cryptography package for a mock). Opaque and account-bound:
    another account's cipher refuses the token. The real cipher is proven
    in a clean process by test_real_encryption_in_a_clean_process."""

    def __init__(self, user_id):
        self.tag = hashlib.sha256(str(user_id).encode()).hexdigest()[:16]

    def encrypt(self, data):
        return (self.tag + ':').encode() + base64.b64encode(data[::-1])

    def decrypt(self, token):
        tag, _, body = token.partition(b':')
        if tag.decode() != self.tag:
            raise ValueError('wrong account')
        return base64.b64decode(body)[::-1]


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv('ENCRYPTION_KEY', 'test-key-not-used-in-process')
    monkeypatch.delenv('SOURCE_CAPTURE_ENABLED', raising=False)
    monkeypatch.delenv('SOURCE_CAPTURE_ACCOUNTS', raising=False)
    monkeypatch.setattr(source_capture, '_cipher_factory', _AccountCipher)
    yield


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / 'capture.db'))


@pytest.fixture
def store(db):
    return source_capture.CaptureStore(db=db)


def _rows(db, table):
    path = db.db_path
    with sqlite3.connect(path) as conn:
        return conn.execute(f'SELECT * FROM {table}').fetchall()


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


# ---------------------------------------------------------------------------
# Encryption, isolation, immutability
# ---------------------------------------------------------------------------

def test_body_is_encrypted_at_rest(db, store):
    secret = 'Lucie field trip Oct 30, bring a bagged lunch'
    assert store.put('user-a', source_kind='gmail', source_id='m1',
                     part_key='body', payload=secret.encode())
    raw = repr(_rows(db, 'source_captures'))
    assert 'Lucie' not in raw and 'bagged lunch' not in raw
    head, payload = store.get('user-a', 'm1', 'body')
    assert payload.decode() == secret
    assert head['user_id'] == 'user-a'


def test_attachment_bytes_encrypted_and_byte_exact(db, store):
    original = b'%PDF-1.4 binary \x00\x01\xff permission slip'
    store.put('user-a', source_kind='gmail_attachment', source_id='m1',
              part_key='part:1:pdf', payload=original,
              meta={'transcript': 'permission slip due Friday'})
    assert b'permission slip' not in repr(_rows(db, 'source_captures')).encode()
    head, payload = store.get('user-a', 'm1', 'part:1:pdf')
    assert payload == original
    assert head['transcript'] == 'permission slip due Friday'


def test_other_account_cannot_read(db, store):
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=b'family A only')
    # Looked up under B: nothing, because rows are keyed by account.
    assert store.get('user-b', 'm1', 'body') is None
    assert store.list_parts('user-b', 'm1') == []
    # Even holding A's ciphertext, B's derived key cannot open it.
    token = _rows(db, 'source_captures')[0][-1]
    with pytest.raises(ValueError):
        source_capture.unseal('user-b', token)


def test_row_moved_to_other_account_will_not_open(db, store):
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=b'family A only')
    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE source_captures SET user_id = 'user-b'")
    with pytest.raises(ValueError):
        store.get('user-b', 'm1', 'body')


def test_real_encryption_in_a_clean_process(tmp_path):
    """conftest replaces cryptography with a mock, so the real cipher is
    proven in a clean process: real Fernet ciphertext at rest, the per-
    account key (paired households are still two accounts), a moved row
    that will not open, and an inventory another account cannot read."""
    program = r'''
import os, sqlite3, sys
from cryptography.fernet import Fernet
os.environ['ENCRYPTION_KEY'] = Fernet.generate_key().decode()
import source_capture as sc
from database import Database
db = Database(sys.argv[1])
store = sc.CaptureStore(db=db)
store.put('partner-1', source_kind='gmail', source_id='m1', part_key='body',
          payload=b'PRIVATE_BODY Lucie field trip')
store.put('partner-1', source_kind='gmail_attachment', source_id='m1',
          part_key='part:1:pdf', payload=b'%PDF PRIVATE_BYTES',
          meta={'transcript': 'PRIVATE_TRANSCRIPT'})
b = sc.Build('partner-1', store=store); b.found('m1')
b.cut('m1', 'gather', 'PRIVATE_REASON'); inv = b.finish('letter_built')
with sqlite3.connect(sys.argv[1]) as con:
    dump = repr(con.execute('SELECT * FROM source_captures').fetchall())
    dump += repr(con.execute('SELECT * FROM source_inventories').fetchall())
assert 'PRIVATE_' not in dump and 'Lucie' not in dump
assert store.get('partner-1', 'm1', 'body')[1] == b'PRIVATE_BODY Lucie field trip'
assert store.get('partner-1', 'm1', 'part:1:pdf')[0]['transcript'] == 'PRIVATE_TRANSCRIPT'
token = sc.seal('partner-1', {}, b'x')
try:
    sc.unseal('partner-2', token); raise SystemExit('partner-2 opened partner-1')
except ValueError:
    pass
assert store.get_inventory('partner-2', inv['build_id']) is None
assert store.get_inventory('partner-1', inv['build_id'])['cuts'][0]['reason'] == 'PRIVATE_REASON'
with sqlite3.connect(sys.argv[1]) as con:
    con.execute("UPDATE source_captures SET user_id='partner-2'")
try:
    store.get('partner-2', 'm1', 'body'); raise SystemExit('moved row opened')
except ValueError:
    pass
print('ok')
'''
    result = subprocess.run(
        [sys.executable, '-c', program, str(tmp_path / 'real.db')],
        cwd=Path(__file__).resolve().parents[1], capture_output=True,
        text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().endswith('ok')


def test_inventory_isolated_and_encrypted(db, store):
    build = source_capture.Build('user-a', store=store,
                                 context={'caller': 'test'})
    build.found('m1')
    build.cut('m1', 'gather', 'excluded_roundup')
    inv = build.finish('letter_built')
    raw = repr(_rows(db, 'source_inventories'))
    assert 'excluded_roundup' not in raw
    assert store.get_inventory('user-a', inv['build_id'])['build_id'] == \
        inv['build_id']
    assert store.get_inventory('user-b', inv['build_id']) is None


def test_stored_source_is_immutable(db, store):
    assert store.put('user-a', source_kind='gmail', source_id='m1',
                     part_key='body', payload=b'first')
    assert not store.put('user-a', source_kind='gmail', source_id='m1',
                         part_key='body', payload=b'first')
    # Different bytes for the same part are a NEW row; the old one stays.
    assert store.put('user-a', source_kind='gmail', source_id='m1',
                     part_key='body', payload=b'second')
    assert len(_rows(db, 'source_captures')) == 2
    shas = {p['content_sha256'] for p in store.list_parts('user-a', 'm1')}
    assert len(shas) == 2
    src = open(source_capture.__file__).read()
    assert f'UPDATE {source_capture.CAPTURE_TABLE}' not in src
    assert 'UPDATE source_captures' not in src


def test_no_key_means_nothing_stored(db, store, monkeypatch):
    monkeypatch.delenv('ENCRYPTION_KEY')
    build = source_capture.Build('user-a', store=store)
    assert not build.key_ok
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'encryption_key_missing'
               for f in inv['failures'])
    assert _rows(db, 'source_captures') == []
    # The build still leaves a durable record (review fix 5): ids, counts
    # and reasons only.
    rows = _rows(db, 'source_inventories')
    assert len(rows) == 1
    got = store.get_inventory('user-a', inv['build_id'])
    assert got['summary']['complete'] is False
    assert got['summary']['encryption_key_present'] is False


def test_tables_leave_with_the_account():
    tables = Database.USER_ID_CLEANUP_TABLES
    assert 'source_captures' in tables
    assert 'source_inventories' in tables


def test_retention_sweep(db, store):
    from datetime import datetime, timedelta, timezone
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=b'old')
    later = datetime.now(timezone.utc) + timedelta(
        days=source_capture.RETENTION_DAYS + 1)
    assert store.cleanup(now=later) == 1
    assert _rows(db, 'source_captures') == []


# ---------------------------------------------------------------------------
# The real Gmail client stores bytes beside their transcription
# ---------------------------------------------------------------------------

ICS = (b'BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Soccer practice\r\n'
       b'DTSTART:20261024T150000Z\r\nDTEND:20261024T160000Z\r\n'
       b'END:VEVENT\r\nEND:VCALENDAR\r\n')
PNG = b'\x89PNG\r\n\x1a\n not really a picture'


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self, **_kw):
        return self.value


class _Attachments:
    def __init__(self, svc):
        self.svc = svc

    def get(self, userId, messageId, id):
        self.svc.attachment_calls.append(id)
        return _Exec({'data': b64(self.svc.attachments[id])})


class _Messages:
    def __init__(self, svc):
        self.svc = svc

    def get(self, userId, id, format):
        return _Exec(self.svc.messages[id])

    def list(self, **_kw):
        return _Exec({'messages': [{'id': mid} for mid in self.svc.messages]})

    def attachments(self):
        return _Attachments(self.svc)


class _Users:
    def __init__(self, svc):
        self.svc = svc

    def messages(self):
        return _Messages(self.svc)


class _Service:
    def __init__(self, messages, attachments):
        self.messages = messages
        self.attachments = attachments
        self.attachment_calls = []

    def users(self):
        return _Users(self)


def _message():
    return {
        'id': 'm1', 'threadId': 't1', 'internalDate': '1790000000000',
        'labelIds': ['INBOX'],
        'payload': {
            'mimeType': 'multipart/mixed',
            'headers': [{'name': 'Subject', 'value': 'Practice moved'},
                        {'name': 'From', 'value': 'coach@club.org'}],
            'parts': [
                {'partId': '0', 'mimeType': 'text/plain', 'filename': '',
                 'body': {'data': b64(b'Practice is now Saturday.')}},
                {'partId': '1', 'mimeType': 'text/calendar',
                 'filename': 'invite.ics',
                 'body': {'data': b64(ICS), 'size': len(ICS)}},
                {'partId': '2', 'mimeType': 'image/png',
                 'filename': 'flyer.png',
                 'body': {'attachmentId': 'att-png', 'size': len(PNG)}},
                {'partId': '3', 'mimeType': 'application/zip',
                 'filename': 'photos.zip',
                 'body': {'attachmentId': 'att-zip', 'size': 10}},
            ]},
    }


def _real_gmail_client_class():
    # Some suites replace gmail_client in sys.modules; load the real file.
    import importlib.util
    path = Path(__file__).parents[1] / 'gmail_client.py'
    spec = importlib.util.spec_from_file_location(
        'source_capture_real_gmail_client', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.GmailClient


def _client(monkeypatch, read_status='text', read_text='Flyer text'):
    import sms_media
    GmailClient = _real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    client.service = _Service({'m1': _message()},
                              {'att-png': PNG, 'att-zip': b'zipzip'})
    monkeypatch.setattr(client, '_ocr_image_bytes',
                        lambda raw, ct, *a, **k: read_text, raising=False)
    # The picture reader's own outcome (vision is never called in tests).
    monkeypatch.setattr(
        client, '_ocr_image_outcome',
        lambda raw, ct, **k: sms_media.OcrOutcome(
            read_status, text=read_text,
            reason='' if read_status == 'text' else 'truncated'),
        raising=False)
    return client


def test_real_client_stores_body_invite_and_attachment(db, store, monkeypatch):
    client = _client(monkeypatch)
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    details = client._get_email_details('m1')
    client._source_capture = None
    assert details is not None
    entry = build.sources['m1']
    assert entry['status'] == 'read' and entry['body_stored']
    head, body = store.get('user-a', 'm1', 'body')
    assert body.decode() == details['_source_archive_body']
    by_kind = {p['kind']: p for p in entry['parts']}
    # The invite: original bytes beside the text we read from it.
    invite = by_kind['calendar_invite']
    assert invite['stored']
    head, raw = store.get('user-a', 'm1', invite['part_key'])
    assert raw == ICS
    # The transcription is its own versioned row beside the bytes.
    _h, text = store.get('user-a', 'm1', invite['part_key'] + ':text',
                         invite['transcript_sha256'])
    assert 'Soccer practice' in text.decode()
    # The picture: fetched once by the build, never again by capture.
    pic = by_kind['image']
    assert pic['stored']
    assert store.get('user-a', 'm1', pic['part_key'])[1] == PNG
    assert client.service.attachment_calls.count('att-png') == 1
    # A type the letter does not read is listed, with its reason, unread.
    other = by_kind['other']
    assert not other['stored']
    assert other['reason'] == 'type_not_read_by_letter'
    assert 'att-zip' not in client.service.attachment_calls
    assert any(c['reason'] == 'type_not_read_by_letter' for c in build.cuts)


def test_complete_build_end_to_end(store, monkeypatch):
    """Real client, real gather: every source read and stored, the
    unread zip named with its reason, and the build calls itself complete."""
    client = _client(monkeypatch)
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        emails = oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=10, gmail_client=client)
    finally:
        source_capture._ACTIVE.reset(token)
    assert [e['gmail_id'] for e in emails] == ['m1']
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is True, inv['failures']
    assert inv['summary']['parts_stored'] == 2
    assert store.get_inventory('user-a', inv['build_id'])['summary'] == \
        inv['summary']


def test_real_client_without_collector_is_unchanged(monkeypatch):
    plain = _client(monkeypatch)._get_email_details('m1')
    client = _client(monkeypatch)
    client._source_capture = source_capture.Build(
        'user-a', store=source_capture.CaptureStore(
            db=Database(os.path.join(os.environ.get('TMPDIR', '/tmp'),
                                     'cap-unchanged.db'))))
    captured = client._get_email_details('m1')
    assert plain == captured


# ---------------------------------------------------------------------------
# The gather: no silent cut
# ---------------------------------------------------------------------------

class _ListService:
    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **kw):
        token = kw.get('pageToken')
        self.calls.append((token, kw.get('maxResults')))
        return _Exec(self.pages[token])


class _FakeGmail:
    def __init__(self, pages, roundup=()):
        self.service = _ListService(pages)
        self.roundup = set(roundup)

    def _get_email_details(self, mid):
        return {'id': mid, 'threadId': 't', 'sender': 'school@x.org',
                'subject': ('Your AI summary' if mid in self.roundup
                            else 'Note ' + mid),
                'body': 'body ' + mid, 'raw_html': ''}


def _pages():
    return {
        None: {'messages': [{'id': 'a'}, {'id': 'b'}, {'id': 'c'}],
               'nextPageToken': 'p2'},
        'p2': {'messages': [{'id': 'd'}, {'id': 'e'}],
               'nextPageToken': 'p3'},
        'p3': {'messages': [{'id': 'f'}]},
    }


def test_capped_gather_records_every_message_it_did_not_read(store):
    gmail = _FakeGmail(_pages())
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        emails = oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=2, gmail_client=gmail)
    finally:
        source_capture._ACTIVE.reset(token)
    assert [e['gmail_id'] for e in emails] == ['a', 'b']
    found = set(build.sources)
    assert found == {'a', 'b', 'c', 'd', 'e', 'f'}
    not_read = {c['source_id'] for c in build.cuts
                if c['reason'] in ('listed_not_read_window_cap',
                                   'beyond_window_cap')}
    assert not_read == {'c', 'd', 'e', 'f'}
    assert any(c['reason'] == 'window_cap_reached_pages_remain'
               for c in build.cuts)
    # Every result page was reached, so nothing is left unlisted.
    q = build.queries[0]
    assert q['pages_remaining'] is False
    # Every found source is accounted for by status or a cut.
    for sid, entry in build.sources.items():
        assert entry['status'] in ('read', 'not_read'), sid
    # The fake client stores no bodies, so this build cannot call itself
    # complete: a read email with no stored body is not a complete capture.
    assert build.summary()['complete'] is False


def test_build_that_read_no_mail_is_never_complete(store):
    build = source_capture.Build('user-a', store=store)
    s = build.summary()
    assert s['gathered_mail'] is False and s['complete'] is False


def test_listing_bound_is_reported_not_silent(store, monkeypatch):
    monkeypatch.setattr(source_capture, 'EXTRA_LIST_PAGES', 1)
    gmail = _FakeGmail(_pages())
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=2, gmail_client=gmail)
    finally:
        source_capture._ACTIVE.reset(token)
    assert build.queries[0]['pages_remaining'] is True
    assert any(c['reason'] == 'listing_bound_reached' for c in build.cuts)
    assert build.summary()['complete'] is False


def test_roundup_exclusion_is_a_recorded_cut(store):
    gmail = _FakeGmail({None: {'messages': [{'id': 'a'}, {'id': 'r'}]}},
                       roundup={'r'})
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=10, gmail_client=gmail,
            exclude_email=lambda em: em['gmail_id'] == 'r')
    finally:
        source_capture._ACTIVE.reset(token)
    assert {'source_id': 'r', 'stage': 'gather',
            'reason': 'excluded_roundup'} in build.cuts


def test_failed_read_is_recorded(store):
    class Broken(_FakeGmail):
        def _get_email_details(self, mid):
            if mid == 'b':
                raise RuntimeError('gmail down')
            return super()._get_email_details(mid)

    gmail = Broken({None: {'messages': [{'id': 'a'}, {'id': 'b'}]}})
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        with pytest.raises(RuntimeError):
            oneshot_digest._fetch_window_emails(
                'user-a', 2, cap=10, gmail_client=gmail)
    finally:
        source_capture._ACTIVE.reset(token)
    assert build.sources['b']['status'] == 'failed'
    assert any(f['source_id'] == 'b' and f['reason'] == 'source_read_failed'
               for f in build.failures)
    assert build.summary()['complete'] is False


def test_writer_plan_drops_and_shortening_are_recorded(store):
    build = source_capture.Build('user-a', store=store)
    emails = [{'gmail_id': f'm{i}', 'subject': f'S{i}', 'sender': 'x@y.org',
               'body': 'word ' * 4000} for i in range(30)]
    token = source_capture._ACTIVE.set(build)
    try:
        kept, bounds = oneshot_digest.plan_writer_chunks(
            emails, 10, max_chunks=1, budget=30_000, caller='test')
    finally:
        source_capture._ACTIVE.reset(token)
    kept_ids = {e['gmail_id'] for e in kept}
    dropped = {c['source_id'] for c in build.cuts
               if c['reason'] == 'dropped_for_relevance'}
    assert dropped == {e['gmail_id'] for e in emails} - kept_ids
    assert dropped, 'the plan should have had to leave emails out'


def test_brief_cap_drops_are_recorded(store):
    build = source_capture.Build('user-a', store=store)
    emails = [{'gmail_id': f'm{i}', 'subject': 's', 'body': 'b'}
              for i in range(12)]
    token = source_capture._ACTIVE.set(build)
    try:
        kept = oneshot_digest.cap_brief_emails(emails, [], 5, caller='t',
                                               max_chunks=1)
    finally:
        source_capture._ACTIVE.reset(token)
    assert len(kept) == 5
    assert len([c for c in build.cuts if c['stage'] == 'brief_cap']) == 7


def test_chunk_workers_see_the_active_build(store):
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        seen = oneshot_digest.run_brief_chunks(
            [1, 2, 3], lambda _k: source_capture.active() is build,
            workers=3)
    finally:
        source_capture._ACTIVE.reset(token)
    assert seen == [True, True, True]


# ---------------------------------------------------------------------------
# Switch OFF: the same letter
# ---------------------------------------------------------------------------

def test_flag_off_engine_is_a_straight_call(monkeypatch):
    calls = []

    def impl(db, user_id, *a, **k):
        calls.append((user_id, a, k))
        return {'sentinel': True}

    class NoDb:
        def get_user(self, _uid):  # must not be asked
            raise AssertionError('capture asked for the user while off')

    monkeypatch.setattr(oneshot_digest, '_run_oneshot_digest_impl', impl)
    out = oneshot_digest.run_oneshot_digest(NoDb(), 'u1', days=2,
                                            persist=True)
    assert out == {'sentinel': True}
    assert calls == [('u1', (), {'days': 2, 'persist': True})]


def test_flag_off_gather_identical_and_writes_nothing(db, store):
    plain = oneshot_digest._fetch_window_emails(
        'user-a', 2, cap=2, gmail_client=_FakeGmail(_pages()))
    gmail = _FakeGmail(_pages())
    assert source_capture.active() is None
    again = oneshot_digest._fetch_window_emails(
        'user-a', 2, cap=2, gmail_client=gmail)
    assert plain == again
    # Off: only the window's own list calls, no extra listing.
    assert [c[0] for c in gmail.service.calls] == [None]
    assert _rows(db, 'source_captures') == []


def test_flag_on_gather_returns_the_same_emails(store):
    plain = oneshot_digest._fetch_window_emails(
        'user-a', 2, cap=2, gmail_client=_FakeGmail(_pages()))
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        captured = oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=2, gmail_client=_FakeGmail(_pages()))
    finally:
        source_capture._ACTIVE.reset(token)
    assert plain == captured


def test_flag_on_writes_one_inventory_per_build(db, monkeypatch):
    monkeypatch.setenv('SOURCE_CAPTURE_ENABLED', '1')
    uid = db.create_user('fam@example.com', 'google-fam')
    if isinstance(uid, dict):
        uid = uid.get('id')

    def impl(_db, user_id, *a, **k):
        oneshot_digest._fetch_window_emails(
            user_id, 2, cap=10,
            gmail_client=_FakeGmail({None: {'messages': [{'id': 'a'}]}}))
        return {'events': []}

    monkeypatch.setattr(oneshot_digest, '_run_oneshot_digest_impl', impl)
    out = oneshot_digest.run_oneshot_digest(db, uid, persist=True,
                                            caller_prefix='oneshot_digest')
    assert out == {'events': []}
    store = source_capture.CaptureStore(db=db)
    builds = store.list_inventories(uid)
    assert len(builds) == 1 and builds[0]['outcome'] == 'letter_built'
    inv = store.get_inventory(uid, builds[0]['build_id'])
    assert inv['context']['caller'] == 'oneshot_digest'
    assert inv['context']['persist'] is True
    assert 'a' in inv['sources']
    assert inv['not_yet_captured']


def test_strict_shadow_is_never_captured(monkeypatch):
    monkeypatch.setenv('SOURCE_CAPTURE_ENABLED', '1')
    monkeypatch.setattr(oneshot_digest, '_run_oneshot_digest_impl',
                        lambda *a, **k: {'ok': 1})

    class NoDb:
        def get_user(self, _uid):
            raise AssertionError('a strict shadow must not start capture')

    assert oneshot_digest.run_oneshot_digest(
        NoDb(), 'u', strict_shadow=True) == {'ok': 1}


def test_accounts_list_only_narrows(monkeypatch):
    assert not source_capture.enabled_for('a@x.com')
    monkeypatch.setenv('SOURCE_CAPTURE_ACCOUNTS', 'a@x.com')
    assert not source_capture.enabled_for('a@x.com')   # switch still off
    monkeypatch.setenv('SOURCE_CAPTURE_ENABLED', '1')
    assert source_capture.enabled_for('A@x.com')
    assert not source_capture.enabled_for('b@x.com')



# ---------------------------------------------------------------------------
# Independent review of PR 686 (five points)
# ---------------------------------------------------------------------------

def test_partner_mailbox_is_stored_under_the_partner(store, monkeypatch):
    """(1) A paired household's partner mail is stored under the PARTNER's
    users.id and key, never the build's, and leaves with the partner."""
    client = _client(monkeypatch)
    build = source_capture.Build('primary', store=store)
    client._source_capture = build
    client._source_capture_owner = 'partner'
    client._get_email_details('m1')
    assert store.get('primary', 'm1', 'body') is None
    assert store.get('partner', 'm1', 'body') is not None
    entry = build.sources['m1']
    assert entry['mailbox_user_id'] == 'partner'
    # The partner's words are not copied into the primary's inventory.
    assert 'subject' not in entry and 'sender' not in entry
    store.delete_user('partner')
    assert store.list_parts('partner', 'm1') == []


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest() if text is not None else None


def _checkpoint_build(store, body=None, client=None, writer_body=None,
                      details=None):
    """A later attempt that takes m1 from its checkpoint. It knows the
    exact body version the earlier attempt read (the checkpointed email's
    own body) AND the text its writer was handed (body plus attachment
    text), as the real gather does."""
    if details is None and client is not None and body is None:
        details = client._get_email_details('m1')
    if details is not None:
        body = details['_source_archive_body'] if body is None else body
        writer_body = details['body'] if writer_body is None else writer_body
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    build.mark('m1', 'from_checkpoint', mailbox_user_id='user-a',
               body_sha256=_sha(body), writer_body_sha256=_sha(writer_body))
    return build


def test_checkpoint_source_proves_its_attachments(store, monkeypatch):
    """(2) An email taken from the build's checkpoint is complete only when
    the earlier attempt's part list shows every part stored."""
    client = _client(monkeypatch)
    first = source_capture.Build('user-a', store=store)
    client._source_capture = first
    details = client._get_email_details('m1')
    client._source_capture = None
    inv = _checkpoint_build(store, details=details).finish('letter_built')
    assert inv['summary']['complete'] is True, inv['failures']
    assert inv['sources']['m1']['parts']


def test_checkpoint_source_without_part_list_is_not_complete(store):
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=b'body only')
    inv = _checkpoint_build(store, body='body only').finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'checkpoint_parts_unverified'
               for f in inv['failures'])


def test_checkpoint_source_with_missing_part_is_not_complete(store):
    import json as _json
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=b'body')
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='parts_manifest', payload=_json.dumps(
                  {'body_sha256': hashlib.sha256(b'body').hexdigest(),
                   'writer_body_sha256': _sha('body + pdf text'),
                   'parts': [{'part_key': 'part:1:pdf', 'kind': 'pdf',
                              'stored': True, 'sha256': 'x'}]}).encode())
    inv = _checkpoint_build(store, body='body', writer_body='body + pdf text'
                            ).finish('letter_built')
    assert any(f['reason'] == 'checkpoint_part_missing'
               for f in inv['failures'])
    assert inv['summary']['complete'] is False


@pytest.mark.parametrize('kwargs', [
    {'persist': False},
    {'persist': True, 'caller_prefix': 'letter_facts_eval'},
    {'persist': True, 'caller_prefix': 'oneshot_digest.preview'},
    {'persist': True, 'strict_shadow': True},
    {'caller_prefix': 'oneshot_digest'},
])
def test_only_live_letters_capture(monkeypatch, kwargs):
    """(3) Previews, shadows, rehearsals, the facts check and the bake-off
    store nothing, even with the switch on."""
    monkeypatch.setenv('SOURCE_CAPTURE_ENABLED', '1')
    monkeypatch.setattr(oneshot_digest, '_run_oneshot_digest_impl',
                        lambda *a, **k: {'ok': 1})

    class NoDb:
        def get_user(self, _uid):
            raise AssertionError('capture started for a non-live build')

    assert oneshot_digest.run_oneshot_digest(NoDb(), 'u', **kwargs) == \
        {'ok': 1}


def test_positional_persist_is_read(monkeypatch):
    monkeypatch.setenv('SOURCE_CAPTURE_ENABLED', '1')
    monkeypatch.setattr(oneshot_digest, '_run_oneshot_digest_impl',
                        lambda *a, **k: {'ok': 1})

    class NoDb:
        def get_user(self, _uid):
            raise AssertionError('persist=False given by position')

    # days, model, client, emails, persist
    assert oneshot_digest.run_oneshot_digest(
        NoDb(), 'u', 2, None, None, None, False) == {'ok': 1}


def test_uncaptured_path_that_ran_breaks_complete(store):
    """(4) An original fetched by id or a followed link page is read but
    not stored: the build says so and cannot be complete."""
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    assert build.summary()['complete'] is True
    token = source_capture._ACTIVE.set(build)
    try:
        import amendment_source_context
        amendment_source_context.fetch_original_source('user-a', 'orig-1')
        oneshot_digest._note_uncaptured('linked_page', 'm9')
    finally:
        source_capture._ACTIVE.reset(token)
    paths = {u['path'] for u in build.uncaptured_ran}
    assert paths == {'original_by_id', 'linked_page'}
    assert build.summary()['complete'] is False


def test_inventory_failure_never_replaces_the_letter(db, monkeypatch):
    """(5) A capture error at the end of a build can never change what the
    engine returns."""
    monkeypatch.setenv('SOURCE_CAPTURE_ENABLED', '1')
    uid = db.create_user('fam2@example.com', 'google-fam2')
    if isinstance(uid, dict):
        uid = uid.get('id')
    monkeypatch.setattr(oneshot_digest, '_run_oneshot_digest_impl',
                        lambda *a, **k: {'events': ['kept']})

    def boom(self, outcome=''):
        raise RuntimeError('inventory exploded')

    monkeypatch.setattr(source_capture.Build, 'inventory', boom)
    out = oneshot_digest.run_oneshot_digest(db, uid, persist=True,
                                            caller_prefix='oneshot_digest')
    assert out == {'events': ['kept']}


# ---------------------------------------------------------------------------
# Astra's review of dfd0c22 (each written to fail on that commit)
# ---------------------------------------------------------------------------

class _FlakyStore(source_capture.CaptureStore):
    """Writes of attachment rows fail; everything else goes through."""

    def put(self, user_id, **kwargs):
        if kwargs.get('source_kind') == 'gmail_attachment':
            raise sqlite3.OperationalError('disk I/O error')
        return super().put(user_id, **kwargs)


def test_resumed_build_keeps_the_earlier_failed_writes(db, monkeypatch):
    """(1) Attachment writes fail on the first attempt; the retry takes the
    email from its checkpoint. It must not say 'parts found, none stored,
    no failures, complete'."""
    client = _client(monkeypatch)
    first = source_capture.Build('user-a', store=_FlakyStore(db=db))
    client._source_capture = first
    details = client._get_email_details('m1')
    client._source_capture = None
    assert first.finish('error')['summary']['complete'] is False
    store = source_capture.CaptureStore(db=db)
    inv = _checkpoint_build(store, details=details).finish('letter_built')
    assert inv['summary']['complete'] is False
    assert inv['summary']['failures'] > 0
    assert any(f['reason'] == 'checkpoint_part_not_stored'
               for f in inv['failures'])


def test_part_marked_unstored_without_reason_is_never_complete(store):
    """(1) stored=false with no reason is a gap, not an accounted cut."""
    import json as _json
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=b'body')
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='parts_manifest', payload=_json.dumps(
                  {'body_sha256': hashlib.sha256(b'body').hexdigest(),
                   'writer_body_sha256': _sha('body'),
                   'parts': [{'part_key': 'part:1:pdf', 'kind': 'pdf',
                              'stored': False}]}).encode())
    inv = _checkpoint_build(store, body='body', writer_body='body'
                            ).finish('letter_built')
    assert inv['summary']['complete'] is False
    assert inv['summary']['parts_unaccounted'] == 1


def test_checkpoint_is_bound_to_the_exact_body_version(store, monkeypatch):
    """(1) A stored body of ANOTHER version does not vouch for the one this
    attempt used."""
    client = _client(monkeypatch)
    client._source_capture = source_capture.Build('user-a', store=store)
    client._get_email_details('m1')
    client._source_capture = None
    inv = _checkpoint_build(store, body='a different body'
                            ).finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'checkpoint_body_missing'
               for f in inv['failures'])


def test_original_fetch_on_date_check_worker_is_named(store):
    """(2) The original-email fetch runs on the date check's worker
    thread and must still reach the build."""
    import date_proof

    def fetch(mailbox, gid):
        source_capture.note_uncaptured('original_by_id', gid)
        return {'body': 'Field trip is Friday.'}

    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        date_proof._fetch_originals([('user-a', 'orig-1')], fetch)
    finally:
        source_capture._ACTIVE.reset(token)
    assert [u['source_id'] for u in build.uncaptured_ran] == ['orig-1']


def test_published_calendar_lines_are_captured(db, store, monkeypatch):
    """(2) Published school calendar facts handed to the writer are an
    input: stored, and part of the inventory."""
    import school_calendar
    monkeypatch.setattr(school_calendar, 'enabled_for', lambda e: True)
    monkeypatch.setattr(school_calendar, 'remember_lines',
                        lambda db, uid, today: ['- Oct 12: No school'])
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        block = oneshot_digest.build_remember_block(
            db, 'user-a', 'a@x.com', '2026-10-01')
    finally:
        source_capture._ACTIVE.reset(token)
    assert 'Oct 12: No school' in block
    entry = build.sources['school_calendar:2026-10-01']
    assert entry['status'] == 'read' and entry['body_stored']
    _h, text = store.get('user-a', 'school_calendar:2026-10-01',
                         'remember_lines')
    assert text.decode() == '- Oct 12: No school'


def test_first_gmail_list_failure_is_never_complete(store):
    class _Broken:
        def users(self):
            raise ConnectionError('list failed')

    class _G:
        service = _Broken()

    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        with pytest.raises(ConnectionError):
            oneshot_digest._fetch_window_emails(
                'user-a', 2, cap=10, gmail_client=_G())
    finally:
        source_capture._ACTIVE.reset(token)
    inv = build.finish('error')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'list_failed' for f in inv['failures'])


def test_partial_image_transcription_is_never_complete(store, monkeypatch):
    """(2) A picture read that came back cut off is a partial
    transcription; the build is not complete."""
    client = _client(monkeypatch, read_status='uncertain',
                     read_text='Fall carnival Sat')
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=10, gmail_client=client)
    finally:
        source_capture._ACTIVE.reset(token)
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'transcription_incomplete'
               for f in inv['failures'])


def test_same_bytes_new_reading_is_a_new_version(store, monkeypatch):
    """(3) Identical picture bytes read Friday, then read differently
    Thursday: the Thursday build points at Thursday's text, and Friday's
    text is still the one Friday's build used."""
    friday = _client(monkeypatch, read_text='Carnival Friday 5pm')
    b1 = source_capture.Build('user-a', store=store)
    friday._source_capture = b1
    friday._get_email_details('m1')
    thursday = _client(monkeypatch, read_text='Carnival Thursday 6pm')
    b2 = source_capture.Build('user-a', store=store)
    thursday._source_capture = b2
    thursday._get_email_details('m1')
    pic1 = next(p for p in b1.sources['m1']['parts'] if p['kind'] == 'image')
    pic2 = next(p for p in b2.sources['m1']['parts'] if p['kind'] == 'image')
    assert pic1['sha256'] == pic2['sha256']            # same original bytes
    assert pic1['transcript_sha256'] != pic2['transcript_sha256']
    key = pic2['part_key'] + ':text'
    assert b'Thursday' in store.get('user-a', 'm1', key,
                                    pic2['transcript_sha256'])[1]
    assert b'Friday' in store.get('user-a', 'm1', key,
                                  pic1['transcript_sha256'])[1]
    assert pic2['extractor_version']
    # The original bytes are one row, never duplicated by a new reading.
    rows = [p for p in store.list_parts('user-a', 'm1')
            if p['part_key'] == pic2['part_key']]
    assert len(rows) == 1


def test_partner_file_names_stay_with_the_partner(store, monkeypatch):
    """(4) A partner's attachment file names are not copied into the
    primary's inventory; they live (encrypted) under the partner."""
    client = _client(monkeypatch)
    build = source_capture.Build('primary', store=store)
    client._source_capture = build
    client._source_capture_owner = 'partner'
    client._get_email_details('m1')
    inv = build.finish('letter_built')
    text = repr(inv)
    for name in ('flyer.png', 'invite.ics', 'photos.zip', 'Practice moved'):
        assert name not in text
    head, _raw = store.get('partner', 'm1', next(
        p['part_key'] for p in inv['sources']['m1']['parts']
        if p['kind'] == 'image'))
    assert head['filename'] == 'flyer.png'


def test_no_key_still_leaves_a_redacted_inventory(db, store, monkeypatch):
    """(5) No encryption key: no bodies stored, but the build's inventory
    is durable, with ids and reasons and none of the family's words."""
    monkeypatch.delenv('ENCRYPTION_KEY')
    client = _client(monkeypatch)
    build = source_capture.Build('user-a', store=store)
    build.query({'query': 'from:school Maya', 'pages': [],
                 'pages_remaining': False})
    client._source_capture = build
    client._get_email_details('m1')
    inv = build.finish('letter_built')
    assert _rows(db, 'source_captures') == []
    raw = repr(_rows(db, 'source_inventories'))
    for word in ('Practice moved', 'coach@club.org', 'flyer.png', 'Maya'):
        assert word not in raw
    got = store.get_inventory('user-a', inv['build_id'])
    assert 'm1' in got['sources']
    assert got['summary']['complete'] is False


# ---------------------------------------------------------------------------
# Re-review of 88145fe (each written to fail on that commit)
# ---------------------------------------------------------------------------

def test_resumed_build_names_the_followed_link_page(store):
    """A followed link page fed the body on the first attempt. A resume that
    takes the email from its checkpoint must not read as complete."""
    first = source_capture.Build('user-a', store=store)
    body = 'See the full newsletter.'
    first.capture_message('m1', _message(), body=body, raw_html='',
                          transcripts={}, linked_pages=1,
                          writer_body=body + ' plus the page text')
    first.finish('error')
    inv = _checkpoint_build(store, body=body,
                            writer_body=body + ' plus the page text'
                            ).finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(u['path'] == 'linked_page' for u in inv['uncaptured_paths_ran'])


def test_partner_with_dead_login_leaves_the_build_incomplete(monkeypatch,
                                                             store):
    """A paired partner whose login is dead fails before any search runs;
    the household loader swallows it. The build must record that mailbox
    as unread."""
    import main

    class _Db:
        def fetch_active_users_for_household(self, hid):
            return [{'id': 'primary', 'email': 'p@x.com'},
                    {'id': 'partner', 'email': 'q@x.com'}]

    def fetch(uid, days=2, **_):
        if uid == 'partner':
            raise ValueError('Could not load OAuth credentials')
        return []

    monkeypatch.setattr(oneshot_digest, '_fetch_window_emails', fetch)
    load = main._household_oneshot_source_loader(
        _Db(), {'id': 'primary', 'household_id': 'h1'})
    build = source_capture.Build('primary', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    token = source_capture._ACTIVE.set(build)
    try:
        load('current', None)
    finally:
        source_capture._ACTIVE.reset(token)
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'mailbox_unread'
               and f['mailbox_user_id'] == 'partner'
               for f in inv['failures'])


def test_window_gather_with_no_login_records_the_mailbox(store, monkeypatch):
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', lambda uid: None)
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        with pytest.raises(ValueError):
            oneshot_digest._fetch_window_emails('user-a', 2)
    finally:
        source_capture._ACTIVE.reset(token)
    assert any(f['reason'] == 'mailbox_unread' for f in build.failures)


def test_picture_pdf_with_no_text_is_never_complete(store, monkeypatch):
    """A picture PDF whose pages gave no text: its dates were never read."""
    client = _client(monkeypatch)
    monkeypatch.setattr(client, '_extract_pdf_text_with_status',
                        lambda payload, mid: {
                            'text': '', 'parts': 1, 'errored': 0,
                            'empty': 1, 'ocred': 0, 'partial': 0,
                            'empty_filenames': ['calendar.pdf']})
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    client._get_email_details('m1')
    assert any(f['reason'] == 'transcription_incomplete'
               and f.get('kind') == 'pdf' for f in build.failures)


class _Img:
    def __init__(self, raw):
        self.data = raw


class _Page:
    def __init__(self, images=None, broken=False):
        self._images = images or []
        self._broken = broken

    @property
    def images(self):
        if self._broken:
            raise ValueError('bad page')
        return self._images


class _Reader:
    def __init__(self, pages):
        self.pages = pages


def _big_png():
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (500, 500), 'white').save(buf, format='PNG')
    return buf.getvalue()


def test_picture_pdf_read_reports_every_gap(monkeypatch):
    """Pages past the cap, a page whose pictures cannot be opened, and a
    page read that fails are all recorded; the read is partial."""
    pytest.importorskip('PIL')
    GmailClient = _real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)
    monkeypatch.setattr(GmailClient, '_pdf_picture_ocr_enabled',
                        staticmethod(lambda: True))
    calls = {'n': 0}

    def ocr(raw, ctype, **k):
        calls['n'] += 1
        if calls['n'] == 2:
            raise TimeoutError('vision timeout')
        return 'Oct 12 no school'

    monkeypatch.setattr(client, '_ocr_image_bytes', ocr, raising=False)
    png = _big_png()
    pages = ([_Page([_Img(png)]), _Page(broken=True), _Page([_Img(png)])]
             + [_Page([]) for _ in range(GmailClient._PDF_OCR_MAX_PAGES)])
    text = client._ocr_pdf_page_images(_Reader(pages), 'cal.pdf')
    assert 'Oct 12' in text
    gaps = set(client._pdf_ocr_gaps)
    assert {'pages_over_cap', 'page_images_unreadable',
            'page_read_failed'} <= gaps


def test_picture_part_that_raises_is_still_reported(store, monkeypatch):
    """An image part whose read raised must still reach the build."""
    client = _client(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError('decode crash')

    monkeypatch.setattr(client, '_image_part_outcome', boom)
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    client._extract_image_attachments(_message()['payload'], 'm1')
    assert any(f['reason'] == 'transcription_incomplete'
               and f.get('status') == 'failed' for f in build.failures)


# ---------------------------------------------------------------------------
# Review of 6a122f9 (each written to fail on that commit)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('status', [
    {'empty': 1, 'partial': 0}, {'empty': 0, 'partial': 1}])
def test_resume_keeps_the_unread_pdf(store, monkeypatch, status):
    """Attempt 1 read a picture PDF with no text (or only some) and was
    killed. Attempt 2 takes the email from its checkpoint: still not
    complete."""
    client = _client(monkeypatch)
    monkeypatch.setattr(client, '_extract_pdf_text_with_status',
                        lambda payload, mid: dict({
                            'text': '', 'parts': 1, 'errored': 0,
                            'ocred': 0, 'empty_filenames': []}, **status))
    first = source_capture.Build('user-a', store=store)
    client._source_capture = first
    details = client._get_email_details('m1')
    client._source_capture = None
    assert first.finish('error')['summary']['complete'] is False
    inv = _checkpoint_build(store, details=details).finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'transcription_incomplete'
               and f.get('kind') == 'pdf' and f.get('from_checkpoint')
               for f in inv['failures'])


def test_resume_keeps_a_failed_image_read(store, monkeypatch):
    client = _client(monkeypatch, read_status='uncertain',
                     read_text='Fall carnival Sat')
    first = source_capture.Build('user-a', store=store)
    client._source_capture = first
    details = client._get_email_details('m1')
    client._source_capture = None
    inv = _checkpoint_build(store, details=details).finish('letter_built')
    assert inv['summary']['complete'] is False


def test_typed_cover_plus_scanned_page_is_partial(monkeypatch):
    """A PDF whose cover has text and whose calendar page is a picture
    that gave no text was only partly read."""
    import sys
    import types
    GmailClient = _real_gmail_client_class()
    client = GmailClient.__new__(GmailClient)

    class _P:
        def __init__(self, text):
            self._t = text

        def extract_text(self):
            return self._t

    class _R:
        def __init__(self, _buf):
            self.pages = [_P('Cover letter text'), _P('')]

    monkeypatch.setitem(sys.modules, 'pypdf',
                        types.SimpleNamespace(PdfReader=_R))
    monkeypatch.setattr(client, '_ocr_pdf_page_images',
                        lambda reader, name: '', raising=False)
    payload = {'parts': [{'mimeType': 'application/pdf',
                          'filename': 'cal.pdf',
                          'body': {'data': b64(b'%PDF-1.4 fake')}}]}
    out = client._extract_pdf_text_with_status(payload, 'm1')
    assert 'Cover letter text' in out['text']
    assert out['partial'] == 1


# ---------------------------------------------------------------------------
# Review of 5914e53 (written to fail on that commit)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('kind,mime,name', [
    ('docx', 'application/vnd.openxmlformats-officedocument.'
             'wordprocessingml.document', 'packing.docx'),
    ('xlsx', 'application/vnd.openxmlformats-officedocument.'
             'spreadsheetml.sheet', 'roster.xlsx'),
])
def test_attachment_that_will_not_parse_is_never_complete(
        store, monkeypatch, kind, mime, name):
    """With no checkpoint, a corrupt Word or Excel file used to read as
    complete. A part we could not read is a capture failure."""
    pytest.importorskip('docx' if kind == 'docx' else 'openpyxl')
    client = _client(monkeypatch)
    message = _message()
    message['payload']['parts'].append(
        {'partId': '9', 'mimeType': mime, 'filename': name,
         'body': {'data': b64(b'not really a zip file'), 'size': 21}})
    client.service = _Service({'m1': message},
                              {'att-png': PNG, 'att-zip': b'zipzip'})
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        oneshot_digest._fetch_window_emails(
            'user-a', 2, cap=10, gmail_client=client)
    finally:
        source_capture._ACTIVE.reset(token)
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'transcription_incomplete'
               and f.get('kind') == kind for f in inv['failures'])


def test_resume_merges_gaps_from_every_earlier_part_list(store):
    import json as _json
    body = 'body'
    sha = hashlib.sha256(body.encode()).hexdigest()
    store.put('user-a', source_kind='gmail', source_id='m1',
              part_key='body', payload=body.encode())
    for gaps in ([], [{'reason': 'transcription_incomplete',
                       'kind': 'pdf', 'status': 'no_text'}]):
        store.put('user-a', source_kind='gmail', source_id='m1',
                  part_key='parts_manifest', payload=_json.dumps(
                      {'body_sha256': sha, 'writer_body_sha256': sha,
                       'parts': [], 'extraction_gaps': gaps}).encode())
    inv = _checkpoint_build(store, body=body, writer_body=body
                            ).finish('letter_built')
    # The gap must come from the part lists, not from an unverified reading.
    assert not any(f['reason'] == 'checkpoint_extraction_unverified'
                   for f in inv['failures'])
    assert inv['summary']['complete'] is False


def test_same_failure_twice_is_counted_once(store):
    build = source_capture.Build('user-a', store=store)
    build.note_extraction('m1', 'image', 'failed', 'timeout')
    build.note_extraction('m1', 'image', 'failed', 'timeout')
    assert len(build.failures) == 1


# ---------------------------------------------------------------------------
# Review of 314906f (written to fail on that commit)
# ---------------------------------------------------------------------------

def test_two_broken_files_are_two_failures(store, monkeypatch):
    pytest.importorskip('docx')
    client = _client(monkeypatch)
    message = _message()
    mime = ('application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document')
    for pid, name in (('8', 'a.docx'), ('9', 'b.docx')):
        message['payload']['parts'].append(
            {'partId': pid, 'mimeType': mime, 'filename': name,
             'body': {'data': b64(b'not a zip'), 'size': 9}})
    client.service = _Service({'m1': message},
                              {'att-png': PNG, 'att-zip': b'zipzip'})
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    client._get_email_details('m1')
    docx_failures = [f for f in build.failures
                     if f.get('kind') == 'docx']
    assert len(docx_failures) == 2
    # And no file name rides in the failure record.
    assert all('a.docx' not in repr(f) and 'b.docx' not in repr(f)
               for f in docx_failures)


def test_link_the_reader_could_not_fetch_is_never_complete(store,
                                                           monkeypatch):
    import link_fetcher
    client = _client(monkeypatch)
    monkeypatch.setattr(link_fetcher, '_camp_link_fetch_enabled',
                        lambda: True)
    monkeypatch.setattr(
        link_fetcher, 'fetch_linked_camp_content',
        lambda *a, **k: ('', [{'url': 'https://camp.example.org/guide',
                               'reason': 'fetch_error', 'chars': 0}]))
    monkeypatch.setattr(client, '_extract_raw_html',
                        lambda payload: '<a href="https://camp.example.org/'
                                        'guide">Guide</a>', raising=False)
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    client._source_capture = build
    client._get_email_details('m1')
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    gap = next(f for f in inv['failures']
               if f['reason'] == 'linked_page_unread')
    assert gap['host'] == 'camp.example.org'


def test_invite_over_the_size_cap_is_a_gap(store, monkeypatch):
    client = _client(monkeypatch)
    message = _message()
    message['payload']['parts'][1]['body']['size'] = 3 * 1024 * 1024
    client.service = _Service({'m1': message},
                              {'att-png': PNG, 'att-zip': b'zipzip'})
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    client._get_email_details('m1')
    assert any(f.get('kind') == 'calendar_invite'
               and f.get('status') == 'over_size_cap'
               for f in build.failures)


def test_missing_reader_library_is_a_gap(store, monkeypatch):
    import builtins
    client = _client(monkeypatch)
    message = _message()
    message['payload']['parts'].append(
        {'partId': '8', 'filename': 'a.docx',
         'mimeType': 'application/vnd.openxmlformats-officedocument.'
                     'wordprocessingml.document',
         'body': {'data': b64(b'x'), 'size': 1}})
    real_import = builtins.__import__

    def no_docx(name, *a, **k):
        if name == 'docx':
            raise ImportError('no python-docx')
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, '__import__', no_docx)
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    client._extract_docx_attachments(message['payload'], 'm1')
    assert any(f.get('kind') == 'docx'
               and f.get('status') == 'reader_missing'
               for f in build.failures)


# ---------------------------------------------------------------------------
# Review of d02894e (written to fail on that commit)
# ---------------------------------------------------------------------------

def test_thin_relay_page_that_gave_the_letter_nothing_is_unread(
        store, monkeypatch):
    """The reader reports chars for a thin relay page but passes nothing on
    to the letter: that link went unread."""
    import link_fetcher
    client = _client(monkeypatch)
    monkeypatch.setattr(link_fetcher, '_camp_link_fetch_enabled',
                        lambda: True)
    monkeypatch.setattr(
        link_fetcher, 'fetch_linked_camp_content',
        lambda *a, **k: ('', [{'url': 'https://camp.example.org/news',
                               'reason': 'relay_page_thin', 'chars': 120}]))
    monkeypatch.setattr(client, '_extract_raw_html',
                        lambda payload: '<a href="x">x</a>', raising=False)
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    client._source_capture = build
    client._get_email_details('m1')
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'linked_page_unread' for f in inv['failures'])


def test_link_gap_has_the_same_stage_on_resume(store, monkeypatch):
    import link_fetcher
    client = _client(monkeypatch)
    monkeypatch.setattr(link_fetcher, '_camp_link_fetch_enabled',
                        lambda: True)
    monkeypatch.setattr(
        link_fetcher, 'fetch_linked_camp_content',
        lambda *a, **k: ('', [{'url': 'https://camp.example.org/guide',
                               'reason': 'fetch_error', 'chars': 0}]))
    monkeypatch.setattr(client, '_extract_raw_html',
                        lambda payload: '<a href="x">x</a>', raising=False)
    first = source_capture.Build('user-a', store=store)
    client._source_capture = first
    details = client._get_email_details('m1')
    client._source_capture = None
    fresh = next(f for f in first.failures
                 if f['reason'] == 'linked_page_unread')
    inv = _checkpoint_build(store, details=details).finish('letter_built')
    resumed = next(f for f in inv['failures']
                   if f['reason'] == 'linked_page_unread')
    assert resumed['stage'] == fresh['stage'] == 'link'


# --- Astra, 1:35am review: a restart records the version its writer saw,
# and a saved forward the date check reads is captured. -----------------

def _read_with(store, monkeypatch, text, builds=None):
    client = _client(monkeypatch, read_text=text)
    build = source_capture.Build('user-a', store=store)
    client._source_capture = build
    details = client._get_email_details('m1')
    client._source_capture = None
    if builds is not None:
        builds.append(build)
    return details


def _transcript_shas(inv):
    return {p.get('transcript_sha256')
            for p in inv['sources']['m1']['parts'] if p.get('transcript_sha256')}


def test_restart_binds_to_the_transcription_its_writer_saw(store, monkeypatch):
    """Thursday's attempt read the flyer one way, Friday's another. A
    restart whose writer used Thursday's text records Thursday's
    transcription, and one that used Friday's records Friday's."""
    reads = []
    thursday = _read_with(store, monkeypatch, 'Picnic is Thursday', reads)
    friday = _read_with(store, monkeypatch, 'Picnic is Friday', reads)
    want = [{p.get('transcript_sha256') for p in b.sources['m1']['parts']
             if p.get('transcript_sha256')} for b in reads]
    assert want[0] and want[1] and want[0] != want[1]
    assert thursday['_source_archive_body'] == friday['_source_archive_body']
    assert thursday['body'] != friday['body']
    seen = {}
    for name, details in (('thu', thursday), ('fri', friday)):
        inv = _checkpoint_build(store, details=details).finish('letter_built')
        assert inv['summary']['complete'] is True, inv['failures']
        seen[name] = _transcript_shas(inv)
    assert seen['thu'] == want[0]
    assert seen['fri'] == want[1]


def test_restart_with_an_unproven_transcription_is_not_complete(
        store, monkeypatch):
    """The writer's text matches no stored attempt: which transcription it
    used cannot be proved, so the part is unverified, never complete."""
    details = _read_with(store, monkeypatch, 'Picnic is Thursday')
    inv = _checkpoint_build(store, body=details['_source_archive_body'],
                            writer_body='body plus a reading nobody stored'
                            ).finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'checkpoint_extraction_unverified'
               for f in inv['failures'])


def test_restart_that_cannot_say_what_its_writer_saw_is_not_complete(
        store, monkeypatch):
    details = _read_with(store, monkeypatch, 'Picnic is Thursday')
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    build.mark('m1', 'from_checkpoint', mailbox_user_id='user-a',
               body_sha256=_sha(details['_source_archive_body']))
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f['reason'] == 'checkpoint_extraction_unverified'
               for f in inv['failures'])


def test_real_gather_marks_the_writer_text_on_a_resume():
    """The gather's checkpoint mark carries the text the writer is handed."""
    import inspect
    src = inspect.getsource(oneshot_digest._fetch_window_emails)
    assert 'writer_body_sha256' in src


class _ForwardDb:
    def __init__(self, source):
        self.source = source
        self.asked = []

    def get_submitted_source(self, user_id, source_id):
        self.asked.append((user_id, source_id))
        if isinstance(self.source, Exception):
            raise self.source
        return self.source


def _date_check_on_forward(store, db):
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    parsed = {'events': [{'title': 'Field trip', 'date': '2026-10-28',
                          'gmail_id': 'fwd-1'}], 'action_items': []}
    token = source_capture._ACTIVE.set(build)
    try:
        oneshot_digest._prove_one_brain_dates(db, 'user-a', parsed, [], False)
    finally:
        source_capture._ACTIVE.reset(token)
    return build


def test_saved_forward_read_by_the_date_check_is_captured(store):
    forward = {'user_id': 'user-a', 'source_id': 'fwd-1',
               'source_kind': 'forwarded_email', 'subject': 'Trip',
               'body': 'The field trip is October 30.'}
    db = _ForwardDb(forward)
    build = _date_check_on_forward(store, db)
    assert db.asked == [('user-a', 'fwd-1')]
    entry = build.sources.get('fwd-1')
    assert entry and entry['status'] == 'read', build.sources
    assert entry['body_stored'] is True
    stored = {(p['part_key']) for p in store.list_parts('user-a', 'fwd-1')}
    assert stored, 'the forward the date check read is not in the store'
    inv = build.finish('letter_built')
    assert 'subject' not in str(inv['sources']['fwd-1']).lower() or \
        'Trip' not in str(inv['sources']['fwd-1'])


def test_saved_forward_that_cannot_be_read_is_named(store):
    build = _date_check_on_forward(store, _ForwardDb(RuntimeError('db down')))
    inv = build.finish('letter_built')
    assert inv['summary']['complete'] is False
    assert any(f.get('source_id') == 'fwd-1' for f in inv['failures'])
    gone = _date_check_on_forward(store, _ForwardDb(None))
    assert any(c.get('source_id') == 'fwd-1' for c in gone.cuts)


# --- Review of 1375b14: a partner's forward stays the partner's; the reads
# capture does not store yet are named. --------------------------------------

def test_partner_forward_is_stored_under_the_partner(store):
    forward = {'user_id': 'user-a', 'source_id': 'fwd-1',
               'submitting_user_id': 'partner',
               'source_kind': 'forwarded_email',
               'body': 'The field trip is October 30.'}
    build = _date_check_on_forward(store, _ForwardDb(forward))
    assert store.list_parts('user-a', 'fwd-1') == []
    assert store.list_parts('partner', 'fwd-1') != []
    assert build.sources['fwd-1']['mailbox_user_id'] == 'partner'
    # The partner leaving (account deleted) takes the copy with them.
    store.delete_user('partner')
    assert store.list_parts('partner', 'fwd-1') == []
    assert store.list_parts('user-a', 'fwd-1') == []


def test_own_forward_is_stored_under_the_family(store):
    forward = {'user_id': 'user-a', 'source_id': 'fwd-1',
               'submitting_user_id': 'user-a', 'body': 'Trip Oct 30.'}
    _date_check_on_forward(store, _ForwardDb(forward))
    assert store.list_parts('user-a', 'fwd-1') != []


def test_partner_forward_is_unreadable_under_the_primary_key(store, monkeypatch):
    """Per-account keys: the primary's key cannot open the partner's copy."""
    forward = {'user_id': 'user-a', 'source_id': 'fwd-1',
               'submitting_user_id': 'partner', 'body': 'Trip Oct 30.'}
    _date_check_on_forward(store, _ForwardDb(forward))
    (key, digest), = [(p['part_key'], p['content_sha256'])
                      for p in store.list_parts('partner', 'fwd-1')]
    assert store.get('user-a', 'fwd-1', key, digest) is None
    assert store.get('partner', 'fwd-1', key, digest) is not None


def test_reminder_memory_gmail_reads_are_named(store, monkeypatch):
    import sys
    import types
    import reminder_memory

    class _Resp:
        status_code = 200

        def json(self):
            return {'messages': [{'id': 'm9'}]}

    monkeypatch.setitem(sys.modules, 'requests', types.SimpleNamespace(
        get=lambda *a, **k: _Resp()))
    gmail = reminder_memory._Gmail('user-a')
    gmail._token = 'tok'
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        gmail.search('in:sent RSVP', 5)
        gmail.full('m9')
    finally:
        source_capture._ACTIVE.reset(token)
    paths = [u['path'] for u in build.uncaptured_ran]
    assert paths and set(paths) == {'reminder_memory_gmail'}
    assert any(u.get('source_id') == 'm9' for u in build.uncaptured_ran)
    # The search words are hers; they never reach the inventory.
    assert 'RSVP' not in str(build.uncaptured_ran)
    assert build.finish('letter_built')['summary']['complete'] is False


def test_memory_highlight_refetch_is_named(store, monkeypatch):
    import auth
    monkeypatch.setattr(auth, 'get_user_credentials', lambda *a, **k: None)
    build = source_capture.Build('user-a', store=store)
    token = source_capture._ACTIVE.set(build)
    try:
        with pytest.raises(Exception):
            oneshot_digest._refetch_native_source_snapshot('user-a', 'g7')
    finally:
        source_capture._ACTIVE.reset(token)
    assert any(u['path'] == 'original_by_id' and u['source_id'] == 'g7'
               for u in build.uncaptured_ran)


# --- Astra, 2:39am review of c3d5c44: an empty or shortened saved forward
# never leaves the build complete, with the recorder on or off. ----------------

def _forward_inventory(store, source, key_on):
    build = source_capture.Build('user-a', store=store)
    build.queries.append({'pages': [], 'pages_remaining': False})
    if not key_on:
        build.key_ok = False
    parsed = {'events': [{'title': 'Field trip', 'date': '2026-10-28',
                          'gmail_id': 'fwd-1'}], 'action_items': []}
    token = source_capture._ACTIVE.set(build)
    try:
        oneshot_digest._prove_one_brain_dates(
            _ForwardDb(source), 'user-a', parsed, [], False)
    finally:
        source_capture._ACTIVE.reset(token)
    return build.finish('letter_built')


def _reasons(inv):
    return {f['reason'] for f in inv['failures']
            if f.get('source_id') == 'fwd-1'}


def test_whole_forward_is_complete(store):
    inv = _forward_inventory(store, {'user_id': 'user-a', 'source_id': 'fwd-1',
                                     'submitting_user_id': 'user-a',
                                     'body': 'The field trip is October 30.'},
                             key_on=True)
    assert inv['summary']['complete'] is True, inv['failures']


@pytest.mark.parametrize('key_on', [True, False])
@pytest.mark.parametrize('source', [
    None,
    {'user_id': 'user-a', 'source_id': 'fwd-1', 'submitting_user_id': 'user-a',
     'body': ''},
    {'user_id': 'user-a', 'source_id': 'fwd-1', 'submitting_user_id': 'user-a',
     'body': '   \n'},
])
def test_empty_forward_read_leaves_the_build_incomplete(store, source, key_on):
    inv = _forward_inventory(store, source, key_on)
    assert inv['summary']['complete'] is False
    assert 'empty_read' in _reasons(inv)
    assert any(c.get('source_id') == 'fwd-1' for c in inv['cuts'])


@pytest.mark.parametrize('key_on', [True, False])
def test_shortened_forward_leaves_the_build_incomplete(store, key_on):
    inv = _forward_inventory(store, {'user_id': 'user-a', 'source_id': 'fwd-1',
                                     'submitting_user_id': 'user-a',
                                     'body': 'The field trip is Oct',
                                     'truncated': True}, key_on)
    assert inv['summary']['complete'] is False
    assert 'shortened' in _reasons(inv)
