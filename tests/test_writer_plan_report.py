"""How much of yesterday's mail the writer read, in the morning report."""

import json
from datetime import date

import writer_plan_report as wpr
from business_report import build_business_report
from tests.test_business_report import _data


def _event(db, uid, plan, created='2026-09-26 11:05:00'):
    with db._connection() as conn:
        conn.execute("INSERT INTO digest_quality_events (user_id, user_email, "
                     "created_at, kind, detail, severity) VALUES (?, ?, ?, 'writer_plan', ?, 'info')",
                     (uid, 'x@example.com', created, json.dumps(plan)))
        conn.commit()


def test_the_day_is_summed_and_said_plainly(temp_db):
    uid = temp_db.create_user(email='x@example.com', google_id='g-x')
    _event(temp_db, uid, {'emails_in': 60, 'emails_read': 60, 'dropped': 0,
                          'shortened': 12, 'chunks': 3})
    _event(temp_db, uid, {'emails_in': 400, 'emails_read': 320, 'dropped': 80,
                          'shortened': 320, 'chunks': 8, 'fallback': 'floor'})
    _event(temp_db, uid, {'emails_in': 9, 'emails_read': 9, 'dropped': 0,
                          'shortened': 0, 'chunks': 1}, created='2026-09-27 11:05:00')
    s = wpr.summary_for_day(temp_db, date(2026, 9, 26))
    assert (s['letters'], s['emails_in'], s['dropped'], s['shortened']) == (2, 460, 80, 332)
    assert s['letters_dropping'] == 1 and s['fallbacks'] == 1 and s['most_chunks'] == 8
    lines = wpr.report_lines(s)
    assert lines[0] == ("The writer was handed 460 emails across 2 letters and read "
                        "48 of them in full.")
    assert any('80 emails were left out' in ln for ln in lines)
    assert any('smallest email size' in ln for ln in lines)


def test_nothing_recorded_or_unreadable_is_said_not_zeroed(temp_db):
    s = wpr.summary_for_day(temp_db, date(2026, 9, 26))
    assert s['letters'] == 0
    assert wpr.report_lines(s)[0].startswith('No letter recorded')
    assert wpr.report_lines({'status': 'unavailable'})[0].startswith("We couldn't tell")
    assert wpr.summary_for_day(object(), date(2026, 9, 26))['status'] == 'unavailable'


def test_the_report_carries_the_standard_and_the_coverage(temp_db):
    standard = {'graded': 4, 'passing': 3, 'pass_rate': 0.75, 'average_score': 91,
                'top_rules': [('already_happened', 1)], 'worst': [], 'from_stored_copy': 0}
    coverage = {'status': 'complete', 'letters': 4, 'emails_in': 120, 'emails_read': 120,
                'dropped': 0, 'shortened': 0, 'letters_dropping': 0,
                'letters_shortening': 0, 'fallbacks': 0, 'most_chunks': 2}
    _, html, text = build_business_report(
        object(), data=_data(), quality={'status': 'unavailable'},
        decisions={'status': 'available', 'items': []},
        trends={'status': 'unavailable'}, work={'status': 'unavailable'},
        fix_check={'status': 'unavailable'}, standard=standard, coverage=coverage)
    assert 'The letter standard yesterday' in text
    assert 'Letter standard: 3 of 4 letters met every hard rule (75%)' in text
    assert 'handed 120 emails across 4 letters' in text
    assert 'No email was left out' in text


def test_the_report_reads_both_from_the_database_when_not_given(temp_db):
    _, _, text = build_business_report(
        temp_db, data=_data(report_date='2026-09-26'), quality={'status': 'unavailable'},
        decisions={'status': 'available', 'items': []},
        trends={'status': 'unavailable'}, work={'status': 'unavailable'},
        fix_check={'status': 'unavailable'})
    assert 'Letter standard: no delivered letters were graded.' in text
    assert 'No letter recorded how much of its mail' in text


def test_cut_off_lines_appear_only_when_non_zero(temp_db):
    uid = temp_db.create_user(email='y@example.com', google_id='g-y')
    _event(temp_db, uid, {'emails_in': 10, 'emails_read': 10, 'dropped': 0,
                          'shortened': 0, 'chunks': 1})
    s = wpr.summary_for_day(temp_db, date(2026, 9, 26))
    assert s['reply_cut'] == 0 and s['letters_reply_cut'] == 0
    assert not any('cut off' in ln for ln in wpr.report_lines(s))
    _event(temp_db, uid, {'emails_in': 40, 'emails_read': 40, 'dropped': 0,
                          'shortened': 0, 'chunks': 1, 'reply_cut': 1,
                          'reply_cut_split': 1})
    _event(temp_db, uid, {'emails_in': 40, 'emails_read': 40, 'dropped': 0,
                          'shortened': 0, 'chunks': 2, 'reply_cut_split': 1})
    s = wpr.summary_for_day(temp_db, date(2026, 9, 26))
    assert (s['reply_cut'], s['reply_cut_split'], s['letters_reply_cut']) == (1, 2, 1)
    lines = wpr.report_lines(s)
    assert any("cut off before it finished in 1 letter." in ln for ln in lines)
    assert any('2 long answers were cut off and asked again in two halves'
               in ln for ln in lines)
