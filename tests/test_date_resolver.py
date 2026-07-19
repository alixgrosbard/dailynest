"""C5 date_resolver — golden fixtures for the single channel-agnostic date
authority. Pure-function tests: no DB, no network, no clock.

Design: docs/designs/C5_DATE_RESOLVER_DESIGN.md.

Coverage: the resolution ladder (explicit / weekday / relative / ordinal /
year-boundary), the provenance-typed admission (explicit / verified-link /
calendar / user_confirmed-with-token / derived-anchor / unknown), the
never-silent-substitute conflict rule, the forwarded-inner-Date anchor helper,
and the adversarial cases the build brief named (off-by-seven weekday, Dec email
about January, next-vs-this Friday, stale forward resolved via inner header,
ordinal past rolling, conflict).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import date_resolver as dr
from date_resolver import (
    PROV_EXPLICIT_SPAN, PROV_VERIFIED_LINK, PROV_DERIVED, PROV_CALENDAR,
    PROV_USER_CONFIRMED, PROV_UNKNOWN,
)


# ---------------------------------------------------------------------------
# resolve_reference — the ladder
# ---------------------------------------------------------------------------

def _res(text, anchor):
    return dr.resolve_reference(text, anchor)


def test_explicit_month_name_date():
    d, cue = _res('Field Day is on June 20.', '2026-06-01')
    assert d.isoformat() == '2026-06-20'
    assert cue == 'md_name'


def test_explicit_day_before_month():
    d, cue = _res('The trip is 20 June.', '2026-06-01')
    assert d.isoformat() == '2026-06-20'


def test_explicit_iso_date():
    d, cue = _res('Deadline 2026-09-03 sharp.', '2026-06-01')
    assert d.isoformat() == '2026-09-03'
    assert cue == 'iso'


def test_explicit_numeric_md_with_year():
    d, _ = _res('Picture day 9/3/2026.', '2026-06-01')
    assert d.isoformat() == '2026-09-03'


def test_explicit_numeric_md_two_digit_year():
    d, _ = _res('Picture day 9/3/26.', '2026-06-01')
    assert d.isoformat() == '2026-09-03'


def test_numeric_md_no_year_uses_boundary():
    # Sent in June, "9/3" with no year -> this year (within window).
    d, _ = _res('Picture day 9/3.', '2026-06-01')
    assert d.isoformat() == '2026-09-03'


# ---- weekday next-occurrence, this/next -----------------------------------

def test_bare_weekday_next_occurrence():
    # Anchor 2026-06-01 is a Monday. Bare "Friday" -> the coming Friday, Jun 5.
    d, cue = _res('Assembly this Friday.', '2026-06-01')
    assert d.isoformat() == '2026-06-05'
    assert cue == 'weekday'


def test_bare_weekday_no_qualifier():
    d, _ = _res('Assembly Friday morning.', '2026-06-01')
    assert d.isoformat() == '2026-06-05'


def test_next_friday_vs_this_friday():
    # "next Friday" adds a week over the coming Friday.
    this_fri, _ = _res('this Friday', '2026-06-01')
    next_fri, _ = _res('next Friday', '2026-06-01')
    assert this_fri.isoformat() == '2026-06-05'
    assert next_fri.isoformat() == '2026-06-12'


def test_weekday_when_anchor_is_that_weekday_goes_next_week():
    # Anchor 2026-06-05 is a Friday; "Friday" must mean the NEXT Friday (strictly
    # after), not today — the off-by-zero trap.
    d, _ = _res('See you Friday.', '2026-06-05')
    assert d.isoformat() == '2026-06-12'


def test_off_by_seven_weekday_adversarial():
    # Anchor Monday Jun 1. "Monday" bare -> next Monday Jun 8 (not today, not +14).
    d, _ = _res('Class resumes Monday.', '2026-06-01')
    assert d.isoformat() == '2026-06-08'


# ---- relative tokens -------------------------------------------------------

def test_relative_tomorrow():
    d, cue = _res('Bring it tomorrow please.', '2026-06-10')
    assert d.isoformat() == '2026-06-11'
    assert cue == 'relative'


def test_relative_today_and_tonight():
    assert _res('do it today', '2026-06-10')[0].isoformat() == '2026-06-10'
    assert _res('concert tonight', '2026-06-10')[0].isoformat() == '2026-06-10'


# ---- bare ordinal rolling --------------------------------------------------

def test_bare_ordinal_same_month_future():
    d, cue = _res('Payment due the 20th.', '2026-06-10')
    assert d.isoformat() == '2026-06-20'
    assert cue == 'bare_ordinal'


def test_bare_ordinal_past_rolls_next_month():
    # Sent the 20th, "the 3rd" -> next month's 3rd (adversarial past-roll).
    d, _ = _res('Fees due the 3rd.', '2026-06-20')
    assert d.isoformat() == '2026-07-03'


def test_bare_ordinal_december_rolls_into_january():
    d, _ = _res('Due the 3rd.', '2026-12-20')
    assert d.isoformat() == '2027-01-03'


# ---- year-boundary rule ----------------------------------------------------

def test_year_boundary_december_email_about_january():
    # December email naming "January 12" -> NEXT year.
    d, _ = _res('Winter concert January 12.', '2026-12-15')
    assert d.isoformat() == '2027-01-12'


def test_year_boundary_january_email_about_december_stays_this_year():
    d, _ = _res('Save the date: December 12.', '2026-01-05')
    assert d.isoformat() == '2026-12-12'


def test_year_boundary_never_resolves_to_past():
    # June email about "May 30" -> next year's May, never the past May.
    d, _ = _res('Reunion May 30.', '2026-06-10')
    assert d.isoformat() == '2027-05-30'


# ---- no reference ----------------------------------------------------------

def test_no_date_reference_returns_none():
    d, cue = _res('Please remember the field trip.', '2026-06-01')
    assert d is None and cue == ''


def test_bad_anchor_returns_none():
    d, cue = _res('June 20', 'not-a-date')
    assert d is None and cue == ''


# ---------------------------------------------------------------------------
# admit_item / resolve_and_admit — provenance-typed admission
# ---------------------------------------------------------------------------

def test_admit_explicit_span():
    r = dr.admit_item({'title': 'Field Day', 'date': '2026-06-20'},
                      'Field Day is June 20.', '2026-06-01')
    assert r.admitted and r.provenance == PROV_EXPLICIT_SPAN
    assert r.resolved_iso == '2026-06-20'
    assert r.reason == 'resolved'


def test_admit_resolver_conflict_never_substitutes():
    # AI emitted June 27 but the text (and resolver) say June 20. Must NOT admit,
    # must NOT substitute; strips to tray with both dates carried.
    r = dr.admit_item({'title': 'Field Day', 'date': '2026-06-27'},
                      'Field Day is June 20.', '2026-06-01')
    assert not r.admitted
    assert r.provenance == PROV_UNKNOWN
    assert r.reason == 'resolver_conflict'
    assert r.resolved_iso == ''          # never carries the resolver's own guess
    assert r.conflict == {'resolved': '2026-06-20', 'parsed': '2026-06-27'}


def test_admit_unknown_when_no_reference():
    r = dr.admit_item({'title': 'Mystery', 'date': '2026-06-20'},
                      'No date anywhere in here.', '2026-06-01')
    assert not r.admitted and r.provenance == PROV_UNKNOWN
    assert r.reason == 'unresolved'


def test_admit_verified_link_carries_date():
    r = dr.admit_item(
        {'title': 'Camp start', 'date': '2026-07-06',
         '_provenance': PROV_VERIFIED_LINK},
        'see attached', '2026-06-01')
    assert r.admitted and r.provenance == PROV_VERIFIED_LINK
    assert r.resolved_iso == '2026-07-06'


def test_admit_calendar_source_carries_date():
    r = dr.admit_item(
        {'title': 'Recital', 'date': '2026-06-14', '_provenance': PROV_CALENDAR},
        'invite.ics', '2026-06-01')
    assert r.admitted and r.provenance == PROV_CALENDAR


def test_verified_link_without_date_drops_to_unknown():
    r = dr.admit_item(
        {'title': 'Camp start', '_provenance': PROV_VERIFIED_LINK},
        'see attached', '2026-06-01')
    assert not r.admitted and r.provenance == PROV_UNKNOWN


# ---- user_confirmed: token required, resolver can never emit it ------------

def test_user_confirmed_requires_token():
    # Claims user_confirmed but carries no tray token -> rejected to unknown.
    r = dr.admit_item(
        {'title': 'Party', 'date': '2026-06-20', '_provenance': PROV_USER_CONFIRMED},
        'whenever', '2026-06-01')
    assert not r.admitted and r.provenance == PROV_UNKNOWN
    assert r.detail.get('_rejected') == 'user_confirmed_no_token'


def test_user_confirmed_with_token_admits():
    r = dr.admit_item(
        {'title': 'Party', 'date': '2026-06-20',
         '_provenance': PROV_USER_CONFIRMED, '_tray_confirmation_token': 'tok-abc'},
        'whenever', '2026-06-01')
    assert r.admitted and r.provenance == PROV_USER_CONFIRMED
    assert r.resolved_iso == '2026-06-20'


def test_resolver_never_emits_user_confirmed_on_its_own():
    # A plain in-text resolution can only ever be explicit_source_span.
    r = dr.admit_item({'title': 'x', 'date': '2026-06-20'},
                      'June 20', '2026-06-01')
    assert r.provenance != PROV_USER_CONFIRMED


# ---- derived_from_verified_anchor -----------------------------------------

def _derived_item(anchor_prov, anchor_iso='2026-07-06'):
    return {
        'title': 'Bring a change of clothes',
        '_provenance': PROV_DERIVED,
        '_anchor_provenance': anchor_prov,
        '_anchor_resolved_iso': anchor_iso,
        '_anchor_source_id': 'evt-camp-1',
        '_anchor_span': 'Camp starts July 6',
        '_derivation_rule': 'logistics_inherits_camp_start',
    }


def test_derived_admitted_on_span_grade_anchor():
    r = dr.admit_item(_derived_item(PROV_VERIFIED_LINK),
                      'bring a change of clothes', '2026-06-01')
    assert r.admitted and r.provenance == PROV_DERIVED
    assert r.resolved_iso == '2026-07-06'
    assert r.detail['_anchor_source_id'] == 'evt-camp-1'
    assert r.detail['_derivation_rule'] == 'logistics_inherits_camp_start'


def test_derived_admitted_on_explicit_span_anchor():
    r = dr.admit_item(_derived_item(PROV_EXPLICIT_SPAN),
                      'bring water', '2026-06-01')
    assert r.admitted and r.provenance == PROV_DERIVED


def test_derived_rejected_when_anchor_unknown():
    # Same logistics item, weak (unknown) anchor -> drops to tray, not admitted.
    r = dr.admit_item(_derived_item(PROV_UNKNOWN),
                      'bring a change of clothes', '2026-06-01')
    assert not r.admitted and r.provenance == PROV_UNKNOWN
    assert r.detail.get('_rejected') == 'anchor_not_span_grade'


def test_derived_rejected_on_chain_of_two():
    # An anchor that is ITSELF derived must not re-anchor (chain length > 1).
    r = dr.admit_item(_derived_item(PROV_DERIVED),
                      'bring water', '2026-06-01')
    assert not r.admitted and r.provenance == PROV_UNKNOWN
    assert r.detail.get('_rejected') == 'chain_gt_1'


def test_derived_rejected_when_anchor_has_no_date():
    r = dr.admit_item(_derived_item(PROV_VERIFIED_LINK, anchor_iso=''),
                      'bring water', '2026-06-01')
    assert not r.admitted
    assert r.detail.get('_rejected') == 'anchor_no_date'


def test_user_confirmed_is_not_a_valid_derivation_anchor():
    # user_confirmed is terminal-trust but NOT span-grade for derivation.
    r = dr.admit_item(_derived_item(PROV_USER_CONFIRMED),
                      'bring water', '2026-06-01')
    assert not r.admitted and r.detail.get('_rejected') == 'anchor_not_span_grade'


# ---- resolve_and_admit — per-item independence -----------------------------

def test_resolve_and_admit_per_item_independence():
    items = [
        {'title': 'grounded', 'date': '2026-06-20'},
        {'title': 'ungrounded', 'date': '2026-11-15'},
    ]
    res = dr.resolve_and_admit(items, 'Field Day is June 20.', '2026-06-01')
    assert len(res) == 2
    # First grounds explicit; second has no in-text reference -> unknown/tray.
    assert res[0].admitted and res[0].provenance == PROV_EXPLICIT_SPAN
    assert not res[1].admitted and res[1].provenance == PROV_UNKNOWN


def test_resolve_and_admit_bad_item_is_unknown_not_raise():
    res = dr.resolve_and_admit([None, 'x', {'date': '2026-06-20'}],
                               'June 20', '2026-06-01')
    assert res[0].provenance == PROV_UNKNOWN
    assert res[1].provenance == PROV_UNKNOWN
    assert res[2].admitted


def test_admit_item_fail_safe_never_raises():
    # A pathological item can't produce a wrong-date admission.
    r = dr.admit_item({'date': 12345}, 'June 20', '2026-06-01')
    assert isinstance(r, dr.Resolution)


# ---------------------------------------------------------------------------
# anchor_for_forward — inner Date: header vs receipt fallback
# ---------------------------------------------------------------------------

_FWD_BLOB = (
    "---------- Forwarded message ----------\n"
    "From: Riverside School <office@riverside.edu>\n"
    "Date: Mon, 2 Feb 2026 09:14:00 -0500\n"
    "Subject: Spirit Week\n\n"
    "Spirit week is this Friday!\n"
)


def test_forward_anchor_uses_inner_date_header():
    anchor, src = dr.anchor_for_forward(_FWD_BLOB, receipt_iso='2026-07-19')
    assert anchor == '2026-02-02'
    assert src == 'forwarded_header'


def test_stale_forward_relative_date_resolves_via_inner_header():
    # The whole point: a stale forward saying "this Friday" must resolve against
    # the ORIGINAL send week (Feb 2 was a Monday -> Fri Feb 6), NOT today's Friday.
    anchor, src = dr.anchor_for_forward(_FWD_BLOB, receipt_iso='2026-07-19')
    d, _ = dr.resolve_reference('Spirit week is this Friday!', anchor)
    assert src == 'forwarded_header'
    assert d.isoformat() == '2026-02-06'


def test_forward_anchor_falls_back_to_receipt_when_no_header():
    anchor, src = dr.anchor_for_forward('No headers here, just text.',
                                        receipt_iso='2026-07-19')
    assert anchor == '2026-07-19'
    assert src == 'receipt_day'


def test_forward_anchor_ignores_implausible_header():
    # A mangled/quoted header decades off from receipt is ignored -> receipt day.
    blob = "Date: Fri, 1 Jan 1999 00:00:00 -0000\n\nsome text"
    anchor, src = dr.anchor_for_forward(blob, receipt_iso='2026-07-19')
    assert src == 'receipt_day'
    assert anchor == '2026-07-19'


def test_forward_anchor_bad_receipt_still_returns_something():
    anchor, src = dr.anchor_for_forward('no header', receipt_iso='bad')
    assert src == 'receipt_day'
