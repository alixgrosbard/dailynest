"""The 2026-08-30 screenshot: a photo we could not read reported as a photo
with nothing in it.

The founder texted a screenshot whose text plainly said a survey closed
"this Friday, 5/15" with the caption "Remember these dates." and got back
"Hmm, I couldn't find a date or to-do in that one. Try a photo of the flyer
itself" -- advice she could not act on, about a photo she had just sent.

Two independent defects produced it, and each gets pinned here:

  1. ROOT CAUSE. `sms_media.ocr_image` still built a raw
     `anthropic.Anthropic()`. The same-day vendor failover moved the scanner
     and the parser onto `llm_client`, and missed the one call that turns a
     photo into text at all. With the Anthropic organisation disabled every
     OCR raised, returned None, and the caption rode on alone.

  2. THE REPLY. Three separate zero-item branches said "I couldn't find a
     date or to-do in that one" for three different reasons: we could not
     read the image, the parser found a date and dropped it for being past,
     and there genuinely was no date. Only the third one is true.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import pytest

import llm_client
import sms_inbound
import sms_media
from test_sms_inbound import _FakeParser, _SmsSink, _opted_in_user, _params


# ===========================================================================
# 1. Root cause: OCR follows the vendor failover
# ===========================================================================

class _RecordingClient:
    """Anthropic-shaped stub that records the call and returns one text block."""

    def __init__(self, text='Early dismissal Thursday, 12:15'):
        self.calls = []
        self._text = text
        outer = self

        class _Block:
            type = 'text'

            def __init__(self, t):
                self.text = t

        class _Resp:
            def __init__(self, t):
                self.content = [_Block(t)]
                self.stop_reason = 'end_turn'

        class _Messages:
            def create(self, **kw):
                outer.calls.append(kw)
                return _Resp(outer._text)

        self.messages = _Messages()


def test_ocr_builds_its_client_through_llm_client(monkeypatch):
    """Not `anthropic.Anthropic()` directly. This is the whole outage: the
    module that reads her photo must fail over with everything else."""
    built = {}
    stub = _RecordingClient()

    def _fake_make_client(timeout=None, **kw):
        built['timeout'] = timeout
        return stub

    monkeypatch.setattr(llm_client, 'make_client', _fake_make_client)
    out = sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg')

    assert built, 'ocr_image did not go through llm_client.make_client'
    assert out == 'Early dismissal Thursday, 12:15'


def test_ocr_model_name_is_remapped_by_the_client_not_the_caller(monkeypatch):
    """`make_client` returns a remapping client when the xAI switch is on, so
    the Claude snapshot name this module asks for is translated on the way
    out. Pinned because a hand-rolled second `resolve_model` at the call site
    was proposed and is redundant — if this ever stops holding, the caller
    needs it back or a Claude name goes to a Grok endpoint as a 404, which
    looks exactly like the silent None the failover exists to escape."""
    inner = _RecordingClient()
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    monkeypatch.setenv('XAI_API_KEY', 'test-key')
    remapped = llm_client._RemapClient(inner)
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: remapped)

    sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg')

    assert inner.calls, 'the model was never called'
    assert inner.calls[0]['model'].startswith('grok-')


def test_ocr_off_switch_keeps_the_claude_model_name(monkeypatch):
    """Flag OFF is byte-identical: the name goes out unchanged."""
    stub = _RecordingClient()
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: stub)
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)

    sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg')

    assert stub.calls[0]['model'].startswith('claude-')


def test_ocr_still_sends_the_image_block(monkeypatch):
    """The failover must not drop the picture on the way through."""
    stub = _RecordingClient()
    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: stub)

    sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg')

    blocks = stub.calls[0]['messages'][0]['content']
    assert blocks[0]['type'] == 'image'
    assert blocks[0]['source']['media_type'] == 'image/jpeg'


def test_ocr_outage_names_itself_in_the_log(monkeypatch, capsys):
    """`AuthenticationError` alone reads like a blip. The sentence
    'organization has been disabled' is what names an outage on day one."""
    def _boom(**kw):
        raise RuntimeError('Your credit balance is too low')

    class _Dead:
        class messages:
            create = staticmethod(_boom)

    monkeypatch.setattr(llm_client, 'make_client', lambda **kw: _Dead())
    assert sms_media.ocr_image(b'\xff\xd8jpeg', 'image/jpeg') is None
    assert 'credit balance is too low' in capsys.readouterr().out


# ===========================================================================
# 2. The reply: three zero-item causes, three sentences
# ===========================================================================

def _run_photo(temp_db, ocr_text, parsed, body='', past_dropped=0):
    _opted_in_user(temp_db)
    sink = _SmsSink()

    class _Parser(_FakeParser):
        _last_past_dropped = past_dropped

    result = sms_inbound.process_inbound_sms(
        _params(body=body, num_media=1,
                media_url='https://mcs.us1.twilio.com/Content/ME9',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: _Parser(parsed),
        send_sms=sink,
        fetch_media=lambda u, c: (b'\x89PNG' + b'x' * 6000, 'image/png'),
        ocr=lambda b, c: ocr_text)
    return result, sink


_NOTHING = {'events': [], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': []}


def test_unreadable_photo_with_a_caption_does_not_blame_the_photo(temp_db):
    """THE FOUNDER'S CASE, exactly: a caption plus a photo the vision step
    could not read. The caption keeps combined_text non-empty, so this lands
    after the parse, in the branch that used to say 'no date in that one'."""
    result, sink = _run_photo(temp_db, None, _NOTHING,
                              body='Remember these dates.')

    assert sms_inbound.REPLY_NOTHING_FOUND not in sink.bodies
    assert sms_inbound.REPLY_PHOTO_UNREADABLE in sink.bodies
    # And it must never send her back for another photo of the same thing.
    assert 'photo of the flyer itself' not in ' '.join(sink.bodies)


def test_unreadable_photo_with_no_caption_says_the_same_thing(temp_db):
    result, sink = _run_photo(temp_db, None, _NOTHING, body='')

    assert sms_inbound.REPLY_PHOTO_UNREADABLE in sink.bodies
    assert result['status'] == 'nothing_found'


def test_readable_photo_with_genuinely_no_dates_keeps_the_old_reply(temp_db):
    """The one case the original sentence was true for. It must survive."""
    result, sink = _run_photo(
        temp_db, 'PTA thank-you note. No dates anywhere.', _NOTHING,
        body='Remember these dates.')

    assert sms_inbound.REPLY_NOTHING_FOUND in sink.bodies
    assert sms_inbound.REPLY_PHOTO_UNREADABLE not in sink.bodies


def test_all_past_dated_photo_says_the_date_has_passed(temp_db):
    """The parser filters already-passed dates INSIDE parse_emails, so an
    all-past flyer reaches the reply as an empty parse and was reported as
    'I couldn't find a date' -- about content whose date we had just read."""
    result, sink = _run_photo(
        temp_db, 'Volunteer survey closes this Friday, 5/15.', _NOTHING,
        body='Remember these dates.', past_dropped=1)

    assert sms_inbound.REPLY_PAST_DATED in sink.bodies
    assert sms_inbound.REPLY_NOTHING_FOUND not in sink.bodies
    assert result['status'] == 'past_dated'


def test_unreadable_photo_outranks_the_past_date_explanation(temp_db):
    """We cannot honestly say a date has passed in text we never read."""
    result, sink = _run_photo(temp_db, None, _NOTHING,
                              body='Remember these dates.', past_dropped=3)

    assert sms_inbound.REPLY_PHOTO_UNREADABLE in sink.bodies
    assert sms_inbound.REPLY_PAST_DATED not in sink.bodies


def test_typed_text_with_no_photo_is_untouched(temp_db):
    """No media -> the unreadable-photo sentence can never fire."""
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='thanks'), temp_db,
        parser_factory=lambda u, d: _FakeParser(_NOTHING), send_sms=sink)

    assert sms_inbound.REPLY_PHOTO_UNREADABLE not in sink.bodies


def test_past_drop_is_recorded_in_the_audit_row(temp_db):
    """So the next time this happens it is one query, not four rounds."""
    _run_photo(temp_db, 'Survey closes 5/15.', _NOTHING,
               body='Remember these dates.', past_dropped=2)

    rows = [r for r in temp_db.get_sms_log(limit=10)
            if r['direction'] == 'inbound']
    assert 'past=2' in rows[0]['status']


# ===========================================================================
# 3. The signal itself: the parser reports what its past-date filter removed
# ===========================================================================

def _stub_parser(monkeypatch, payload):
    """A real ClaudeParser with the model call stubbed, so the whole
    post-processing pipeline (including the past-date filter) really runs."""
    import json as _json
    import types
    from claude_parser import ClaudeParser

    class _Block:
        type = 'text'

        def __init__(self, t):
            self.text = t

    class _Resp:
        def __init__(self, t):
            self.content = [_Block(t)]
            self.stop_reason = 'end_turn'

    class _Messages:
        def create(self, **kw):
            return _Resp(_json.dumps(payload))

    monkeypatch.setenv('ANTHROPIC_API_KEY', 'test-key')
    p = ClaudeParser(user_name='Alix', known_children=[{'name': 'Lucie'}],
                     user_email='alixgrosbard@gmail.com',
                     timezone='America/New_York')
    p.client = types.SimpleNamespace(messages=_Messages())
    return p


_SMS_EMAIL = {'id': 'sms-1', 'gmail_id': 'sms-1', 'subject': 'Text from you',
              'body': 'Volunteer survey closes this Friday, 5/15.',
              'sender': '+15551234567'}


def test_parser_counts_the_past_items_it_filtered(monkeypatch):
    """A single already-passed deadline: the parse comes back empty, and the
    count is the only thing left that knows a date was ever there."""
    p = _stub_parser(monkeypatch, {
        'events': [],
        'action_items': [{'task': 'Complete the volunteer survey',
                          'deadline': '2020-05-15', 'child': 'Family',
                          'urgency': 'medium'}],
        'schedule_changes': [], 'items_to_bring': []})

    out = p.parse_emails([dict(_SMS_EMAIL)]) or {}

    assert not (out.get('action_items') or [])   # dropped, as it should be
    assert p._last_past_dropped == 1


def test_parser_reports_zero_when_nothing_was_past(monkeypatch):
    """The count must not fire on an ordinary empty parse, or every dateless
    note would claim its date had passed."""
    p = _stub_parser(monkeypatch, {
        'events': [], 'action_items': [], 'schedule_changes': [],
        'items_to_bring': []})

    p.parse_emails([dict(_SMS_EMAIL)])

    assert p._last_past_dropped == 0


def test_parser_count_does_not_leak_into_the_returned_payload(monkeypatch):
    """It rides on the instance on purpose. Every downstream consumer walks
    these four keys, and a stray fifth one is how a diagnostic becomes an
    outage of its own."""
    p = _stub_parser(monkeypatch, {
        'events': [], 'action_items': [{'task': 'x', 'deadline': '2020-01-01'}],
        'schedule_changes': [], 'items_to_bring': []})

    out = p.parse_emails([dict(_SMS_EMAIL)]) or {}

    assert 'past_dropped' not in out
    assert '_last_past_dropped' not in out
