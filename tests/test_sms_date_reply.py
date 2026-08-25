"""
Date-clarification loop for texted-in captures.

Founder call 2026-07-25: when a capture has no clean date, we're in a live
thread with her — ASK ("What date should I use?" / "Is that Tue Jul 28?")
and accept a date-shaped reply, instead of parking it undated.

Guarantees locked here:
  - a short date-shaped reply resolves FORWARD and never to the past
  - it only counts as an answer when something is actually parked
  - a photo is always fresh content, never an answer
  - a long message is a new capture, not a date
  - YES still commits undated (the old path is intact)
"""

import os
import sys
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import sms_inbound
from test_sms_inbound import (_FakeParser, _SmsSink, _opted_in_user, _params,
                              PHONE)


NOW = datetime(2026, 7, 25, 9, 0)      # a Saturday


def _d(text, now=NOW):
    return sms_inbound._parse_date_reply(text, 'America/New_York', now=now)


# ---- date-reply parsing ---------------------------------------------------

def test_month_day_forms():
    assert _d('Aug 28') == '2026-08-28'
    assert _d('August 28th') == '2026-08-28'
    assert _d('28 Aug') == '2026-08-28'
    assert _d('8/28') == '2026-08-28'
    assert _d('8-28-2026') == '2026-08-28'


def test_relative_forms():
    assert _d('today') == '2026-07-25'
    assert _d('tomorrow') == '2026-07-26'
    assert _d('the 28th') == '2026-07-28'


def test_weekday_resolves_forward():
    # 2026-07-25 is a Saturday; Tuesday is the 28th.
    assert _d('Tuesday') == '2026-07-28'
    assert _d('tuesday') == '2026-07-28'
    assert _d('next Tuesday') == '2026-07-28'


def test_conversational_prefixes_tolerated():
    assert _d('on Tuesday') == '2026-07-28'
    assert _d("it's Aug 28") == '2026-08-28'
    assert _d('the 28th.') == '2026-07-28'


def test_past_month_day_rolls_to_next_year():
    """'Jan 5' asked in July means next January, never eight months ago."""
    assert _d('Jan 5') == '2027-01-05'


def test_non_dates_are_rejected():
    for junk in ('', 'yes', 'sounds good', 'the flyer is on the fridge',
                 'add it', 'what time is soccer practice on Tuesday please'):
        assert _d(junk) is None, junk


def test_impossible_date_rejected():
    assert _d('2/30') is None


# ---- the ask names the item + asks for a date -----------------------------

def test_ask_names_item_and_requests_date(temp_db):
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [{'title': 'Dinner with Sara',
                                      'date': '', 'child': ''}],
                          'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='dinner with sara'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'confirm_asked'
    assert 'Dinner with Sara' in sink.bodies[0]
    assert 'date' in sink.bodies[0].lower()


def test_ask_proposes_a_parser_suggested_date(temp_db):
    """When the parser produced a day the body text does NOT ground (read
    off a photo, say), propose it back: 'Is that Tue Jul 28?' rather than
    committing it silently."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [{'title': 'Dinner with Sara',
                                      'date': '2026-07-28', 'child': ''}],
                          'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='dinner with sara'), temp_db,   # body has no date words
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'confirm_asked'
    body = sink.bodies[0]
    assert 'Dinner with Sara' in body
    assert 'Jul 28' in body


# ---- answering the question commits --------------------------------------

def _park_dateless(temp_db, title='Dinner with Sara'):
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({'events': [{'title': title, 'date': '',
                                      'child': ''}], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body=title.lower(), message_sid='SMpark'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    return uid


def test_date_reply_commits_the_parked_item(temp_db):
    uid = _park_dateless(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Tuesday', message_sid='SManswer'), temp_db,
        send_sms=sink)
    assert result['status'] == 'date_reply_added'
    assert 'Dinner with Sara' in sink.bodies[0]
    # The hold is consumed, so a later YES can't double-add it.
    assert temp_db.get_newest_pending_confirm(uid) is None


def test_date_reply_with_nothing_parked_is_treated_as_new_content(temp_db):
    """A bare 'Tuesday' out of the blue must NOT hijack the date path."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Tuesday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] != 'date_reply_added'


def test_long_message_is_new_content_not_a_date(temp_db):
    _park_dateless(temp_db)
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='actually can you remind me about the dentist Tuesday',
                message_sid='SMlong'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] != 'date_reply_added'


def test_yes_on_an_undated_event_reasks_and_keeps_the_hold(temp_db):
    """DOCUMENTED LIMITATION (found 2026-07-25): an EVENT with no date can't
    be stored (pending_events needs a start_time), so YES on a dateless
    event adds nothing. QA finding 2026-08-03 changed what happens next:
    consuming the hold anyway silently burned the item forever while the
    reply claimed nothing was waiting. Now the hold stays intact and the
    reply re-asks for the date, so her next text can still rescue it."""
    uid = _park_dateless(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='YES', message_sid='SMyes'), temp_db, send_sms=sink)
    assert result['status'] == 'yes_needs_date'
    assert 'date' in sink.bodies[0].lower()
    # The hold survives so a date reply can still add it.
    assert temp_db.get_newest_pending_confirm(uid) is not None
    # And nothing was persisted by the YES itself.
    with temp_db._connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM pending_events "
                         "WHERE user_id = ?", (uid,)).fetchone()[0]
    assert n == 0


def test_ask_does_not_promise_a_broken_yes_escape():
    """Guard the copy: never offer 'YES to add it without a date' while an
    undated event can't persist."""
    assert 'without one' not in sms_inbound.REPLY_DATE_ASK
    assert 'What date' in sms_inbound.REPLY_DATE_ASK


# ---- helpers --------------------------------------------------------------

def test_apply_date_only_fills_blanks():
    parsed = {'events': [{'title': 'A', 'date': ''},
                         {'title': 'B', 'date': '2026-09-01'}],
              'action_items': [{'task': 'C', 'deadline': ''}]}
    out = sms_inbound._apply_date_to_parsed(parsed, '2026-07-28')
    assert out['events'][0]['date'] == '2026-07-28'
    assert out['events'][1]['date'] == '2026-09-01'   # untouched
    assert out['action_items'][0]['deadline'] == '2026-07-28'


def test_friendly_date_is_human():
    assert sms_inbound._friendly_date('2026-07-28') == 'Tue Jul 28'


# ===========================================================================
# Clear typed message -> just do it (founder call 2026-07-25:
# "of course I want it in my digest")
# ===========================================================================

def test_typed_day_word_commits_without_asking(temp_db):
    """'Remind me to do X on Wednesday' is not ambiguous. Receipt, not a
    question."""
    _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [{'task': 'Send in the field trip form',
                          'deadline': '', 'urgency': 'normal'}],
    })
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Remind me to send in the field trip form on Wednesday'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'
    assert 'Reply YES' not in sink.bodies[0]
    assert 'Send in the field trip form' in sink.bodies[0]


def test_typed_tomorrow_commits(temp_db):
    _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [], 'action_items': [{'task': 'Pack cleats',
                                        'deadline': '', 'urgency': 'normal'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='remind me to pack cleats tomorrow'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'


def test_ungrounded_parser_date_still_holds(temp_db):
    """SAFETY: an item carrying a date the body never supports keeps
    holding — her day word is not evidence for the parser's guess."""
    _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [], 'action_items': [],
        'schedule_changes': [{'change': 'Half day', 'date': '2026-09-30',
                              'child': 'Jack'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='half day of camp Tuesday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'confirm_asked'


def test_multi_item_message_still_asks(temp_db):
    """SAFETY: one day named in the text does not belong to every item."""
    _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [{'title': 'Recital', 'date': '', 'child': ''}],
        'action_items': [{'task': 'Buy tights', 'deadline': '',
                          'urgency': 'normal'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='recital Thursday and buy tights'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'confirm_asked'


def test_photo_content_still_asks(temp_db):
    """SAFETY: OCR'd words are someone else's, not hers — a day word in a
    flyer photo does not earn the no-question path."""
    _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [], 'action_items': [{'task': 'Wear green',
                                        'deadline': '', 'urgency': 'normal'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, media_url='https://x/y.jpg',
                media_ctype='image/jpeg'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink,
        fetch_media=lambda u, c: (b'bytes', 'image/jpeg'),
        ocr=lambda b, c: 'Spirit Week: wear green Friday')
    assert result['status'] == 'confirm_asked'


def test_resolve_date_phrase_finds_day_inside_sentence():
    assert sms_inbound._resolve_date_phrase(
        'remind me to send the form on Wednesday', 'America/New_York',
        now=NOW) == '2026-07-29'
    assert sms_inbound._resolve_date_phrase(
        'dentist Aug 28 at 3', 'America/New_York', now=NOW) == '2026-08-28'
    assert sms_inbound._resolve_date_phrase(
        'remind me to call the school', 'America/New_York', now=NOW) is None


# ===========================================================================
# Inbound audit logging (2026-07-25): until now only our REPLIES were logged,
# so a failing capture was undiagnosable from /admin/sms/status.
# ===========================================================================

def test_inbound_is_logged_with_outcome(temp_db):
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='hello there'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    rows = [r for r in temp_db.get_sms_log(limit=10)
            if r['direction'] == 'inbound']
    assert rows, 'inbound message was not logged'
    assert 'nothing_found' in rows[0]['status']


def test_inbound_log_records_media_and_ocr_counters(temp_db):
    """The counters that distinguish a fetch failure from a thin OCR."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, media_url='https://x/y.jpg',
                media_ctype='image/jpeg'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink(),
        fetch_media=lambda u, c: (b'12345', 'image/jpeg'),
        ocr=lambda b, c: '')
    rows = [r for r in temp_db.get_sms_log(limit=10)
            if r['direction'] == 'inbound']
    assert rows
    status = rows[0]['status']
    assert 'media=1' in status
    assert 'fetch=5b' in status      # bytes actually arrived
    assert 'ocr=0c' in status        # transcription came back empty


def test_inbound_logging_never_breaks_the_webhook(temp_db, monkeypatch):
    """Audit logging is best-effort: a log failure must not 500 Twilio."""
    _opted_in_user(temp_db)
    monkeypatch.setattr(temp_db, 'log_sms',
                        lambda **kw: (_ for _ in ()).throw(RuntimeError('x')))
    parser = _FakeParser({'events': [], 'action_items': []})
    # Body must reach the PARSER for this test to mean anything. 'hello'
    # was fine until 2026-07-30, when bare greetings started short-
    # circuiting to an orientation reply before the parser ever ran.
    result = sms_inbound.process_inbound_sms(
        _params(body='some flyer text with nothing extractable'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    assert result['status'] == 'nothing_found'


# ===========================================================================
# Media host allowlist (ROOT CAUSE of the repeated screenshot failures,
# 2026-07-19 -> 2026-07-26): Twilio serves MMS media from mcs.*.twilio.com
# as well as api.twilio.com. Only api was allowed, so every mcs-hosted photo
# was rejected before download and a captionless photo fell to
# "couldn't find a date or to-do".
# ===========================================================================

def _fetch(url, monkeypatch, status=200, ctype='image/jpeg', body=b'abc'):
    """Drive the REAL _default_fetch_media with a stubbed requests.get."""
    import requests

    class _Resp:
        status_code = status
        headers = {'Content-Type': ctype, 'Content-Length': str(len(body))}

        def iter_content(self, chunk_size=None):
            yield body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'ACtest')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'tok')
    monkeypatch.setattr(requests, 'get', lambda *a, **k: _Resp())
    return sms_inbound._default_fetch_media(url, ctype)


def test_media_fetch_accepts_mcs_host(monkeypatch):
    """The regression that mattered: mcs.us1.twilio.com must be fetchable."""
    got = _fetch('https://mcs.us1.twilio.com/Content/ME123', monkeypatch)
    assert got is not None, 'mcs-hosted media was rejected'
    assert got[0] == b'abc'


def test_media_fetch_still_accepts_api_host(monkeypatch):
    got = _fetch('https://api.twilio.com/2010-04-01/Accounts/AC/Messages/'
                 'MM/Media/ME', monkeypatch)
    assert got is not None


def test_media_fetch_rejects_lookalike_and_foreign_hosts(monkeypatch):
    for bad in ('https://evil-twilio.com/x',
                'https://twilio.com.evil.net/x',
                'https://example.com/x',
                'http://api.twilio.com/x'):          # http is not allowed
        assert _fetch(bad, monkeypatch) is None, bad
