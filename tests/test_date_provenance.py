"""Date provenance guard (2026-06-06).

The parser must never show a GUESSED date. A Ramapo "Transportation Information"
email contained no date at all (pure bus logistics) yet the parser fabricated
June 22 for Lucie and June 29 for Jack. `date_in_source` decides whether an
event's date is plausibly grounded in its source email:
  - an explicit date representation appears in the text, OR
  - a weekday/relative reference appears AND the event is within a few days of the
    email's own date (a relative term can only resolve to a NEARBY date).
If neither holds, the date was guessed and should be stripped (event -> undated).
We err toward NOT stripping (return True) when we can't reason, so legitimate
dates are never lost.
"""
from date_provenance import (
    date_in_source, strip_guessed_dates, provenance_enabled)


# real slice of the Ramapo transportation email (email dated 2026-06-04). It has
# "yesterday"/"today"/"Thursday, June 4" but NO camp start date.
RAMAPO = ("Hi Alix, Aussie Paul tried to give you a call yesterday. If you can give "
          "him a call back today at 845-356-6440. Ramapo Country Day Camp. "
          "Sent: Thursday, June 4, 2026 1:33 PM. Your Bus # is 13. Your Pick-Up "
          "Location is 79th St. & Columbus. Drop-Off Time is 4:55 PM. Lucie will go "
          "home on Mini-Day #1.")


# ---- explicit dates are grounded ----

def test_explicit_month_day_is_sourced():
    assert date_in_source('2026-06-29', '2026-06-04', 'Camp starts June 29 this summer.')

def test_explicit_numeric_is_sourced():
    assert date_in_source('2026-06-29', '2026-06-04', 'First day 6/29, see you then.')
    assert date_in_source('2026-06-29', '2026-06-04', 'Begins 06/29/2026.')

def test_explicit_iso_is_sourced():
    assert date_in_source('2026-06-29', '2026-06-04', 'start=2026-06-29')

def test_day_before_month_is_sourced():
    assert date_in_source('2026-06-29', '2026-06-04', 'on 29 June we begin')


# ---- the Ramapo fabrication: far date, no explicit, stray relative words ----

def test_ramapo_fabricated_june22_is_not_sourced():
    # June 22 is 18 days from the email date; "today"/"yesterday" can't reach it.
    assert not date_in_source('2026-06-22', '2026-06-04', RAMAPO)

def test_ramapo_fabricated_june29_is_not_sourced():
    assert not date_in_source('2026-06-29', '2026-06-04', RAMAPO)


# ---- legitimate relative/weekday dates near the email date are protected ----

def test_relative_tomorrow_near_email_is_sourced():
    # email 2026-06-04, "tomorrow" -> 06-05, within window
    assert date_in_source('2026-06-05', '2026-06-04', 'Field trip is tomorrow, pack a lunch.')

def test_this_saturday_near_email_is_sourced():
    # 2026-06-06 is a Saturday, 2 days from the email
    assert date_in_source('2026-06-06', '2026-06-04', 'See you this Saturday!')

def test_weekday_mismatch_far_is_not_sourced():
    # event is a Monday far away; text only says "Friday" -> not grounded
    assert not date_in_source('2026-06-29', '2026-06-04', 'Reminder for Friday pickup.')


# ---- safety: never strip when we cannot reason ----

def test_no_email_date_does_not_strip():
    assert date_in_source('2026-06-22', '', RAMAPO)

def test_no_event_date_is_trivially_sourced():
    assert date_in_source('', '2026-06-04', RAMAPO)


# ---- strip_guessed_dates (the apply layer) ----

def test_strip_removes_fabricated_keeps_grounded():
    parsed = {'events': [
        {'title': 'Ramapo Country Day Camp — Lucie', 'date': '2026-06-22',
         'source_email_id': 'gA'},
        {'title': 'Ramapo Camp starts', 'date': '2026-06-29',
         'source_email_id': 'gB'},
    ]}
    emails = [
        {'id': 'gA', 'date': 'Thu, 4 Jun 2026 12:08:00 -0400', 'body': RAMAPO},
        {'id': 'gB', 'date': 'Thu, 4 Jun 2026 09:00:00 -0400',
         'body': 'Camp officially starts June 29. Welcome to the summer!'},
    ]
    n = strip_guessed_dates(parsed, emails)
    assert n == 1
    lucie = parsed['events'][0]
    start = parsed['events'][1]
    assert lucie['date'] == '' and lucie.get('all_day') is True   # fabricated -> undated
    assert start['date'] == '2026-06-29'                          # grounded -> untouched


def test_strip_leaves_event_untouched_when_source_email_missing():
    parsed = {'events': [{'title': 'X', 'date': '2026-06-22', 'source_email_id': 'gZ'}]}
    n = strip_guessed_dates(parsed, emails=[])   # no source text to check
    assert n == 0
    assert parsed['events'][0]['date'] == '2026-06-22'


# ---- the guard must NOT strip events that carry their own provenance ----
# The completeness pass RESOLVES relative dates ("Monday" -> 2026-06-08) that are
# not literally in the body; the verifier already trusts them. Stripping those
# would wrongly send correct events to the undated section. So the guard skips
# completeness/newsletter-pass + promoted-to-do events and only polices the main
# parser's fabrication risk.

def _far_ungrounded_event(via=None, promoted=False):
    ev = {'title': 'Send a reusable bag', 'date': '2026-06-29', 'source_email_id': 'gC'}
    if via:
        ev['_extracted_via'] = via
    if promoted:
        ev['_promoted_from_todo'] = True
    return ev


def test_strip_skips_completeness_pass_event():
    parsed = {'events': [_far_ungrounded_event(via='completeness_pass')]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'   # untouched


def test_strip_no_longer_skips_promoted_todo_event():
    """Fixed 2026-08-04 (WRONG_DATE Cause A): `_promoted_from_todo` is no
    longer its own exemption clause. An ungrounded promoted-todo event is
    now stripped exactly like any other main-parser event."""
    parsed = {'events': [_far_ungrounded_event(promoted=True)]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 1
    assert parsed['events'][0]['date'] == ''
    assert parsed['events'][0]['_date_stripped'] is True
    # the marker itself is untouched -- only the exemption is gone
    assert parsed['events'][0]['_promoted_from_todo'] is True


def test_strip_still_keeps_promoted_todo_event_when_actually_grounded():
    """A promoted-todo event whose deadline genuinely appears in its own
    source email (the normal live-parse case: the deadline text IS in the
    body that produced it) still survives -- removing the exemption doesn't
    mean promoted-todo events always strip, only that they now have to earn
    their date like everything else."""
    ev = {'title': 'Return the health form', 'date': '2026-06-29',
          'source_email_id': 'gQ', '_promoted_from_todo': True}
    parsed = {'events': [ev]}
    emails = [{'id': 'gQ', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400',
               'body': 'Please return the health form by June 29.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'


def test_strip_still_strips_main_pass_fabrication():
    parsed = {'events': [_far_ungrounded_event()]}   # no _extracted_via = main pass
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 1
    assert parsed['events'][0]['date'] == ''


def test_subject_line_date_is_grounded():
    """A date stated ONLY in the subject line is grounded — the guard folds the
    subject into the haystack, so a real subject-anchored date is not stripped.
    (Second out-of-body grounding class, 2026-06-22 audit.)"""
    ev = {'title': 'Field Day', 'date': '2026-06-20', 'source_email_id': 'gS'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gS', 'subject': 'Field Day — June 20',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Wear sneakers and bring a water bottle.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-20'   # untouched


def test_date_in_neither_subject_nor_body_is_stripped():
    """A fabricated date absent from BOTH subject and body still strips."""
    ev = {'title': 'Mystery event', 'date': '2026-06-20', 'source_email_id': 'gS'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gS', 'subject': 'Newsletter',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Lots of updates, no dates here.'}]
    assert strip_guessed_dates(parsed, emails) == 1


def test_strip_skips_camp_guide_recovered_event():
    """A camp-guide-recovered date is grounded in FETCHED guide content, not the
    email body — the body-only guard must not strip it (the prerequisite for
    widening the guard past the founder)."""
    ev = _far_ungrounded_event()
    ev['_recovered_from'] = 'camp_guide'
    parsed = {'events': [ev]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'   # untouched


def test_strip_skips_first_session_recovered_event():
    """REGRESSION GUARD (2026-08-04): first_session events are minted with
    `_recovered_from='first_session'` and remain exempt via the generic
    truthy `_recovered_from` check -- they were never their own clause, and
    the `_promoted_from_todo` fix must not touch them."""
    ev = _far_ungrounded_event()
    ev['_recovered_from'] = 'first_session'
    parsed = {'events': [ev]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'   # untouched


def test_strip_skips_party_invite_recovered_event():
    """REGRESSION GUARD (2026-08-04): party_invite events
    (`_recovered_from='party_invite'`) remain exempt for the same reason."""
    ev = _far_ungrounded_event()
    ev['_recovered_from'] = 'party_invite'
    parsed = {'events': [ev]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'   # untouched


def test_strip_skips_camp_milestone_recovered_event():
    """REGRESSION GUARD (2026-08-04): camp_milestone events
    (`_recovered_from='camp_milestone'`) remain exempt for the same reason."""
    ev = _far_ungrounded_event()
    ev['_recovered_from'] = 'camp_milestone'
    parsed = {'events': [ev]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'   # untouched


def test_strip_skips_theme_day_date_recovered_event():
    """A theme-day date snapped to the corroborated guide date must not be
    stripped by the body-only guard."""
    ev = _far_ungrounded_event()
    ev['_theme_day_date_recovered'] = {'from': '2026-06-30', 'to': '2026-06-29',
                                       'phrase': 'water day'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gC', 'date': 'Thu, 4 Jun 2026 12:00:00 -0400', 'body': RAMAPO}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['date'] == '2026-06-29'   # untouched


# ---- the gate: re-enabled, scoped to the founder, env kill-switch ----

def test_provenance_enabled_founder_default_on(monkeypatch):
    monkeypatch.delenv('DATE_PROVENANCE_ENABLED', raising=False)
    assert provenance_enabled('alixgrosbard@gmail.com') is True
    assert provenance_enabled('someone.else@gmail.com') is False
    assert provenance_enabled('') is False


def test_provenance_env_kill_switch(monkeypatch):
    monkeypatch.setenv('DATE_PROVENANCE_ENABLED', 'off')
    assert provenance_enabled('alixgrosbard@gmail.com') is False


def test_provenance_env_fleet_ramp(monkeypatch):
    """A truthy env value enables the guard for EVERY user, not just the
    allowlist — the one-flip fleet ramp. The kill switch still wins."""
    for truthy in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('DATE_PROVENANCE_ENABLED', truthy)
        assert provenance_enabled('someone.else@gmail.com') is True
        assert provenance_enabled('alixgrosbard@gmail.com') is True
    # off still beats on-by-allowlist and is the unambiguous kill switch
    monkeypatch.setenv('DATE_PROVENANCE_ENABLED', 'off')
    assert provenance_enabled('someone.else@gmail.com') is False


# ---- end_date grounding (task #30 defense-in-depth) ----
# strip_guessed_dates historically grounded only the START. A fabricated
# multi-month camp END ("June 25 - August" -> invented Aug 31) sailed through
# because nothing checked end_date. Now the guard grounds end_date too: an
# unverifiable end_date is nulled, but the event + its start are kept.

def test_end_date_ungrounded_is_nulled_event_and_start_kept():
    ev = {'title': 'Camp Walden', 'date': '2026-06-25', 'end_date': '2026-08-31',
          'source_email_id': 'gE'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gE', 'subject': 'Camp Walden summer',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Camp Walden runs June 25 - August. See you there!'}]
    n = strip_guessed_dates(parsed, emails)
    assert n == 1                                   # only the end_date stripped
    assert parsed['events'][0]['date'] == '2026-06-25'    # start kept
    assert parsed['events'][0]['end_date'] == ''          # fabricated end nulled
    assert parsed['events'][0].get('_end_date_stripped') is True


def test_grounded_end_date_is_kept():
    ev = {'title': 'Spirit Week', 'date': '2026-06-25', 'end_date': '2026-08-14',
          'source_email_id': 'gF'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gF', 'subject': 'Camp dates',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Session runs June 25 - August 14 this year.'}]
    n = strip_guessed_dates(parsed, emails)
    assert n == 0
    assert parsed['events'][0]['end_date'] == '2026-08-14'   # grounded -> untouched


def test_end_date_grounded_in_subject_is_kept():
    ev = {'title': 'Book fair', 'date': '2026-06-02', 'end_date': '2026-06-06',
          'source_email_id': 'gG'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gG', 'subject': 'Book Fair June 2 - June 6',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Come browse all week.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['end_date'] == '2026-06-06'


def test_single_day_event_never_gains_end_date():
    # No end_date present -> the guard adds nothing; a single-day event stays so.
    ev = {'title': 'Field Day', 'date': '2026-06-20', 'source_email_id': 'gH'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gH', 'subject': 'Field Day June 20',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Wear sneakers.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert 'end_date' not in parsed['events'][0] or not parsed['events'][0]['end_date']


def test_end_date_stripped_even_when_start_grounded():
    # Start is explicit (kept); end is fabricated (nulled). Independent checks.
    ev = {'title': 'Camp', 'date': '2026-06-25', 'end_date': '2026-07-14',
          'source_email_id': 'gI'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gI', 'subject': 'Camp',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Camp starts June 25 - 14.'}]   # bare end day, unverifiable
    n = strip_guessed_dates(parsed, emails)
    assert n == 1
    assert parsed['events'][0]['date'] == '2026-06-25'
    assert parsed['events'][0]['end_date'] == ''


# ---- FIX 1 (BLOCKER regression): same-month compact ranges must be KEPT ----
# The end grounding must NOT over-strip a legitimate same-month range tail
# ("April 6-10", "July 6-10"): "April 10" never appears literally, only "6-10",
# so an explicit-only check would wrongly null a valid end and the back half of
# a multi-day event would VANISH from the render. Narrow the strip to the actual
# cross-month/reversed fabrication class only.

def test_same_month_compact_range_end_kept_april():
    ev = {'title': 'Spring Break', 'date': '2026-04-06', 'end_date': '2026-04-10',
          'source_email_id': 'gJ'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gJ', 'subject': 'Spring Break',
               'date': 'Wed, 1 Apr 2026 09:00:00 -0400',
               'body': 'Spring Break April 6-10. Enjoy the week off.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['end_date'] == '2026-04-10'   # KEPT


def test_same_month_compact_range_end_kept_july():
    ev = {'title': 'Camp week', 'date': '2026-07-06', 'end_date': '2026-07-10',
          'source_email_id': 'gK'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gK', 'subject': 'Camp week',
               'date': 'Wed, 1 Jul 2026 09:00:00 -0400',
               'body': 'Camp week July 6-10.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['end_date'] == '2026-07-10'   # KEPT


def test_cross_month_invented_end_stripped():
    # "June 25 - August" -> a model that invented Aug 31 (never in the text).
    ev = {'title': 'Camp', 'date': '2026-06-25', 'end_date': '2026-08-31',
          'source_email_id': 'gL'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gL', 'subject': 'Camp',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Camp runs June 25 - August.'}]
    assert strip_guessed_dates(parsed, emails) == 1
    assert parsed['events'][0]['date'] == '2026-06-25'       # start kept
    assert parsed['events'][0]['end_date'] == ''             # invented end nulled


def test_reversed_end_stripped():
    # end BEFORE start, same month, not in the text -> reversed fabrication.
    ev = {'title': 'Camp', 'date': '2026-06-25', 'end_date': '2026-06-14',
          'source_email_id': 'gM'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gM', 'subject': 'Camp',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Camp starts June 25.'}]
    assert strip_guessed_dates(parsed, emails) == 1
    assert parsed['events'][0]['end_date'] == ''


def test_full_form_cross_month_end_kept():
    # "June 25 - August 14": cross-month BUT "August 14" is explicit -> KEEP.
    ev = {'title': 'Camp', 'date': '2026-06-25', 'end_date': '2026-08-14',
          'source_email_id': 'gN'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gN', 'subject': 'Camp',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Camp runs June 25 - August 14.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['end_date'] == '2026-08-14'   # KEPT


# ---- FIX 2: end_date grounding has its own kill switch ----

def test_end_date_grounding_kill_switch(monkeypatch):
    # With CAMP_END_DATE_GROUNDING off, a cross-month invented end is NOT
    # stripped, but the START-date phantom guard still runs untouched.
    monkeypatch.setenv('CAMP_END_DATE_GROUNDING', 'off')
    ev = {'title': 'Camp', 'date': '2026-06-25', 'end_date': '2026-08-31',
          'source_email_id': 'gO'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gO', 'subject': 'Camp',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Camp runs June 25 - August.'}]
    assert strip_guessed_dates(parsed, emails) == 0
    assert parsed['events'][0]['end_date'] == '2026-08-31'   # NOT stripped (flag off)


def test_start_strip_still_runs_when_end_grounding_off(monkeypatch):
    # The sub-flag disables ONLY the end grounding; the start phantom guard
    # keeps stripping a fabricated START.
    monkeypatch.setenv('CAMP_END_DATE_GROUNDING', 'off')
    ev = {'title': 'Mystery', 'date': '2026-06-20', 'source_email_id': 'gP'}
    parsed = {'events': [ev]}
    emails = [{'id': 'gP', 'subject': 'Newsletter',
               'date': 'Mon, 1 Jun 2026 09:00:00 -0400',
               'body': 'Lots of updates, no dates here.'}]
    assert strip_guessed_dates(parsed, emails) == 1
    assert parsed['events'][0]['date'] == ''
