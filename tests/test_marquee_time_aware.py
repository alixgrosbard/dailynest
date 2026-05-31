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


def test_gate_nonfounder_leads_even_in_evening():
    # the gate is OFF for everyone else — byte-identical to today's behavior
    coral, _ = _sender(OTHER, _evening())._v2_compose_daily_headline(
        [], [], [DATEONLY_TODAY], state=None)
    assert coral == 'Lucie: Ramapo PLAY Date'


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


def test_subject_nonfounder_unchanged_in_evening():
    subj = _sender(OTHER, _evening())._v2_subject_for_combined(
        [], [], [DATEONLY_TODAY], [])
    assert 'Ramapo PLAY Date today' in subj
