"""INBOUND SMS — a parent texts our number a flyer photo (or plain text) and it
lands in their digest. Phase 1.

All network is mocked: no real Twilio, no real Anthropic. The parser is injected
via parser_factory; media download via fetch_media; OCR via ocr; outbound
replies via send_sms. Uses the real temp_db so the confirm-before-add hold, the
processed-email dedup, and the household-owner routing exercise real SQL.

Covers the seams the architect's plan names:
  - signature fail-closed 403 (route)
  - flag-off 404 (route)
  - unknown number silent drop
  - opted-out number drop
  - confident-dated photo commits + reply shape (lead + Plus N more, no enumeration)
  - dateless text does NOT auto-mint -> confirm ask
  - YES commits the held payload
  - YES with nothing pending -> graceful reply
  - duplicate MessageSid -> no-op
  - audio -> coming-soon reply
  - partner text lands under the household owner
"""

import os
import sys
import base64
import hashlib
import hmac

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import sms_inbound
import sms_media
import sms_service


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

PHONE = '+12025550100'
STRANGER = '+19995550000'
_TODAY_ANCHOR = '2026-08-03'   # the frozen "today" for every date fixture
# (Monday Aug 3: 'Tuesday' resolves to the Aug-4 deadlines these
# fixtures use, and the Aug-14 dated fixtures stay in the future.)


@pytest.fixture(autouse=True)
def _frozen_today(monkeypatch):
    """Pin the parent-local clock to the fixture anchor. The dated fixtures
    in this file ('2026-08-14' etc.) were written as FUTURE dates; on the
    real clock they went stale on 2026-08-15 and the past-date gate
    (_all_grounded_dates_past) started answering 'past_dated' instead of
    committing — a time-bomb, not a regression. Relative day words
    ('Wednesday') resolve off the same clock. sms_inbound reads time via
    call-time imports of time_utils.local_now / today_iso (and today_iso
    itself calls local_now), so patching local_now freezes everything."""
    import time_utils
    from datetime import datetime as _dt
    import pytz as _pytz
    frozen = _pytz.timezone('America/New_York').localize(
        _dt(2026, 8, 3, 12, 0))           # == _TODAY_ANCHOR
    monkeypatch.setattr(time_utils, 'local_now',
                        lambda tz_name=None, now=None: frozen)


class _FakeParser:
    """Injectable parser: returns a fixed parse result, records what it saw."""
    def __init__(self, result):
        self._result = result
        self.seen = []

    def parse_emails(self, emails):
        self.seen.extend(emails)
        return self._result


class _SmsSink:
    """Captures outbound replies (to, body, force)."""
    def __init__(self):
        self.calls = []

    def __call__(self, to, body, force=True):
        self.calls.append((to, body, force))

    @property
    def bodies(self):
        return [c[1] for c in self.calls]


def _opted_in_user(db, phone=PHONE, email='parent@example.com', active=True):
    uid = db.create_user(email=email, google_id='g-' + email,
                         display_name='Test Parent')
    if not active:
        db.update_user(uid, is_active=0)
    # Explicit consent: phone + sms_opted_in_at.
    db.set_user_sms_optin(uid, phone)
    return uid


def _params(from_phone=PHONE, body='', message_sid='SM123', num_media=0,
            media_url='', media_ctype=''):
    p = {'From': from_phone, 'Body': body, 'MessageSid': message_sid,
         'NumMedia': str(num_media)}
    if num_media >= 1:
        p['MediaUrl0'] = media_url or 'https://api.twilio.com/media/abc'
        p['MediaContentType0'] = media_ctype or 'image/jpeg'
    return p


# A flyer whose text carries an explicit, grounded date (Aug 14).
_DATED_BODY = 'Back to School Night is August 14. See you there.'
_DATED_PARSE = {
    'events': [{'title': 'Back to School Night', 'date': '2026-08-14',
                'child': 'Jack'}],
    'action_items': [],
}


# ===========================================================================
# 1. Sender matching
# ===========================================================================

def test_unknown_number_silent_drop(temp_db):
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(from_phone=STRANGER, body=_DATED_BODY), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'no_match'
    assert parser.seen == []            # never parsed a stranger's text
    assert sink.calls == []             # never replied to a stranger


def test_known_number_without_consent_silent_drop(temp_db):
    # Phone set but NOT opted in (no sms_opted_in_at).
    uid = temp_db.create_user(email='p@example.com', google_id='g-p',
                              display_name='P')
    temp_db.update_user(uid, phone=PHONE)
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body=_DATED_BODY), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'no_match'
    assert sink.calls == []


def test_opted_out_number_drop(temp_db):
    _opted_in_user(temp_db)
    temp_db.add_sms_optout(PHONE)       # STOP on the ledger
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body=_DATED_BODY), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'opted_out'
    assert sink.calls == []


# ===========================================================================
# 2. Confident-dated photo commits + reply shape
# ===========================================================================

def test_confident_dated_photo_commits_single(temp_db):
    uid = _opted_in_user(temp_db)
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()

    def _fetch(url, ctype):
        return (b'\xff\xd8fakejpeg', 'image/jpeg')

    def _ocr(image_bytes, ctype):
        return _DATED_BODY

    result = sms_inbound.process_inbound_sms(
        _params(num_media=1), temp_db,
        parser_factory=lambda u, d: parser,
        fetch_media=_fetch, ocr=_ocr, send_sms=sink)

    assert result['status'] == 'added'
    assert result['events'] == 1
    # Reply names the lead item, no "Plus N more" for a single item.
    # Reply names the item + its date (2026-07-27: name them, don't count).
    assert sink.bodies == ['Got it. Added: Back to School Night Fri Aug 14.']
    # It persisted under the user with the sms- source marker.
    with temp_db._connection() as conn:
        rows = [r[0] for r in conn.execute(
            "SELECT source_email_id FROM pending_events WHERE user_id = ?",
            (uid,)).fetchall()]
    assert any((r or '').startswith('sms-') for r in rows)


def test_confident_dated_multi_item_reply_shape(temp_db):
    _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [{'title': 'Field Day', 'date': '2026-08-14', 'child': 'Jack'},
                   {'title': 'Picture Day', 'date': '2026-08-15', 'child': 'Jack'}],
        'action_items': [{'task': 'Sign the slip', 'deadline': '2026-08-14',
                          'urgency': 'high'}],
    })
    sink = _SmsSink()
    body = ('Field Day is August 14. Picture Day is August 15. '
            'Sign the slip by August 14.')
    result = sms_inbound.process_inbound_sms(
        _params(body=body), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'
    # Founder 2026-07-27: NAME every item with its own date. "Plus 2 more"
    # hid what they were and implied a wrong total.
    # Chronological, and on a tie the TO-DO leads (it's the thing she must
    # do). Rewrite 2026-07-28.
    assert sink.bodies == [
        'Got it. Added: Sign the slip Fri Aug 14, Field Day Fri Aug 14, '
        'Picture Day Sat Aug 15.']
    assert 'Picture Day' in sink.bodies[0]
    assert 'Sign the slip' in sink.bodies[0]
    assert 'Plus' not in sink.bodies[0]


# ===========================================================================
# 3. Dateless text does NOT auto-mint -> confirm ask -> YES commits
# ===========================================================================

def test_dateless_text_asks_before_adding(temp_db):
    """No day word anywhere in HER text -> we still ask (2026-07-25: the
    ask survives only when she gave us nothing to resolve). With a day word
    it commits silently — see test_typed_day_word_commits_without_asking."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [{'title': 'Pajama Day', 'date': '', 'child': 'Jack'}],
        'action_items': [],
    })
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='pajama day sometime soon'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)

    assert result['status'] == 'confirm_asked'
    # The ask now names the item and asks for the DATE (founder call
    # 2026-07-25) instead of a bare "reply YES". Same guarantees below.
    assert len(sink.bodies) == 1
    assert 'Pajama Day' in sink.bodies[0]
    assert 'date' in sink.bodies[0].lower()
    # NOTHING was persisted to the digest.
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 0
    # But a pending-confirm hold was parked.
    held = temp_db.get_newest_pending_confirm(uid)
    assert held is not None
    assert held['status'] == 'pending'


def test_yes_commits_held_payload(temp_db):
    uid = _opted_in_user(temp_db)
    # Hold a dated payload directly (simulating a prior ambiguous text the
    # parent is now confirming). ingest re-persists it verbatim.
    import json
    payload = json.dumps({
        'email': {'id': 'sms-SMOLD', 'gmail_id': 'sms-SMOLD',
                  'subject': 'Text from you', 'body': 'Bake sale next week',
                  'sender': PHONE, 'source_sender': PHONE},
        'parsed': {'events': [{'title': 'Bake Sale', 'date': '2099-08-20',
                               'child': 'Jack'}],
                   'action_items': []},
    })
    temp_db.add_sms_pending_confirm('SMOLD', uid, uid, payload)

    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='YES', message_sid='SMYES'), temp_db, send_sms=sink)

    assert result['status'] == 'yes_added'
    assert result['events'] == 1
    assert sink.bodies[0].startswith('Got it. Added: Bake Sale')
    # Hold consumed so a second YES can't re-add it.
    assert temp_db.get_newest_pending_confirm(uid) is None


def test_yes_with_nothing_pending_is_graceful(temp_db):
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='yes', message_sid='SMYES2'), temp_db, send_sms=sink)
    assert result['status'] == 'yes_nothing_pending'
    assert sink.bodies == [sms_inbound.REPLY_YES_NOTHING]


# ===========================================================================
# 4. Idempotency, media edge cases
# ===========================================================================

def test_duplicate_message_sid_is_noop(temp_db):
    uid = _opted_in_user(temp_db)
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    p = _params(body=_DATED_BODY, message_sid='SMDUP')
    first = sms_inbound.process_inbound_sms(
        p, temp_db, parser_factory=lambda u, d: parser, send_sms=sink)
    assert first['status'] == 'added'

    # Same MessageSid again — no-op, no second persist, no second reply.
    parser2 = _FakeParser(_DATED_PARSE)
    sink2 = _SmsSink()
    second = sms_inbound.process_inbound_sms(
        p, temp_db, parser_factory=lambda u, d: parser2, send_sms=sink2)
    assert second['status'] == 'duplicate'
    assert parser2.seen == []
    assert sink2.calls == []
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 1                       # only the first landed


def test_audio_gets_coming_soon_reply(temp_db):
    uid = _opted_in_user(temp_db)
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(num_media=1, media_ctype='audio/amr'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'audio_unsupported'
    assert sink.bodies == [sms_inbound.REPLY_AUDIO]
    assert parser.seen == []            # never OCR'd or parsed an audio note


def test_multiple_media_politely_refuses(temp_db):
    _opted_in_user(temp_db)
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(num_media=2), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'too_many_media'
    assert sink.bodies == [sms_inbound.REPLY_TOO_MANY_MEDIA]


# ===========================================================================
# 5. Household routing — a partner's text lands under the household owner
# ===========================================================================

def test_partner_text_lands_under_household_owner(temp_db):
    primary = temp_db.create_user(email='primary@example.com',
                                  google_id='g-primary',
                                  display_name='Primary')
    partner = temp_db.create_user(email='partner@example.com',
                                  google_id='g-partner',
                                  display_name='Partner')
    # Put the partner into the primary's household as role='partner'.
    prim = temp_db.get_user(primary)
    temp_db.update_user(partner, household_id=prim['household_id'],
                        role='partner')
    temp_db.set_user_sms_optin(partner, PHONE)

    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body=_DATED_BODY), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'
    # The event is stored under the PRIMARY (household owner), not the partner.
    with temp_db._connection() as conn:
        prim_rows = conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (primary,)).fetchone()[0]
        partner_rows = conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (partner,)).fetchone()[0]
    assert prim_rows == 1
    assert partner_rows == 0


# ===========================================================================
# 6. Question caption is never auto-added even with a grounded date
# ===========================================================================

def test_question_caption_asks_before_adding(temp_db):
    uid = _opted_in_user(temp_db)
    parser = _FakeParser(_DATED_PARSE)
    sink = _SmsSink()
    # Parser found a grounded date, but the parent is ASKING, not handing us an item.
    result = sms_inbound.process_inbound_sms(
        _params(body='Is Back to School Night on August 14?'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    # 2026-07-19: a text-only question now gets the honest answers-coming
    # reply. The safety property this test guards is unchanged: a question
    # NEVER auto-adds, even with a grounded date.
    assert result['status'] == 'question_deferred'
    assert sink.bodies == [sms_inbound.REPLY_QUESTION]
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 0


# ===========================================================================
# 7. Route-level: flag-off 404, signature fail-closed 403
# ===========================================================================

def _twilio_sign(token, url, params):
    data = url
    for key in sorted(params.keys()):
        data += key + (params[key] if params[key] is not None else '')
    mac = hmac.new(token.encode('utf-8'), data.encode('utf-8'), hashlib.sha1)
    return base64.b64encode(mac.digest()).decode('utf-8')


def test_route_flag_off_returns_404(client, monkeypatch):
    monkeypatch.delenv('SMS_INBOUND_ENABLED', raising=False)
    resp = client.post('/webhooks/twilio/sms', data=_params(body='hi'))
    assert resp.status_code == 404


def test_route_bad_signature_returns_403(client, monkeypatch):
    monkeypatch.setenv('SMS_INBOUND_ENABLED', '1')
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'ACtest')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'faketoken')
    resp = client.post('/webhooks/twilio/sms', data=_params(body='hi'),
                       headers={'X-Twilio-Signature': 'not-a-valid-sig'})
    assert resp.status_code == 403


def test_route_valid_signature_passes_verification(client, monkeypatch):
    # A correctly-signed request clears verification (unknown sender then gets a
    # silent 200, proving the signature gate opened without processing).
    token = 'faketoken'
    monkeypatch.setenv('SMS_INBOUND_ENABLED', '1')
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'ACtest')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', token)
    params = _params(from_phone=STRANGER, body='hi')
    # The route rebuilds the URL from forwarded headers; match that here.
    url = 'https://localhost/webhooks/twilio/sms'
    sig = _twilio_sign(token, url, params)
    resp = client.post(
        '/webhooks/twilio/sms', data=params,
        headers={'X-Twilio-Signature': sig,
                 'X-Forwarded-Proto': 'https',
                 'X-Forwarded-Host': 'localhost'})
    assert resp.status_code == 200
    assert resp.headers.get('Content-Type', '').startswith('text/xml')


# ===========================================================================
# 8. OCR module (sms_media) — injectable anthropic client, network-free
# ===========================================================================

class _FakeBlock:
    def __init__(self, text):
        self.text = text


class _FakeResponse:
    def __init__(self, text):
        self.content = [_FakeBlock(text)]


class _FakeAnthropic:
    def __init__(self, text):
        self._text = text
        self.messages = self

    def create(self, **kwargs):
        self._last = kwargs
        return _FakeResponse(self._text)


def test_ocr_returns_transcribed_text():
    client = _FakeAnthropic('Bake sale Friday August 22')
    out = sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg', client=client)
    assert out == 'Bake sale Friday August 22'
    # It sent an image content block with the right media_type.
    content = client._last['messages'][0]['content']
    assert content[0]['type'] == 'image'
    assert content[0]['source']['media_type'] == 'image/jpeg'


def test_ocr_none_response_maps_to_none():
    client = _FakeAnthropic('NONE')
    assert sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg', client=client) is None


def test_ocr_unsupported_content_type_returns_none():
    client = _FakeAnthropic('should not be called')
    assert sms_media.ocr_image(b'data', 'application/pdf', client=client) is None


def test_ocr_empty_bytes_returns_none():
    assert sms_media.ocr_image(b'', 'image/png') is None


# ===========================================================================
# Principal-gate fixes (2026-07-19): per-item split, fail-closed grounding,
# host allowlist, early idempotency mark.
# ===========================================================================

def test_mixed_payload_commits_grounded_holds_ungrounded(temp_db):
    """One grounded event + one dateless action: the event commits, the action
    parks for YES, and the reply says both things without enumerating."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [{'title': 'Back to School Night', 'date': '2026-08-14',
                    'child': 'Jack'}],
        'action_items': [{'task': 'Buy a red folder', 'deadline': None}],
    })
    sink = _SmsSink()
    body = 'Back to School Night is August 14. Also buy a red folder.'
    result = sms_inbound.process_inbound_sms(
        _params(body=body), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'
    assert result['events'] == 1 and result['actions'] == 0
    assert sink.bodies[0].startswith(
        'Got it. Added: Back to School Night Fri Aug 14.')
    # Waiting items are NAMED now, and the pronoun agrees with the
    # count (2026-07-27).
    assert 'Also waiting: Buy a red folder' in sink.bodies[0]
    assert 'Reply YES to add that too' in sink.bodies[0]
    # (Was: the held item must NOT be named. Founder reversed that
    # 2026-07-27 — naming them is the point.)
    # The dateless action is parked, not persisted.
    held = temp_db.get_newest_pending_confirm(uid)
    assert held is not None
    import json as _j
    parked = _j.loads(held['payload'])['parsed']
    assert parked['action_items'][0]['task'] == 'Buy a red folder'
    assert parked['events'] == []


def test_grounded_is_fail_closed_on_empty_anchor():
    """date_provenance is fail-open for the digest; the SMS gate must be
    fail-closed: no anchor timestamp means ASK, never commit."""
    assert sms_inbound._grounded('2026-08-14', '', 'August 14 party') is False
    assert sms_inbound._grounded('', '2026-07-19T12:00:00', 'x') is False
    assert sms_inbound._grounded('2026-08-14', '2026-07-19T12:00:00', '') is False


def test_media_fetch_rejects_non_twilio_hosts(monkeypatch):
    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'AC1')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'tok')
    assert sms_inbound._default_fetch_media(
        'https://evil.example.com/media/abc', 'image/jpeg') is None
    assert sms_inbound._default_fetch_media(
        'http://api.twilio.com/media/abc', 'image/jpeg') is None  # not https


def test_message_sid_marked_before_slow_work(temp_db):
    """Early idempotency mark: by the time the parser runs, the MessageSid is
    already recorded, so a Twilio retry mid-processing is a no-op."""
    uid = _opted_in_user(temp_db)
    seen = {}

    class _Probe:
        def parse_emails(self, emails, **kw):
            seen['processed_during_parse'] = temp_db.is_email_processed(
                'sms-SMRACE', uid)
            return {'events': [], 'action_items': []}

    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='hello there', message_sid='SMRACE'), temp_db,
        parser_factory=lambda u, d: _Probe(), send_sms=sink)
    assert seen.get('processed_during_parse') is True


def test_schedule_change_photo_commits_or_holds_never_vanishes(temp_db):
    """Founder pilot 2026-07-19: a photo of 'Reminder: half day of camp
    Tuesday!' parses as a SCHEDULE_CHANGE, a bucket the gate used to ignore
    entirely — it vanished through every branch. Grounded date -> commits as
    a pending event with memory_type='schedule_change'; ungrounded -> parks
    for YES."""
    uid = _opted_in_user(temp_db)
    from datetime import datetime, timedelta
    future = (datetime.now() + timedelta(days=4)).strftime('%Y-%m-%d')
    parser = _FakeParser({
        'events': [], 'action_items': [],
        'schedule_changes': [{'change': 'Half day of camp',
                              'date': future, 'child': 'Jack'}],
    })
    sink = _SmsSink()
    body = f'Reminder: half day of camp on {future}'
    result = sms_inbound.process_inbound_sms(
        _params(body=body), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added', (result, sink.bodies)
    assert sink.bodies[0].startswith('Got it. Added: Half day of camp ')
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT title, memory_type FROM pending_events WHERE user_id = ? "
            "AND memory_type = 'schedule_change'", (uid,)).fetchone()
    assert row is not None and row[0] == 'Half day of camp'


def test_schedule_change_relative_dayword_holds_for_yes(temp_db):
    """'half day Tuesday' with an unresolvable/ungrounded date must PARK for
    YES (never vanish, never auto-mint)."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [], 'action_items': [],
        'schedule_changes': [{'change': 'Half day of camp',
                              'date': '2026-09-30', 'child': 'Jack'}],
    })
    sink = _SmsSink()
    # Body never mentions that date -> ungrounded -> held.
    result = sms_inbound.process_inbound_sms(
        _params(body='Reminder: half day of camp Tuesday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'confirm_asked'
    held = temp_db.get_newest_pending_confirm(uid)
    assert held is not None
    import json as _j
    parked = _j.loads(held['payload'])['parsed']
    assert parked['schedule_changes'][0]['change'] == 'Half day of camp'


def test_plain_question_gets_honest_coming_soon(temp_db):
    """A text-only QUESTION isn't an item: reply that answers are coming,
    never the confirm-ask (founder plan-ahead review 2026-07-19)."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='What time is soccer on Saturday?'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'question_deferred'
    assert "can't answer questions quite yet" in sink.bodies[0]


# ===========================================================================
# Conversational closers get silence, not a failed-parse apology
# (founder screenshot, 2026-07-29: replying "Thanks." to a deferred
# question got back "Hmm, I couldn't find a date or to-do in that one" —
# reads as if she'd done something wrong, when there was never anything
# to find. Nobody expects a reply to "thanks" in a normal text thread.)
# ===========================================================================

def test_bare_thanks_gets_no_reply(temp_db):
    uid = _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Thanks.'), temp_db, send_sms=sink)
    assert result['status'] == 'closer_acknowledged'
    assert sink.bodies == []


def test_various_closers_all_get_silence(temp_db):
    _opted_in_user(temp_db)
    for word in ('got it', 'Perfect.', 'thanks', 'Cool', 'gotcha', 'kk'):
        sink = _SmsSink()
        result = sms_inbound.process_inbound_sms(
            _params(body=word, message_sid=f'SM-{word}'), temp_db,
            send_sms=sink)
        assert result['status'] == 'closer_acknowledged', word
        assert sink.bodies == [], word


def test_closer_with_real_content_still_gets_parsed(temp_db):
    """'thanks, also library books friday' carries a real to-do — the
    closer check must not swallow it."""
    parser = _FakeParser({'events': [], 'schedule_changes': [],
                          'action_items': [{'task': 'Library books',
                                            'deadline': ''}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='thanks, also library books friday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] != 'closer_acknowledged'


def test_closer_intercept_never_fires_on_a_photo(temp_db):
    """A photo captioned 'thanks' is still fresh content, never silence —
    only a bare text with no media counts as a closer."""
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='thanks', num_media=1), temp_db, send_sms=sink)
    assert result['status'] != 'closer_acknowledged'


def test_closer_is_marked_processed_for_idempotency(temp_db):
    uid = _opted_in_user(temp_db)
    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='thanks', message_sid='SM-dedupe'), temp_db,
        send_sms=sink)
    result2 = sms_inbound.process_inbound_sms(
        _params(body='thanks', message_sid='SM-dedupe'), temp_db,
        send_sms=sink)
    assert result2['status'] == 'duplicate'


def test_thanks_after_a_question_deferral_does_not_apologize(temp_db):
    """The exact founder screenshot, 2026-07-29: she asked a question (got
    the honest defer), then said 'Thanks.' and got back 'Hmm, I couldn't
    find a date or to-do in that one' — as if she'd done something wrong.
    There was never anything to find; 'Thanks.' must get silence."""
    _opted_in_user(temp_db)
    sink1 = _SmsSink()
    r1 = sms_inbound.process_inbound_sms(
        _params(body='What do I need to know for tomorrow?',
                message_sid='SM-q'), temp_db, send_sms=sink1)
    # As of 2026-07-30 this exact question is ANSWERED from her stored
    # items rather than deferred (it was the question she reached for
    # twice before the feature existed). Either way, what matters for
    # THIS test is what happens to the "Thanks." that follows.
    assert r1['status'] in ('answered_tomorrow', 'question_deferred')
    sink2 = _SmsSink()
    r2 = sms_inbound.process_inbound_sms(
        _params(body='Thanks.', message_sid='SM-thanks'), temp_db,
        send_sms=sink2)
    assert r2['status'] == 'closer_acknowledged'
    assert sink2.bodies == []
    assert not any("couldn't find" in b for b in sink2.bodies)


# ===========================================================================
# Inbound reply audit, 2026-07-30. Found ON PURPOSE by enumerating the
# input space rather than waiting for the next founder screenshot. Every
# class below previously got "Hmm, I couldn't find a date or to-do in that
# one" -- an apology for finding nothing in a message that never contained
# anything to find.
# ===========================================================================

# ---- opt-out must win over every other interpretation ---------------------

def test_plain_english_opt_out_is_honored(temp_db):
    """THE SERIOUS ONE. Twilio only auto-handles the exact keyword STOP.
    'stop texting me' previously got the couldn't-find reply AND left her
    subscribed."""
    uid = _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='please stop texting me'), temp_db, send_sms=sink)
    assert result['status'] == 'opted_out_intent'
    assert 'unsubscribed' in sink.bodies[0].lower()
    assert temp_db.get_user(uid)['sms_opted_in_at'] is None
    assert temp_db.is_phone_opted_out(PHONE) is True


def test_carrier_stop_mirrors_to_our_records_silently(temp_db):
    """Twilio blocks the number and sends its OWN confirmation, so we must
    stay silent -- but our records have to agree, or the nightly tick keeps
    trying to text someone Twilio is refusing to deliver to."""
    uid = _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='STOP'), temp_db, send_sms=sink)
    assert result['status'] == 'opted_out_carrier_keyword'
    assert sink.bodies == []          # no double-text
    assert temp_db.get_user(uid)['sms_opted_in_at'] is None
    assert temp_db.is_phone_opted_out(PHONE) is True


def test_help_is_left_to_twilio_without_a_double_reply(temp_db):
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='HELP'), temp_db, send_sms=sink)
    assert result['status'] == 'carrier_keyword'
    assert sink.bodies == []


def test_stop_by_the_store_is_not_an_opt_out(temp_db):
    """'stop by the store tomorrow' is a real errand, not a STOP."""
    assert sms_inbound._asks_to_stop('stop by the store tomorrow') is False
    assert sms_inbound._is_carrier_stop('stop by the store tomorrow') is False


# ---- reactions and noise -------------------------------------------------

def test_iphone_tapback_gets_silence(temp_db):
    """An iPhone 'Liked' on an SMS thread arrives as literal text. It's a
    reaction to OUR message, never content of hers."""
    _opted_in_user(temp_db)
    for body in ('Liked "Water Day tomorrow!"',
                 'Loved "Water Day tomorrow!"',
                 'Emphasized "Due tomorrow: Sign the slip."',
                 'Laughed at "Water Day tomorrow!"'):
        sink = _SmsSink()
        result = sms_inbound.process_inbound_sms(
            _params(body=body, message_sid=f'SM{hash(body) % 99999}'),
            temp_db, send_sms=sink)
        assert result['status'] == 'reaction_ignored', body
        assert sink.bodies == [], body


def test_emoji_only_gets_silence(temp_db):
    _opted_in_user(temp_db)
    for body in ('\U0001F44D', '❤️', '?', '...'):
        sink = _SmsSink()
        result = sms_inbound.process_inbound_sms(
            _params(body=body, message_sid=f'SM{hash(body) % 99999}'),
            temp_db, send_sms=sink)
        assert result['status'] == 'reaction_ignored', body
        assert sink.bodies == [], body


# ---- orientation ---------------------------------------------------------

def test_who_is_this_gets_oriented_not_apologized_to(temp_db):
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Who is this?'), temp_db, send_sms=sink)
    assert result['status'] == 'oriented'
    body = sink.bodies[0]
    assert 'This is DailyNest' in body
    assert 'STOP' in body            # every orientation names the exit
    assert "couldn't find" not in body


def test_greeting_gets_oriented(temp_db):
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='hi'), temp_db, send_sms=sink)
    assert result['status'] == 'oriented'


# ---- day queries: the thing she reached for twice ------------------------

def test_day_query_without_a_question_mark_is_answered(temp_db):
    """The exact founder screenshot 2026-07-30: 'Thanks what's happening
    tomorrow' had no question mark, so it fell through to the parser and
    got the couldn't-find reply."""
    import uuid as _uuid
    from datetime import datetime as _dt, timedelta as _td
    uid = _opted_in_user(temp_db)
    temp_db.update_user(uid, timezone='America/New_York')
    import pytz
    tmr = (_dt.now(pytz.timezone('America/New_York')).date()
           + _td(days=1)).strftime('%Y-%m-%d')
    temp_db.add_action_item(str(_uuid.uuid4()), "Sign Jack's slip", uid,
                            deadline=tmr, child_name='Jack',
                            source_email_id='g-1')
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body="Thanks what's happening tomorrow"), temp_db,
        send_sms=sink)
    assert result['status'] == 'answered_tomorrow'
    assert "Sign Jack's slip" in sink.bodies[0]
    assert "couldn't find" not in sink.bodies[0]


def test_empty_day_says_clear_not_broken(temp_db):
    uid = _opted_in_user(temp_db)
    temp_db.update_user(uid, timezone='America/New_York')
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='anything tomorrow?'), temp_db, send_sms=sink)
    assert result['status'] == 'answered_tomorrow'
    assert 'clear' in sink.bodies[0].lower()


def test_a_statement_naming_a_day_is_not_a_day_query():
    """'library books tomorrow' hands us an item; it must still be parsed
    and added, never answered as a question."""
    assert sms_inbound._asks_about_day('library books tomorrow') is None
    assert sms_inbound._asks_about_day('bring cupcakes today') is None
    assert sms_inbound._asks_about_day("what's happening tomorrow") == \
        'tomorrow'


# ---- texting something already in her digest (founder question 2026-07-30) --

def test_texting_an_item_already_in_the_digest_says_so(temp_db):
    """Dedup was already correct (no double rows), but the reply LIED: it
    said "Got it. Added: ..." for two items that were already there.
    ingest returns the EXISTING row on a dedup match, so a truthy return
    never meant anything was stored."""
    import uuid as _uuid
    uid = _opted_in_user(temp_db)
    temp_db.update_user(uid, timezone='America/New_York')
    temp_db.add_pending_event(str(_uuid.uuid4()), 'Back to School Night',
                              '2026-08-14', all_day=True, child_name='Jack',
                              source_email_id='gmail-abc', user_id=uid)
    temp_db.add_action_item(str(_uuid.uuid4()), 'Sign the permission slip',
                            uid, deadline='2026-08-14', child_name='Jack',
                            source_email_id='gmail-abc')
    parser = _FakeParser({
        'events': [{'title': 'Back to School Night', 'date': '2026-08-14',
                    'child': 'Jack', 'all_day': True}],
        'action_items': [{'task': 'Sign the permission slip',
                          'deadline': '2026-08-14', 'child': 'Jack'}],
        'schedule_changes': [], 'items_to_bring': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Back to School Night is August 14',
                message_sid='SM-dupe'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'already_have_it'
    assert 'already in your digest' in sink.bodies[0]
    assert 'Added' not in sink.bodies[0]
    # And still exactly one of each -- dedup itself was never the bug.
    with temp_db._connection() as c:
        assert c.execute("SELECT COUNT(*) FROM pending_events "
                         "WHERE user_id = ?", (uid,)).fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM action_items "
                         "WHERE user_id = ?", (uid,)).fetchone()[0] == 1


def test_a_genuinely_new_item_still_says_added(temp_db):
    """The honesty fix must not swing the other way and under-claim."""
    uid = _opted_in_user(temp_db)
    temp_db.update_user(uid, timezone='America/New_York')
    parser = _FakeParser({
        'events': [], 'schedule_changes': [], 'items_to_bring': [],
        'action_items': [{'task': 'Return library books',
                          'deadline': '2026-08-20', 'child': 'Jack'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Return library books August 20',
                message_sid='SM-new'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'
    assert 'Added' in sink.bodies[0]


# ---- "Which kid?" is optional and answerable (founder 2026-07-30) ---------

def test_ignoring_the_kid_question_still_keeps_the_item(temp_db):
    """THE FOUNDER'S REQUIREMENT: 'If user doesn't reply to the question
    asking which kid, please make sure the item is still added.' The
    question is appended AFTER the commit, so silence costs nothing."""
    uid = _opted_in_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    temp_db.add_child(uid, 'Lucie', grade=1)
    parser = _FakeParser({
        'events': [], 'schedule_changes': [], 'items_to_bring': [],
        'action_items': [{'task': 'Pick up dry cleaning',
                          'deadline': '2026-08-04'}]})
    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='On Tuesday, remind me to pick up the dry cleaning',
                message_sid='SM-kidq'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert 'Which kid?' in sink.bodies[0]        # asked
    with temp_db._connection() as c:
        n = c.execute("SELECT COUNT(*) FROM action_items WHERE user_id = ? "
                      "AND dismissed_at IS NULL AND hidden_at IS NULL",
                      (uid,)).fetchone()[0]
    assert n == 1, 'the item must survive an unanswered question'


def test_neither_is_understood_as_an_answer(temp_db):
    """'Neither' got the couldn't-find-anything reply. The item was
    already saved; we just failed to understand a reasonable answer."""
    uid = _opted_in_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    temp_db.add_child(uid, 'Lucie', grade=1)
    parser = _FakeParser({
        'events': [], 'schedule_changes': [], 'items_to_bring': [],
        'action_items': [{'task': 'Pick up dry cleaning',
                          'deadline': '2026-08-04'}]})
    sms_inbound.process_inbound_sms(
        _params(body='remind me to pick up the dry cleaning Tuesday',
                message_sid='SM-a'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Neither', message_sid='SM-b'), temp_db, send_sms=sink)
    assert result['status'] == 'kid_declined'
    assert sink.bodies[0] == 'Got it, no kid on that one.'
    assert "couldn't find" not in sink.bodies[0]
    # And the item is STILL there.
    with temp_db._connection() as c:
        assert c.execute("SELECT COUNT(*) FROM action_items "
                         "WHERE user_id = ?", (uid,)).fetchone()[0] == 1


def test_her_own_errand_is_not_asked_about(temp_db):
    """'pick up MY dry cleaning' is hers; asking 'Which kid?' reads as if
    we weren't listening."""
    uid = _opted_in_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    temp_db.add_child(uid, 'Lucie', grade=1)
    parser = _FakeParser({
        'events': [], 'schedule_changes': [], 'items_to_bring': [],
        'action_items': [{'task': 'Pick up my dry cleaning',
                          'deadline': '2026-08-04'}]})
    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='On Tuesday, remind me to pick up my dry cleaning',
                message_sid='SM-mine'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert 'Which kid?' not in sink.bodies[0]
    assert 'Added' in sink.bodies[0]


def test_a_mixed_note_still_asks(temp_db):
    """Only skip when EVERY item is first-person."""
    assert sms_inbound._all_items_first_person(
        {'action_items': [{'task': 'Pick up my dry cleaning'},
                          {'task': "Sign Jack's slip"}],
         'events': [], 'schedule_changes': [], 'items_to_bring': []}) is False


# ---- a complaint is a product report, not content (founder 2026-07-30) ----

def test_frustration_gets_an_honest_ack_not_flyer_instructions(temp_db,
                                                                monkeypatch):
    """'this doesn't work' got the generic parse-failure reply -- telling
    someone who says we're broken to send a photo of a flyer."""
    _opted_in_user(temp_db)
    alerts = []
    import notifications
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None:
                        alerts.append((subject, body)))
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body="this doesn't work"), temp_db, send_sms=sink)
    assert result['status'] == 'frustration_ack'
    body = sink.bodies[0]
    assert "Sorry, that's on me" in body
    assert 'flyer' not in body
    assert "couldn't find" not in body
    # The founder hears about it the same minute.
    assert len(alerts) == 1
    assert "this doesn't work" in alerts[0][1]
    assert '/admin/sms/debug-last' not in alerts[0][1]
    assert 'Work record: https://app.notion.com/p/3d94f2f99ec581a7a7e0c199a26c41e4' in alerts[0][1]
    assert 'Next step: review this complaint and decide whether the customer needs personal help.' in alerts[0][1]


def test_a_wrong_date_report_is_routed_as_feedback(temp_db, monkeypatch):
    """The most valuable complaint this product can get must never fall
    through to the parser."""
    _opted_in_user(temp_db)
    import notifications
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda **kw: None)
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None: None)
    for body in ('that date is wrong', 'wrong kid', 'this is broken',
                 'why did you add that'):
        sink = _SmsSink()
        result = sms_inbound.process_inbound_sms(
            _params(body=body, message_sid=f'SM{abs(hash(body)) % 9999}'),
            temp_db, send_sms=sink)
        assert result['status'] == 'frustration_ack', body


def test_real_content_is_never_mistaken_for_a_complaint():
    """The detector must not swallow items she's trying to add."""
    for ok in ('library books friday', 'bake sale is on friday',
               'the dentist is on tuesday',
               'soccer practice moved to thursday',
               'Water Day tomorrow, pack a towel'):
        assert sms_inbound._looks_frustrated(ok) is False, ok


def test_alert_failure_never_changes_the_reply(temp_db, monkeypatch):
    """Mail is best-effort; the parent still gets acknowledged."""
    _opted_in_user(temp_db)
    import notifications
    monkeypatch.setattr(
        notifications, 'send_alert_email',
        lambda subject, body, recipient=None: (_ for _ in ()).throw(
            RuntimeError('smtp down')))
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='this is useless'), temp_db, send_sms=sink)
    assert result['status'] == 'frustration_ack'
    assert "Sorry, that's on me" in sink.bodies[0]


def test_opt_out_still_outranks_a_complaint(temp_db):
    """'stop texting me, this doesn't work' is an OPT-OUT first."""
    uid = _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body="stop texting me, this doesn't work"), temp_db,
        send_sms=sink)
    assert result['status'] == 'opted_out_intent'
    assert temp_db.get_user(uid)['sms_opted_in_at'] is None
