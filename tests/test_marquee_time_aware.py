"""Time-aware MARQUEE selection (founder-gated): the hero headline + subject
must not LEAD with a today item whose time has already passed — including a
date-only / all-day event late in the day. Regression: the 2026-05-30 5:03pm
digest led with "Lucie: Ramapo PLAY Date." hours after it happened.

Selection-only: the item still renders in the body. For non-founder mailboxes
the behavior is byte-identical to before (the gate is off)."""
import datetime as _dt

from digest_sender import DigestSender, _MARQUEE_DATE_ONLY_STALE_HOUR

FOUNDER = 'alixgrosbard@gmail.com'
OTHER = 'someone@else.com'

DATEONLY_TODAY = {'child': 'Lucie', 'title': 'Ramapo PLAY Date', 'date': '2026-05-30'}


def _sender(email, now):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = email
    s._v2_now_local = lambda: now          # deterministic "now"
    return s


def _evening():
    return _dt.datetime(2026, 5, 30, _MARQUEE_DATE_ONLY_STALE_HOUR, 3)


def _morning():
    return _dt.datetime(2026, 5, 30, 9, 0)


# ---- hero headline ----

def test_dateonly_event_does_not_lead_in_evening_for_founder():
    coral, _ = _sender(FOUNDER, _evening())._v2_compose_daily_headline(
        [], [], [DATEONLY_TODAY], state=None)
    assert 'Ramapo' not in coral          # demoted; greeting fallback instead


def test_dateonly_event_leads_in_morning_for_founder():
    coral, _ = _sender(FOUNDER, _morning())._v2_compose_daily_headline(
        [], [], [DATEONLY_TODAY], state=None)
    assert coral == 'Lucie: Ramapo PLAY Date'


def test_ramped_nonfounder_also_demotes_in_evening():
    # RAMPED to all users 2026-05-31: a non-founder now ALSO gets the time-aware
    # demote in the evening (gate flipped from the parked frozenset to all).
    coral, _ = _sender(OTHER, _evening())._v2_compose_daily_headline(
        [], [], [DATEONLY_TODAY], state=None)
    assert 'Ramapo' not in coral


def test_timed_past_excluded_future_leads():
    past = {'child': 'Lucie', 'title': 'Morning Assembly', 'date': '2026-05-30 09:00'}
    future = {'child': 'Jack', 'title': 'Evening Recital', 'date': '2026-05-30 19:30'}
    coral, _ = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 0))._v2_compose_daily_headline(
        [], [], [past, future], state=None)
    assert 'Recital' in coral and 'Assembly' not in coral


def test_timed_within_grace_still_leads():
    # event 5 min ago is still within the 15-min grace -> still leads
    just_past = {'child': 'Jack', 'title': 'Pickup', 'date': '2026-05-30 16:55'}
    coral, _ = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 0))._v2_compose_daily_headline(
        [], [], [just_past], state=None)
    assert 'Pickup' in coral


# ---- fail-open on sloppy time formats (adversarial review MEDIUM) ----

def test_sloppy_7pm_format_fails_open_and_leads_in_evening():
    # '7pm' (no colon) can't be confidently parsed -> keep leading, don't blank
    ev = {'child': 'Lucie', 'title': 'Spring Concert', 'date': '2026-05-30 7pm'}
    coral, _ = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 30))._v2_compose_daily_headline(
        [], [], [ev], state=None)
    assert 'Spring Concert' in coral


def test_twelve_hour_pm_parsed_correctly_leads():
    # '7:00 PM' must be read as 19:00 (not 07:00) -> still upcoming at 17:30
    ev = {'child': 'Lucie', 'title': 'Spring Concert', 'date': '2026-05-30 7:00 PM'}
    coral, _ = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 30))._v2_compose_daily_headline(
        [], [], [ev], state=None)
    assert 'Spring Concert' in coral


def test_twelve_hour_am_event_demoted_in_evening():
    # '9:00 AM' is genuinely past by 17:30 -> demoted from the lead
    ev = {'child': 'Lucie', 'title': 'Morning Sing', 'date': '2026-05-30 9:00 AM'}
    coral, _ = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 30))._v2_compose_daily_headline(
        [], [], [ev], state=None)
    assert 'Morning Sing' not in coral


def test_out_of_range_time_fails_open():
    ev = {'child': 'Jack', 'title': 'Garbled Event', 'date': '2026-05-30 24:99'}
    coral, _ = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 30))._v2_compose_daily_headline(
        [], [], [ev], state=None)
    assert 'Garbled Event' in coral


# ---- evening / actual-time framing (#30) ----

def test_evening_actual_founder_evening_true():
    assert _sender(FOUNDER, _dt.datetime(2026, 5, 30, 17, 0))._v2_evening_actual() is True
    assert _sender(FOUNDER, _dt.datetime(2026, 5, 30, 20, 30))._v2_evening_actual() is True


def test_evening_actual_founder_morning_false():
    assert _sender(FOUNDER, _dt.datetime(2026, 5, 30, 7, 0))._v2_evening_actual() is False
    assert _sender(FOUNDER, _dt.datetime(2026, 5, 30, 16, 59))._v2_evening_actual() is False


def test_evening_actual_ramped_to_all_users():
    # RAMPED 2026-05-31: evening framing now applies to all users (flag on),
    # so a non-founder in the evening is evening-actual too.
    assert _sender(OTHER, _dt.datetime(2026, 5, 30, 20, 30))._v2_evening_actual() is True
    # still time-gated: any user before the cutoff is False
    assert _sender(OTHER, _dt.datetime(2026, 5, 30, 7, 0))._v2_evening_actual() is False


def test_narrative_swaps_schedule_change_copy_in_evening():
    s = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 20, 30))
    sc = [{'change': 'Last day of school - dismissal at 12:00pm', 'date': '2026-06-09'}]
    html = s._v2_narrative_html({}, sc, [], [], [], state=None)
    assert 'before the day gets going' not in html
    assert 'before tomorrow' in html


def test_narrative_keeps_morning_copy_in_morning():
    s = _sender(FOUNDER, _dt.datetime(2026, 5, 30, 7, 0))
    sc = [{'change': 'Last day of school - dismissal at 12:00pm', 'date': '2026-06-09'}]
    html = s._v2_narrative_html({}, sc, [], [], [], state=None)
    assert 'before the day gets going' in html


def test_narrative_ramped_nonfounder_gets_evening_copy():
    # RAMPED 2026-05-31: evening copy now applies to all users in the evening.
    s = _sender(OTHER, _dt.datetime(2026, 5, 30, 20, 30))
    sc = [{'change': 'Last day of school - dismissal at 12:00pm', 'date': '2026-06-09'}]
    html = s._v2_narrative_html({}, sc, [], [], [], state=None)
    assert 'before the day gets going' not in html
    assert 'before tomorrow' in html


# ---- subject line ----

def test_subject_falls_through_to_next_upcoming_in_evening():
    nextwk = {'child': 'Jack', 'title': 'Field Day', 'date': '2026-06-05'}
    subj = _sender(FOUNDER, _evening())._v2_subject_for_combined(
        [], [], [DATEONLY_TODAY, nextwk], [])
    assert 'today' not in subj.lower()
    assert 'Field Day' in subj


def test_subject_leads_today_in_morning():
    subj = _sender(FOUNDER, _morning())._v2_subject_for_combined(
        [], [], [DATEONLY_TODAY], [])
    assert 'Ramapo PLAY Date today' in subj


def test_subject_ramped_nonfounder_falls_through_in_evening():
    # RAMPED 2026-05-31: a non-founder's evening subject now also drops the
    # passed date-only event and falls through to the next upcoming item.
    nextwk = {'child': 'Jack', 'title': 'Field Day', 'date': '2026-06-05'}
    subj = _sender(OTHER, _evening())._v2_subject_for_combined(
        [], [], [DATEONLY_TODAY, nextwk], [])
    assert 'today' not in subj.lower()
    assert 'Field Day' in subj
