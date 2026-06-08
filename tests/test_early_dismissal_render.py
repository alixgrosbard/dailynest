"""Early dismissal must stay a prominent, TIMED item — never demoted into the
compact 'schoolwide' block (which strips the time).

Real customer (Rachel Senio, 2026-06-07): the June 9 early dismissal rendered as a
bare "Closing Assembly · Tue, Jun 9 · Details" line — the 10:30/12:00 dismissal
time and "all students dismissed early" detail were gone. An early dismissal (pick
your kid up early) is the single most actionable thing in the digest.

Root cause: _v2_is_general_school already excludes alerts/dismissals via
_GS_ALERT_RE — but that regex matched 'dismissal' (noun) and MISSED 'dismissed'
(verb), which is how the school phrased it.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def test_alert_regex_matches_dismissed_verb_forms():
    r = DigestSender._GS_ALERT_RE
    assert r.search('all students dismissed immediately following the assembly')
    assert r.search('School dismisses at noon on the last day')
    assert r.search('Early Dismissal Tuesday')          # noun still works
    assert r.search('early release at 11:30')


def test_early_dismissal_stays_prominent_not_general_school():
    s = DigestSender.__new__(DigestSender)
    item = {'title': 'Last day of classes — all students dismissed immediately '
                     'following Closing Assembly', 'date': '2026-06-09 10:30',
            'child': 'Family'}
    assert s._v2_is_general_school(item) is False        # kept prominent + timed


def test_real_schoolwide_item_still_demotes():
    """Regression: a genuine school-wide notice with NO dismissal is still
    eligible for the compact block (the schoolwide signal fires, the alert/
    dismissal guard does not)."""
    assert DigestSender._GS_SCHOOLWIDE_RE.search('All School Shabbat Dinner')
    assert not DigestSender._GS_ALERT_RE.search('All School Shabbat Dinner')
