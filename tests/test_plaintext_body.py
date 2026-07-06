"""P-3 — the text/plain digest body must not leak internal sentinels.

Verified in tonight's sends: the plaintext alternative rendered raw
'Unknown | EVENT: ...' prefixes and dates as the literal 'None'. A kid-less
item now drops the prefix entirely, and a missing/None date renders nothing
(present dates are formatted like the HTML).
"""
import datetime

import pytz

from digest_sender import DigestSender


def _sender():
    s = DigestSender.__new__(DigestSender)
    s._v2_now_local = lambda: pytz.timezone('America/New_York').localize(
        datetime.datetime(2026, 7, 5, 7, 0))
    s.user_id = None
    s.db = None
    return s


def _text(parsed):
    return _sender()._generate_text(parsed, email_count=3)


# ---- _text_kid_label ------------------------------------------------------

def test_kid_label_drops_sentinels():
    for sentinel in ('Unknown', 'unknown', 'Family', 'Both', 'None', '?', '', None):
        assert DigestSender._text_kid_label(sentinel) == ''


def test_kid_label_keeps_real_name():
    assert DigestSender._text_kid_label('Chloe') == 'Chloe'
    assert DigestSender._text_kid_label('  Chloe ') == 'Chloe'


# ---- rendering ------------------------------------------------------------

def test_no_unknown_prefix_leaks():
    txt = _text({
        'schedule_changes': [{'child': 'Unknown', 'change': 'Early dismissal'}],
        'events': [{'child': 'Unknown', 'title': 'Water Day', 'date': None}],
        'action_items': [{'child': 'Family', 'task': 'Sign form'}],
        'items_to_bring': [{'child': '', 'item': 'Towel'}],
    })
    assert 'Unknown |' not in txt
    assert 'Family |' not in txt
    assert 'SCHEDULE CHANGES' in txt          # section header
    assert 'Early dismissal' in txt
    assert 'EVENT: Water Day' in txt


def test_none_date_omitted_not_rendered_literally():
    txt = _text({'events': [{'child': 'Chloe', 'title': 'Water Day', 'date': None}]})
    assert 'None' not in txt
    # No dangling date line for the undated event.
    assert 'EVENT: Water Day' in txt
    lines = txt.splitlines()
    ev_idx = next(i for i, l in enumerate(lines) if 'EVENT: Water Day' in l)
    # The line after the event is not a bare/None date line.
    nxt = lines[ev_idx + 1] if ev_idx + 1 < len(lines) else ''
    assert nxt.strip() not in ('None', 'TBD')


def test_present_date_is_formatted():
    txt = _text({'events': [{'child': 'Chloe', 'title': 'Recital', 'date': '2026-07-11'}]})
    assert 'Chloe | EVENT: Recital' in txt
    assert 'Saturday, July 11' in txt   # formatted, not raw ISO
    assert '2026-07-11' not in txt


def test_real_kid_keeps_prefix():
    txt = _text({'events': [{'child': 'Chloe', 'title': 'Recital', 'date': '2026-07-11'}]})
    assert 'Chloe | EVENT: Recital' in txt


def test_high_urgency_marker_and_no_double_space():
    txt = _text({'action_items': [{'child': 'Family', 'task': 'Sign form', 'urgency': 'high'}]})
    assert '[!] Sign form' in txt
    assert '|  ' not in txt   # the old '{child} | {urgency} {task}' double-space is gone
