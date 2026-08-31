"""The inbox preview must never greet her by her email localpart.

Anchor: ypearse@gmail.com. Google's OAuth profile returned no name, so
`auth.py` fell back to `email.split('@')[0]` and stored "ypearse" as the
display name. The narrative prompt then addressed her as "ypearse", and the
AI summary opened "Hey ypearse, ...". The HTML narrative already stripped
that salutation; the Gmail preview line and the text/plain copy shipped the
summary raw, so the inbox list view read "Hey ypearse" right beside the
subject (real sends 2026-08-11 and 2026-08-12).

These drive a real SQLite Database through the real render, and assert on
the bytes that ship, because the defect lived entirely in the two surfaces a
helper-level test would never touch.
"""
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from database import Database
from digest_sender import DigestSender, _strip_salutation


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('ypearse@gmail.com', 'g-y', 'ypearse')
        sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                              database=db, user_id=uid)
        # Pin a Monday so "the dean's call on Wednesday" is this week's
        # Wednesday — inside the letter, not a far-horizon drop. BODY_TRUTH
        # quotes only what the HTML rendered, so a December date made the
        # preview fall through to the empty-inbox line.
        try:
            from zoneinfo import ZoneInfo
            sender._v2_local_now_cache = datetime(
                2026, 8, 10, 7, 0, tzinfo=ZoneInfo('America/New_York'))
        except Exception:
            sender._v2_local_now_cache = datetime(2026, 8, 10, 7, 0)
        yield sender
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _preheader(html):
    """The hidden preview span Gmail renders next to the subject."""
    m = re.search(r'display:\s*none[^>]*>(.*?)</div>', html or '', re.S)
    return re.sub(r'<[^>]+>', '', m.group(1)).strip() if m else ''


# The real shipped summary, minus "today" (which trips a separate guard and
# would mask the defect under test).
SHIPPED = "Hey ypearse, the big news is the dean's call on Wednesday."

PARSED = {
    'summary': SHIPPED,
    'events': [{'title': "Dean's call", 'date': '2026-08-12',
                'child': 'Mia', 'source_email_id': 'g1'}],
    'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    'coming_up': [], 'class_life': [],
}


def test_preheader_never_ships_the_localpart_greeting(sender):
    html = sender._generate_html_v2(dict(PARSED), email_count=3)
    pre = _preheader(html)
    assert 'Hey ypearse' not in pre
    assert 'Hey ypearse' not in html
    # BODY_TRUTH quotes the paragraph the HTML actually rendered (the
    # next-up line naming the dean's call), not the raw summary. The
    # greeting is gone; the news is still what the letter is about.
    assert 'ypearse' not in pre.lower()
    assert 'dean' in pre.lower()


def test_text_part_never_ships_the_localpart_greeting(sender):
    text = sender._generate_text(dict(PARSED), email_count=3)
    assert 'Hey ypearse' not in text
    assert 'the big news' in text


def test_every_greeting_shape_is_stripped_from_the_preview(sender):
    for opener in ("Hi ypearse,", "Hey ypearse!", "Hello ypearse,",
                   "Good morning, ypearse.", "Good evening ypearse,"):
        parsed = dict(PARSED)
        parsed['summary'] = f"{opener} the big news is the dean's call."
        html = sender._generate_html_v2(parsed, email_count=3)
        pre = _preheader(html)
        assert 'ypearse' not in pre.lower(), f"{opener!r} leaked into {pre!r}"


def test_a_summary_that_was_only_a_greeting_does_not_ship_bare(sender):
    """Stripping must not leave the preview empty or dangling."""
    parsed = dict(PARSED)
    parsed['summary'] = "Hey ypearse,"
    html = sender._generate_html_v2(parsed, email_count=3)
    pre = _preheader(html)
    assert 'ypearse,' not in pre
    assert pre.strip(), "preview fell through to nothing"


def test_a_real_first_name_is_still_stripped_not_special_cased(sender):
    """This is greeting hygiene, not a blocklist of bad names. A proper
    name gets the same treatment the HTML narrative already gives it."""
    parsed = dict(PARSED)
    parsed['summary'] = "Hi Danielle, the big news is the dean's call."
    html = sender._generate_html_v2(parsed, email_count=3)
    assert 'Hi Danielle' not in _preheader(html)


def test_helper_leaves_a_summary_with_no_greeting_alone():
    t = "The big news is the dean's call on Wednesday."
    assert _strip_salutation(t) == t


def test_empty_summary_preview_does_not_greet_the_localpart(sender):
    """Jonathan 2026-08-30 Resend ba1f54c4: no narrative, so the Gmail
    preview fell through to 'Good morning, Jmorrow' from the stored
    inbox prefix. Same shape here with the ypearse fixture."""
    parsed = dict(PARSED)
    parsed['summary'] = ''
    html = sender._generate_html_v2(parsed, email_count=3)
    pre = _preheader(html)
    assert 'ypearse' not in pre.lower()
    assert 'Good morning, Ypearse' not in html
    assert 'Good morning, ypearse' not in html


def test_localpart_display_name_is_not_a_first_name(sender):
    from digest_sender import _first_name_looks_like_email_handle
    assert _first_name_looks_like_email_handle('Jmorrow', 'jmorrow@gmail.com')
    assert _first_name_looks_like_email_handle('ypearse', 'ypearse@gmail.com')
    assert not _first_name_looks_like_email_handle(
        'Allison Grant', 'allisonmgrant4@gmail.com')
    assert not _first_name_looks_like_email_handle(
        'John Smith', 'john.smith@gmail.com')
    assert not _first_name_looks_like_email_handle(
        'Jonathan', 'jmorrow@gmail.com')
    assert not _first_name_looks_like_email_handle(
        'Sarah Smith', 'sarah@gmail.com')
    # The ypearse fixture stored the localpart as display_name.
    assert sender._v2_first_name() == ''


def test_jmorrow_preview_is_not_good_morning_jmorrow():
    """Resend ba1f54c4 HTML preview: 'Good morning, Jmorrow'."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('jmorrow@gmail.com', 'g-j', 'Jmorrow')
        sender = DigestSender(gmail_client=None,
                              base_url='https://dailynest.io',
                              database=db, user_id=uid)
        parsed = dict(PARSED)
        parsed['summary'] = ''
        html = sender._generate_html_v2(parsed, email_count=3)
        pre = _preheader(html)
        assert 'jmorrow' not in pre.lower()
        assert 'Good morning, Jmorrow' not in html
        assert 'Good afternoon, Jmorrow' not in html
        assert 'Good evening, Jmorrow' not in html
        assert sender._v2_first_name() == ''
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_real_name_matching_inbox_prefix_is_kept_when_family_name_is_present():
    """Sarah Smith / sarah@ is a person, not a manufactured handle.

    The first token matches the localpart (normal). The family name is
    how we know Google gave a real profile name. Do not re-check the
    first token alone or Sunday greetings fall back to "there".
    """
    from digest_sender import _first_name_looks_like_email_handle
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('sarah@gmail.com', 'g-s', 'Sarah Smith')
        sender = DigestSender(gmail_client=None,
                              base_url='https://dailynest.io',
                              database=db, user_id=uid)
        assert not _first_name_looks_like_email_handle(
            'Sarah Smith', 'sarah@gmail.com')
        assert sender._v2_first_name() == 'Sarah'
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_empty_display_name_does_not_invent_the_inbox_prefix():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 't.db'))
        uid = db.create_user('jmorrow@gmail.com', 'g-j', '')
        sender = DigestSender(gmail_client=None,
                              base_url='https://dailynest.io',
                              database=db, user_id=uid)
        assert sender._v2_first_name() == ''
    finally:
        shutil.rmtree(d, ignore_errors=True)
