"""FORWARD-IN — customer forwards an email to save@dailynest.io.

Covers the two seams:
  1. forward_in.verify_svix_signature  — auth (valid / invalid / stale-timestamp)
  2. forward_in.process_inbound_payload — sender match (fail-closed/silent),
     the pipeline (mocked parser), confirmation reply, rate limit, oversized body,
     and dedup of a later Gmail twin.

Plus the route-level dark-mode behavior on POST /email/inbound (verified but
disabled -> 200, no processing).

All network is mocked: no real Resend, no real Anthropic. The parser is injected
via parser_factory; the confirmation sender is injected via send_confirmation.
"""

import os
import sys
import json
import time
import base64
import hmac
import hashlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import forward_in

import pytest


@pytest.fixture(autouse=True)
def _forward_source_encryption(monkeypatch):
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

WHSEC = 'whsec_' + base64.b64encode(b'super-secret-key-for-tests').decode()


def _sign(secret, svix_id, svix_ts, raw_body):
    key = secret[len('whsec_'):]
    key_bytes = base64.b64decode(key)
    if isinstance(raw_body, str):
        raw_body = raw_body.encode('utf-8')
    signed = (svix_id.encode() + b'.' + str(svix_ts).encode() + b'.' + raw_body)
    return 'v1,' + base64.b64encode(
        hmac.new(key_bytes, signed, hashlib.sha256).digest()).decode()


class _FakeParser:
    """Injectable parser: returns a fixed parse result, records the email it saw."""
    def __init__(self, result):
        self._result = result
        self.seen = []

    def parse_emails(self, emails):
        self.seen.extend(emails)
        return self._result


def _make_user(db, email='parent@example.com', active=True):
    uid = db.create_user(email=email, google_id='g-' + email, display_name='Test Parent')
    if not active:
        db.update_user(uid, is_active=0)
    return uid


def _payload(from_email='parent@example.com', subject='Fwd: Field Trip',
             text='The field trip is Friday July 24.'):
    return {'data': {'from': f'Test Parent <{from_email}>',
                     'subject': subject, 'text': text, 'html': ''}}


class _Sink:
    """Captures confirmation sends."""
    def __init__(self):
        self.calls = []

    def __call__(self, to, kind, detail):
        self.calls.append((to, kind, detail))


# ---------------------------------------------------------------------------
# 1. signature verification
# ---------------------------------------------------------------------------

def test_signature_valid():
    body = b'{"hello":"world"}'
    ts = int(time.time())
    sig = _sign(WHSEC, 'msg_1', ts, body)
    assert forward_in.verify_svix_signature(WHSEC, 'msg_1', str(ts), sig, body) is True


def test_signature_invalid_body_tamper():
    body = b'{"hello":"world"}'
    ts = int(time.time())
    sig = _sign(WHSEC, 'msg_1', ts, body)
    tampered = b'{"hello":"evil"}'
    assert forward_in.verify_svix_signature(WHSEC, 'msg_1', str(ts), sig, tampered) is False


def test_signature_invalid_wrong_secret():
    body = b'{"a":1}'
    ts = int(time.time())
    sig = _sign(WHSEC, 'msg_1', ts, body)
    other = 'whsec_' + base64.b64encode(b'a-different-secret').decode()
    assert forward_in.verify_svix_signature(other, 'msg_1', str(ts), sig, body) is False


def test_signature_stale_timestamp_rejected():
    body = b'{"a":1}'
    ts = int(time.time()) - (10 * 60)  # 10 minutes old, tolerance is 5
    sig = _sign(WHSEC, 'msg_1', ts, body)
    assert forward_in.verify_svix_signature(WHSEC, 'msg_1', str(ts), sig, body) is False


def test_signature_future_timestamp_rejected():
    body = b'{"a":1}'
    ts = int(time.time()) + (10 * 60)
    sig = _sign(WHSEC, 'msg_1', ts, body)
    assert forward_in.verify_svix_signature(WHSEC, 'msg_1', str(ts), sig, body) is False


def test_signature_within_tolerance_ok():
    body = b'{"a":1}'
    ts = int(time.time()) - (4 * 60)  # 4 minutes old, within 5
    sig = _sign(WHSEC, 'msg_1', ts, body)
    assert forward_in.verify_svix_signature(WHSEC, 'msg_1', str(ts), sig, body) is True


def test_signature_missing_headers():
    assert forward_in.verify_svix_signature(WHSEC, '', '', '', b'x') is False


def test_signature_non_numeric_timestamp():
    body = b'{"a":1}'
    sig = _sign(WHSEC, 'msg_1', 'not-a-number', body)
    assert forward_in.verify_svix_signature(WHSEC, 'msg_1', 'not-a-number', sig, body) is False


# ---------------------------------------------------------------------------
# 2. flag helper
# ---------------------------------------------------------------------------

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('FORWARD_IN_ENABLED', raising=False)
    assert forward_in.forward_in_enabled() is False


def test_flag_on(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'TRUE'):
        monkeypatch.setenv('FORWARD_IN_ENABLED', v)
        assert forward_in.forward_in_enabled() is True
    monkeypatch.setenv('FORWARD_IN_ENABLED', 'nope')
    assert forward_in.forward_in_enabled() is False


# ---------------------------------------------------------------------------
# 3. payload normalization
# ---------------------------------------------------------------------------

def test_strip_fwd_prefix():
    assert forward_in.strip_fwd_prefix('Fwd: Field Trip') == 'Field Trip'
    assert forward_in.strip_fwd_prefix('FW: Fwd: Party') == 'Party'
    assert forward_in.strip_fwd_prefix('No prefix') == 'No prefix'


def test_detect_inner_from():
    body = ('---------- Forwarded message ----------\n'
            'From: Riverside School <office@riverside.edu>\n'
            'Date: Mon, Jul 21\nSubject: Field trip\n\nDetails...')
    assert forward_in.detect_inner_from(body) == 'Riverside School <office@riverside.edu>'


def test_normalize_uses_inner_from_as_source_sender():
    body = 'From: Riverside School <office@riverside.edu>\n\nField trip Friday.'
    norm = forward_in.normalize_payload(_payload(text=body))
    assert 'riverside.edu' in norm['source_sender']
    assert norm['from_email'] == 'parent@example.com'


def test_oversized_body_truncated():
    big = 'x' * (forward_in.MAX_BODY_BYTES + 5000)
    norm = forward_in.normalize_payload(_payload(text=big))
    assert norm['truncated'] is True
    assert len(norm['body'].encode('utf-8')) <= forward_in.MAX_BODY_BYTES


def test_html_fallback_when_no_text():
    p = {'data': {'from': 'a@b.com', 'subject': 'Fwd: X',
                  'text': '', 'html': '<p>Party on <b>Friday</b></p>'}}
    norm = forward_in.normalize_payload(p)
    assert 'Party on' in norm['body']
    assert '<p>' not in norm['body']


# ---------------------------------------------------------------------------
# 4. process_inbound_payload — sender matching
# ---------------------------------------------------------------------------

def test_unmatched_sender_no_processing_no_reply(temp_db):
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='stranger@nowhere.com'), temp_db,
        parser_factory=lambda u, d: parser,
        send_confirmation=sink)
    assert result['status'] == 'no_match'
    assert parser.seen == []          # pipeline never ran
    assert sink.calls == []           # never replied to an unmatched forwarder


def test_inactive_user_treated_as_unmatched(temp_db):
    _make_user(temp_db, email='gone@example.com', active=False)
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='gone@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)
    assert result['status'] == 'no_match'
    assert parser.seen == []
    assert sink.calls == []


def test_case_insensitive_match(temp_db):
    _make_user(temp_db, email='parent@example.com')
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='PARENT@EXAMPLE.COM'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)
    assert result['status'] == 'processed_no_items'
    assert len(parser.seen) == 1


# ---------------------------------------------------------------------------
# 5. process_inbound_payload — pipeline + confirmation
# ---------------------------------------------------------------------------

_FUTURE = '2099-07-24'


def test_matched_sender_pipeline_and_confirmation(temp_db):
    uid = _make_user(temp_db, email='parent@example.com')
    parser = _FakeParser({
        'events': [{'title': "Jack's field trip", 'date': _FUTURE,
                    'child': 'Jack', 'source_sender': 'office@riverside.edu'}],
        'action_items': [{'task': 'Sign the slip', 'deadline': _FUTURE,
                          'child': 'Jack', 'urgency': 'high'}],
    })
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)

    assert result['status'] == 'processed'
    assert result['events'] == 1
    assert result['actions'] == 1
    assert len(parser.seen) == 1
    # The parser saw a fwd-prefixed id and the Fwd-stripped subject.
    assert parser.seen[0]['id'].startswith('fwd-')
    assert parser.seen[0]['subject'] == 'Field Trip'
    # Confirmation was sent, kind 'added'.
    assert len(sink.calls) == 1
    to, kind, detail = sink.calls[0]
    assert to == 'parent@example.com'
    assert kind == 'added'
    # Items landed under the household state owner (== the user for a solo hh),
    # and the persisted rows carry the fwd- source id.
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT source_email_id FROM pending_events WHERE user_id = ?", (uid,))
        rows = [r[0] for r in cur.fetchall()]
    assert any((r or '').startswith('fwd-') for r in rows)


def test_honest_miss_when_nothing_extracted(temp_db):
    _make_user(temp_db, email='parent@example.com')
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)
    assert result['status'] == 'processed_no_items'
    assert sink.calls[0][1] == 'miss'


def test_past_dated_event_skipped(temp_db):
    _make_user(temp_db, email='parent@example.com')
    parser = _FakeParser({
        'events': [{'title': 'Old thing', 'date': '2000-01-01', 'child': 'Jack'}],
        'action_items': [],
    })
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)
    assert result['events'] == 0
    assert result['status'] == 'processed_no_items'


def test_pipeline_error_fails_open_with_miss_reply(temp_db):
    _make_user(temp_db, email='parent@example.com')

    class _BoomParser:
        def parse_emails(self, emails):
            raise RuntimeError('anthropic down')

    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: _BoomParser(), send_confirmation=sink)
    assert result['status'] == 'error'
    # Fail-open: still replied honestly, never raised.
    assert sink.calls and sink.calls[0][1] == 'miss'


# ---------------------------------------------------------------------------
# 6. rate limit
# ---------------------------------------------------------------------------

def test_rate_limit_blocks_after_cap(temp_db):
    uid = _make_user(temp_db, email='parent@example.com')
    # Pre-seed the cap's worth of forwards as processed rows.
    for i in range(forward_in.MAX_FORWARDS_PER_DAY):
        temp_db.mark_email_processed(f'fwd-seed{i}', 'x', 'y', uid)

    parser = _FakeParser({'events': [{'title': 'X', 'date': _FUTURE}], 'action_items': []})
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)

    assert result['status'] == 'rate_limited'
    assert parser.seen == []                      # processed nothing
    assert sink.calls and sink.calls[0][1] == 'rate_limited'


def test_under_cap_processes(temp_db):
    uid = _make_user(temp_db, email='parent@example.com')
    for i in range(forward_in.MAX_FORWARDS_PER_DAY - 1):
        temp_db.mark_email_processed(f'fwd-seed{i}', 'x', 'y', uid)
    parser = _FakeParser({'events': [{'title': 'X', 'date': _FUTURE}], 'action_items': []})
    sink = _Sink()
    result = forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=sink)
    assert result['status'] == 'processed'


# ---------------------------------------------------------------------------
# 7. dedup — a later Gmail twin doesn't double-add
# ---------------------------------------------------------------------------

def test_gmail_twin_dedups_against_forward(temp_db):
    """A forwarded email creates an action; when the same email later arrives via
    Gmail scan (same task/deadline/child), the add_action_item fuzzy dedup keeps
    it single. We simulate the Gmail arrival by calling add_action_item directly
    with a different source id."""
    uid = _make_user(temp_db, email='parent@example.com')
    parser = _FakeParser({
        'events': [],
        'action_items': [{'task': 'Sign the permission slip', 'deadline': _FUTURE,
                          'child': 'Jack', 'urgency': 'high'}],
    })
    forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    with temp_db._connection() as conn:
        n_before = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?", (uid,)).fetchone()[0]
    assert n_before == 1

    # Same task arrives later via a normal Gmail scan (different source id).
    import uuid as _uuid
    temp_db.add_action_item(
        item_id=_uuid.uuid4().hex, task='Sign the permission slip',
        user_id=uid, deadline=_FUTURE, urgency='high', child_name='Jack',
        source_email_id='gmail-abc123', item_type='action')

    with temp_db._connection() as conn:
        n_after = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?", (uid,)).fetchone()[0]
    assert n_after == 1, 'Gmail twin should dedup against the forwarded item'


# ---------------------------------------------------------------------------
# 8. quality logging
# ---------------------------------------------------------------------------

def test_quality_event_logged_on_accept(temp_db):
    _make_user(temp_db, email='parent@example.com')
    parser = _FakeParser({'events': [{'title': 'X', 'date': _FUTURE}], 'action_items': []})
    forward_in.process_inbound_payload(
        _payload(from_email='parent@example.com'), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())
    with temp_db._connection() as conn:
        rows = conn.execute(
            "SELECT detail FROM digest_quality_events WHERE kind = 'forward_in'"
        ).fetchall()
    assert rows
    payload = json.loads(rows[0][0])
    assert payload['action'] == 'accept'


def test_quality_event_logged_on_no_match(temp_db):
    forward_in.process_inbound_payload(
        _payload(from_email='stranger@nowhere.com'), temp_db,
        parser_factory=lambda u, d: _FakeParser({'events': [], 'action_items': []}),
        send_confirmation=_Sink())
    with temp_db._connection() as conn:
        rows = conn.execute(
            "SELECT detail FROM digest_quality_events WHERE kind = 'forward_in'"
        ).fetchall()
    assert rows
    assert json.loads(rows[0][0])['action'] == 'drop_no_match'


# ---------------------------------------------------------------------------
# 9. route-level dark mode + auth (POST /email/inbound)
# ---------------------------------------------------------------------------

def test_route_disabled_returns_200_no_processing(client, monkeypatch):
    monkeypatch.setenv('RESEND_INBOUND_WEBHOOK_SECRET', WHSEC)
    monkeypatch.delenv('FORWARD_IN_ENABLED', raising=False)  # dark

    called = {'n': 0}
    monkeypatch.setattr(forward_in, 'process_inbound_payload',
                        lambda *a, **k: called.__setitem__('n', called['n'] + 1))

    body = json.dumps(_payload()).encode()
    ts = int(time.time())
    sig = _sign(WHSEC, 'msg_1', ts, body)
    resp = client.post('/email/inbound', data=body,
                       headers={'svix-id': 'msg_1', 'svix-timestamp': str(ts),
                                'svix-signature': sig,
                                'Content-Type': 'application/json'})
    assert resp.status_code == 200
    assert resp.get_json().get('disabled') is True
    assert called['n'] == 0


def test_route_bad_signature_returns_401(client, monkeypatch):
    monkeypatch.setenv('RESEND_INBOUND_WEBHOOK_SECRET', WHSEC)
    monkeypatch.setenv('FORWARD_IN_ENABLED', '1')
    body = json.dumps(_payload()).encode()
    ts = int(time.time())
    resp = client.post('/email/inbound', data=body,
                       headers={'svix-id': 'msg_1', 'svix-timestamp': str(ts),
                                'svix-signature': 'v1,deadbeef',
                                'Content-Type': 'application/json'})
    assert resp.status_code == 401


def test_route_no_secret_returns_401(client, monkeypatch):
    monkeypatch.delenv('RESEND_INBOUND_WEBHOOK_SECRET', raising=False)
    monkeypatch.setenv('FORWARD_IN_ENABLED', '1')
    body = json.dumps(_payload()).encode()
    ts = int(time.time())
    sig = _sign(WHSEC, 'msg_1', ts, body)
    resp = client.post('/email/inbound', data=body,
                       headers={'svix-id': 'msg_1', 'svix-timestamp': str(ts),
                                'svix-signature': sig,
                                'Content-Type': 'application/json'})
    assert resp.status_code == 401


def test_route_enabled_valid_sig_invokes_processing(client, monkeypatch):
    monkeypatch.setenv('RESEND_INBOUND_WEBHOOK_SECRET', WHSEC)
    monkeypatch.setenv('FORWARD_IN_ENABLED', '1')

    seen = {'payload': None}
    def _fake_process(payload, db, **kwargs):
        seen['payload'] = payload
        return {'status': 'processed'}
    monkeypatch.setattr(forward_in, 'process_inbound_payload', _fake_process)

    body = json.dumps(_payload()).encode()
    ts = int(time.time())
    sig = _sign(WHSEC, 'msg_1', ts, body)
    resp = client.post('/email/inbound', data=body,
                       headers={'svix-id': 'msg_1', 'svix-timestamp': str(ts),
                                'svix-signature': sig,
                                'Content-Type': 'application/json'})
    assert resp.status_code == 200
    assert seen['payload'] is not None
