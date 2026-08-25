"""Don't say Enjoy the quiet in the Gmail snippet when the letter still
has to-dos or coming up.

Heather 2026-08-25: hidden preview said Enjoy the quiet while five open
to-dos sat in the body. Same class as Betty's fake calm line. Not a
hide-list — the rows stay; the preview has to match them.
"""
import datetime
import html as _html
import re
import uuid

import pytest
import pytz

from digest_sender import (
    DigestSender,
    _item_preview_title,
    _lede_claims_quiet,
)


NY = pytz.timezone('America/New_York')
# Friday — so Sat Jun 20 is coming up, not this-week-only noise.
ANCHOR = NY.localize(datetime.datetime(2026, 6, 12, 8, 0))

HEATHER_QUIET = 'All quiet today. Enjoy the quiet.'


def _preheader(html):
    m = re.search(r'display:none[^>]*>(.*?)</div>', html, re.S)
    if not m:
        return ''
    return _html.unescape(m.group(1)).replace('\xa0', ' ').strip()


def _sender(db, uid, monkeypatch):
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', '0')
    s = DigestSender(None, 'https://dailynest.io', db, user_id=uid)
    s._v2_local_now_cache = ANCHOR
    s._v2_now_local = lambda: ANCHOR
    s._cached_user_email = 'heather@example.com'
    return s


def _todo(task, deadline, n):
    return {
        'task': task,
        'deadline': deadline,
        'child': 'Family',
        'urgency': 'medium',
        'gmail_id': f'todo-{n}',
        '_action_id': f'a{n}',
    }


def _parsed(summary, actions=None, events=None):
    return {
        'summary': summary,
        'events': events or [],
        'action_items': actions or [],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


@pytest.fixture
def heather_db(temp_db):
    uid = temp_db.create_user(
        f'heather-{uuid.uuid4().hex[:8]}@example.com',
        uuid.uuid4().hex, 'Heather')
    temp_db.update_user(uid, timezone='America/New_York')
    return temp_db, uid


def test_lede_claims_quiet_catches_enjoy_the_quiet():
    assert _lede_claims_quiet('Enjoy the quiet.')
    assert _lede_claims_quiet(HEATHER_QUIET)
    assert not _lede_claims_quiet('Sign the camp health form.')


def test_item_preview_title_reads_task_and_title():
    assert _item_preview_title({'task': 'Pay soccer'}) == 'Pay soccer'
    assert _item_preview_title({'title': 'Field Day'}) == 'Field Day'
    assert _item_preview_title({}) == ''
    assert _item_preview_title(None) == ''


def test_heather_five_todos_do_not_preview_quiet(heather_db, monkeypatch):
    """Five open to-dos, none due today: preview names a real to-do."""
    db, uid = heather_db
    s = _sender(db, uid, monkeypatch)
    actions = [
        _todo('Sign camp health form', '2026-06-18', 1),
        _todo('Pay soccer invoice', '2026-06-19', 2),
        _todo('RSVP to the picnic', '2026-06-20', 3),
        _todo('Return the library books', '2026-06-21', 4),
        _todo('Order picture day package', '2026-06-22', 5),
    ]
    html = s._generate_html_v2(_parsed(HEATHER_QUIET, actions=actions), 5)
    ph = _preheader(html)
    low = ph.lower()
    assert 'quiet' not in low
    assert 'enjoy' not in low
    assert 'sign camp health form' in low


def test_coming_up_event_does_not_preview_quiet(heather_db, monkeypatch):
    db, uid = heather_db
    s = _sender(db, uid, monkeypatch)
    events = [{
        'title': 'Field Day',
        'date': '2026-06-20',
        'child': 'Sam',
        'gmail_id': 'fd-1',
        'event_id': 'e1',
        'id': 'e1',
    }]
    html = s._generate_html_v2(_parsed(HEATHER_QUIET, events=events), 1)
    ph = _preheader(html)
    low = ph.lower()
    assert 'quiet' not in low
    assert 'enjoy' not in low
    assert 'field day' in low


def test_genuinely_empty_letter_may_preview_quiet(heather_db, monkeypatch):
    db, uid = heather_db
    s = _sender(db, uid, monkeypatch)
    html = s._generate_html_v2(_parsed(HEATHER_QUIET), 0)
    ph = _preheader(html)
    assert ph
    # Empty body: a quiet snippet is honest. Greeting fallback is also fine
    # if the summary path did not win.
    assert 'quiet' in ph.lower() or 'good' in ph.lower()


def test_text_part_drops_quiet_intro_when_todos_remain(heather_db, monkeypatch):
    db, uid = heather_db
    s = _sender(db, uid, monkeypatch)
    actions = [
        _todo('Sign camp health form', '2026-06-18', 1),
        _todo('Pay soccer invoice', '2026-06-19', 2),
    ]
    parsed = _parsed(HEATHER_QUIET, actions=actions)
    s._generate_html_v2(parsed, 2)
    text = s._generate_text(parsed, 2)
    low = text.lower()
    assert 'enjoy the quiet' not in low
    assert 'all quiet today' not in low
    assert 'sign camp health form' in low


def test_helpers_see_rendered_rows_not_hidden_pile():
    s = DigestSender.__new__(DigestSender)
    s._v2_rendered_op_items = [
        ('action', {'task': 'Pay soccer invoice'}),
    ]
    assert s._v2_letter_has_visible_work() is True
    assert s._v2_busy_preview_line() == 'Pay soccer invoice'

    # After HTML render the ledger is always a list. Empty = filtered
    # body. Do not fall back to parsed_data (those rows are not on
    # the letter).
    s._v2_rendered_op_items = []
    hidden = {'action_items': [{'task': 'RSVP to the picnic'}],
              'events': [], 'coming_up': []}
    assert s._v2_letter_has_visible_work(hidden) is False
    assert s._v2_busy_preview_line(hidden) == ''

    # Before HTML render the ledger is missing. parsed_data is the
    # only signal.
    del s._v2_rendered_op_items
    assert s._v2_letter_has_visible_work(hidden) is True
    assert s._v2_busy_preview_line(hidden) == 'RSVP to the picnic'
