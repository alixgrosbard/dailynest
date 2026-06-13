"""Open-rate subject-line lever: "lead with the most important thing".

Founder-gated (SUBJECT_LEAD_ALLOWLIST + SUBJECT_LEAD_ENABLED kill switch).
The subject names the single highest-priority item in the digest plus a count
of the rest, while a per-day date stamp (added by _thread_unique_subject) keeps
Gmail threading one-thread-per-day. Non-allowlisted mailboxes keep the legacy
"Today from DailyNest" subject byte-for-byte; the A/B 'old' variant keeps the
legacy subject for side-by-side comparison.

Hypothesis under test: generic constant subjects suppress opens. Measure the
open rate before widening past the founder.
"""
import datetime as _dt

import pytest

from digest_sender import (
    DigestSender,
    SUBJECT_LEAD_ALLOWLIST,
    _subject_lead_enabled,
    DIGEST_STATE_TODAY_POPULATED,
)

FOUNDER = 'alixgrosbard@gmail.com'
OTHER = 'someone@else.com'

# A Friday so weekday names are stable.
TODAY = _dt.datetime(2026, 6, 13, 8, 0)        # Sat Jun 13 8am (morning send)
TODAY_STR = '2026-06-13'
TOMORROW_STR = '2026-06-14'
LATER_STR = '2026-06-16'


def _sender(email=FOUNDER, now=TODAY):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = now      # pin "today" (used by _v2_now_local cache)
    s._v2_now_local = lambda: now    # belt + suspenders
    # Pretend the v3 two-state framing is OFF so the lead lever drives the
    # subject directly (v3 state only matters for the legacy fallback path).
    s._v2_digest_state = None
    return s


def _subj(sender, parsed):
    """Return the subject the lead builder produces (pre threading stamp)."""
    return sender._generate_subject_v2(parsed)


# --------------------------------------------------------------------------- #
#  Gating
# --------------------------------------------------------------------------- #

def test_founder_is_allowlisted():
    assert FOUNDER in SUBJECT_LEAD_ALLOWLIST


def test_enabled_for_founder_by_default(monkeypatch):
    monkeypatch.delenv('SUBJECT_LEAD_ENABLED', raising=False)
    assert _subject_lead_enabled(FOUNDER) is True


def test_disabled_for_non_allowlisted(monkeypatch):
    monkeypatch.delenv('SUBJECT_LEAD_ENABLED', raising=False)
    assert _subject_lead_enabled(OTHER) is False


def test_kill_switch_disables_even_for_founder(monkeypatch):
    monkeypatch.setenv('SUBJECT_LEAD_ENABLED', 'false')
    assert _subject_lead_enabled(FOUNDER) is False
    monkeypatch.setenv('SUBJECT_LEAD_ENABLED', '0')
    assert _subject_lead_enabled(FOUNDER) is False
    monkeypatch.setenv('SUBJECT_LEAD_ENABLED', 'off')
    assert _subject_lead_enabled(FOUNDER) is False


def test_non_allowlisted_gets_legacy_subject():
    # A non-founder with a TODAY event keeps the constant v3 subject.
    s = _sender(OTHER)
    s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
    parsed = {'events': [{'title': "Benny's party", 'date': TODAY_STR,
                          'child': 'Benny'}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    subj = _subj(s, parsed)
    assert 'party' not in subj.lower()
    assert subj == 'Today from DailyNest'


# --------------------------------------------------------------------------- #
#  Shape: TODAY event leads
# --------------------------------------------------------------------------- #

def test_today_event_shape():
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': "Benny's party", 'date': TODAY_STR + ' 14:00', 'child': 'Benny'},
            {'title': 'Soccer practice', 'date': TODAY_STR + ' 16:00', 'child': 'Jack'},
            {'title': 'Recital', 'date': TODAY_STR + ' 18:00', 'child': 'Lucie'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    # "Benny's party today + 2 more"  (kid prefix not duplicated, count of rest)
    assert 'party' in subj.lower()
    assert 'today' in subj.lower()
    assert '+ 2' in subj
    assert 'more' in subj.lower()


def test_today_single_event_no_count():
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Picture day', 'date': TODAY_STR + ' 09:00',
                    'child': 'Family'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'Picture day' in subj
    assert 'today' in subj.lower()
    assert '+' not in subj          # nothing else to count


# --------------------------------------------------------------------------- #
#  Shape: TODAY deadline (action) leads when there's no live today event
# --------------------------------------------------------------------------- #

def test_today_deadline_shape():
    s = _sender(FOUNDER)
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Camp forms due', 'deadline': TODAY_STR, 'urgency': 'high',
             'child': 'Family'},
            {'task': 'Sign permission slip', 'deadline': TOMORROW_STR},
            {'task': 'Pay dues', 'deadline': LATER_STR},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'Camp forms' in subj
    assert 'today' in subj.lower()
    # 2 other items remain (tomorrow + later)
    assert '+ 2' in subj


# --------------------------------------------------------------------------- #
#  Shape: TOMORROW event leads when today is empty
# --------------------------------------------------------------------------- #

def test_tomorrow_event_shape():
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': 'Field trip', 'date': TOMORROW_STR + ' 08:30', 'child': 'Jack'},
            {'title': 'Swim meet', 'date': LATER_STR + ' 10:00', 'child': 'Lucie'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'Field trip' in subj
    assert 'tomorrow' in subj.lower()
    assert '+ 1' in subj


# --------------------------------------------------------------------------- #
#  Empty-day forward-looking fallback
# --------------------------------------------------------------------------- #

def test_empty_day_fallback():
    s = _sender(FOUNDER)
    parsed = {'events': [], 'action_items': [], 'schedule_changes': [],
              'items_to_bring': []}
    subj = _subj(s, parsed)
    # Clean forward-looking fallback; no "+N", no crash.
    assert subj
    assert 'clear' in subj.lower() or 'quiet' in subj.lower()
    assert '+' not in subj


# --------------------------------------------------------------------------- #
#  Threading: per-day token differs across two dates (Gmail one-thread-per-day)
# --------------------------------------------------------------------------- #

def test_per_day_token_differs_across_dates():
    parsed = {
        'events': [{'title': 'Picture day', 'date': '2026-06-13 09:00',
                    'child': 'Family'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    s1 = _sender(FOUNDER, now=_dt.datetime(2026, 6, 13, 8, 0))
    s2 = _sender(FOUNDER, now=_dt.datetime(2026, 6, 14, 8, 0))
    # The subject sent over the wire is the lead subject + the date stamp.
    full1 = s1._thread_unique_subject(_subj(s1, parsed))
    full2 = s2._thread_unique_subject(_subj(s2, parsed))
    assert full1 != full2
    assert 'Jun 13' in full1
    assert 'Jun 14' in full2
    # The "+N · date" suffix stays intact: the date stamp is appended after a ·
    assert full1.endswith('· Jun 13')


def test_thread_stamp_not_doubled():
    # Lead subject must not itself contain the date stamp, so threading adds
    # exactly one (idempotency relies on the stamp appearing once).
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Picture day', 'date': TODAY_STR + ' 09:00',
                    'child': 'Family'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    lead = _subj(s, parsed)
    full = s._thread_unique_subject(lead)
    assert full.count('Jun 13') == 1


# --------------------------------------------------------------------------- #
#  Length: long lead truncates at a word boundary, suffix intact
# --------------------------------------------------------------------------- #

def test_long_lead_truncates_at_word_boundary_suffix_intact():
    s = _sender(FOUNDER)
    # ONE long today event (it's the only thing today, so it leads) plus three
    # future items so the "+ N more" count is high and the lead must be cut.
    long_title = ('Annual all-school spring fundraising gala and silent '
                  'auction celebration evening')
    parsed = {
        'events': [
            {'title': long_title, 'date': TODAY_STR + ' 18:00', 'child': 'Family'},
            {'title': 'Field trip', 'date': TOMORROW_STR, 'child': 'Jack'},
            {'title': 'Swim meet', 'date': LATER_STR, 'child': 'Lucie'},
            {'title': 'Recital', 'date': LATER_STR, 'child': 'Benny'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    full = s._thread_unique_subject(subj)
    # The lead was genuinely truncated (ellipsis present).
    assert '…' in subj
    # No dangling mid-word fragment: the cut backs off to a space, so the char
    # right before the ellipsis is a complete-word character, not a partial of
    # the next word being split — i.e. there is a space-delimited word boundary.
    head = subj.split('…')[0]
    assert head == head.rstrip()        # no trailing space left dangling
    assert ' ' in head                  # backed off to a real word boundary
    # The whole visible subject stays inbox-preview friendly.
    assert len(subj) <= 60
    # The "+N more" tail + the day word survive in full despite the cut.
    assert 'today' in subj.lower()
    assert '+ 3 more' in subj
    # And the threading stamp still appends cleanly after the intact suffix.
    assert full.endswith('+ 3 more · Jun 13')


# --------------------------------------------------------------------------- #
#  Sanitizers: emoji / dash / kid-prefix stripped from the lead
# --------------------------------------------------------------------------- #

def test_emoji_dash_kid_prefix_stripped():
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': "Benny — Crazy Hat Day 🎉", 'date': TODAY_STR + ' 09:00',
             'child': 'Benny'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert '🎉' not in subj
    assert '—' not in subj                 # em-dash softened/removed
    # The "Benny —" kid prefix is render noise; the kid is conveyed elsewhere.
    assert 'Crazy Hat Day' in subj
    # leading "Benny —" prefix collapsed, not duplicated as "Benny — Benny..."
    assert subj.lower().count('benny') <= 1


# --------------------------------------------------------------------------- #
#  A/B 'old' variant keeps the legacy subject for comparison
# --------------------------------------------------------------------------- #

def test_old_variant_keeps_legacy_subject_for_founder():
    s = _sender(FOUNDER)
    s._render_variant = 'old'
    s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
    parsed = {
        'events': [{'title': "Benny's party", 'date': TODAY_STR + ' 14:00',
                    'child': 'Benny'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    # 'old' = the legacy constant subject, NOT the new lead subject.
    assert 'party' not in subj.lower()
    assert subj == 'Today from DailyNest'
