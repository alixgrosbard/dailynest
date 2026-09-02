"""The `[freeze-review]` log lines carry counts, never letter contents.

On 2026-09-01 the Render log held every row title, kid tag, opener and
description of every parked letter — medication notes and insurance
codes among them. The log is a hosting provider's pipeline, not a place
for a kid's medical detail. The reviewer reads the parked letter itself
(/admin/freeze/view, the parked-letter review email); the log only says
a letter was parked and how big it is.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import first_letter_freeze as flf

LETTER = {
    'events': [
        {'title': 'Allergy shot at Dr. Patel (insurance code J3490)',
         'child': 'Maddie', 'date': '2026-09-03',
         'description': 'Bring the EpiPen and the updated allergy plan.'},
        {'title': 'First day at Riverside', 'child': 'Maddie',
         'date': '2026-09-02'},
    ],
    'action_items': [
        {'task': 'Refill Concerta before Friday', 'child': 'Owen',
         'deadline': '2026-09-04'},
    ],
    'schedule_changes': [
        {'title': 'Early dismissal', 'child': 'Family', 'date': '2026-09-04'},
    ],
    'items_to_bring': [
        {'item': 'Inhaler and spacer', 'child': 'Owen'},
    ],
    'summary': 'Two medical appointments and one form this week.',
    '_email_count': 23,
}

SENSITIVE = ('Allergy shot', 'Dr. Patel', 'J3490', 'EpiPen', 'Concerta',
             'Inhaler', 'Early dismissal', 'First day at Riverside',
             'Maddie', 'Owen', 'Two medical appointments')


def test_review_log_contains_no_row_text(capsys):
    ok = flf.log_review_manifest(
        42, 'felicia.ortiz@example.com',
        'Maddie: allergy shot Thursday, Concerta refill by Friday',
        '2026-09-02T11:01:00+00:00', parsed_data=LETTER, html='<p>' + 'x' * 500 + '</p>')
    assert ok is True
    out = capsys.readouterr().out
    for needle in SENSITIVE:
        assert needle not in out, needle
    # The subject is letter content too.
    assert 'allergy shot Thursday' not in out
    # Full email address is not needed either; the localpart identifies her.
    assert 'felicia.ortiz@example.com' not in out
    assert 'user=felicia.ortiz' in out


def test_review_log_keeps_begin_end_and_the_counts(capsys):
    flf.log_review_manifest(
        42, 'felicia.ortiz@example.com', 'Subject line',
        '2026-09-02T11:01:00+00:00', parsed_data=LETTER, html='<p>hi</p>')
    out = capsys.readouterr().out
    assert '[freeze-review] BEGIN hold_id=42' in out
    assert '[freeze-review] END hold_id=42' in out
    assert ('[freeze-review] hold_id=42 user=felicia.ortiz rows=5 events=2 '
            'todos=1 html_bytes=9 emails_read=23 subject_len=12') in out


def test_review_log_survives_a_junk_payload(capsys):
    assert flf.log_review_manifest(1, None, None, None,
                                   parsed_data=None, html=None) is True
    out = capsys.readouterr().out
    assert 'rows=0 events=0 todos=0' in out
