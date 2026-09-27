"""FORWARD-IN date-grounding gate (Amendment C3, FORWARD_IN_GROUNDING_ENABLED).

Forwarded emails get the same per-item date-grounding contract the SMS gate and
the digest-path provenance strip already enforce: a dated event / schedule_change
whose date isn't grounded in the forwarded text (date_provenance.date_in_source)
persists UNDATED rather than as a fabricated dated row. The item SURVIVES — only
the unverified date is stripped — never silently dropped. actions / items_to_bring
are untouched.

Ships DARK behind FORWARD_IN_GROUNDING_ENABLED (default OFF). OFF = byte-identical
current behavior.

All network is mocked: the parser is injected via parser_factory, the confirmation
sender via send_confirmation. Uses the real temp_db so persistence exercises real
SQL (dated vs. undated pending_events rows).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import forward_in

import pytest


@pytest.fixture(autouse=True)
def _forward_source_encryption(monkeypatch):
    monkeypatch.setenv('ENCRYPTION_KEY', 'MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=')


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

# Far-future so the past-date skip never fires. The date must be EXPLICITLY
# present in the forwarded text to ground; an absent date must strip.
_GROUNDED_DATE = '2099-07-24'
_UNGROUNDED_DATE = '2099-11-15'   # never appears in the body -> not grounded


class _FakeParser:
    """Injectable parser: returns a fixed parse result, records the email seen."""
    def __init__(self, result):
        self._result = result
        self.seen = []

    def parse_emails(self, emails):
        self.seen.extend(emails)
        return self._result


class _Sink:
    def __init__(self):
        self.calls = []

    def __call__(self, to, kind, detail):
        self.calls.append((to, kind, detail))


def _make_user(db, email='parent@example.com'):
    return db.create_user(email=email, google_id='g-' + email,
                          display_name='Test Parent')


def _payload(from_email='parent@example.com', subject='Fwd: Field Trip',
             text='The field trip is on July 24, 2099. Please sign the slip.'):
    return {'data': {'from': f'Test Parent <{from_email}>',
                     'subject': subject, 'text': text, 'html': ''}}


def _events_for(db, uid):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT title, start_time FROM pending_events WHERE user_id = ?",
            (uid,))
        return cur.fetchall()


def _actions_for(db, uid):
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT task, deadline FROM action_items WHERE user_id = ?", (uid,))
        return cur.fetchall()


# ---------------------------------------------------------------------------
# 1. flag helper
# ---------------------------------------------------------------------------

def test_grounding_flag_default_off(monkeypatch):
    monkeypatch.delenv('FORWARD_IN_GROUNDING_ENABLED', raising=False)
    assert forward_in.forward_in_grounding_enabled() is False


def test_grounding_flag_on(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'TRUE'):
        monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', v)
        assert forward_in.forward_in_grounding_enabled() is True
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', 'nope')
    assert forward_in.forward_in_grounding_enabled() is False


# ---------------------------------------------------------------------------
# 2. flag OFF -> unchanged (an ungrounded date persists AS DATED, byte-identical)
# ---------------------------------------------------------------------------

def test_flag_off_ungrounded_date_persists_dated(temp_db, monkeypatch):
    monkeypatch.delenv('FORWARD_IN_GROUNDING_ENABLED', raising=False)
    uid = _make_user(temp_db)
    # The date never appears in the forwarded body -> it WOULD be stripped if the
    # gate were on. With the gate off it must land dated, exactly as before.
    parser = _FakeParser({
        'events': [{'title': 'Mystery event', 'date': _UNGROUNDED_DATE,
                    'child': 'Jack'}],
        'action_items': [],
    })
    result = forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    assert result['status'] == 'processed'
    assert result['events'] == 1
    rows = _events_for(temp_db, uid)
    assert len(rows) == 1
    # Persisted DATED (start_time carries the ungrounded date), unchanged behavior.
    assert (rows[0][1] or '').startswith(_UNGROUNDED_DATE)


# ---------------------------------------------------------------------------
# 3. flag ON + grounded date -> persists DATED
# ---------------------------------------------------------------------------

def test_flag_on_grounded_date_persists_dated(temp_db, monkeypatch):
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    # The date IS explicitly in the body ("July 24, 2099") -> grounded -> kept.
    parser = _FakeParser({
        'events': [{'title': 'Field trip', 'date': _GROUNDED_DATE,
                    'child': 'Jack'}],
        'action_items': [],
    })
    result = forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    assert result['status'] == 'processed'
    assert result['events'] == 1
    rows = _events_for(temp_db, uid)
    assert len(rows) == 1
    assert (rows[0][1] or '').startswith(_GROUNDED_DATE)


# ---------------------------------------------------------------------------
# 4. flag ON + ungrounded date -> persists UNDATED (survives, not dropped)
# ---------------------------------------------------------------------------

def test_flag_on_ungrounded_date_persists_undated(temp_db, monkeypatch):
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    # The date (_UNGROUNDED_DATE) never appears in the body -> strip to undated.
    parser = _FakeParser({
        'events': [{'title': 'Mystery event', 'date': _UNGROUNDED_DATE,
                    'child': 'Jack'}],
        'action_items': [],
    })
    result = forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    # The item SURVIVES (counted, persisted), just undated.
    assert result['events'] == 1
    assert result['status'] == 'processed'
    rows = _events_for(temp_db, uid)
    assert len(rows) == 1, 'ungrounded item must survive, never silently dropped'
    assert rows[0][0] == 'Mystery event'
    # start_time is empty -> undated "Date to confirm" surface, not a guessed day.
    assert (rows[0][1] or '') == ''


def test_flag_on_grounded_and_ungrounded_split(temp_db, monkeypatch):
    """A single grounded sibling must NOT sweep an ungrounded one into a dated
    row (per-item, mirroring the SMS gate). One dated, one undated — both survive."""
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    parser = _FakeParser({
        'events': [
            {'title': 'Field trip', 'date': _GROUNDED_DATE, 'child': 'Jack'},
            {'title': 'Mystery event', 'date': _UNGROUNDED_DATE, 'child': 'Jack'},
        ],
        'action_items': [],
    })
    forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    rows = dict(_events_for(temp_db, uid))
    assert len(rows) == 2
    assert (rows['Field trip'] or '').startswith(_GROUNDED_DATE)
    assert (rows['Mystery event'] or '') == ''


# ---------------------------------------------------------------------------
# 5. actions + items_to_bring unaffected by the gate
# ---------------------------------------------------------------------------

def test_flag_on_actions_unaffected(temp_db, monkeypatch):
    """The gate strips only event/schedule_change dates. An action keeps its
    deadline even when that deadline isn't grounded in the text (a deadline is
    never rendered as a fabricated calendar day)."""
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [{'task': 'Sign the slip', 'deadline': _UNGROUNDED_DATE,
                          'child': 'Jack', 'urgency': 'high'}],
    })
    result = forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    assert result['actions'] == 1
    rows = _actions_for(temp_db, uid)
    assert len(rows) == 1
    assert rows[0][0] == 'Sign the slip'
    # Deadline preserved verbatim, gate did not touch it.
    assert (rows[0][1] or '').startswith(_UNGROUNDED_DATE)


def test_flag_on_items_to_bring_unaffected(temp_db, monkeypatch):
    """items_to_bring persist as bring-type actions and are untouched by the gate."""
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [],
        'items_to_bring': [{'item': 'water bottle', 'child': 'Jack'}],
    })
    result = forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    assert result['actions'] == 1
    rows = _actions_for(temp_db, uid)
    assert len(rows) == 1
    assert 'water bottle' in rows[0][0].lower()


# ---------------------------------------------------------------------------
# 6. schedule_change grounding — stripped one survives undated
# ---------------------------------------------------------------------------

def test_flag_on_ungrounded_schedule_change_persists_undated(temp_db, monkeypatch):
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [],
        'schedule_changes': [{'change': 'Early dismissal',
                              'date': _UNGROUNDED_DATE, 'child': 'Jack'}],
    })
    result = forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    assert result['events'] == 1     # schedule_changes count as events_persisted
    rows = _events_for(temp_db, uid)
    assert len(rows) == 1
    assert rows[0][0] == 'Early dismissal'
    assert (rows[0][1] or '') == ''  # stripped to undated, survived


def test_flag_on_grounded_schedule_change_persists_dated(temp_db, monkeypatch):
    monkeypatch.setenv('FORWARD_IN_GROUNDING_ENABLED', '1')
    uid = _make_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [],
        'schedule_changes': [{'change': 'Early dismissal',
                              'date': _GROUNDED_DATE, 'child': 'Jack'}],
    })
    forward_in.process_inbound_payload(
        _payload(), temp_db,
        parser_factory=lambda u, d: parser, send_confirmation=_Sink())

    rows = _events_for(temp_db, uid)
    assert len(rows) == 1
    assert (rows[0][1] or '').startswith(_GROUNDED_DATE)


# ---------------------------------------------------------------------------
# 7. the grounding helper itself, in isolation
# ---------------------------------------------------------------------------

def test_ground_forwarded_dates_helper():
    email = {'subject': 'Field Trip', 'body': 'The trip is on July 24, 2099.'}
    parsed = {
        'events': [
            {'title': 'grounded', 'date': _GROUNDED_DATE},
            {'title': 'ungrounded', 'date': _UNGROUNDED_DATE},
            {'title': 'dateless', 'date': ''},
        ],
        'action_items': [{'task': 'x', 'deadline': _UNGROUNDED_DATE}],
    }
    # Anchor far from both far-future dates so proximity never rescues the
    # ungrounded one — only the explicit-in-text date grounds.
    n = forward_in._ground_forwarded_dates(parsed, email, '2026-07-19')
    assert n == 1
    ev = {e['title']: e for e in parsed['events']}
    assert ev['grounded']['date'] == _GROUNDED_DATE      # kept
    assert ev['ungrounded']['date'] == ''                # stripped
    assert ev['ungrounded'].get('_date_stripped') is True
    assert ev['dateless']['date'] == ''                  # untouched (had no date)
    # actions never touched
    assert parsed['action_items'][0]['deadline'] == _UNGROUNDED_DATE


def test_ground_forwarded_dates_fail_open_on_bad_input():
    # A non-dict item / missing keys must not raise; helper returns a count and
    # leaves the payload usable.
    assert forward_in._ground_forwarded_dates({'events': [None, 'x']},
                                              {'subject': '', 'body': ''},
                                              '2026-07-19') == 0
