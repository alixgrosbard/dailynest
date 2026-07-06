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


@pytest.fixture(autouse=True)
def _disable_subject_voice(monkeypatch):
    """This suite validates the MECHANICAL subject lead lever. The founder is
    also in the 2026-07-06 SUBJECT_VOICE cohort (default ON), whose assistant-
    voice sentences supersede the mechanical lever for cohort mailboxes. Pin
    the voice kill switch OFF here so these tests exercise the mechanical lever
    in isolation; the voice lever has its own suite (test_subject_voice.py)."""
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')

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


import re as _re


def _subj(sender, parsed):
    """Return the subject the lead builder produces, exercising the REAL send
    order: HTML is built FIRST (which is what records the true rendered-row
    count the subject's '+N more' must reflect), THEN the subject. This mirrors
    generate_and_send, where _generate_html runs before _generate_subject.

    Building the HTML with db=None is supported (every db-touching pass guards
    on self.db); a couple of non-fatal '[recap] ... failed' logs are expected.
    """
    sender._generate_html_v2(parsed, _email_count(parsed))
    return sender._generate_subject_v2(parsed)


def _subj_no_html(sender, parsed):
    """The subject WITHOUT a prior HTML build (no rendered count available).
    Used to prove the fail-safe: the count is DROPPED rather than guessed."""
    # Defensively clear any rendered-count state a prior call may have set.
    for attr in ('_v2_rendered_count_available', '_v2_rendered_op_row_count',
                 '_v2_rendered_op_rows'):
        if hasattr(sender, attr):
            delattr(sender, attr)
    return sender._generate_subject_v2(parsed)


def _email_count(parsed):
    return (len(parsed.get('events') or [])
            + len(parsed.get('action_items') or []))


# Event title rows in the body carry the signature Fraunces row style with
# letter-spacing:-0.1px. Schedule-change rows and General-School lines use a
# different style, so this regex is a PARTIAL view — useful for spot-checking
# that the lead's event row is present, but NOT a complete row count. The
# authoritative body-true count is the code's own survivor scan,
# sender._v2_rendered_op_row_count, asserted directly below.
_ROW_TITLE_RE = _re.compile(r'letter-spacing:-0\.1px;">(.*?)</div>')


def _rendered_event_titles(html):
    return [_re.sub(r'<[^>]+>', '', m) for m in _ROW_TITLE_RE.findall(html)]


def _body_count(sender):
    """The code's authoritative body-true operational row count (DISTINCT rows
    surviving into the final HTML, post-fold, post-trim)."""
    assert getattr(sender, '_v2_rendered_count_available', False), (
        "HTML must be built before the subject so the body-true count exists")
    return int(sender._v2_rendered_op_row_count)


def _rendered_count(sender, parsed):
    """Build the HTML, then the subject. Returns
    (subject, html, body_count, event_title_spotcheck_list)."""
    html = sender._generate_html_v2(parsed, _email_count(parsed))
    subj = sender._generate_subject_v2(parsed)
    return subj, html, _body_count(sender), _rendered_event_titles(html)


def _parse_plus_n(subj):
    """Return the integer N from a '+ N more' suffix, or None if absent."""
    m = _re.search(r'\+\s*(\d+)\s+more', subj)
    return int(m.group(1)) if m else None


# --------------------------------------------------------------------------- #
#  Gating
# --------------------------------------------------------------------------- #

def test_founder_is_allowlisted():
    assert FOUNDER in SUBJECT_LEAD_ALLOWLIST


def test_enabled_for_founder_by_default(monkeypatch):
    monkeypatch.delenv('SUBJECT_LEAD_ENABLED', raising=False)
    assert _subject_lead_enabled(FOUNDER) is True


def test_enabled_for_all_users_after_ramp(monkeypatch):
    # Ramped to all users 2026-06-13 — a non-allowlisted mailbox is now ON.
    monkeypatch.delenv('SUBJECT_LEAD_ENABLED', raising=False)
    assert _subject_lead_enabled(OTHER) is True


def test_kill_switch_disables_for_everyone(monkeypatch):
    # The fleet kill switch overrides the ramp for ALL users.
    for off in ('false', '0', 'no', 'off'):
        monkeypatch.setenv('SUBJECT_LEAD_ENABLED', off)
        assert _subject_lead_enabled(FOUNDER) is False
        assert _subject_lead_enabled(OTHER) is False


def test_ramped_non_founder_gets_lead_subject(monkeypatch):
    # After the ramp, a non-founder with a TODAY event gets the LEAD subject,
    # not the legacy constant. (kill switch unset -> on.)
    monkeypatch.delenv('SUBJECT_LEAD_ENABLED', raising=False)
    s = _sender(OTHER)
    s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
    parsed = {'events': [{'title': "Benny's party", 'date': TODAY_STR + ' 14:00',
                          'child': 'Benny'}],
              'action_items': [], 'schedule_changes': [], 'items_to_bring': []}
    subj = _subj(s, parsed)
    assert 'party' in subj.lower()
    assert subj != 'Today from DailyNest'


def test_kill_switch_off_falls_back_to_legacy_subject(monkeypatch):
    # With the kill switch off, everyone (incl. founder) gets the legacy
    # constant subject again — proving the env flip is a true fleet rollback.
    monkeypatch.setenv('SUBJECT_LEAD_ENABLED', 'off')
    s = _sender(FOUNDER)
    s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
    parsed = {'events': [{'title': "Benny's party", 'date': TODAY_STR + ' 14:00',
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

def test_today_deadline_does_not_lead_events_only():
    # Founder rule (2026-06-13): the subject leads with EVENTS ONLY.
    # A day of nothing-but-to-dos (even a high-urgency today deadline) does
    # NOT promote a to-do into the lead — it falls to the empty-day voice.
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
    assert 'Camp forms' not in subj
    assert subj == "Your day's clear"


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


# =========================================================================== #
#  COUNT ACCURACY — the founder's verified risk.
#
#  "+ N more" MUST equal (actual rendered rows in the body) - 1, NOT the raw
#  pre-fold bucket count. A specific-but-WRONG count is the exact error we
#  cannot ship. These tests build the REAL body, count the rows the reader
#  sees, and assert the subject matches. They also assert the lead names a row
#  that is actually present.
# =========================================================================== #

def _final_html_op_row_count(html):
    """An INDEPENDENT body-truth measure built only from the final HTML — used
    to cross-check the code's tracked count never overstates the body.

    Counts the DISTINCT full operational rows the reader sees:
      * event/schedule-change rows: the Fraunces title style (letter-spacing:
        -0.1px) — one per rendered row;
      * General-School compact lines: the muted GS line style (color:#6a6a73).
    A folded pile is a single parent row, so it contributes 1. Source banners
    and section eyebrows use other styles and are intentionally excluded.
    """
    ev = len(_re.findall(r'letter-spacing:-0\.1px;">', html))
    gs = len(_re.findall(r'color:#6a6a73;margin:0;">', html))
    return ev + gs


def test_count_matches_rendered_unfolded_today():
    """No fold: three distinct today events render as three rows; the count is
    the rest after the lead = 2."""
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': "Benny's party", 'date': TODAY_STR + ' 14:00', 'child': 'Benny'},
            {'title': 'Soccer practice', 'date': TODAY_STR + ' 16:00', 'child': 'Jack'},
            {'title': 'Recital', 'date': TODAY_STR + ' 18:00', 'child': 'Lucie'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert body_count == 3
    assert _parse_plus_n(subj) == body_count - 1 == 2
    # Independent cross-check: the code's count never overstates the body.
    assert body_count <= _final_html_op_row_count(html)
    # Lead names a row that is actually in the body.
    assert 'party' in subj.lower()
    assert any('party' in t.lower() for t in ev_titles)


def test_count_matches_rendered_folded_party_pile():
    """THE BUG. One party email -> the cross-bin honoree fold collapses the
    pile into one row. The raw INPUT total overstates; the count MUST track
    the rendered rows, never the input. (As of the 2026-06-16 whole-digest
    fold the collapse happens at bucket time, so the cached buckets are
    already folded -- strictly better -- hence the baseline here is the raw
    parsed input, not the post-bucket total.)"""
    s = _sender(FOUNDER)
    D = TOMORROW_STR
    src = {'gmail_id': 'party-1', 'source_subject_full': "Benny's Party",
           'source_sender': 'Mom <mom@gmail.com>'}
    evs = [dict(src, title="Benny's Birthday Party", date=D + ' 14:00',
                child='Benny', event_id='pe0', id='pe0')]
    acts = [dict(src, task=t, deadline=D, child='Benny', _action_id=f'pa{i}')
            for i, t in enumerate([
                'Bring a gift for Benny', 'RSVP to Benny party',
                'Wear costume to Benny party', 'Drop off at Benny party venue'])]
    parsed = {'events': evs, 'action_items': acts,
              'schedule_changes': [], 'items_to_bring': []}
    # The raw INPUT total (5 rows) is GREATER than what renders (1 folded row).
    raw_total = len(evs) + len(acts)
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert body_count < raw_total, "fixture must actually fold"
    n = _parse_plus_n(subj)
    # The count equals the rendered rest, and never overstates the body.
    assert n == body_count - 1, (
        f"+N must equal rendered rest: got +{n}, body {body_count} rows")
    assert body_count <= _final_html_op_row_count(html)
    # Lead is the party, and the party row is in the body.
    assert 'party' in subj.lower()
    assert any('party' in t.lower() for t in ev_titles)


def test_count_never_overstates_distinct_pile():
    """A distinct-events pile from one school email GROUPS under a banner but
    every member stays a full row. Whatever the body shows, +N must not promise
    more than is there."""
    s = _sender(FOUNDER)
    D = TOMORROW_STR
    src = {'gmail_id': 'nl-1', 'source_subject_full': 'Spring Fair Details',
           'source_sender': 'PTA <pta@maple.org>'}
    titles = ['Bake sale opens at the gym', 'Dunk tank behind the cafeteria',
              'Face painting in the art room', 'Silent auction in the library',
              'Raffle on the main stage', 'Book swap in the courtyard']
    evs = [dict(src, title=t, date=D, child='Jack', event_id=f'fe{i}', id=f'fe{i}')
           for i, t in enumerate(titles)]
    parsed = {'events': evs, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': []}
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    n = _parse_plus_n(subj)
    assert n == body_count - 1
    assert body_count <= _final_html_op_row_count(html), (
        f"+{n} overstates: body_count {body_count} exceeds HTML rows")


def test_count_matches_after_whale_trim():
    """A whale: dozens of far-future rows push the body past the byte budget,
    so the final byte-budget pass TRIMS some rows out of the assembled HTML.
    The count must reflect the TRIMMED (final) body, not what was emitted
    before the trim."""
    s = _sender(FOUNDER)
    # One TODAY lead + a large far-future pile from many distinct sources so
    # nothing folds; the far-future rows are byte-trimmed.
    evs = [{'title': 'Field day today', 'date': TODAY_STR + ' 09:00',
            'child': 'Jack', 'gmail_id': 'today-1', 'event_id': 't0', 'id': 't0'}]
    far_base = _dt.datetime(2026, 7, 1)
    for i in range(60):
        d = (far_base + _dt.timedelta(days=i)).strftime('%Y-%m-%d')
        evs.append({
            'title': f'Distinct far-future activity number {i} with a long '
                     f'descriptive title to inflate bytes',
            'date': d + ' 10:00', 'child': 'Lucie',
            'gmail_id': f'far-{i}', 'event_id': f'f{i}', 'id': f'f{i}',
            'source_subject_full': f'Source {i}',
            'source_sender': f'org{i} <s{i}@org{i}.org>'})
    parsed = {'events': evs, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': []}
    # Tight budget to force a trim deterministically.
    s.FINAL_BYTE_BUDGET = 20_000
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    n = _parse_plus_n(subj)
    # The body was trimmed below the raw item count, and the count tracks the
    # TRIMMED body — never the pre-trim emit count.
    assert body_count < 61, "fixture must actually trim at render time"
    assert n == body_count - 1, (
        f"+{n} != rendered rest {body_count - 1}")
    assert body_count <= _final_html_op_row_count(html), (
        f"+{n} overstates trimmed body: count {body_count} > HTML rows")
    # The lead (today's field day) survives the trim and is in the body.
    assert 'field day' in subj.lower()
    assert any('field day' in t.lower() for t in ev_titles)


def test_no_html_built_drops_the_count():
    """Fail-safe: if the subject is built with NO prior HTML render (no body
    truth available), the count is DROPPED, never guessed from raw buckets.
    A subject with no count is fine; a wrong count is not."""
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': "Benny's party", 'date': TODAY_STR + ' 14:00', 'child': 'Benny'},
            {'title': 'Soccer practice', 'date': TODAY_STR + ' 16:00', 'child': 'Jack'},
            {'title': 'Recital', 'date': TODAY_STR + ' 18:00', 'child': 'Lucie'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj_no_html(s, parsed)
    # Lead still names the top item; the count is simply omitted.
    assert 'party' in subj.lower()
    assert '+' not in subj
    assert subj  # non-empty, no crash


# =========================================================================== #
#  REMAINING EXHAUSTIVE SCENARIOS (build the real body each time).
# =========================================================================== #

def test_only_dateless_todos():
    s = _sender(FOUNDER)
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Email the teacher back', 'child': 'Jack'},
            {'task': 'Find the lost library book', 'child': 'Lucie'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    n = _parse_plus_n(subj)
    assert subj
    assert n is None or n == max(0, body_count - 1)
    assert body_count <= _final_html_op_row_count(html)


def test_schedule_change_today_leads():
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Math class', 'date': LATER_STR, 'child': 'Jack'}],
        'action_items': [],
        'schedule_changes': [
            {'change': 'Early dismissal at noon', 'date': TODAY_STR,
             'child': 'Family'},
        ],
        'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert 'early dismissal' in subj.lower()
    assert 'today' in subj.lower()
    n = _parse_plus_n(subj)
    # The schedule-change row + the Math-class row = 2 body rows -> +1.
    assert n == body_count - 1
    assert body_count <= _final_html_op_row_count(html)


def test_future_todo_does_not_lead_events_only():
    # Founder rule (2026-06-13): to-dos never lead, even a high-urgency one,
    # even when there is no event today or tomorrow. Events-only lead.
    s = _sender(FOUNDER)
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Submit camp medical forms', 'deadline': LATER_STR,
             'urgency': 'high', 'child': 'Family'},
            {'task': 'Pay spring dues', 'deadline': '2026-06-30',
             'urgency': 'low', 'child': 'Family'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert 'camp medical forms' not in subj.lower()
    assert subj == "Your day's clear"


def test_all_emoji_title_falls_through_not_blank():
    """A lead whose title sanitizes to empty must NOT yield a blank or
    count-only subject; the builder falls through to the next datable item."""
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': '🎉🎊✨', 'date': TODAY_STR + ' 09:00', 'child': 'Family'},
            {'title': 'Picture day', 'date': TODAY_STR + ' 10:00', 'child': 'Family'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert subj.strip()
    assert '🎉' not in subj
    # The subject must lead with a REAL title (not just a count / day word).
    assert subj.strip().lower() not in ('today', '+ 1 more', 'today + 1 more')
    assert not subj.lstrip().startswith('+')


def test_fail_open_to_legacy_on_crash(monkeypatch):
    """Any exception inside the lead builder must fall through to the legacy
    subject, never crash the send."""
    s = _sender(FOUNDER)
    s._v2_digest_state = DIGEST_STATE_TODAY_POPULATED
    parsed = {
        'events': [{'title': "Benny's party", 'date': TODAY_STR + ' 14:00',
                    'child': 'Benny'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }

    def _boom(*a, **k):
        raise RuntimeError('synthetic lead failure')

    monkeypatch.setattr(s, '_v2_subject_lead', _boom)
    # No crash; falls through to the v3 legacy constant subject.
    subj = s._generate_subject_v2(parsed)
    assert subj == 'Today from DailyNest'


def test_subject_fits_budget_after_threading_stamp():
    """(a) the visible lead+suffix stays within budget AND the threading stamp
    still appends cleanly."""
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': ('Annual all-school spring fundraising gala and silent '
                       'auction celebration evening downtown'),
             'date': TODAY_STR + ' 18:00', 'child': 'Family'},
            {'title': 'Field trip', 'date': TOMORROW_STR, 'child': 'Jack'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert len(subj) <= DigestSender._SUBJECT_LEAD_MAX
    full = s._thread_unique_subject(subj)
    assert 'Jun 13' in full
    assert full.count('Jun 13') == 1


# --------------------------------------------------------------------------- #
#  Founder rework 2026-06-13: event-led, soonest-first, WHEN-prefix, clean title
# --------------------------------------------------------------------------- #

def test_today_event_uses_today_prefix():
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Picture day', 'date': TODAY_STR + ' 09:00',
                    'child': 'Family'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Today: ')
    assert 'Picture day' in subj


def test_tomorrow_event_uses_tomorrow_prefix():
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Field trip', 'date': TOMORROW_STR + ' 08:30',
                    'child': 'Jack'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Tomorrow: ')
    assert 'Field trip' in subj


def test_future_event_uses_coming_up_prefix_with_weekday():
    # LATER_STR = 2026-06-16 is a Tuesday; nothing today/tomorrow.
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Swim meet', 'date': LATER_STR + ' 10:00',
                    'child': 'Lucie'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Coming up: ')
    assert 'Swim meet' in subj
    assert 'Tue' in subj          # weekday named because prefix isn't specific


def test_soonest_event_leads_over_later_event():
    s = _sender(FOUNDER)
    parsed = {
        'events': [
            {'title': 'Swim meet', 'date': LATER_STR + ' 10:00', 'child': 'Lucie'},
            {'title': 'Field trip', 'date': TOMORROW_STR + ' 08:30', 'child': 'Jack'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Tomorrow: ')
    assert 'Field trip' in subj
    assert 'Swim meet' not in subj


def test_event_leads_even_when_a_todo_is_sooner():
    # A payment to-do due TODAY must NOT beat a real event tomorrow.
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Dance recital', 'date': TOMORROW_STR + ' 17:00',
                    'child': 'Lucie'}],
        'action_items': [{'task': 'Pay $326.09 for Lucie by Monday',
                          'deadline': TODAY_STR, 'urgency': 'high',
                          'child': 'Lucie'}],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Tomorrow: ')
    assert 'Dance recital' in subj
    assert '326' not in subj          # the payment never reaches the subject
    assert 'Pay' not in subj


def test_session_qualifier_stripped_from_lead_title():
    # The real-data case the founder flagged: long session qualifier garbled
    # the truncated title. Now stripped so it leads clean.
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Dance with Miss Rachel Winter/Spring Session',
                    'date': TOMORROW_STR + ' 16:00', 'child': 'Lucie'}],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Tomorrow: ')
    assert 'Dance with Miss Rachel' in subj
    assert 'Session' not in subj
    assert '/' not in subj            # no "Winter/ Spring..." fragment


def test_session_strip_does_not_eat_meaningful_season():
    # "Spring Concert" must survive — only season+session-word / season-pair go.
    assert (DigestSender._v2_strip_session_qualifier('Spring Concert')
            == 'Spring Concert')
    assert (DigestSender._v2_strip_session_qualifier('Winter Wonderland')
            == 'Winter Wonderland')
    # season pair + session word -> stripped
    assert (DigestSender._v2_strip_session_qualifier(
        'Dance with Miss Rachel Winter/Spring Session')
        == 'Dance with Miss Rachel')
    # single season + explicit session word -> stripped
    assert (DigestSender._v2_strip_session_qualifier('Soccer Spring Session')
            == 'Soccer')


def test_schedule_change_today_leads_over_event_today():
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Recital', 'date': TODAY_STR + ' 18:00',
                    'child': 'Lucie'}],
        'action_items': [],
        'schedule_changes': [{'change': 'Early dismissal at noon',
                              'date': TODAY_STR, 'child': 'Family'}],
        'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert subj.startswith('Today: ')
    assert 'Early dismissal' in subj


def test_todos_still_counted_in_plus_n_even_though_they_dont_lead():
    # The lead is an event; to-dos don't lead but DO count toward "+ N more".
    s = _sender(FOUNDER)
    parsed = {
        'events': [{'title': 'Picture day', 'date': TODAY_STR + ' 09:00',
                    'child': 'Family'}],
        'action_items': [
            {'task': 'Sign permission slip', 'deadline': TODAY_STR},
            {'task': 'Pay dues', 'deadline': LATER_STR},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj, html, body_count, ev_titles = _rendered_count(s, parsed)
    assert subj.startswith('Today: ')
    assert 'Picture day' in subj
    n = _parse_plus_n(subj)
    assert n is None or n == body_count - 1


# ---- MONEY-LEAD GUARD (founder 2026-06-24): money items never lead the subject ----
import os as _os_money


def _mk():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def test_money_item_detector():
    s = _mk()
    for t in ["Brearley tuition invoice #18179213 for Chloe",
              "Pay the camp balance of $1,525",
              "Tuition auto-debit scheduled July 1",
              "Account statement ready to review",
              "Your receipt for the order"]:
        assert s._is_money_item(t) is True, t
    for t in ["Field Day Friday", "Magic Show at Ramapo",
              "RSVP to Benny's birthday party", "Pack a bathing suit"]:
        assert s._is_money_item(t) is False, t


def test_money_never_leads_subject_when_flag_on():
    s = _mk()
    _os_money.environ["MONEY_LEAD_GUARD"] = "1"
    try:
        # a money item is blocked from leading the subject...
        assert s._subject_lead_blocked("Brearley tuition invoice for Chloe", {}) is True
        # ...a real kid event is NOT blocked.
        assert s._subject_lead_blocked("Field Day Friday at school", {}) is False
    finally:
        _os_money.environ.pop("MONEY_LEAD_GUARD", None)


def test_money_lead_guard_default_on_blocks():
    s = _mk()
    _os_money.environ.pop("MONEY_LEAD_GUARD", None)
    # founder FINAL rule 2026-06-25: money-never-leads is DEFAULT-ON. A money item
    # is blocked from leading the subject even with the env var unset.
    assert s._subject_lead_blocked("Brearley tuition invoice for Chloe", {}) is True


def test_money_lead_guard_kill_switch_off_unblocks():
    s = _mk()
    _os_money.environ["MONEY_LEAD_GUARD"] = "0"
    try:
        # kill switch -> the money rule no longer blocks (legacy behavior restored).
        assert s._subject_lead_blocked("Brearley tuition invoice for Chloe", {}) is False
    finally:
        _os_money.environ.pop("MONEY_LEAD_GUARD", None)
