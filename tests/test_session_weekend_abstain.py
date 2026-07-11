"""CLASS 8 (2026-07-10, nehaleelaruch spot-check): implausible weekend
session-start dates get demoted to undated.

Camp sessions don't start Sat/Sun. A session/camp-START event dated on a weekend
is almost always a mis-bound date (a different event's real Saturday sewn onto a
vague 'late July/August session'). The tripwire demotes it to undated unless the
source explicitly places the start on that weekend day.

Anchor: 'Camp Southampton late July/August session' dated Saturday Jul 25 —
plausibly Bodie's Camp-Walden return date mis-bound to the SCC session row.

Flag SESSION_START_WEEKEND_ABSTAIN, default OFF; the helper is pure/deterministic
(caller owns the flag).
"""
import datetime
import date_provenance as dp


def _ev(title, date, src='E1'):
    return {'title': title, 'date': date, 'start_time': date, 'source_email_id': src}


def _email(body, subject='', eid='E1'):
    return [{'id': eid, 'subject': subject, 'body': body}]


def test_saturday_jul25_is_a_saturday():
    assert datetime.date(2026, 7, 25).strftime('%A') == 'Saturday'


def test_anchor_weekend_session_demoted():
    pd = {'events': [_ev('Camp Southampton late July/August session', '2026-07-25')]}
    n = dp.demote_implausible_session_dates(
        pd, _email('Welcome to camp! Your late July/August session is coming up.',
                   subject='Re: Welcome to Camp 2026!'))
    assert n == 1
    ev = pd['events'][0]
    assert ev['date'] == '' and ev['start_time'] == ''
    assert ev['all_day'] is True
    assert ev.get('_session_weekend_demoted') is True


def test_legit_saturday_party_untouched():
    # A birthday party genuinely on a Saturday is NOT a session -> not policed.
    pd = {'events': [_ev("Ada's Birthday Party", '2026-07-25', src='E2')]}
    n = dp.demote_implausible_session_dates(
        pd, _email('Join us Saturday!', subject='Party', eid='E2'))
    assert n == 0
    assert pd['events'][0]['date'] == '2026-07-25'


def test_explicit_starts_saturday_honored():
    pd = {'events': [_ev('Chess session', '2026-07-25', src='E3')]}
    n = dp.demote_implausible_session_dates(
        pd, _email('The session starts Saturday July 25.', subject='Chess', eid='E3'))
    assert n == 0
    assert pd['events'][0]['date'] == '2026-07-25'


def test_explicit_first_day_saturday_honored():
    pd = {'events': [_ev('Camp session', '2026-07-25', src='E3b')]}
    n = dp.demote_implausible_session_dates(
        pd, _email('First day is Saturday.', subject='Camp', eid='E3b'))
    assert n == 0
    assert pd['events'][0]['date'] == '2026-07-25'


def test_weekday_session_untouched():
    # Jul 20 2026 is a Monday -> a plausible session start.
    assert datetime.date(2026, 7, 20).strftime('%A') == 'Monday'
    pd = {'events': [_ev('Second Half Session Start', '2026-07-20', src='E4')]}
    n = dp.demote_implausible_session_dates(pd, _email('x', eid='E4'))
    assert n == 0
    assert pd['events'][0]['date'] == '2026-07-20'


def test_non_session_weekend_event_untouched():
    # A weekend event that isn't a session start (no session/start cue) is not
    # policed even on a Saturday.
    pd = {'events': [_ev('Visiting Day', '2026-07-25', src='E5')]}
    n = dp.demote_implausible_session_dates(pd, _email('x', eid='E5'))
    assert n == 0
    assert pd['events'][0]['date'] == '2026-07-25'


def test_no_source_email_weekend_session_still_demoted():
    # No source text to prove an explicit weekend start -> conservative-toward-
    # demotion here (a weekend SESSION start with no proof is implausible).
    pd = {'events': [_ev('Camp session', '2026-07-25', src='MISSING')]}
    n = dp.demote_implausible_session_dates(pd, [])
    assert n == 1
    assert pd['events'][0]['date'] == ''


def test_flag_default_off():
    import os
    os.environ.pop('SESSION_START_WEEKEND_ABSTAIN', None)
    assert dp._session_weekend_abstain_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('SESSION_START_WEEKEND_ABSTAIN', '1')
    assert dp._session_weekend_abstain_enabled() is True


def test_fail_open():
    assert dp.demote_implausible_session_dates({'events': [None]}, []) == 0
    assert dp.demote_implausible_session_dates({}, []) == 0


# Principal night-4 fix-first: bare start verbs need a session noun; parties
# NEVER qualify, so a Saturday party keeps its date.
def test_saturday_party_with_starts_keeps_date():
    from date_provenance import _is_session_start_title
    assert not _is_session_start_title("Birthday party starts at 2pm")
    assert not _is_session_start_title("Pizza party begins after school")
    assert not _is_session_start_title("Colette's 5th Birthday Pool Party")


def test_bare_start_with_session_noun_still_qualifies():
    from date_provenance import _is_session_start_title
    assert _is_session_start_title("Camp Southampton late July/August session")
    assert _is_session_start_title("Fall semester begins")
    assert _is_session_start_title("Summer program starts next week")
