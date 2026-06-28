"""Tier 2.06: Google Calendar 'Canceled event:' notices are dropped pre-AI.

A dad's personal 'Canceled event: SH LIRR @ ...' (from a work domain) was
ingested into Frances's kid digest and HALLUCINATED into 'Tutoring session with
Anthony Chedid', mis-tagged to a kid. Calendar-system cancellations are noise
(the parent's own calendar already reflects them) and a prime hallucination
source. High-precision subject match; email-based 'practice cancelled' (rule 2g)
is NOT this pattern and still flows through.
"""
from smart_scanner import _CALENDAR_CANCEL_SUBJECT_RE as R


def test_google_calendar_cancellations_match():
    assert R.search("Canceled event: SH LIRR -> @ Thu Jul 9, 2026 4pm - 5:50pm (EDT)")
    assert R.search("Cancelled event: Soccer Practice @ Mon Jun 30 5pm")
    assert R.search("  Canceled event: Dentist @ ...")  # leading space


def test_non_calendar_cancellations_do_not_match():
    # email-based cancellations (rule 2g) must NOT be caught here
    assert not R.search("Practice cancelled tonight due to rain")
    assert not R.search("Your tutoring session is cancelled")
    assert not R.search("Update: the field trip has been cancelled")
    # invitations / other calendar mail
    assert not R.search("Updated invitation: Class Picnic @ Fri")
    assert not R.search("Invitation: Birthday Party @ Sat")
    # normal kid items
    assert not R.search("Camp Fernwood: Visiting Day")
    assert not R.search("")
