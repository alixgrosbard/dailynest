"""Subject words must be findable in the row they name (Sat 2026-08-22 QA).

A row worded "... letter study assessment" produced the subject
"...'s evaluation today" — the parent searched the body for an evaluation
that is not there. The appointment label now echoes the row's OWN word:
an assessment row says "assessment", an evaluation row says "evaluation".
"""
import datetime as _dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import subject_voice as sv

NOW = _dt.datetime(2026, 7, 6, 7, 0)   # a Monday
TODAY = '2026-07-06'

KIDS = ['Marcus', 'Dana', 'Priya']


def _item(**kw):
    d = {'kind': 'event', 'text': '', 'child_name': '', 'date': TODAY,
         'item_type': ''}
    d.update(kw)
    return d


def test_assessment_row_says_assessment():
    subject = sv.compose_subject_voice(
        [_item(text='Reading folder: letter study assessment',
               child_name='Priya')], KIDS, NOW)
    assert subject == "Priya's assessment is today" or \
        subject == "Priya's assessment today", subject
    assert 'evaluation' not in (subject or '')


def test_evaluation_row_still_says_evaluation():
    subject = sv.compose_subject_voice(
        [_item(text='Speech evaluation at the clinic',
               child_name='Marcus')], KIDS, NOW)
    assert 'evaluation' in (subject or '')


def test_appt_label_echoes_the_rows_word():
    assert sv._appt_label('letter study assessment') == 'assessment'
    assert sv._appt_label('speech evaluation') == 'evaluation'


def test_conference_signups_are_not_the_conference():
    """Danielle 2026-08-25: subject named a parent-teacher conference
    on the day conference sign-ups opened."""
    row = 'Packer: PS/LS Fall Conference sign-ups open'
    assert sv._appt_label(row) is None
    subject = sv.compose_subject_voice(
        [_item(text=row, child_name='Mila', date='2026-09-22')],
        ['Mila'], _dt.datetime(2026, 8, 25, 7, 0))
    assert subject is None or 'parent-teacher conference' not in (
        subject or '').lower()


def test_real_conference_still_names_the_conference():
    assert sv._appt_label(
        "Parent-teacher conference with Mrs. Lee") == (
        'parent-teacher conference')
