"""BUILD 2 (2026-06-13): measure open rate by subject lead type.

Records WHAT the subject lever led with on each send (subject_lead_type +
consequence weight on digest_history) and reports open rate grouped by it.
Measurement only — changes no send behavior. These tests pin:
  * the migration columns exist + log_digest persists them,
  * get_subject_lead_open_rates groups + computes open rate correctly,
  * the QA spot-check one-liner renders.
"""
import datetime as _dt

import pytest

from digest_qa import subject_open_rate_line


def _mark_opened(db, user_id):
    """Stamp the most recent digest_history row for a user as opened."""
    with db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """UPDATE digest_history SET opened_at = ?
               WHERE id = (SELECT id FROM digest_history
                           WHERE user_id = ? ORDER BY id DESC LIMIT 1)""",
            (_dt.datetime.utcnow().isoformat(), user_id))
        conn.commit()


# --------------------------------------------------------------------------- #
#  Migration + persistence
# --------------------------------------------------------------------------- #

def test_log_digest_persists_lead_type_and_consequence(temp_db):
    uid = temp_db.create_user("lt@x.com", "g-lt1", "LT")
    temp_db.log_digest(3, 2, "body", uid,
                       subject_lead_type='today_deadline',
                       subject_lead_consequence=5.0)
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT subject_lead_type, subject_lead_consequence "
            "FROM digest_history WHERE user_id = ?", (uid,))
        row = cur.fetchone()
    assert row[0] == 'today_deadline'
    assert row[1] == 5.0


def test_log_digest_lead_type_defaults_null(temp_db):
    """Old-style call (no lead-type kwargs) leaves the columns NULL — backfill
    rows + every pre-build-2 send read as NULL, grouped as 'legacy' by the
    report."""
    uid = temp_db.create_user("lt2@x.com", "g-lt2", "LT2")
    temp_db.log_digest(1, 0, "body", uid)
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT subject_lead_type FROM digest_history WHERE user_id = ?",
            (uid,))
        assert cur.fetchone()[0] is None


# --------------------------------------------------------------------------- #
#  Aggregation
# --------------------------------------------------------------------------- #

def test_open_rates_grouped_by_lead_type(temp_db):
    uid = temp_db.create_user("lt3@x.com", "g-lt3", "LT3")
    # two today_event sends, one opened -> 50%
    temp_db.log_digest(1, 1, "a", uid, subject_lead_type='today_event',
                       subject_lead_consequence=1.0)
    _mark_opened(temp_db, uid)
    temp_db.log_digest(1, 1, "b", uid, subject_lead_type='today_event',
                       subject_lead_consequence=1.0)
    # one tomorrow_event, opened -> 100%
    temp_db.log_digest(1, 1, "c", uid, subject_lead_type='tomorrow_event',
                       subject_lead_consequence=1.0)
    _mark_opened(temp_db, uid)
    # one NULL -> grouped as 'legacy', not opened -> 0%
    temp_db.log_digest(1, 0, "d", uid)

    rep = temp_db.get_subject_lead_open_rates(days_back=14)
    assert rep['total_sent'] == 4
    assert rep['total_opened'] == 2
    by = {r['lead_type']: r for r in rep['by_lead_type']}
    assert by['today_event']['sent'] == 2
    assert by['today_event']['opened'] == 1
    assert by['today_event']['open_rate_pct'] == 50.0
    assert by['tomorrow_event']['open_rate_pct'] == 100.0
    assert by['legacy']['sent'] == 1
    assert by['legacy']['open_rate_pct'] == 0.0
    # avg_consequence is reported for typed rows, None for legacy.
    assert by['today_event']['avg_consequence'] == 1.0
    assert by['legacy']['avg_consequence'] is None


def test_open_rates_empty_db(temp_db):
    rep = temp_db.get_subject_lead_open_rates(days_back=14)
    assert rep['total_sent'] == 0
    assert rep['by_lead_type'] == []


# --------------------------------------------------------------------------- #
#  QA one-liner
# --------------------------------------------------------------------------- #

def test_subject_open_rate_line_renders():
    data = {
        'days_back': 14, 'total_sent': 100, 'total_opened': 40,
        'open_rate_pct': 40.0,
        'by_lead_type': [
            {'lead_type': 'today_event', 'sent': 60, 'opened': 30,
             'open_rate_pct': 50.0, 'avg_consequence': 1.0},
            {'lead_type': 'legacy', 'sent': 40, 'opened': 10,
             'open_rate_pct': 25.0, 'avg_consequence': None},
        ],
    }
    line = subject_open_rate_line(data)
    assert line.startswith('Subject opens by lead type (14d):')
    assert 'today_event 50.0% (sent 60)' in line
    assert 'legacy 25.0% (sent 40)' in line


def test_subject_open_rate_line_none_on_empty():
    assert subject_open_rate_line(None) is None
    assert subject_open_rate_line({'by_lead_type': []}) is None


# --------------------------------------------------------------------------- #
#  Endpoint gating (fail-closed)
# --------------------------------------------------------------------------- #

def test_endpoint_fails_closed_without_key(app, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'secret-key-xyz')
    client = app.test_client()
    # No key -> 404 (fail-closed).
    assert client.get('/admin/subject-open-rates').status_code == 404
    # Wrong key -> 404.
    assert client.get(
        '/admin/subject-open-rates?key=nope').status_code == 404
    # Right key -> 200 with the metrics dict.
    resp = client.get('/admin/subject-open-rates?key=secret-key-xyz')
    assert resp.status_code == 200
    body = resp.get_json()
    assert 'by_lead_type' in body
    assert 'total_sent' in body
