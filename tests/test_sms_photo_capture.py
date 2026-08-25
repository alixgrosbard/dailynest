"""
End-to-end photo capture with REAL fixture images.

Founder ask 2026-07-26: "create some mock flyers, screenshots of text convos
about parents discussing early dismissal and test on your end."

Fixtures in tests/fixtures/sms_mocks/ are real PNGs (a dark-mode parent text
thread and a school flyer, both about an early dismissal). They drive the
whole inbound path: Twilio params -> media fetch -> OCR -> parse -> reply.

The Anthropic vision call is stubbed with the text that image genuinely
contains (CI has no API key), so what's exercised here is everything AROUND
the model: host allowlist, download, content-type handling, the synthetic
email handed to the parser, the grounding gate, and the reply. That is
exactly where the 2026-07-19..26 failures lived — the model was never the
problem, the fetch was.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(0, os.path.dirname(__file__))

import sms_inbound

# A near-future date for fixture events, computed at run time so the
# suite never rots when the calendar advances (mistakes-ledger M3:
# a pinned '2026-07-13' week strip went red at midnight and blocked
# every session's deploys). '2026-07-28' died the same way on 07-29.
from datetime import date, timedelta

import pytest

FUTURE_DATE = (date.today() + timedelta(days=3)).isoformat()

from test_sms_inbound import _FakeParser, _SmsSink, _opted_in_user, _params

# The hardcoded fixture dates in this file ('2026-07-27'..'2026-08-14') were
# FUTURE when written and rotted as the calendar advanced (the same M3 class
# the comment above describes): the past-date gate started answering
# 'past_dated' and the commit-path tests went red on 2026-08-14+. Freeze the
# parent-local day at the era the fixtures were written in. The genuinely
# past fixture (Spring Fair 2025) stays past under this anchor.
_TODAY_ANCHOR = '2026-07-27'


@pytest.fixture(autouse=True)
def _frozen_today(monkeypatch):
    import time_utils
    from datetime import datetime as _dt
    import pytz as _pytz
    frozen = _pytz.timezone('America/New_York').localize(
        _dt(2026, 7, 27, 12, 0))          # == _TODAY_ANCHOR
    # (Monday Jul 27: 'Monday' resolves to the Jul-27 bake-sale
    # deadlines and 'Wednesday' to the Jul-29 field-trip form.)
    monkeypatch.setattr(time_utils, 'local_now',
                        lambda tz_name=None, now=None: frozen)

FIXTURES = os.path.join(os.path.dirname(__file__), 'fixtures', 'sms_mocks')

# What Claude's vision step actually reads off each fixture.
CONVO_OCR = (
    "Yesterday 6:04 PM\n"
    "Did you see the email from school?\n"
    "no what happened\n"
    "Early dismissal Thursday, 12:15. Conferences.\n"
    "ugh that's the middle of my workday\n"
    "Same. I can grab both kids if you do Friday pickup?\n"
    "deal, thank you!!")

FLYER_OCR = (
    "MAPLE GROVE ELEMENTARY\n"
    "Parent-Teacher Conference Week\n"
    "Early Dismissal: Thursday, August 13\n"
    "Students will be dismissed at 12:15 PM each day, Tuesday through Friday.\n"
    "Bus routes run 3 hours early. Aftercare is closed all week.\n"
    "Action needed: Sign up for your conference slot by Monday, August 10. "
    "Return the yellow form with your child.")


def _image(name):
    with open(os.path.join(FIXTURES, name), 'rb') as f:
        return f.read()


def _run(temp_db, fixture, ocr_text, parsed, body='',
         media_url='https://mcs.us1.twilio.com/Content/ME123'):
    """Drive the inbound path with a REAL image and a stubbed vision call."""
    _opted_in_user(temp_db)
    sink = _SmsSink()
    seen = {}

    def _fetch(url, ctype):
        seen['url'] = url
        return (_image(fixture), 'image/png')

    def _ocr(image_bytes, ctype):
        seen['bytes'] = len(image_bytes)
        seen['ctype'] = ctype
        return ocr_text

    result = sms_inbound.process_inbound_sms(
        _params(body=body, num_media=1, media_url=media_url,
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: _FakeParser(parsed),
        send_sms=sink, fetch_media=_fetch, ocr=_ocr)
    return result, sink, seen


# ---- the fixtures are real images -----------------------------------------

def test_fixtures_exist_and_are_pngs():
    for name in ('convo_early_dismissal.png', 'flyer_early_dismissal.png'):
        data = _image(name)
        assert data[:8] == b'\x89PNG\r\n\x1a\n', name
        assert len(data) > 5000, name


# ---- flyer photo ----------------------------------------------------------

def test_flyer_photo_reaches_ocr_and_commits(temp_db):
    """A dated flyer whose date IS in the transcribed text commits."""
    result, sink, seen = _run(
        temp_db, 'flyer_early_dismissal.png', FLYER_OCR,
        {'events': [], 'action_items': [],
         'schedule_changes': [{'change': 'Early dismissal 12:15',
                               'date': '2026-08-13', 'child': ''}]})
    assert seen['bytes'] > 5000          # the real image was handed to OCR
    assert seen['ctype'] == 'image/png'
    assert result['status'] == 'added'


def test_flyer_ocr_text_reaches_the_parser_verbatim(temp_db):
    """The transcription becomes the synthetic email body the parser sees."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='', num_media=1,
                media_url='https://mcs.us1.twilio.com/Content/ME1',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink(),
        fetch_media=lambda u, c: (_image('flyer_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: FLYER_OCR)
    assert parser.seen, 'parser never ran'
    body = parser.seen[0]['body']
    assert 'Early Dismissal' in body
    assert 'August 13' in body


# ---- conversation screenshot (the founder's exact case) -------------------

def test_convo_screenshot_is_not_dismissed_as_chatter(temp_db):
    """The 2026-07-25 class: a texted screenshot of parents settling plans
    must produce an item, not 'I couldn't find a date or to-do'."""
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', CONVO_OCR,
        {'events': [], 'action_items': [],
         'schedule_changes': [{'change': 'Early dismissal 12:15',
                               'date': '', 'child': ''}]})
    assert result['status'] != 'nothing_found'
    assert sms_inbound.REPLY_NOTHING_FOUND not in sink.bodies


def test_convo_dateless_item_asks_for_the_date(temp_db):
    """No grounded date in the photo -> ask, naming the item."""
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', CONVO_OCR,
        {'events': [], 'action_items': [],
         'schedule_changes': [{'change': 'Early dismissal 12:15',
                               'date': '', 'child': ''}]})
    assert result['status'] == 'confirm_asked'
    assert 'Early dismissal' in sink.bodies[0]
    assert 'date' in sink.bodies[0].lower()


def test_empty_ocr_is_the_only_nothing_found_path(temp_db):
    """When the vision step genuinely returns nothing, the honest reply is
    correct — and the audit row now says ocr=0c so it's diagnosable."""
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', '',
        {'events': [], 'action_items': []})
    assert result['status'] == 'nothing_found'
    rows = [r for r in temp_db.get_sms_log(limit=10)
            if r['direction'] == 'inbound']
    assert 'ocr=0c' in rows[0]['status']
    assert 'media=1' in rows[0]['status']


# ---- the regression that caused all of it ---------------------------------

def test_mcs_hosted_photo_is_fetched_not_dropped(temp_db, monkeypatch):
    """Before the fix the host allowlist rejected mcs.*.twilio.com, so the
    real path returned None and every photo became 'nothing found'."""
    import requests

    class _Resp:
        status_code = 200
        headers = {'Content-Type': 'image/png'}

        def iter_content(self, chunk_size=None):
            yield _image('flyer_early_dismissal.png')

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setenv('TWILIO_ACCOUNT_SID', 'ACtest')
    monkeypatch.setenv('TWILIO_AUTH_TOKEN', 'tok')
    monkeypatch.setattr(requests, 'get', lambda *a, **k: _Resp())
    got = sms_inbound._default_fetch_media(
        'https://mcs.us1.twilio.com/Content/ME123', 'image/png')
    assert got is not None
    assert got[0][:8] == b'\x89PNG\r\n\x1a\n'


# ===========================================================================
# Founder debug capture (2026-07-26): the four-round diagnosis happened
# because no intermediate was visible. The parser's input + output now
# persist for the founder's own messages.
# ===========================================================================

def test_debug_capture_records_founder_parse(temp_db):
    _opted_in_user(temp_db, email='alixgrosbard@gmail.com')
    parser = _FakeParser({'events': [], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='dinner with sara tuesday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    with temp_db._connection() as conn:
        rows = conn.execute(
            "SELECT payload FROM sms_debug_capture").fetchall()
    assert len(rows) == 1
    import json as _j
    payload = _j.loads(rows[0][0])
    assert 'dinner with sara tuesday' in payload['body']
    assert 'parsed' in payload


def test_debug_capture_never_stores_other_users(temp_db):
    """JP's and Becky's message content must never land in the debug
    table — founder-own-data only."""
    _opted_in_user(temp_db, email='beckykatzdavis@gmail.com')
    parser = _FakeParser({'events': [], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='private message'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    with temp_db._connection() as conn:
        try:
            rows = conn.execute(
                "SELECT payload FROM sms_debug_capture").fetchall()
        except Exception:
            rows = []
    assert rows == []


def test_role_header_flips_on_provenance():
    """The prompt's opening frame must not fight rule 3: user-submitted
    content is framed as hers-to-remember, not 'kid-related emails'."""
    import claude_parser
    p = object.__new__(claude_parser.ClaudeParser)
    p.user_submitted = True
    assert 'sent you this content herself' in p._role_header()
    assert 'kid-related emails' not in p._role_header()
    p.user_submitted = False
    assert 'kid-related emails' in p._role_header()


# ===========================================================================
# Non-kid photo content (founder copy 2026-07-26): be honest that it looks
# off-domain and hand her the override — never the false "couldn't find a
# date or to-do".
# ===========================================================================

DINNER_OCR = (
    "My Tuesday dinner was cancelled if it's better to swap instead of Wed?\n"
    "Yea! Let's do it")


def test_non_kid_photo_asks_the_honest_question(temp_db):
    """The founder's dinner screenshot: items found, no kid signal ->
    her copy, not 'nothing found'."""
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', DINNER_OCR,
        {'events': [{'title': 'Dinner with Sara', 'date': FUTURE_DATE,
                     'child': ''}], 'action_items': []})
    assert result['status'] == 'not_kid_asked'
    assert "doesn't look kid-related" in sink.bodies[0]
    assert sms_inbound.REPLY_NOTHING_FOUND not in sink.bodies


def test_non_kid_photo_yes_commits(temp_db):
    """'Just say the word' — an affirmation commits the parked dinner."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [{'title': 'Dinner with Sara',
                                      'date': FUTURE_DATE, 'child': ''}],
                          'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, message_sid='SMdinner',
                media_url='https://mcs.us1.twilio.com/Content/ME9',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink(),
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: DINNER_OCR)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='sure', message_sid='SMword'), temp_db, send_sms=sink)
    assert result['status'] == 'yes_added'
    assert 'Dinner with Sara' in sink.bodies[0]


def test_non_kid_dateless_photo_asks_for_the_date_too(temp_db):
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', DINNER_OCR,
        {'events': [{'title': 'Dinner with Sara', 'date': '', 'child': ''}],
         'action_items': []})
    assert result['status'] == 'not_kid_asked'
    body = sink.bodies[0]
    assert "doesn't look kid-related" in body
    assert 'date' in body.lower()


def test_kid_named_photo_skips_the_question(temp_db):
    """A photo mentioning a registered kid never gets the not-kid ask."""
    uid = _opted_in_user(temp_db)
    temp_db.add_child(user_id=uid, name='Jack')
    parser = _FakeParser({'events': [{'title': 'Trampoline party',
                                      'date': '2026-08-02', 'child': ''}],
                          'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='', num_media=1,
                media_url='https://mcs.us1.twilio.com/Content/ME8',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink,
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: "Jack's invited to a trampoline party Aug 2")
    assert result['status'] != 'not_kid_asked'


def test_typed_text_never_gets_the_not_kid_question(temp_db):
    """Founder ruling 2026-07-25 preserved: typed words are her intent."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [{'title': 'Dinner with Sara',
                                      'date': FUTURE_DATE, 'child': ''}],
                          'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='dinner with sara July 28'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] != 'not_kid_asked'
    assert not any("kid-related" in b for b in sink.bodies)


# ===========================================================================
# The bake-sale note (founder test 2026-07-27): "Monday - bring cupcakes /
# Tuesday - bring brownies". Two to-dos whose days are IN the note. The
# reply must propose BOTH with DISTINCT days; one YES commits both.
# ===========================================================================

BAKE_SALE_OCR = (
    "Bake sale - ethical culture\n"
    "Monday - bring cupcakes\n"
    "Tuesday- bring brownies")

def _bake_sale_parsed():
    """Fresh copy per test — _resolve_item_weekdays stamps dates onto the
    dict it's given, so sharing one module-level dict poisons later tests."""
    return {
        'events': [],
        'action_items': [
            {'task': 'Bring cupcakes for Ethical Culture bake sale',
             'deadline': '', 'urgency': 'normal'},
            {'task': 'Bring brownies for Ethical Culture bake sale',
             'deadline': '', 'urgency': 'normal'},
        ],
    }


def test_bake_sale_note_proposes_both_items_with_distinct_days(temp_db):
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', BAKE_SALE_OCR,
        _bake_sale_parsed())
    assert result['status'] == 'confirm_asked'
    body = sink.bodies[0]
    assert '2 things' in body
    assert 'cupcakes' in body
    assert 'brownies' in body
    assert 'What date should I use?' not in body
    # Distinct weekdays resolved from the note's own lines.
    assert 'Mon' in body and 'Tue' in body


def test_bake_sale_yes_commits_both_with_their_own_dates(temp_db):
    _opted_in_user(temp_db)
    import json as _j
    parser = _FakeParser(_bake_sale_parsed())
    sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, message_sid='SMbake',
                media_url='https://mcs.us1.twilio.com/Content/ME7',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink(),
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: BAKE_SALE_OCR)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='YES', message_sid='SMbakeyes'), temp_db,
        send_sms=sink)
    assert result['status'] == 'yes_added'
    with temp_db._connection() as conn:
        rows = conn.execute(
            "SELECT task, deadline FROM action_items ORDER BY task"
        ).fetchall()
    assert len(rows) == 2
    deadlines = {r[0]: r[1] for r in rows}
    cup = next(v for k, v in deadlines.items() if 'cupcakes' in k)
    brown = next(v for k, v in deadlines.items() if 'brownies' in k)
    assert cup and brown and cup != brown   # DISTINCT days, both real


def test_multi_blank_date_reply_bounces_instead_of_sweeping(temp_db):
    """A single 'Monday' reply to a two-blank payload must not stamp both."""
    _opted_in_user(temp_db)
    import json as _j
    # Park a payload with two dateless items and NO weekday lines to
    # resolve (so blanks survive parking).
    parser = _FakeParser(_j.loads(_j.dumps({
        'events': [],
        'action_items': [
            {'task': 'Bring cupcakes', 'deadline': '', 'urgency': 'normal'},
            {'task': 'Bring brownies', 'deadline': '', 'urgency': 'normal'},
        ]})))
    sms_inbound.process_inbound_sms(
        _params(body='cupcakes and brownies for the bake sale',
                message_sid='SMblank2'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Monday', message_sid='SMmon'), temp_db, send_sms=sink)
    assert result['status'] == 'date_reply_ambiguous'
    assert 'not sure' in sink.bodies[0]
    # Nothing committed.
    with temp_db._connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0]
    assert n == 0


def test_bake_sale_single_line_ocr_still_resolves_distinct_days(temp_db):
    """OCR sometimes flattens the note to ONE line. Weekday segmentation
    must still give each item its own day (2026-07-27 retry failure)."""
    flat_ocr = ("Bake sale - ethical culture Monday - bring cupcakes "
                "Tuesday- bring brownies")
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', flat_ocr, _bake_sale_parsed())
    assert result['status'] == 'confirm_asked'
    body = sink.bodies[0]
    assert '2 things' in body
    assert 'Mon' in body and 'Tue' in body


def test_weekday_segments_splitter():
    segs = sms_inbound._weekday_segments(
        'Bake sale Monday - cupcakes Tuesday- brownies')
    assert len(segs) == 2
    assert 'cupcakes' in segs[0] and 'Monday' in segs[0]
    assert 'brownies' in segs[1] and 'Tuesday' in segs[1]
    # Newline structure with one weekday per line passes through.
    segs2 = sms_inbound._weekday_segments('a\nMonday - x\nTuesday - y')
    assert segs2 == ['a', 'Monday - x', 'Tuesday - y']


def test_reply_never_contains_an_em_dash(temp_db):
    """House rule: no em-dashes in customer copy. Parser titles carry them
    (founder screenshot 2026-07-27: 'Ethical Culture Fieldston School —
    Bring Brownies'), so the reply chokepoint scrubs."""
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', BAKE_SALE_OCR,
        {'events': [], 'action_items': [
            {'task': 'Bake Sale at Ethical Culture — Bring Brownies',
             'deadline': '2026-07-28', 'urgency': 'normal'}]})
    assert sink.bodies
    for b in sink.bodies:
        assert '—' not in b and '–' not in b


def test_whats_waiting_question_lists_the_pending_items(temp_db):
    """'What are the 2 more?' is about OUR last message — answer it from
    local state, never 'I can't answer questions yet' (founder
    2026-07-27)."""
    _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Bring cupcakes', 'deadline': '', 'urgency': 'normal'}]})
    sms_inbound.process_inbound_sms(
        _params(body='cupcakes for the bake sale', message_sid='SMpark9'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='What are the 2 more?', message_sid='SMask9'),
        temp_db, send_sms=sink)
    assert result['status'] == 'listed_pending'
    assert 'Bring cupcakes' in sink.bodies[0]
    assert sms_inbound.REPLY_QUESTION not in sink.bodies


def test_other_questions_still_get_coming_soon(temp_db):
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='where is soccer practice?'), temp_db,
        parser_factory=lambda u, d: _FakeParser({'events': [],
                                                 'action_items': []}),
        send_sms=sink)
    assert result['status'] == 'question_deferred'


def test_cross_bucket_restatements_collapse(temp_db):
    """The '4 things' bug: the parser emitted each thing twice (action_item
    + items_to_bring). Two lines in must be two items out."""
    result, sink, _ = _run(
        temp_db, 'convo_early_dismissal.png', BAKE_SALE_OCR,
        {'events': [],
         'action_items': [
             {'task': 'Bring cupcakes for Ethical Culture bake sale',
              'deadline': '', 'urgency': 'normal'},
             {'task': 'Bring brownies for Ethical Culture bake sale',
              'deadline': '', 'urgency': 'normal'}],
         'items_to_bring': [
             {'item': 'Cupcakes', 'deadline': ''},
             {'item': 'Brownies', 'deadline': ''}]})
    body = sink.bodies[0]
    assert '2 things' in body, body
    assert 'plus' not in body.lower()
    assert 'Mon' in body and 'Tue' in body


def test_collapse_keeps_genuinely_distinct_items():
    parsed = {
        'events': [], 'schedule_changes': [],
        'action_items': [{'task': 'Bring cupcakes', 'deadline': '2026-07-27'}],
        'items_to_bring': [{'item': 'Swim goggles', 'deadline': '2026-07-27'}],
    }
    dropped = sms_inbound._collapse_cross_bucket_dupes(parsed)
    assert dropped == 0
    assert len(parsed['action_items']) == 1
    assert len(parsed['items_to_bring']) == 1


def test_collapse_never_merges_two_items_in_one_bucket():
    """Two real to-dos in the same bucket are never collapsed, even when
    one's words are a subset of the other's."""
    parsed = {'events': [], 'schedule_changes': [], 'items_to_bring': [],
              'action_items': [
                  {'task': 'Bring cupcakes', 'deadline': ''},
                  {'task': 'Bring cupcakes and napkins for the bake sale',
                   'deadline': ''}]}
    assert sms_inbound._collapse_cross_bucket_dupes(parsed) == 0
    assert len(parsed['action_items']) == 2


def test_collapse_respects_conflicting_dates():
    """Same words, DIFFERENT dates = two real occurrences, not a dupe."""
    parsed = {'events': [], 'schedule_changes': [],
              'action_items': [{'task': 'Bring cupcakes for the bake sale',
                                'deadline': '2026-07-27'}],
              'items_to_bring': [{'item': 'Cupcakes',
                                  'deadline': '2026-08-04'}]}
    assert sms_inbound._collapse_cross_bucket_dupes(parsed) == 0


def test_multi_item_ask_persists_nothing_until_yes(temp_db):
    """Founder process check 2026-07-27: when we SAY 'Reply YES to add
    them', nothing may be in the digest yet."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [
            {'task': 'Bring cupcakes for the bake sale', 'deadline': '',
             'urgency': 'normal'},
            {'task': 'Bring brownies for the bake sale', 'deadline': '',
             'urgency': 'normal'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, message_sid='SMproc',
                media_url='https://mcs.us1.twilio.com/Content/MEp',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink,
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: BAKE_SALE_OCR)
    assert result['status'] == 'confirm_asked'
    assert 'Reply YES' in sink.bodies[0]
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 0, 'items landed in the digest before YES'
    # And YES then commits exactly those two.
    sms_inbound.process_inbound_sms(
        _params(body='YES', message_sid='SMprocyes'), temp_db,
        send_sms=_SmsSink())
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 2


def test_event_and_its_schedule_change_collapse(temp_db):
    """Founder screenshot 2026-07-27 (carpool thread): the same practice
    came back as an event AND a schedule_change AND a real to-do, so the
    reply said the same thing three times. The pair collapses; the shin
    guards survive as a genuinely separate item."""
    parsed = {
        'events': [{'title': 'Soccer Practice, Riverside Field 4',
                    'date': '2026-07-30', 'child': ''}],
        'schedule_changes': [
            {'change': 'Soccer practice moved from usual day to Thursday',
             'date': '2026-07-30', 'child': ''}],
        'action_items': [
            {'task': 'Get shin guards ready for soccer',
             'deadline': '2026-07-30', 'urgency': 'normal'}],
    }
    dropped = sms_inbound._collapse_cross_bucket_dupes(parsed)
    assert dropped == 1
    remaining = (len(parsed['events']) + len(parsed['schedule_changes'])
                 + len(parsed['action_items']))
    assert remaining == 2
    assert parsed['action_items'], 'the shin guards must survive'


def test_event_and_schedule_change_on_different_dates_both_survive():
    """Two soccer entries on DIFFERENT days are two occurrences."""
    parsed = {
        'events': [{'title': 'Soccer practice', 'date': '2026-07-30'}],
        'schedule_changes': [{'change': 'Soccer practice moved to Friday',
                              'date': '2026-07-31'}],
        'action_items': [], 'items_to_bring': [],
    }
    assert sms_inbound._collapse_cross_bucket_dupes(parsed) == 0


def test_weakly_related_items_on_same_date_both_survive():
    """One shared word is not a restatement."""
    parsed = {
        'events': [{'title': 'Soccer practice at Riverside',
                    'date': '2026-07-30'}],
        'schedule_changes': [{'change': 'Early dismissal for conferences',
                              'date': '2026-07-30'}],
        'action_items': [], 'items_to_bring': [],
    }
    assert sms_inbound._collapse_cross_bucket_dupes(parsed) == 0


# ===========================================================================
# Time + no-double-date (founder 2026-07-27: "Why is the date said twice?
# What about the time change?")
# ===========================================================================

def test_schedule_change_shows_the_new_time():
    parsed = {'events': [], 'action_items': [], 'items_to_bring': [],
              'schedule_changes': [{
                  'change': 'Soccer practice moved from usual day to Thursday',
                  'date': '2026-07-30', 'new_time': '17:30'}]}
    out = sms_inbound._name_all(parsed)
    assert '5:30pm' in out
    # ...and the day is said ONCE.
    assert 'Thursday' not in out
    assert out.count('Thu') == 1


def test_event_time_inside_the_date_field_is_shown():
    """The events schema is 'YYYY-MM-DD or YYYY-MM-DD HH:MM'."""
    assert sms_inbound._friendly_date('2026-07-30 17:30') == \
        'Thu Jul 30, 5:30pm'
    assert sms_inbound._friendly_date('2026-07-30') == 'Thu Jul 30'


def test_friendly_time_forms():
    assert sms_inbound._friendly_time('17:00') == '5pm'
    assert sms_inbound._friendly_time('09:15') == '9:15am'
    assert sms_inbound._friendly_time('12:00') == '12pm'
    assert sms_inbound._friendly_time('00:30') == '12:30am'
    assert sms_inbound._friendly_time('nonsense') == ''


def test_strip_trailing_when_keeps_real_titles():
    """A day word that IS the event's name must survive."""
    keep = ('Pajama Day', 'Crazy Hair Day', 'Bring cupcakes',
            'Sunday School registration')
    for t in keep:
        assert sms_inbound._strip_trailing_when(t) == (t, ''), t
    # Trailing references go, and a 'to' connector is reported back so the
    # caller can re-attach the date on the right side.
    assert sms_inbound._strip_trailing_when(
        'Soccer practice moved to Thursday') == ('Soccer practice moved', 'to')
    assert sms_inbound._strip_trailing_when(
        'Return library books tomorrow') == ('Return library books', '')
    assert sms_inbound._strip_trailing_when(
        'Pack swim bag on Friday') == ('Pack swim bag', '')


def test_moved_to_reads_unambiguously():
    """Founder 2026-07-27: 'moved from usual day Thu Jul 30, 5:30pm'
    sounded like Thursday was the OLD day. Keep the 'to'."""
    parsed = {'events': [], 'action_items': [], 'items_to_bring': [],
              'schedule_changes': [{
                  'change': 'Soccer practice moved from usual day to Thursday',
                  'date': '2026-07-30', 'new_time': '17:30'}]}
    out = sms_inbound._name_all(parsed)
    assert out == 'Soccer practice moved to Thu Jul 30, 5:30pm'
    assert 'usual day' not in out


# ===========================================================================
# "Which kid?" (founder 2026-07-28). Unlike the confirm-ask we removed, this
# buys information we cannot derive — and it never blocks: the item is
# already committed when the question is appended.
# ===========================================================================

def _kids(temp_db, uid, *names):
    for n in names:
        temp_db.add_child(user_id=uid, name=n)


def test_single_kid_household_autofills_instead_of_asking(temp_db):
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Mia')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-07-29',
         'child': ''}]})
    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='remind me to send in the field trip form Wednesday'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink)
    assert 'Which kid' not in sink.bodies[0]
    with temp_db._connection() as conn:
        kid = conn.execute(
            "SELECT child_name FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert kid == 'Mia'


def test_two_kid_household_asks_after_committing(temp_db):
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-07-29',
         'child': ''}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='remind me to send in the field trip form Wednesday'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'added'          # committed, not blocked
    body = sink.bodies[0]
    assert 'Got it. Added:' in body
    assert 'Which kid? Reply Jack, Lucie, or both.' in body
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 1, 'the item must already be saved'


def test_replying_with_a_kid_name_attributes_it(temp_db):
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-07-29',
         'child': ''}]})
    sms_inbound.process_inbound_sms(
        _params(body='field trip form Wednesday', message_sid='SMkid1'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Jack', message_sid='SMkid2'), temp_db, send_sms=sink)
    assert result['status'] == 'kid_attributed'
    assert "that's Jack" in sink.bodies[0]
    with temp_db._connection() as conn:
        kid = conn.execute(
            "SELECT child_name FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert kid == 'Jack'


def test_replying_both_kids_attributes_to_every_registered_kid(temp_db):
    """Founder incident 2026-08-02: replying 'Both kids' to 'Which kid?
    Reply Jack or Lucie.' was silently dropped -- the item stayed
    unattributed forever because _match_kid_reply had no concept of
    'both'. Assign to every registered kid, comma-joined, same
    convention the digest already uses for multi-kid items from email."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-07-29',
         'child': ''}]})
    sms_inbound.process_inbound_sms(
        _params(body='field trip form Wednesday', message_sid='SMboth1'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Both kids', message_sid='SMboth2'), temp_db,
        send_sms=sink)
    assert result['status'] == 'kid_attributed'
    assert "that's Jack and Lucie" in sink.bodies[0]
    with temp_db._connection() as conn:
        kid = conn.execute(
            "SELECT child_name FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert kid == 'Jack,Lucie'


def test_all_kids_phrase_variants_all_attribute_to_everyone(temp_db):
    kids = ['Jack', 'Lucie']
    for phrase in ('both', 'Both kids', 'all of them', 'ALL', 'everyone',
                   'every kid', 'them both', 'the kids'):
        assert sms_inbound._match_kid_reply(phrase, kids) == 'Jack,Lucie'


# ---------------------------------------------------------------------------
# Free-text correction (Bug B, 2026-08-02, flag-gated) -----------------------
# ---------------------------------------------------------------------------

def _mint_one_event(temp_db, uid, body='Sunday, October 4th. Save the date!',
                    message_sid='SMcorr1', title='Tie-Dye Day / One More '
                    'Day of Camp', date='2026-10-04'):
    """Land one SMS-sourced event, the shape the correction path scopes to.
    Body text must actually carry the date (mirroring a real flyer's OCR
    text) so the grounding gate commits it directly instead of parking it
    behind a 'Reply YES' confirm-hold."""
    parser = _FakeParser({'events': [
        {'title': title, 'date': date, 'child': ''}], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body=body, message_sid=message_sid), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())


def test_freetext_correction_is_off_by_default(temp_db, monkeypatch):
    """The flag defaults off: a correction-shaped reply must fall through
    to today's (imperfect but unchanged) fresh-parse behavior, never touch
    _classify_correction at all."""
    monkeypatch.delenv('SMS_FREETEXT_CORRECTION_ENABLED', raising=False)
    uid = _opted_in_user(temp_db)
    _mint_one_event(temp_db, uid)
    called = []
    monkeypatch.setattr(sms_inbound, '_classify_correction',
                        lambda *a, **k: called.append(1) or {'action': 'none'})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body="ignore tie dye day, it's just called X",
               message_sid='SMcorr2'), temp_db, send_sms=sink)
    assert not called
    assert result['status'] not in ('corrected_rename', 'corrected_remove')


def test_freetext_correction_renames_the_recent_item(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_FREETEXT_CORRECTION_ENABLED', '1')
    uid = _opted_in_user(temp_db)
    _mint_one_event(temp_db, uid)
    monkeypatch.setattr(
        sms_inbound, '_classify_correction',
        lambda *a, **k: {'action': 'rename',
                         'new_title': 'One More Day of Camp'})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body="it's not tie dye day, it's just called One More Day "
               "of Camp", message_sid='SMcorr3'), temp_db, send_sms=sink)
    assert result['status'] == 'corrected_rename'
    assert 'One More Day of Camp' in sink.bodies[0]
    with temp_db._connection() as conn:
        title = conn.execute(
            "SELECT title FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert title == 'One More Day of Camp'


def test_freetext_correction_remove_hides_not_deletes(temp_db, monkeypatch):
    monkeypatch.setenv('SMS_FREETEXT_CORRECTION_ENABLED', '1')
    uid = _opted_in_user(temp_db)
    _mint_one_event(temp_db, uid)
    monkeypatch.setattr(sms_inbound, '_classify_correction',
                        lambda *a, **k: {'action': 'remove'})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='remove that, it was wrong', message_sid='SMcorr4'),
        temp_db, send_sms=sink)
    assert result['status'] == 'corrected_remove'
    assert 'removed' in sink.bodies[0].lower()
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT hidden_at, hidden_reason FROM pending_events "
            "WHERE user_id = ?", (uid,)).fetchone()
    assert row[0] is not None                      # hidden, not deleted
    assert row[1] == 'user_correction'


def test_freetext_correction_none_falls_through_to_fresh_parse(
        temp_db, monkeypatch):
    monkeypatch.setenv('SMS_FREETEXT_CORRECTION_ENABLED', '1')
    uid = _opted_in_user(temp_db)
    _mint_one_event(temp_db, uid)
    monkeypatch.setattr(sms_inbound, '_classify_correction',
                        lambda *a, **k: {'action': 'none'})
    parser = _FakeParser({'events': [], 'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='something unrelated entirely', message_sid='SMcorr5'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] not in ('corrected_rename', 'corrected_remove')


def test_freetext_correction_respects_the_freshness_window(
        temp_db, monkeypatch):
    """A correction-shaped reply arriving long after the item it might be
    about must NOT reattribute -- only something texted moments ago is
    plausibly a correction to it."""
    monkeypatch.setenv('SMS_FREETEXT_CORRECTION_ENABLED', '1')
    uid = _opted_in_user(temp_db)
    _mint_one_event(temp_db, uid)
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE pending_events SET created_at = datetime('now', "
            "'-2 hours') WHERE user_id = ?", (uid,))
    called = []
    monkeypatch.setattr(
        sms_inbound, '_classify_correction',
        lambda *a, **k: called.append(1) or {'action': 'remove'})
    sms_inbound.process_inbound_sms(
        _params(body='remove that', message_sid='SMcorr6'), temp_db,
        send_sms=_SmsSink())
    assert not called


def test_correction_candidate_gate_rejects_long_messages():
    assert sms_inbound._looks_like_correction_candidate('remove that') is True
    assert sms_inbound._looks_like_correction_candidate('') is False
    assert sms_inbound._looks_like_correction_candidate('x' * 201) is False
    assert sms_inbound._looks_like_correction_candidate('x' * 200) is True


def test_ignoring_the_kid_question_costs_nothing(temp_db):
    """It never blocks: the item stays saved, just without a kid."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-07-29',
         'child': ''}]})
    sms_inbound.process_inbound_sms(
        _params(body='field trip form Wednesday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT task, child_name FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()
    assert row[0] == 'Send in the field trip form'
    assert not row[1]


def test_a_non_kid_word_is_not_treated_as_attribution(temp_db):
    _opted_in_user(temp_db)
    assert sms_inbound._match_kid_reply('Jack', ['Jack', 'Lucie']) == 'Jack'
    assert sms_inbound._match_kid_reply("it's Lucie", ['Jack', 'Lucie']) \
        == 'Lucie'
    assert sms_inbound._match_kid_reply('Monday', ['Jack', 'Lucie']) is None
    assert sms_inbound._match_kid_reply(
        'remind me to call Jack the plumber', ['Jack']) is None


def test_no_question_when_the_parser_already_named_a_kid(temp_db):
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-07-29',
         'child': 'Jack'}]})
    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='field trip form for Jack Wednesday'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=sink)
    assert 'Which kid' not in sink.bodies[0]


# ===========================================================================
# First-principles reply rewrite (founder 2026-07-28: "everything before
# asking which kid is still very low quality. The ... and picking those 2
# random dates"). A text is a SENTENCE, not truncated database rows.
# ===========================================================================

def test_reply_is_chronological():
    """Aug 14 before Aug 3 is why the dates read as random."""
    parsed = {'events': [{'title': 'Last Day of Camp', 'date': '2026-08-14'}],
              'schedule_changes': [], 'items_to_bring': [],
              'action_items': [{'task': 'Return the medication form',
                                'deadline': '2026-08-03'}]}
    out = sms_inbound._name_all(parsed, 'America/New_York')
    assert out.index('Aug 3') < out.index('Aug 14')


def test_reply_never_contains_an_ellipsis():
    parsed = {'events': [], 'schedule_changes': [], 'items_to_bring': [],
              'action_items': [{
                  'task': 'Return completed medication form to Riverside '
                          'Day Camp (required for overnight attendance)',
                  'deadline': '2026-08-03'}]}
    out = sms_inbound._name_all(parsed, 'America/New_York')
    assert '...' not in out
    assert '…' not in out
    assert out == 'Return completed medication form Mon Aug 3'


def test_appended_venue_is_dropped_but_event_names_survive():
    """'Last Day of Camp - Riverside Day Camp' repeats the camp she just
    sent us. But 'Back to School Night' is a NAME, not a venue."""
    assert sms_inbound._sms_phrase(
        'Last Day of Camp - Riverside Day Camp') == 'Last Day of Camp'
    assert sms_inbound._sms_phrase(
        'Back to School Night') == 'Back to School Night'
    assert sms_inbound._sms_phrase(
        'Sign up for Before School Music') == 'Sign up for Before School Music'


def test_shared_context_is_said_once():
    parsed = {'events': [], 'schedule_changes': [], 'items_to_bring': [],
              'action_items': [
                  {'task': 'Bring cupcakes for Ethical Culture bake sale',
                   'deadline': '2026-07-27'},
                  {'task': 'Bring brownies for Ethical Culture bake sale',
                   'deadline': '2026-07-28'}]}
    out = sms_inbound._name_all(parsed, 'America/New_York')
    assert out.count('Ethical Culture bake sale') == 1
    assert out == ('Bring cupcakes Mon Jul 27, Bring brownies Tue Jul 28 '
                   'for Ethical Culture bake sale')


def test_bare_noun_context_is_not_appended_as_a_dangling_tail():
    """'Riverside Day Camp' can't be tacked on the end of a sentence, and
    stripping it must not leave a dangling 'to'."""
    parsed = {'events': [], 'schedule_changes': [], 'items_to_bring': [],
              'action_items': [
                  {'task': 'Return the form to Riverside Day Camp',
                   'deadline': '2026-08-03'},
                  {'task': 'Pack the trunk for Riverside Day Camp',
                   'deadline': '2026-08-04'}]}
    out = sms_inbound._name_all(parsed, 'America/New_York')
    assert not out.rstrip('.').endswith('to')
    assert not out.rstrip('.').endswith('for')


def test_undated_items_sort_last():
    parsed = {'events': [{'title': 'Field trip', 'date': '2026-08-14'}],
              'schedule_changes': [], 'items_to_bring': [],
              'action_items': [{'task': 'Buy a red folder', 'deadline': ''}]}
    out = sms_inbound._name_all(parsed, 'America/New_York')
    assert out.index('Field trip') < out.index('Buy a red folder')


# ---- long lists: confirm the count, don't recite (founder 2026-07-28) ------

def test_long_list_summarizes_instead_of_reciting():
    """An EVENT always leads over an action item, even one with an earlier
    date (founder incident 2026-08-02: pure soonest-date-wins named an
    Oct 16 order-form deadline ahead of the Oct 17 Fall Harvest Festival it
    was actually about -- an event is stronger proof of correct capture
    than an administrative deadline). Was 'Mon Aug 3' (the action item)
    before that fix; now the soonest EVENT leads."""
    parsed = {'events': [
        {'title': 'Visiting Day - Riverside Day Camp', 'date': '2026-08-09'},
        {'title': 'Color War - Riverside Day Camp', 'date': '2026-08-11'},
        {'title': 'Last Day of Camp - Riverside Day Camp',
         'date': '2026-08-14'}],
        'action_items': [{'task': 'Return the medication form',
                          'deadline': '2026-08-03'}],
        'schedule_changes': [], 'items_to_bring': []}
    body = sms_inbound._added_reply(parsed, 'America/New_York')
    assert 'added 4 things' in body
    assert 'Visiting Day' in body
    assert 'Color War' not in body
    assert len(body) <= 160


def test_short_list_still_names_every_item():
    parsed = {'events': [], 'schedule_changes': [], 'items_to_bring': [],
              'action_items': [
                  {'task': 'Bring cupcakes', 'deadline': '2026-07-27'},
                  {'task': 'Bring brownies', 'deadline': '2026-07-28'}]}
    body = sms_inbound._added_reply(parsed, 'America/New_York')
    assert 'cupcakes' in body and 'brownies' in body
    assert 'things' not in body


# ---------------------------------------------------------------------------
# Holistic scenario sweep, 2026-08-03 (founder: "think about various
# scenarios a parent would experience... fix it before it's flagged").
# Each test below is a distinct real-world shape an SMS/photo capture can
# take; together they pin the three defect classes found in the Fall
# Harvest Festival incident (event deleted by over-eager dedup, wrong lead
# item, inflated count) against every plausible variant, not just the one
# screenshot that surfaced them.
# ---------------------------------------------------------------------------

def test_lead_selection_falls_back_when_there_are_no_events_at_all():
    """An events-free batch (just to-dos) must still pick a sensible lead
    -- the event-priority rule must never leave 'First up' empty just
    because there happen to be no events this time."""
    parsed = {'events': [], 'schedule_changes': [], 'items_to_bring': [],
              'action_items': [
                  {'task': 'Return the medication form',
                   'deadline': '2026-08-03'},
                  {'task': 'Pay the balance', 'deadline': '2026-08-05'},
                  {'task': 'RSVP for the trip', 'deadline': '2026-08-01'},
                  {'task': 'Sign the waiver', 'deadline': '2026-08-10'}]}
    body = sms_inbound._added_reply(parsed, 'America/New_York')
    assert 'added 4 things' in body
    assert 'Sign the waiver' not in body
    assert 'RSVP for the trip' in body    # soonest deadline, Aug 1


def test_lead_selection_picks_soonest_among_multiple_events():
    """All-events batch: lead is the earliest event, not just any event."""
    parsed = {'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
              'events': [
                  {'title': 'Color War', 'date': '2026-08-11'},
                  {'title': 'Visiting Day', 'date': '2026-08-09'},
                  {'title': 'Last Day of Camp', 'date': '2026-08-14'},
                  {'title': 'Talent Show', 'date': '2026-08-12'}]}
    body = sms_inbound._added_reply(parsed, 'America/New_York')
    assert 'Visiting Day' in body
    assert 'Color War' not in body and 'Talent Show' not in body


def test_event_survives_when_an_unrelated_action_item_mentions_its_name():
    """Generalizes the Fall Harvest Festival incident beyond that one
    flyer: ANY event whose name is echoed inside a longer, genuinely
    different action item must survive the collapse."""
    parsed = {
        'events': [{'title': 'Back to School Night', 'date': '2026-09-10'}],
        'action_items': [
            {'task': 'Buy a folder and pencils for Back to School Night '
                     'sign-in table', 'deadline': '2026-09-10'}],
        'schedule_changes': [], 'items_to_bring': [],
    }
    dropped = sms_inbound._collapse_cross_bucket_dupes(parsed)
    assert dropped == 0
    assert len(parsed['events']) == 1
    assert parsed['events'][0]['title'] == 'Back to School Night'


def test_high_urgency_deadline_still_loses_the_lead_to_a_low_stakes_event():
    """Documents a deliberate, known tradeoff (not a bug): once a batch is
    big enough to summarize (>3 items), an EVENT always leads over an
    action item for 'first up', even a high-urgency one. A parent who
    wants to be sure a MEDICATION FORM specifically isn't missed still
    sees it named in the digest -- it just isn't the headline of the
    confirmation text. If this tradeoff ever needs revisiting (e.g.
    urgency-aware lead selection), this test is where that design
    conversation should start. (With <=3 items every one is named
    individually and this tradeoff doesn't arise -- see
    test_short_list_still_names_every_item.)"""
    parsed = {
        'events': [{'title': 'Visiting Day', 'date': '2026-08-09'}],
        'action_items': [
            {'task': 'Submit signed medication form', 'deadline': '2026-08-03',
             'urgency': 'high'},
            {'task': 'Pack sunscreen', 'deadline': '2026-08-08',
             'urgency': 'low'},
            {'task': 'RSVP headcount', 'deadline': '2026-08-07',
             'urgency': 'low'}],
        'schedule_changes': [], 'items_to_bring': [],
    }
    body = sms_inbound._added_reply(parsed, 'America/New_York')
    assert 'added 4 things' in body
    assert 'Visiting Day' in body
    assert 'medication form' not in body.lower()


def test_count_override_never_exceeds_or_understates_what_actually_landed():
    """Direct unit coverage of the n_override plumbing: the displayed
    count must be whatever the DB truly stored, regardless of how many
    items the pre-insert dict still lists."""
    parsed = {'events': [
        {'title': 'A', 'date': '2026-08-09'}, {'title': 'B', 'date': '2026-08-10'},
        {'title': 'C', 'date': '2026-08-11'}, {'title': 'D', 'date': '2026-08-12'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    body = sms_inbound._added_reply(parsed, 'America/New_York', n_override=2)
    assert 'added 2 things' in body
    assert 'added 4 things' not in body


def test_yes_confirm_path_also_reports_the_true_stored_count(temp_db):
    """The count fix must apply on the YES-confirm branch too, not just
    the direct-commit branch -- a held multi-item batch where the DB's
    own fuzzy dedup silently absorbs one item into another must still
    report an accurate count once she replies YES."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({
        'events': [],
        'action_items': [
            {'task': 'Submit picture retake order form',
             'deadline': '2026-10-16', 'urgency': 'medium'},
            {'task': 'Submit picture retake order form if your child '
                     'wants a redo', 'deadline': '2026-10-16',
             'urgency': 'medium'},
            {'task': 'Sign up for the bake sale', 'deadline': '2026-08-01',
             'urgency': 'low'}]})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, message_sid='SMyesdup',
                media_url='https://mcs.us1.twilio.com/Content/MEyd',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink,
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: BAKE_SALE_OCR)
    assert result['status'] == 'confirm_asked'
    yes_sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body='YES', message_sid='SMyesdupconfirm'), temp_db,
        send_sms=yes_sink)
    reply = yes_sink.bodies[0]
    with temp_db._connection() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert n == 2, f'the near-duplicate must be absorbed, not double-stored: {n}'
    if 'things' in reply:
        assert 'added 2 things' in reply, reply
    else:
        assert reply.count('Submit picture retake order form') <= 1, reply


def test_fall_harvest_festival_incident_end_to_end(temp_db):
    """The frozen regression for the exact founder capture (2026-08-02,
    WhatsApp screenshot forwarded via SMS). Pins all three defects at
    once: the event must survive collapse, the count must match what's
    truly in the digest, and the event must lead -- not the Oct 16
    order-form deadline."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    body = (
        "Priya Patel\n\nLINCOLN ELEMENTARY PTA\nFall Harvest Festival\n"
        "Saturday, October 17th\n4:00 - 6:30 PM - School Yard\n\n"
        "Hi all! Flyer went home in backpacks today. Bring the kids Sat "
        "Oct 17, 4-6:30pm - pumpkin decorating, cake walk, food trucks. "
        "They still need 3 volunteers for the dunk tank 3-4pm if "
        "anyone's free!\n\nPriya Patel\nAlso heads up - picture retake day "
        "got moved to that same week, Thurs Oct 22. Order forms are due "
        "the Friday before (Oct 16) if your kid wants a redo.")
    parsed = {
        'action_items': [
            {'child': 'Family', 'deadline': '2026-10-16',
             'task': 'Submit picture retake order form', 'urgency': 'medium'},
            {'child': 'Jack,Lucie', 'deadline': '2026-10-16',
             'task': 'Submit picture retake order form if your child '
                     'wants a redo', 'urgency': 'medium'},
            {'child': 'Jack,Lucie', 'deadline': '2026-10-17',
             'task': 'Sign up to volunteer for dunk tank (3-4 PM) at Fall '
                     'Harvest Festival if available - 2 slots still needed',
             'urgency': 'low'},
        ],
        'events': [
            {'all_day': False, 'child': 'Family', 'date': '2026-10-17',
             'title': 'Fall Harvest Festival'},
            {'all_day': False, 'child': 'Jack,Lucie', 'date': '2026-10-17',
             'title': "Dunk tank volunteer slot (Jack's dad)"},
            {'all_day': True, 'child': 'Family', 'date': '2026-10-22',
             'title': 'Picture retake day'},
        ],
        'schedule_changes': [
            {'change': 'Picture retake day moved to Thu Oct 22 (same week '
                      'as Fall Harvest Festival)', 'child': 'Family',
             'date': '2026-10-22', 'new_time': ''},
        ],
        'items_to_bring': [],
    }
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body=body, message_sid='SMfallharvest'), temp_db,
        parser_factory=lambda u, d: _FakeParser(parsed), send_sms=sink)
    assert result['status'] == 'added'
    reply = sink.bodies[0]

    with temp_db._connection() as conn:
        events = conn.execute(
            "SELECT title FROM pending_events WHERE user_id = ?",
            (uid,)).fetchall()
    titles = [e[0] for e in events]
    assert 'Fall Harvest Festival' in titles, (
        f"the actual event must survive -- got {titles}")
    assert 'Fall Harvest Festival' in reply, reply
    assert 'order form' not in reply.lower(), (
        f"the order-form deadline must not lead over the event: {reply}")


def test_extraction_bench_fails_when_dates_are_missing():
    """REPLACES a tautological test (consultant audit 2026-07-28).

    The old version asserted `'EXTRACT EVERY DATED ITEM' in header` — i.e.
    that the prompt contains a sentence I wrote, which can never fail for
    the reason that matters. The camp newsletter returned 2 of 4 dates
    three separate times with CI green.

    This asserts the BENCH's own contract instead: given a parser that
    returns only 2 of the 4 expected dates, the bench must report FAIL.
    The bench itself runs the real model server-side via
    /admin/sms/extraction-bench."""
    import sms_extraction_bench as bench

    class _Under:
        """Mimics the real failure: medication form + last day only."""
        def parse_emails(self, emails):
            return {'events': [{'title': 'Last Day of Camp',
                                'date': '2026-08-14'}],
                    'action_items': [{'task': 'Return medication form',
                                      'deadline': '2026-08-03'}],
                    'schedule_changes': [], 'items_to_bring': []}

    out = bench.run_bench({}, {'timezone': 'America/New_York'},
                          only='camp_newsletter_4_dates',
                          parser_factory=lambda u, d: _Under())
    assert out['verdict'] == 'FAIL'
    r = out['results'][0]
    assert r['passed'] is False
    assert r['missing_dates'] == ['2026-08-09', '2026-08-11']


def test_extraction_bench_passes_when_all_dates_present():
    import sms_extraction_bench as bench

    class _Complete:
        def parse_emails(self, emails):
            return {'events': [
                        {'title': 'Visiting Day', 'date': '2026-08-09'},
                        {'title': 'Color War', 'date': '2026-08-11'},
                        {'title': 'Last Day of Camp', 'date': '2026-08-14'}],
                    'action_items': [{'task': 'Return medication form',
                                      'deadline': '2026-08-03'}],
                    'schedule_changes': [], 'items_to_bring': []}

    out = bench.run_bench({}, {'timezone': 'America/New_York'},
                          only='camp_newsletter_4_dates',
                          parser_factory=lambda u, d: _Complete())
    assert out['verdict'] == 'PASS'
    assert out['results'][0]['missing_dates'] == []


def test_bench_cases_cover_the_real_founder_failures():
    """The frozen fixtures ARE her screenshots, not invented samples."""
    import sms_extraction_bench as bench
    names = {c['name'] for c in bench.CASES}
    assert 'camp_newsletter_4_dates' in names      # 2 of 4, three times
    assert 'spirit_week_5_days' in names           # five weekdays
    assert 'bake_sale_two_days' in names           # her typed note
    assert 'carpool_thread_time_change' in names   # conversation shape
    camp = next(c for c in bench.CASES
                if c['name'] == 'camp_newsletter_4_dates')
    assert len(camp['expect_dates']) == 4


# ===========================================================================
# UNDO — the escape hatch that makes "add everything" safe rather than
# presumptuous (founder 2026-07-28). Chosen over asking her to multi-select
# in a text: no numbered list to hold in her head, and no dead end if she
# never replies.
# ===========================================================================

def test_long_list_reply_offers_undo():
    parsed = {'events': [
        {'title': 'Visiting Day', 'date': '2026-08-09'},
        {'title': 'Color War', 'date': '2026-08-11'},
        {'title': 'Last Day of Camp', 'date': '2026-08-14'}],
        'action_items': [{'task': 'Return the medication form',
                          'deadline': '2026-08-03'}],
        'schedule_changes': [], 'items_to_bring': []}
    body = sms_inbound._added_reply(parsed, 'America/New_York')
    assert 'Reply UNDO to remove them.' in body
    assert len(body) <= 160


def test_undo_removes_the_last_batch(temp_db):
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({'events': [], 'schedule_changes': [],
                          'action_items': [
                              {'task': 'Bring cupcakes',
                               'deadline': '2026-07-27'},
                              {'task': 'Bring brownies',
                               'deadline': '2026-07-28'}]})
    sms_inbound.process_inbound_sms(
        _params(body='cupcakes Monday and brownies Tuesday',
                message_sid='SMundo1'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='UNDO', message_sid='SMundo2'), temp_db,
        send_sms=sink)
    assert result['status'] == 'undone'
    assert 'removed 2 things' in sink.bodies[0]
    # Recoverable HIDE, not a delete — provenance survives.
    with temp_db._connection() as conn:
        rows = conn.execute(
            "SELECT hidden_reason FROM action_items WHERE user_id = ?",
            (uid,)).fetchall()
    assert len(rows) == 2
    assert all(r[0] == 'user_undo' for r in rows)


def test_undo_with_nothing_to_remove_is_graceful(temp_db):
    _opted_in_user(temp_db)
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='undo'), temp_db, send_sms=sink)
    assert result['status'] == 'undo_nothing'
    assert 'Nothing to undo' in sink.bodies[0]


def test_undo_is_strict_about_what_counts(temp_db):
    """'undo the cupcakes one' must NOT nuke the batch — it flows through
    as a fresh message."""
    assert sms_inbound._is_undo('UNDO') is True
    assert sms_inbound._is_undo('undo that.') is True
    assert sms_inbound._is_undo('nevermind') is True
    assert sms_inbound._is_undo('undo the cupcakes one') is False
    assert sms_inbound._is_undo('can you undo that please') is False


def test_undo_only_touches_the_latest_source(temp_db):
    """A batch from an EARLIER message stays put."""
    uid = _opted_in_user(temp_db)
    first = _FakeParser({'events': [], 'schedule_changes': [],
                         'action_items': [{'task': 'Old item',
                                           'deadline': '2026-07-01'}]})
    sms_inbound.process_inbound_sms(
        _params(body='old item July 1', message_sid='SMold'), temp_db,
        parser_factory=lambda u, d: first, send_sms=_SmsSink())
    second = _FakeParser({'events': [], 'schedule_changes': [],
                          'action_items': [{'task': 'New item',
                                            'deadline': '2026-07-02'}]})
    sms_inbound.process_inbound_sms(
        _params(body='new item July 2', message_sid='SMnew'), temp_db,
        parser_factory=lambda u, d: second, send_sms=_SmsSink())
    sms_inbound.process_inbound_sms(
        _params(body='undo', message_sid='SMu'), temp_db,
        send_sms=_SmsSink())
    with temp_db._connection() as conn:
        rows = dict(conn.execute(
            "SELECT task, hidden_reason FROM action_items WHERE user_id = ?",
            (uid,)).fetchall())
    assert rows['Old item'] is None
    assert rows['New item'] == 'user_undo'


def test_banned_phrase_cannot_be_emitted_even_on_pathological_payloads():
    """'plus N more' is banned in EVERY surface (founder 2026-07-28). The
    _name_all overflow was the last live emitter; it now degrades to the
    approved count shape."""
    parsed = {'events': [{'title': f'Event {n}', 'date': f'2026-08-{n+1:02d}'}
                         for n in range(12)],
              'schedule_changes': [], 'items_to_bring': [],
              'action_items': []}
    out = sms_inbound._name_all(parsed, 'America/New_York')
    assert 'plus' not in out.lower()
    assert '12 things' in out
    assert not hasattr(sms_inbound, 'REPLY_ADDED_PLUS')


# ===========================================================================
# THE WORST BUG OF THE SESSION (founder 2026-07-30): "the last day of camp
# didn't make it into my digest. That is the worse possible mistake
# DailyNest can make - missing a date."
#
# It WAS extracted and WAS stored. An AI relevance judge then hid it with
# reason 'judge_relevance' -- a date she had personally photographed and
# texted in. The user_submitted exemption existed at the parser layer
# (camp narrowing, grade guards) and the render layer (LUP), but the judge
# was never given it.
#
# Worse, dedup then matched every re-send against that hidden row, so the
# item could never come back no matter how many times she sent it.
# ===========================================================================

def test_judge_never_relevance_drops_user_submitted_content():
    import judge_consumer as jc
    assert jc._is_user_submitted({'source_email_id': 'sms-MM123'}) is True
    assert jc._is_user_submitted({'gmail_id': 'fwd-abc'}) is True
    # A normal scanned email is still judged -- the exemption is scoped.
    assert jc._is_user_submitted({'source_email_id': '19fafa4a86744bab'}) \
        is False
    assert jc._is_user_submitted({}) is False
    assert jc._is_user_submitted(None) is False


def test_the_exact_hidden_row_would_now_be_exempt():
    """The real row from her account: 'Last Day of Camp - Riverside Day
    Camp', Aug 14, source sms-MM5a8956598c940b5b15569503, hidden
    judge_relevance."""
    import judge_consumer as jc
    row = {'event_id': 'e1',
           'title': 'Last Day of Camp - Riverside Day Camp',
           'start_time': '2026-08-14',
           'source_email_id': 'sms-MM5a8956598c940b5b15569503'}
    assert jc._is_user_submitted(row) is True


def test_judge_sweep_skips_user_submitted_rows(monkeypatch):
    """The sweep runs the SAME judge over STORED rows hours later, so
    exempting only the consumer would leave this path able to hide her own
    submissions after the fact."""
    import judge_sweep

    class _DB:
        def get_renderable_items_for_critic_sweep(self, uid, limit=None,
                                                  marker_col=None):
            return {'events': [{'event_id': 'e1', 'title': 'Last Day of Camp',
                                'start_time': '2026-08-14',
                                'source_email_id': 'sms-MM5a89'}],
                    'actions': []}

    called = {'judged': False}

    def _never(*a, **k):
        called['judged'] = True
        return {'relevance': 'drop'}

    summary = judge_sweep.sweep_user(
        _DB(), 'u1', user_email='p@example.com', judge_fn=_never,
        dry_run=True)
    assert called['judged'] is False, 'the judge must never see her own text'
    assert summary.get('skipped_user_submitted') == 1


# ---- the repair for rows already stuck hidden (Aug 14 incident) -----------

def test_unhide_repair_clears_our_guess_but_never_her_decision(temp_db):
    """Scope proof. The judge's hide on HER OWN submission is reversed;
    a row she dismissed herself is untouched; a hide on a normal scanned
    email is untouched."""
    import uuid as _uuid
    uid = temp_db.create_user(email='p@example.com', google_id='g1',
                              display_name='T')
    ids = {}
    for name, src, reason, dismissed in (
            ('her_text_judge_hidden', 'sms-MM5a89', 'judge_relevance', None),
            ('her_text_she_dismissed', 'sms-MM777', 'judge_relevance',
             '2026-07-28'),
            ('scanned_email_hidden', '19fafa4a', 'judge_relevance', None)):
        eid = str(_uuid.uuid4())
        ids[name] = eid
        temp_db.add_pending_event(eid, name, '2026-08-14', all_day=True,
                                  child_name='Jack', source_email_id=src,
                                  user_id=uid)
        with temp_db._connection() as c:
            c.execute("UPDATE pending_events SET hidden_at = ?, "
                      "hidden_reason = ?, dismissed_at = ? "
                      "WHERE event_id = ?",
                      ('2026-07-28', reason, dismissed, eid))

    dry = temp_db.unhide_user_submitted_judge_drops(execute=False,
                                                    user_id=uid)
    assert dry['executed'] is False
    assert dry['count'] == 1, 'only the un-dismissed user-submitted row'
    assert dry['sample'][0]['title'] == 'her_text_judge_hidden'

    run = temp_db.unhide_user_submitted_judge_drops(execute=True,
                                                    user_id=uid)
    assert run['count'] == 1
    with temp_db._connection() as c:
        state = {r[0]: (r[1], r[2]) for r in c.execute(
            "SELECT title, hidden_at, dismissed_at FROM pending_events "
            "WHERE user_id = ?", (uid,)).fetchall()}
    assert state['her_text_judge_hidden'][0] is None      # un-hidden
    assert state['her_text_she_dismissed'][0] is not None  # HER call, kept
    assert state['scanned_email_hidden'][0] is not None    # out of scope


# ---------------------------------------------------------------------------
# Red-team regression pins, 2026-08-03 (pre-CEO-demo sweep). Each test is
# one confirmed finding from running the real pipeline; see the commit
# message for the full report.
# ---------------------------------------------------------------------------

def test_compound_kid_reply_jack_and_lucie_attributes_both(temp_db):
    """Red-team #1: the prompt says "Reply Jack, Lucie, or both" -- so
    "Jack and Lucie" (and & / + / comma joins) must work, not apologize."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [], 'action_items': [
        {'task': 'Send in the field trip form', 'deadline': '2026-09-29',
         'child': ''}]})
    sms_inbound.process_inbound_sms(
        _params(body='field trip form Sep 29 2026-09-29', message_sid='SMrt1a'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Jack and Lucie', message_sid='SMrt1b'), temp_db,
        send_sms=sink)
    assert result['status'] == 'kid_attributed'
    with temp_db._connection() as conn:
        kid = conn.execute(
            "SELECT child_name FROM action_items WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert kid == 'Jack,Lucie'


def test_compound_kid_reply_variants():
    kids = ['Jack', 'Lucie']
    for phrase in ('Jack and Lucie', 'jack & lucie', 'jack+lucie',
                   'Jack, Lucie', 'both of my kids'):
        assert sms_inbound._match_kid_reply(phrase, kids) == 'Jack,Lucie', phrase
    # Non-answers must still fall through.
    for phrase in ('call Jack and the plumber', 'Jack and dinner Friday',
                   'jackie', 'my son'):
        assert sms_inbound._match_kid_reply(phrase, kids) is None, phrase


def test_past_dated_content_gets_honest_reply_not_already_lie(temp_db):
    """Red-team #2: an old flyer said "already in your Digest" while
    storing NOTHING. Must say the date passed instead."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({'events': [
        {'title': 'Spring Fair', 'date': '2025-05-10', 'child': ''}],
        'action_items': []})
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Spring Fair May 10 2025-05-10', message_sid='SMrt2'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=sink)
    assert result['status'] == 'past_dated'
    assert 'already in your digest' not in sink.bodies[0].lower()
    assert 'passed' in sink.bodies[0].lower()
    with temp_db._connection() as conn:
        n = conn.execute("SELECT COUNT(*) FROM pending_events "
                         "WHERE user_id = ?", (uid,)).fetchone()[0]
    assert n == 0


def test_kid_answer_prefers_the_batch_still_missing_a_kid(temp_db):
    """Red-team #3: flyer A asks "Which kid?"; flyer B arrives already
    attributed; her "Jack" answer must land on A (the open question), not
    relabel B (the newest)."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser_a = _FakeParser({'events': [
        {'title': 'Book Fair', 'date': '2026-09-10', 'child': ''}],
        'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='Book Fair Sep 10 2026-09-10', message_sid='SMrt3a'),
        temp_db, parser_factory=lambda u, d: parser_a, send_sms=_SmsSink())
    parser_b = _FakeParser({'events': [
        {'title': 'Science Night', 'date': '2026-09-12', 'child': 'Lucie'}],
        'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='Science Night Sep 12 2026-09-12', message_sid='SMrt3b'),
        temp_db, parser_factory=lambda u, d: parser_b, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Jack', message_sid='SMrt3c'), temp_db, send_sms=sink)
    assert result['status'] == 'kid_attributed'
    with temp_db._connection() as conn:
        rows = dict(conn.execute(
            "SELECT title, child_name FROM pending_events "
            "WHERE user_id = ?", (uid,)).fetchall())
    assert rows['Book Fair'] == 'Jack'
    assert rows['Science Night'] == 'Lucie'


def test_bare_kid_name_corrects_a_wrong_attribution(temp_db):
    """Red-team #4: parser guessed Jack; she texts "Lucie"; the row must
    flip to Lucie (scoped to her latest message), not apologize."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    parser = _FakeParser({'events': [
        {'title': 'Soccer Practice', 'date': '2026-09-15', 'child': 'Jack'}],
        'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='Soccer Practice Sep 15 2026-09-15',
                message_sid='SMrt4a'),
        temp_db, parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Lucie', message_sid='SMrt4b'), temp_db, send_sms=sink)
    assert result['status'] == 'kid_corrected'
    assert 'changed that to Lucie' in sink.bodies[0]
    with temp_db._connection() as conn:
        kid = conn.execute(
            "SELECT child_name FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()[0]
    assert kid == 'Lucie'


def test_one_yes_commits_every_pending_batch(temp_db):
    """Red-team #5: two dateless reminders each parked a confirm; one
    "yes" committed only the newest and silently stranded the first."""
    uid = _opted_in_user(temp_db)
    p1 = _FakeParser({'events': [], 'action_items': [
        {'task': 'Email the coach', 'deadline': '', 'urgency': 'low'}]})
    sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, message_sid='SMrt5a',
                media_url='https://mcs.us1.twilio.com/Content/ME5a',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: p1, send_sms=_SmsSink(),
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: 'Please email the coach about the roster')
    p2 = _FakeParser({'events': [], 'action_items': [
        {'task': 'Buy cleats', 'deadline': '', 'urgency': 'low'}]})
    sms_inbound.process_inbound_sms(
        _params(body='', num_media=1, message_sid='SMrt5b',
                media_url='https://mcs.us1.twilio.com/Content/ME5b',
                media_ctype='image/png'),
        temp_db, parser_factory=lambda u, d: p2, send_sms=_SmsSink(),
        fetch_media=lambda u, c: (_image('convo_early_dismissal.png'),
                                  'image/png'),
        ocr=lambda b, c: 'New cleats needed before the season')
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='yes', message_sid='SMrt5c'), temp_db, send_sms=sink)
    assert result['status'] == 'yes_added'
    with temp_db._connection() as conn:
        tasks = {r[0] for r in conn.execute(
            "SELECT task FROM action_items WHERE user_id = ?",
            (uid,)).fetchall()}
    assert 'Email the coach' in tasks
    assert 'Buy cleats' in tasks


def test_yes_against_dateless_event_keeps_the_hold_and_asks_for_date(temp_db):
    """QA finding 2026-08-03: YES against a dateless-EVENT hold consumed
    the hold while committing nothing (the grounding gate drops a dateless
    event on re-ingest), silently dropping the item forever with a
    "Nothing waiting" reply. The hold must survive so her date reply can
    still rescue it."""
    uid = _opted_in_user(temp_db)
    parser = _FakeParser({'events': [
        {'title': 'Book Fair', 'date': '', 'child': ''}], 'action_items': []})
    sms_inbound.process_inbound_sms(
        _params(body='book fair coming up', message_sid='SMdl1'), temp_db,
        parser_factory=lambda u, d: parser, send_sms=_SmsSink())
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='YES', message_sid='SMdl2'), temp_db, send_sms=sink)
    assert result['status'] == 'yes_needs_date'
    assert 'need a date' in sink.bodies[0]
    assert temp_db.get_newest_pending_confirm(uid), 'hold must survive'
    # The date reply still rescues it.
    date_sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body='Oct 4', message_sid='SMdl3'), temp_db,
        send_sms=date_sink)
    assert result['status'] == 'date_reply_added'
    with temp_db._connection() as conn:
        row = conn.execute(
            "SELECT title, start_time FROM pending_events WHERE user_id = ?",
            (uid,)).fetchone()
    assert row == ('Book Fair', '2026-10-04')


def test_retext_acknowledges_dedup_and_inherits_prior_kid_answer(temp_db):
    """Founder 2026-08-03 (second screenshot): re-texted the same flyer
    after the event-deletion fix. Only the once-deleted event newly
    stored; the reply named it alone (read as "we saw 1 of 4") and
    re-asked "Which kid?" she had already answered "Both" to. The reply
    must acknowledge the deduped rest AND inherit the prior kid answer
    from the deduped twins instead of re-asking."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    body = ('Fall Harvest Festival Sat Oct 17 2026-10-17. '
            'Order forms due Oct 16 2026-10-16.')
    first = {'events': [], 'action_items': [
        {'task': 'Submit picture retake order form', 'deadline': '2026-10-16',
         'child': '', 'urgency': 'medium'}],
        'schedule_changes': [], 'items_to_bring': []}
    sms_inbound.process_inbound_sms(
        _params(body=body, message_sid='SMrx1'), temp_db,
        parser_factory=lambda u, d: _FakeParser(first), send_sms=_SmsSink())
    sms_inbound.process_inbound_sms(
        _params(body='Both', message_sid='SMrx2'), temp_db,
        send_sms=_SmsSink())
    second = {'events': [
        {'title': 'Fall Harvest Festival', 'date': '2026-10-17',
         'child': 'Family'}],
        'action_items': [
        {'task': 'Submit picture retake order form', 'deadline': '2026-10-16',
         'child': 'Family', 'urgency': 'medium'}],
        'schedule_changes': [], 'items_to_bring': []}
    sink = _SmsSink()
    result = sms_inbound.process_inbound_sms(
        _params(body=body, message_sid='SMrx3'), temp_db,
        parser_factory=lambda u, d: _FakeParser(second), send_sms=sink)
    assert result['status'] == 'added'
    reply = sink.bodies[0]
    assert 'Fall Harvest Festival' in reply
    assert 'The rest is already in your digest.' in reply
    assert 'Which kid?' not in reply
    assert 'same as before' in reply
    with temp_db._connection() as conn:
        kid = conn.execute(
            "SELECT child_name FROM pending_events "
            "WHERE title = 'Fall Harvest Festival'").fetchone()[0]
    assert kid == 'Jack,Lucie'


def test_retext_with_no_prior_kid_answer_still_asks(temp_db):
    """The inheritance is precision-first: if the deduped twin was never
    attributed, the question must still be asked, never guessed."""
    uid = _opted_in_user(temp_db)
    _kids(temp_db, uid, 'Jack', 'Lucie')
    body = ('Fall Harvest Festival Sat Oct 17 2026-10-17. '
            'Order forms due Oct 16 2026-10-16.')
    first = {'events': [], 'action_items': [
        {'task': 'Submit picture retake order form', 'deadline': '2026-10-16',
         'child': '', 'urgency': 'medium'}],
        'schedule_changes': [], 'items_to_bring': []}
    sms_inbound.process_inbound_sms(
        _params(body=body, message_sid='SMry1'), temp_db,
        parser_factory=lambda u, d: _FakeParser(first), send_sms=_SmsSink())
    # No kid reply this time.
    second = {'events': [
        {'title': 'Fall Harvest Festival', 'date': '2026-10-17',
         'child': 'Family'}],
        'action_items': [
        {'task': 'Submit picture retake order form', 'deadline': '2026-10-16',
         'child': 'Family', 'urgency': 'medium'}],
        'schedule_changes': [], 'items_to_bring': []}
    sink = _SmsSink()
    sms_inbound.process_inbound_sms(
        _params(body=body, message_sid='SMry2'), temp_db,
        parser_factory=lambda u, d: _FakeParser(second), send_sms=sink)
    reply = sink.bodies[0]
    assert 'Which kid?' in reply
    assert 'same as before' not in reply
