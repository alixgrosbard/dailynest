"""The inbox preview must not say "enjoy the quiet" over open to-dos.

Anchor: Heather 2026-08-26. The grey Gmail preview line read "No major
items found in recent emails. Enjoy the quiet!" while the letter below it
carried five open to-dos. Same class as Betty's fake calm line, one surface
over.

The floor already existed. It just asked the wrong question on these two
surfaces: the preview veto tested today-dated rows plus dated events, and
the text/plain veto tested only "is anything due TODAY". A to-do dated next
month, or with no date at all, left the claim standing.

Related but different: `letter_grader.check_preheader_matches_body` catches
a preview naming a thing the body lacks. A cheerful line over real work
names nothing, so that check cannot see it.

Real SQLite Database, real render, assertions on the shipped preview span.
"""
import os
import re
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database
from digest_sender import DigestSender, _parsed_has_open_rows


@pytest.fixture(autouse=True)
def _clear_flags(monkeypatch):
    monkeypatch.delenv('FALSE_QUIET_ACTIONS_CHECK', raising=False)


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('heather.n.soffer@gmail.com', 'g-h', 'Heather')
        yield DigestSender(gmail_client=None, base_url='https://dailynest.io',
                           database=db, user_id=uid)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _preheader(html):
    m = re.search(r'display:\s*none[^>]*>(.*?)</div>', html or '', re.S)
    return re.sub(r'<[^>]+>', '', m.group(1)).strip() if m else ''


QUIET = "No major items found in recent emails. Enjoy the quiet!"

# Five open to-dos. None is due today -- that is the whole point.
FIVE_TODOS = [
    {'task': 'Pay Fusion tuition balance $1,950', 'deadline': '2026-12-20'},
    {'task': 'Submit health packet for Mary', 'deadline': '2026-12-22'},
    {'task': 'Return signed media release', 'deadline': ''},
    {'task': 'Order school photos', 'deadline': ''},
    {'task': 'RSVP to the fall potluck', 'deadline': ''},
]


def _parsed(**over):
    base = {
        'summary': QUIET, 'events': [], 'action_items': [],
        'schedule_changes': [], 'items_to_bring': [], 'coming_up': [],
        'class_life': [],
    }
    base.update(over)
    return base


def test_preview_does_not_claim_quiet_over_open_todos(sender):
    html = sender._generate_html_v2(
        _parsed(action_items=list(FIVE_TODOS)), email_count=9)
    pre = _preheader(html)
    assert 'Enjoy the quiet' not in pre
    assert 'quiet' not in pre.lower()


def test_text_copy_does_not_claim_quiet_over_open_todos(sender):
    text = sender._generate_text(
        _parsed(action_items=list(FIVE_TODOS)), email_count=9)
    assert 'Enjoy the quiet' not in text
    # The to-dos themselves are untouched -- this is a preview fix, not a
    # hide-list.
    assert 'Pay Fusion tuition balance $1,950' in text


def test_an_undated_todo_alone_is_enough_to_kill_the_quiet_claim(sender):
    """The narrowest version of the bug: one to-do, no date anywhere."""
    html = sender._generate_html_v2(
        _parsed(action_items=[{'task': 'Return signed media release',
                               'deadline': ''}]), email_count=2)
    assert 'quiet' not in _preheader(html).lower()


def test_a_genuinely_empty_letter_may_still_say_quiet(sender):
    """The floor must not become "never say the day is empty". Nothing open here."""
    html = sender._generate_html_v2(_parsed(), email_count=0)
    text = sender._generate_text(_parsed(), email_count=0)
    combined = (_preheader(html) + ' ' + text).lower()
    # The HTML empty-day line is "We're watching the inbox...", not the
    # writer's "Enjoy the quiet!". BODY_TRUTH copies that, so the preview
    # is allowed to say the day is empty in the body's own words.
    assert ('quiet' in combined or 'watching the inbox' in combined)


def test_hidden_and_dismissed_rows_do_not_count_as_work():
    """A letter whose only rows were filtered out IS quiet."""
    assert not _parsed_has_open_rows(
        {'action_items': [{'task': 'x', 'hidden_at': '2026-08-26'},
                          {'task': 'y', 'dismissed_at': '2026-08-26'}]})
    assert _parsed_has_open_rows({'action_items': [{'task': 'z'}]})


def test_open_rows_helper_ignores_malformed_rows():
    assert not _parsed_has_open_rows({'action_items': [42, None, 'junk']})
    assert not _parsed_has_open_rows(None)
    assert not _parsed_has_open_rows({})
