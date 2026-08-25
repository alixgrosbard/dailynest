"""SUBJECT_VOICE_FIRSTDAY_GUARD (unset = ON) — "before first day" is not
the first day.

Heather's live subject (2026-08-24): "Charles's first day of camp is
today". The row behind it said "Complete camper's medical/health forms
and upload to CampInTouch portal ... BEFORE first day" — a forms
deadline relative to the first day; camp had not started. The first-day
template now skips a "first day"/"camp starts" phrase preceded by
before / by / until / prior to / ahead of, and the item falls through
to the truthful templates. A genuine first-day row is unchanged.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import subject_voice

NOW = datetime(2026, 8, 24, 7, 0)
KIDS = ['Charles', 'Luca']

HEATHER_ROW = {
    'kind': 'action',
    'text': ("Complete camper's medical/health forms and upload to "
             "CampInTouch portal (Forms & Documents section) before "
             "first day of camp"),
    'child_name': 'Charles',
    'date': '2026-08-24',
    'item_type': '',
}


def test_forms_before_first_day_never_claims_camp_started(monkeypatch):
    monkeypatch.delenv('SUBJECT_VOICE_FIRSTDAY_GUARD', raising=False)
    out = subject_voice.compose_subject_voice([HEATHER_ROW], KIDS, NOW)
    assert not (out or '').lower().count('first day of camp')


def test_kill_switch_restores_the_old_match(monkeypatch):
    monkeypatch.setenv('SUBJECT_VOICE_FIRSTDAY_GUARD', '0')
    out = subject_voice.compose_subject_voice([HEATHER_ROW], KIDS, NOW)
    assert out == "Charles's first day of camp is today"


def test_genuine_first_day_still_leads(monkeypatch):
    monkeypatch.delenv('SUBJECT_VOICE_FIRSTDAY_GUARD', raising=False)
    row = {
        'kind': 'event',
        'text': 'First day of camp at Wildwood',
        'child_name': 'Charles',
        'date': '2026-08-24',
        'item_type': '',
    }
    out = subject_voice.compose_subject_voice([row], KIDS, NOW)
    assert out == "Charles's first day of camp is today"


def test_before_camp_starts_is_also_relative(monkeypatch):
    monkeypatch.delenv('SUBJECT_VOICE_FIRSTDAY_GUARD', raising=False)
    row = {
        'kind': 'action',
        'text': 'Submit health forms before camp starts',
        'child_name': 'Luca',
        'date': '2026-08-24',
        'item_type': '',
    }
    out = subject_voice.compose_subject_voice([row], KIDS, NOW)
    assert not (out or '').lower().count('first day of camp')


def test_by_the_first_day_is_relative(monkeypatch):
    monkeypatch.delenv('SUBJECT_VOICE_FIRSTDAY_GUARD', raising=False)
    row = {
        'kind': 'action',
        'text': 'Upload immunization records by the first day of camp',
        'child_name': 'Charles',
        'date': '2026-08-24',
        'item_type': '',
    }
    out = subject_voice.compose_subject_voice([row], KIDS, NOW)
    assert not (out or '').lower().count('first day of camp')
