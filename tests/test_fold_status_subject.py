"""FOLD_STATUS_SUBJECT_GUARD (unset = ON) — an app's empty-agenda
notification subject never becomes a banner.

Alix's live letter 2026-08-24 printed "You have no events scheduled
today" as a bare source banner between two September rows: a scheduling
app emailed its empty-agenda notification, real items were extracted
from elsewhere in that email, and the subject rendered verbatim as the
group's banner — reading as OUR sentence, contradicting the letter
around it. _clean_fold_subject now returns '' for that subject class;
every banner and fold-title site already falls back to
"From {org}: {N} items" when the cleaned subject is empty.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import _clean_fold_subject

ANCHOR = 'You have no events scheduled today'


def test_anchor_status_subject_is_muted(monkeypatch):
    monkeypatch.delenv('FOLD_STATUS_SUBJECT_GUARD', raising=False)
    assert _clean_fold_subject(ANCHOR) == ''


def test_variants_are_muted(monkeypatch):
    monkeypatch.delenv('FOLD_STATUS_SUBJECT_GUARD', raising=False)
    for subj in (
            'No events scheduled for today',
            'Nothing scheduled this week',
            'You have no games scheduled tomorrow',
            "You don't have anything scheduled today",
            'Re: You have no events scheduled today',
    ):
        assert _clean_fold_subject(subj) == '', subj


def test_real_school_subjects_are_untouched(monkeypatch):
    monkeypatch.delenv('FOLD_STATUS_SUBJECT_GUARD', raising=False)
    for subj in (
            'Picture Day rescheduled to Friday',
            'No school Friday — teacher workday',
            'Welcome Back, Here\u2019s What\u2019s Ahead',
            'What\u2019s Bruin? Week of August 24',
            'Nothing beats summer camp — register now',
    ):
        assert _clean_fold_subject(subj) != '', subj


def test_kill_switch_restores_the_previous_banner(monkeypatch):
    monkeypatch.setenv('FOLD_STATUS_SUBJECT_GUARD', '0')
    assert _clean_fold_subject(ANCHOR) == ANCHOR
