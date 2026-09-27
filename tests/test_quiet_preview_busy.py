"""The inbox preview must not say "enjoy the quiet" over open to-dos.

Anchor: Heather 2026-08-26. The grey Gmail preview line read "No major
items found in recent emails. Enjoy the quiet!" while the letter below it
carried five open to-dos. Same class as Betty's fake calm line, one surface
over.

The floor already existed. It just asked the wrong question on these two
surfaces: the preview veto tested today-dated rows plus dated events, and
the text/plain veto tested only "is anything due TODAY". A to-do dated next
month, or with no date at all, left the claim standing.

After SUBJECT_VOICE, a last-chance choke still has to catch a quiet snippet
when the body still has work. After HTML, an empty rendered ledger is a
quiet letter — do not name a filtered parsed_data row in the preview.

Related but different: `letter_grader.check_preheader_matches_body` catches
a preview naming a thing the body lacks. A cheerful line over real work
names nothing, so that check cannot see it.

Real SQLite Database, real render, assertions on the shipped preview span.
"""
import datetime
import os
import re
import shutil
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database
from digest_sender import (
    DigestSender,
    _item_preview_title,
    _lede_claims_quiet,
    _parsed_has_open_rows,
)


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


def test_lede_claims_quiet_catches_enjoy_the_quiet():
    assert _lede_claims_quiet('Enjoy the quiet.')
    assert _lede_claims_quiet(QUIET)
    assert not _lede_claims_quiet('Sign the camp health form.')


def test_item_preview_title_reads_task_and_title():
    assert _item_preview_title({'task': 'Pay soccer'}) == 'Pay soccer'
    assert _item_preview_title({'title': 'Field Day'}) == 'Field Day'
    assert _item_preview_title({}) == ''
    assert _item_preview_title(None) == ''


def test_preview_does_not_claim_quiet_over_open_todos(sender):
    html = sender._generate_html_v2(
        _parsed(action_items=list(FIVE_TODOS)), email_count=9)
    pre = _preheader(html)
    assert 'Enjoy the quiet' not in pre
    assert 'quiet' not in pre.lower()
    # Name a real to-do in the snippet so Gmail does not stay blank-calm.
    assert 'pay fusion tuition' in pre.lower() or 'fusion' in pre.lower() \
        or 'health packet' in pre.lower() or 'media release' in pre.lower() \
        or 'school photos' in pre.lower() or 'potluck' in pre.lower() \
        or 'good' in pre.lower()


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


def test_coming_up_event_does_not_preview_quiet(sender):
    # Inside the usual Coming Up window (not months out, which the
    # letter would drop). Same class as Heather: work later this week,
    # none of it due today.
    soon = (sender._v2_now_local() + datetime.timedelta(days=8)
            ).strftime('%Y-%m-%d')
    html = sender._generate_html_v2(
        _parsed(events=[{
            'title': 'Field Day',
            'date': soon,
            'child': 'Sam',
            'gmail_id': 'fd-1',
            'event_id': 'e1',
            'id': 'e1',
        }]), email_count=1)
    pre = _preheader(html).lower()
    assert 'quiet' not in pre
    assert 'enjoy' not in pre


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


def test_snippet_names_visible_row_not_quiet_lede():
    s = DigestSender.__new__(DigestSender)
    s._v2_rendered_op_items = [
        ('action', {'task': 'Early dismissal all clear at 2pm'}),
        ('action', {'task': 'Pay soccer invoice'}),
    ]
    assert s._v2_snippet_names_visible_row(
        'Early dismissal all clear at 2pm') is True
    assert s._v2_snippet_names_visible_row('Enjoy the quiet.') is False
    assert s._v2_snippet_names_visible_row('Also: Pay soccer invoice') is True


def test_real_all_clear_row_keeps_its_preview(sender):
    """A schedule change that says all clear is work, not a fake calm line."""
    html = sender._generate_html_v2(
        _parsed(
            schedule_changes=[{
                'change': 'Early dismissal all clear at 2pm',
                'date': sender._v2_now_local().strftime('%Y-%m-%d'),
            }],
            action_items=[{'task': 'Pay soccer invoice',
                           'deadline': '2026-12-20'}],
        ),
        email_count=3)
    pre = _preheader(html).lower()
    assert 'all clear' in pre
    # Must not have swapped the real line for a different to-do.
    assert 'pay soccer' not in pre

