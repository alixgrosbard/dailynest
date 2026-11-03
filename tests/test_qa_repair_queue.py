"""Repair-queue loop closure for the nightly Digest Spot-Check (2026-07-29).

The spot-check reported findings nightly and persisted them (qa_findings),
but nothing recorded REPAIR: the overnight fixer habit lapsed ~Jul 22 and the
lapse was invisible — readouts kept arriving while nobody worked the list.
This adds the missing lifecycle: an open repair queue deduped across nights
by the morning report's fingerprint, a mark-repaired event
(digest_quality_events kind='finding_repaired', no new table), automatic
re-open when a repaired finding recurs on a later night, and a one-line
queue summary in the founder's nightly email so a lapse can never be silent
again.
"""
import uuid

import pytest
from tests.neutral_db import session as neutral_session

from database import Database
from digest_qa import build_repair_queue, repair_queue_line, build_qa_report


@pytest.fixture()
def db(tmp_path):
    return Database(str(tmp_path / f"qa_{uuid.uuid4().hex}.db"))


def _find(db, run_date, message, user="parent@example.com", severity="high"):
    n = db.record_qa_findings(run_date, [{
        'user_email': user, 'bucket': 'novel', 'severity': severity,
        'check_id': 'review', 'message': message, 'digest_date': 'Jul 20',
    }])
    assert n == 1


def _backdate_repairs(db, days):
    """Force repair events into the past so a subsequent finding is strictly
    newer — deterministic re-open tests without sleeping across seconds."""
    with neutral_session(db) as conn:
        conn.execute(
            "UPDATE digest_quality_events SET created_at = "
            "datetime('now', ?) WHERE kind = 'finding_repaired'",
            (f'-{days} days',))
        conn.commit()


def test_same_finding_across_nights_is_one_open_entry(db):
    # Same underlying issue, different date tokens night to night — the
    # fingerprint must fold them into ONE queue entry with nights=2.
    _find(db, '2026-07-20', 'Item "Book fair" dated Oct 12 contradicts title')
    _find(db, '2026-07-21', 'Item "Book fair" dated Nov 3 contradicts title')
    queue = build_repair_queue(db)
    assert len(queue) == 1
    assert queue[0]['nights'] == 2
    assert queue[0]['user_email'] == 'parent@example.com'


def test_mark_repaired_empties_the_queue(db):
    _find(db, '2026-07-20', 'Stevie party row renders its title twice')
    queue = build_repair_queue(db)
    assert len(queue) == 1
    assert db.record_finding_repaired(queue[0]['fingerprint'], note='fixed row')
    assert build_repair_queue(db) == []


def test_reoccurrence_after_repair_reopens(db):
    """A repair that didn't stick cannot stay silently 'done': a finding row
    NEWER than the repair puts the fingerprint back in the open queue."""
    _find(db, '2026-07-20', 'Camp item shows wrong kid pill')
    fp = build_repair_queue(db)[0]['fingerprint']
    assert db.record_finding_repaired(fp)
    _backdate_repairs(db, days=2)
    _find(db, '2026-07-22', 'Camp item shows wrong kid pill')
    queue = build_repair_queue(db)
    assert len(queue) == 1
    assert queue[0]['fingerprint'] == fp


def test_distinct_users_are_distinct_entries(db):
    _find(db, '2026-07-20', 'Summary truncated mid-sentence', user='a@x.com')
    _find(db, '2026-07-20', 'Summary truncated mid-sentence', user='b@x.com')
    assert len(build_repair_queue(db)) == 2


def test_empty_fingerprint_rows_are_skipped(db):
    _find(db, '2026-07-20', '')          # no message -> no fingerprint
    assert build_repair_queue(db) == []
    assert not db.record_finding_repaired('')


def test_queue_line_wording(db):
    assert 'empty' in repair_queue_line(db)
    _find(db, '2026-07-20', 'Digest shows dismissed item again')
    line = repair_queue_line(db)
    assert line.startswith('Repair queue: 1 open')
    assert '/admin/qa/findings' in line


def test_queue_line_is_none_for_fake_dbs():
    class _Fake:                          # QA tests use fake DBs; the line
        pass                              # must vanish, never claim 'empty'.
    assert repair_queue_line(_Fake()) is None


def test_report_renders_repair_line_in_both_branches():
    stats = {'open_count': 2, 'oldest_days': 3,
             'oldest_since': '2026-07-20', 'repeat_count': 0,
             'lookback_days': 14}
    # All-clear branch: technical detail line present in the detail section,
    # plain-English mention present in the headline.
    _, body = build_qa_report('2026-07-29', [], [], 0,
                              {'input_tokens': 0, 'output_tokens': 0},
                              repair_stats=stats)
    assert 'Repair queue: 2 open (oldest first seen 2026-07-20)' in body
    assert '2 findings remain open' in body
    # Default (repair_stats=None) stays byte-compatible: no queue text at all.
    _, body2 = build_qa_report('2026-07-29', [], [], 0,
                               {'input_tokens': 0, 'output_tokens': 0})
    assert 'Repair queue' not in body2
    assert 'repairs are still waiting' not in body2
