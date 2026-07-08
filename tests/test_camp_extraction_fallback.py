"""Camp EXTRACTION FALLBACK (flag CAMP_EXTRACTION_FALLBACK, default OFF).

The Horace Mann gap (verified on prod, Jul 6 coverage audit): a family's camp
mail is captured every time (camp_recall / registered / detected tier), but the
general parser AND the cue-proximity backstop (recover_camp_dates, which needs a
date near an event cue) both produce ZERO events — the dates live in
portal/attachment phrasing with no anchor. This last-resort pass, keyed on the
SCAN TIER (not content heuristics, since the Horace Mann sender carries no 'camp'
token), reads ABSOLUTE body dates (date_reader — never a relative/guessed date)
into pending_events with _routing_source='camp_date_recovery'.

These call the fallback directly (a captured camp email that yielded nothing) —
recover_camp_dates_fallback is what block 0d2 wires in behind the flag.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import (
    recover_camp_dates_fallback,
    recover_camp_dates,
    _email_is_camp_tier,
    _camp_extraction_fallback_enabled,
    CAMP_FALLBACK_MAX_EVENTS_PER_EMAIL,
)


def _tier_email(subject, body, sender='katie_diaz@horacemann.org', gid='g1',
                date='Mon, 1 Jun 2026 09:00:00'):
    """A camp-TIER-captured email: the scanner stamped _appears_camp=True even
    though the sender (horacemann.org) carries no 'camp' token."""
    return {'id': gid, 'subject': subject, 'body': body, 'sender': sender,
            'date': date, '_appears_camp': True}


def _children():
    return [{'name': 'Ari', 'camp': 'Camp HMLD'}]


# ---- the core Horace Mann state: captured, zero output -> recovered ----------

def test_body_date_with_no_event_cue_is_recovered_via_tier():
    # No 'first day / session / drop-off' cue near the date, so recover_camp_dates
    # (cue-proximity) mints nothing — the exact gap. But the email IS camp-tier,
    # so the fallback trusts the absolute body date.
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'Summer at Horace Mann — important information',
        'Please note that our program runs on June 30, 2026. See the parent '
        'portal for the full schedule.')
    # recover_camp_dates alone finds nothing (no event cue near the date, and the
    # sender is not a camp domain / detected camp).
    assert recover_camp_dates(dict(res), [em], _children()) == []
    added = recover_camp_dates_fallback(res, [em], _children())
    assert len(added) == 1
    ev = added[0]
    assert ev['date'][:10] == '2026-06-30'
    assert ev.get('_routing_source') == 'camp_date_recovery'
    assert ev.get('_recovered_from') == 'camp_date'
    assert ev in res['events']


def test_recovered_event_attributes_to_registered_kid_when_matchable():
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'Camp HMLD schedule for Ari',
        "Ari's group meets on July 7, 2026 for the first gathering.")
    added = recover_camp_dates_fallback(res, [em], _children())
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-07-07'
    # Attribution rides the normal camp-kid matcher; Family is acceptable when
    # unsure, a registered kid when the matcher resolves one.
    assert added[0]['child_name'] in ('Ari', 'Family')


# ---- provenance contract: NEVER a guessed / relative date --------------------

def test_relative_dates_are_not_recovered():
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'Reminder from camp',
        'Camp starts tomorrow! We will see you next Monday for pickup.')
    added = recover_camp_dates_fallback(res, [em], _children())
    # 'tomorrow' / 'next Monday' are inferred, not verbatim-in-body -> never minted.
    assert added == []
    assert res['events'] == []


def test_no_date_in_body_recovers_nothing():
    res = {'events': [], 'action_items': []}
    em = _tier_email('Welcome to camp', 'We are so glad your child is joining us.')
    assert recover_camp_dates_fallback(res, [em], _children()) == []


# ---- scope: camp-tier ONLY ---------------------------------------------------

def test_non_tier_email_untouched():
    res = {'events': [], 'action_items': []}
    # Same body, but NOT camp-tier (no _appears_camp, non-camp sender).
    em = {'id': 'g9', 'subject': 'Newsletter',
          'body': 'Our program runs on June 30, 2026.',
          'sender': 'news@retailer.com', 'date': 'Mon, 1 Jun 2026 09:00:00'}
    assert recover_camp_dates_fallback(res, [em], _children()) == []
    assert res['events'] == []


def test_detected_camp_domain_counts_as_tier():
    # No _appears_camp flag, but the sender's domain is a detected camp for this
    # family -> equivalent tier signal.
    res = {'events': [], 'action_items': []}
    em = {'id': 'g2', 'subject': 'Program dates',
          'body': 'The season begins June 30, 2026.',
          'sender': 'office@hmld-camp.org', 'date': 'Mon, 1 Jun 2026 09:00:00'}
    assert _email_is_camp_tier(em) is False
    added = recover_camp_dates_fallback(
        res, [em], _children(), detected_camp_domains={'hmld-camp.org'})
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-30'


# ---- no duplicates: an email that already extracted is skipped ---------------

def test_email_with_existing_event_untouched():
    # recover_camp_dates already minted an event for this gid -> fallback skips it.
    res = {'events': [
        {'title': 'Camp first day', 'date': '2026-06-30', 'gmail_id': 'g1',
         'source_email_id': 'g1', 'child_name': 'Ari'}],
        'action_items': []}
    em = _tier_email(
        'Camp info',
        'The first day is June 30, 2026. Visiting day is July 15, 2026.')
    added = recover_camp_dates_fallback(res, [em], _children())
    assert added == []
    assert len(res['events']) == 1  # no dup, no extra July 15 row


def test_email_with_dated_action_untouched():
    res = {'events': [], 'action_items': [
        {'task': 'Submit camp forms', 'deadline': '2026-05-01',
         'gmail_id': 'g1', 'source_email_id': 'g1', 'child_name': 'Ari'}]}
    em = _tier_email('Forms', 'Forms are due 5/1/2026.')
    assert recover_camp_dates_fallback(res, [em], _children()) == []
    assert res['events'] == []


# ---- commerce / deadline dates are not minted as events ----------------------

def test_commerce_date_not_minted():
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'Camp store — 20% off',
        'Our summer sale ends June 30, 2026. Shop now for 20% off camp gear!')
    added = recover_camp_dates_fallback(res, [em], _children())
    assert added == []


def test_deadline_date_not_minted_as_event():
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'Health forms',
        'All health forms must be completed by June 30, 2026 in the portal.')
    added = recover_camp_dates_fallback(res, [em], _children())
    assert added == []


# ---- bounds + ranges ---------------------------------------------------------

def test_capped_at_max_events_per_email():
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'All the dates',
        'Mark your calendar: June 30, 2026, July 7, 2026, July 14, 2026, '
        'July 21, 2026, and July 28, 2026.')
    added = recover_camp_dates_fallback(res, [em], _children())
    assert len(added) == CAMP_FALLBACK_MAX_EVENTS_PER_EMAIL
    assert len(res['events']) == CAMP_FALLBACK_MAX_EVENTS_PER_EMAIL


def test_session_range_mints_one_event_with_end_date():
    res = {'events': [], 'action_items': []}
    em = _tier_email(
        'Session dates',
        'The session runs June 30, 2026 - July 24, 2026 in the portal.')
    added = recover_camp_dates_fallback(res, [em], _children())
    assert len(added) == 1
    assert added[0]['date'][:10] == '2026-06-30'
    assert (added[0].get('end_date') or '')[:10] == '2026-07-24'


# ---- flag gating -------------------------------------------------------------

def test_flag_default_off():
    os.environ.pop('CAMP_EXTRACTION_FALLBACK', None)
    assert _camp_extraction_fallback_enabled() is False


def test_flag_reads_env_at_call_time():
    os.environ['CAMP_EXTRACTION_FALLBACK'] = '1'
    try:
        assert _camp_extraction_fallback_enabled() is True
    finally:
        os.environ.pop('CAMP_EXTRACTION_FALLBACK', None)
    assert _camp_extraction_fallback_enabled() is False
