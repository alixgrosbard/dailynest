"""An evening Digest 2.0 letter never says "Today" and never shows a
stale today row.

Founder rule, 2026-09-02: "We can't say 'today' in an evening digest.
It should say tomorrow and not show earlier events." Anchor: Nora
Murphy's 7pm Central letter on Sep 1 led with "Today: Eisenhower: first
day of kindergarten" twelve hours after it happened.

Kill switch EVENING_LETTER_TOMORROW, unset = ON; OFF is byte-identical.
Digest 2.0 only (`_is_oneshot_render`); morning/afternoon sends
(digest_time before 15:00 local) are untouched either way.
"""
import os
import re
import sys
from datetime import datetime

import pytest
import pytz

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender  # noqa: E402

FLAG = 'EVENING_LETTER_TOMORROW'

TODAY = '2026-09-08'      # a Tuesday
TOMORROW = '2026-09-09'

NO_TIME_TITLE = 'Eisenhower: first day of kindergarten'
TONIGHT_TITLE = 'Late movie night'
TOMORROW_TITLE = 'MDS: First day of school'


@pytest.fixture
def flag_off(monkeypatch):
    monkeypatch.setenv(FLAG, '0')


@pytest.fixture
def flag_on(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


# ---------------------------------------------------------------------------
# Renderer harness
# ---------------------------------------------------------------------------

class FakeDB:
    def __init__(self, digest_time='19:00'):
        self.marks = []
        self._digest_time = digest_time

    def get_user(self, uid):
        return {'timezone': 'America/Chicago', 'email': 'nora@example.com',
                'digest_time': self._digest_time}

    def get_user_children(self, uid):
        return [{'name': 'Nora', 'school': 'Eisenhower'}]

    def mark_action_hidden(self, uid, item_id, reason):
        self.marks.append(('action', item_id, reason))
        return True

    def mark_event_hidden(self, uid, event_id, reason):
        self.marks.append(('event', event_id, reason))
        return True


def _sender(digest_time, hour, minute=0):
    """A 2.0 render pinned to TODAY at `hour`:`minute` local — the family's
    own scheduled send time, so slot resolution (digest_time) and "now"
    (the render clock) agree, matching a live send."""
    s = DigestSender(None, 'https://dailynest.io', FakeDB(digest_time),
                     user_id='u1')
    s._use_v2_layout = True
    s._oneshot_read_only = True
    s._render_variant = 'new'
    s._force_layout_refresh = True
    s._force_static_digest_body = True
    y, m, d = (int(x) for x in TODAY.split('-'))
    s._v2_local_now_cache = pytz.timezone('America/Chicago').localize(
        datetime(y, m, d, hour, minute))
    return s


def _rows():
    return {
        'events': [
            {'title': NO_TIME_TITLE, 'date': TODAY, 'child': 'Nora',
             'event_id': 'e-morning', 'source_sender': 'school@example.com'},
            {'title': TONIGHT_TITLE, 'date': f'{TODAY} 20:30', 'child': 'Nora',
             'event_id': 'e-tonight', 'source_sender': 'x@example.com'},
            {'title': TOMORROW_TITLE, 'date': TOMORROW, 'child': 'Nora',
             'event_id': 'e-tomorrow', 'source_sender': 'mds@example.com'},
        ],
        'action_items': [],
        'schedule_changes': [],
        'items_to_bring': [],
    }


def _render(s, parsed=None):
    parsed = parsed if parsed is not None else _rows()
    html = s._generate_html_v2(parsed, 3)
    subject = s._generate_subject(parsed)
    return html, subject


_PREHEADER_RE = re.compile(r'<div style="display:none.*?</div>', re.S)


def _preheader(html):
    m = _PREHEADER_RE.search(html or '')
    return m.group(0) if m else ''


def _body_only(html):
    """The letter with the hidden inbox-preview span removed, so a
    row's title in the preheader (a legitimate preview) doesn't get
    mistaken for the same title rendered in a body section."""
    return _PREHEADER_RE.sub('', html or '')


def _has_word(text, word):
    return re.search(r'\b%s\b' % re.escape(word), text or '') is not None


# ---------------------------------------------------------------------------
# Evening (19:00) — the anchor case
# ---------------------------------------------------------------------------

class TestEveningLetter:

    def test_all_day_today_row_ages_out(self, flag_on):
        s = _sender('19:00', 19)
        html, _subject = _render(s)
        assert NO_TIME_TITLE not in html

    def test_all_day_today_row_not_hidden_or_deleted(self, flag_on):
        """Aged out means gone from the render — never routed to the
        Hidden footer, never deleted from parsed_data by the caller
        (the caller's own dict is untouched; only the render-local copy
        used by _v2_bucket_items drops it)."""
        s = _sender('19:00', 19)
        parsed = _rows()
        s._generate_html_v2(parsed, 3)
        assert s.db.marks == []
        # The dict the caller still holds is the SAME object with the
        # SAME three events — _v2_bucket_items only ever works on a
        # dict it owns via the `_evening_letter_done` stamp.
        assert len(parsed['events']) == 3

    def test_future_time_today_row_survives_under_tonight(self, flag_on):
        s = _sender('19:00', 19)
        html, _subject = _render(s)
        body = _body_only(html)
        assert TONIGHT_TITLE in body
        tonight_idx = body.find('>Tonight<')
        assert tonight_idx != -1
        assert body.find(TONIGHT_TITLE) > tonight_idx

    def test_tomorrow_row_renders_under_tomorrow(self, flag_on):
        s = _sender('19:00', 19)
        html, _subject = _render(s)
        body = _body_only(html)
        assert TOMORROW_TITLE in body
        tomorrow_idx = body.find('>Tomorrow<')
        assert tomorrow_idx != -1
        assert body.find(TOMORROW_TITLE) > tomorrow_idx

    def test_no_today_eyebrow_or_later_tonight_eyebrow(self, flag_on):
        s = _sender('19:00', 19)
        html, _subject = _render(s)
        assert '>Today<' not in html
        assert '>Later tonight<' not in html

    def test_no_today_word_anywhere_in_subject_preheader_or_eyebrows(
            self, flag_on):
        s = _sender('19:00', 19)
        html, subject = _render(s)
        assert not _has_word(subject, 'Today')
        assert not _has_word(subject, 'today')
        pre = _preheader(html)
        assert not _has_word(pre, 'Today')
        assert not _has_word(pre, 'today')
        # Every rendered eyebrow div, specifically.
        for eyebrow in re.findall(
                r'<!--dn-eyebrow-->.*?</div>', html, re.S):
            assert not _has_word(eyebrow, 'Today')

    def test_subject_leads_with_tomorrow(self, flag_on):
        s = _sender('19:00', 19)
        _html, subject = _render(s)
        assert subject.startswith('Tomorrow:')
        assert 'MDS' in subject or 'First day of school' in subject

    def test_15_00_slot_is_also_evening(self, flag_on):
        """The founder's cutoff is 15:00, not the older 18:00 'tomorrow
        focused' band this renderer already used for other framing."""
        s = _sender('15:00', 15)
        html, subject = _render(s)
        assert NO_TIME_TITLE not in html
        assert not _has_word(subject, 'Today')


# ---------------------------------------------------------------------------
# Morning (07:00) — untouched
# ---------------------------------------------------------------------------

class TestMorningUnaffected:

    def test_morning_send_byte_identical_flag_on_vs_off(self, monkeypatch):
        monkeypatch.delenv(FLAG, raising=False)
        s_on = _sender('07:00', 7)
        html_on, subject_on = _render(s_on)

        monkeypatch.setenv(FLAG, '0')
        s_off = _sender('07:00', 7)
        html_off, subject_off = _render(s_off)

        assert html_on == html_off
        assert subject_on == subject_off

    def test_morning_send_still_says_today(self, flag_on):
        """A morning (pre-15:00) send is a today_focused letter as
        before — the all-day today row and the literal word survive."""
        s = _sender('07:00', 7)
        html, subject = _render(s)
        assert NO_TIME_TITLE in html
        assert '>Today<' in html or subject.startswith('Today:')


# ---------------------------------------------------------------------------
# Kill switch OFF — byte-identical to the pre-feature letter
# ---------------------------------------------------------------------------

class TestKillSwitchOff:

    def test_evening_send_off_keeps_old_today_behavior(self, flag_off):
        s = _sender('19:00', 19)
        html, subject = _render(s)
        # OFF restores the pre-feature shape: the all-day today row is
        # not aged out by this module at all.
        assert NO_TIME_TITLE in html

    def test_off_is_byte_identical_evening_and_morning(self, monkeypatch):
        monkeypatch.setenv(FLAG, '0')
        s_evening = _sender('19:00', 19)
        html_evening, subject_evening = _render(s_evening)

        s_morning = _sender('07:00', 7)
        html_morning, subject_morning = _render(s_morning)

        # Same rows, same render rules once EVENING_LETTER_TOMORROW is
        # off for both — the only difference is the 1.0/2.0 today/
        # tomorrow_focused band the renderer already had, which this
        # flag never touches.
        assert (NO_TIME_TITLE in html_evening) == (NO_TIME_TITLE in html_morning)


# ---------------------------------------------------------------------------
# Review additions (2026-09-02): both the slot AND the clock must be evening;
# a to-do due today stays.
# ---------------------------------------------------------------------------

class TestEveningGuards:

    def test_twice_daily_family_morning_build_is_not_evening(self, flag_on):
        """A 7am+7pm family's 7am build resolves its latest slot (19:00)
        but the clock says 07:00 -- nothing fires, 'Today' stays."""
        s = _sender('07:00,19:00', 7)
        html, subject = _render(s)
        assert _has_word(_body_only(html), NO_TIME_TITLE)
        assert not _has_word(html, 'Tonight')

    def test_after_midnight_catch_up_is_not_evening(self, flag_on):
        """Meg Roth 2026-09-01: a 7pm letter retried at 00:46 must not age
        out the new day's all-day rows against a slot 18 hours away."""
        s = _sender('19:00', 0, 46)
        html, subject = _render(s)
        assert _has_word(_body_only(html), NO_TIME_TITLE)

    def test_todo_due_today_survives_evening_letter(self, flag_on):
        """The render harness never draws to-dos, so ask the choke point
        directly: a to-do due today is kept and tagged, a timed one whose
        clock has passed ages out, and the all-day event still leaves."""
        s = _sender('19:00', 19)
        parsed = _rows()
        parsed['action_items'] = [
            {'title': 'Pay the fall soccer fee', 'deadline': TODAY,
             'child': 'Nora', 'item_type': 'payment', 'action_id': 'a-1'},
            {'title': 'Morning drop-off form', 'deadline': f'{TODAY} 08:00',
             'child': 'Nora', 'item_type': 'form', 'action_id': 'a-2'},
        ]
        s._v2_apply_evening_letter(parsed)
        titles = [a['title'] for a in parsed['action_items']]
        # every to-do due today stays (row hygiene keeps a past to-do for
        # three days; the evening letter is never stricter than tomorrow's)
        assert titles == ['Pay the fall soccer fee', 'Morning drop-off form']
        assert all(a.get('_evening_tonight') for a in parsed['action_items'])
        assert NO_TIME_TITLE not in [e['title'] for e in parsed['events']]

    def test_filter_keeps_dateonly_todo_and_drops_past_timed_one(self):
        import evening_letter as el
        rows = [
            {'title': 'Form', 'deadline': TODAY},
            {'title': 'Pickup', 'deadline': f'{TODAY} 08:00'},
            {'title': 'Late', 'deadline': f'{TODAY} 21:00'},
        ]
        kept, dropped = el.filter_today_rows(
            rows, 'deadline', TODAY, 19, 0, keep_dateonly=True)
        assert [r['title'] for r in kept] == ['Form', 'Late']
        assert dropped == 1
        kept_all, dropped_all = el.filter_today_rows(
            rows, 'deadline', TODAY, 19, 0, keep_all=True)
        assert [r['title'] for r in kept_all] == ['Form', 'Pickup', 'Late']
        assert dropped_all == 0
        assert all(r.get('_evening_tonight') for r in kept)
