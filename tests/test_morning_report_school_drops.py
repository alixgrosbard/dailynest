"""FIX 4 (September audit) — morning-report SCHOOL-SHAPED DROPS watchdog.

Every scanner drop is parent-invisible (it happens pre-parse, so nothing reaches
the digest's recoverable footer). This section makes the founder's morning email
the guarantee surface: any capture_log drop in the last 24h whose sender/subject
LOOKS school-shaped (recall_review.flag_drop / _KID_CONTEXT_RE) is listed there,
grouped by user, capped at 20 lines with a '+N more' note. A clean day reads
'None.'. So no school-looking drop stays invisible for more than a day.
"""
from unittest.mock import MagicMock

from morning_report import (school_shaped_drops_lines, _school_shaped_drops,
                            _SCHOOL_DROPS_CAP)


def _row(user, sender, subject, tier):
    return {'user_id': user, 'gmail_id': f'g-{subject[:6]}',
            'sender': sender, 'subject': subject, 'tier': tier,
            'verdict': 'dropped'}


def _db(rows):
    db = MagicMock()
    db.get_dropped_capture_log_since.return_value = rows
    return db


def test_empty_renders_none():
    db = _db([])
    lines = school_shaped_drops_lines(db)
    assert lines[0] == 'SCHOOL-SHAPED DROPS (last 24h)'
    assert lines[1] == '  None.'


def test_no_telemetry_method_renders_none():
    class NoMethod:
        pass
    lines = school_shaped_drops_lines(NoMethod())
    assert lines == ['SCHOOL-SHAPED DROPS (last 24h)', '  None.']


def test_nonempty_day_explains_this_is_a_safety_net_not_a_problem_list():
    """Founder, 2026-08-02: "it should be items that are filtered OUT because
    theyre marketing but the headline is confusing." A row appearing here
    means it merely matched school/camp wording, not that it's wrong -- most
    rows are correctly-filtered marketing. The explainer only needs to show
    up when there's actually a list to read; a clean day's 'None.' needs no
    caveat."""
    rows = [_row('user-aaaa', 'sales@retailer.com',
                 'Back to school sale!', 'learned_skip')]
    lines = school_shaped_drops_lines(_db(rows))
    assert lines[0] == 'SCHOOL-SHAPED DROPS (last 24h)'
    assert any('safety net, not a problem list' in ln for ln in lines)
    assert any('correctly-filtered marketing' in ln for ln in lines)


def test_school_shaped_drops_are_listed_non_school_are_not():
    rows = [
        # School-shaped -> listed.
        _row('user-aaaa', 'news@mailchimp.com',
             'Welcome to the 2026-27 School Year', 'promotions'),
        _row('user-aaaa', 'office@ps334.edu',
             'Class Placement 2026-27', 'learned_skip'),
        # Pure retail -> NOT listed (flag_drop returns None).
        _row('user-bbbb', 'deals@amazon.com', 'Your order shipped',
             'transactional_subject'),
        _row('user-bbbb', 'sales@shopmart.com', '50% off sitewide',
             'promotions_subject'),
    ]
    flagged = _school_shaped_drops(_db(rows))
    subjects = {f['subject'] for f in flagged}
    assert 'Welcome to the 2026-27 School Year' in subjects
    assert 'Class Placement 2026-27' in subjects
    assert 'Your order shipped' not in subjects
    assert '50% off sitewide' not in subjects


def test_section_groups_by_user_and_shows_tier():
    rows = [
        _row('user-aaaa', 'news@mailchimp.com',
             'Fall soccer practice starts Sept 9', 'promotions'),
        _row('user-bbbb', 'office@ps9.edu', 'Health Forms Due Sept 8',
             'learned_skip'),
    ]
    lines = school_shaped_drops_lines(_db(rows))
    text = '\n'.join(lines)
    # Grouped by user (short prefixes appear as their own header lines).
    assert '  user-aaa:' in lines or any('user-aaa' in ln and ln.endswith(':')
                                         for ln in lines)
    assert any('user-bbb' in ln and ln.strip().endswith(':') for ln in lines)
    # Tier appears on each drop row.
    assert '[promotions]' in text
    assert '[learned_skip]' in text
    # No 'None.' when there are drops.
    assert '  None.' not in lines


def test_cap_and_overflow_note():
    rows = [
        _row('user-aaaa', 'news@mailchimp.com',
             f'School newsletter number {i}', 'promotions')
        for i in range(_SCHOOL_DROPS_CAP + 8)
    ]
    lines = school_shaped_drops_lines(_db(rows))
    # Count the actual drop rows rendered (indented 4 spaces, start with '[').
    drop_rows = [ln for ln in lines if ln.startswith('    [')]
    assert len(drop_rows) == _SCHOOL_DROPS_CAP
    assert any('...and 8 more' in ln for ln in lines)


def test_read_failure_fails_open_to_none():
    db = MagicMock()
    db.get_dropped_capture_log_since.side_effect = RuntimeError('boom')
    lines = school_shaped_drops_lines(db)
    assert lines == ['SCHOOL-SHAPED DROPS (last 24h)', '  None.']
