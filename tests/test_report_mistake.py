"""REPORT A MISTAKE (/report-mistake, 2026-07-15).

A one-field "what looked wrong?" form. Submissions land as kind='user_reported'
rows in digest_quality_events (no new table, no AI call), rate-limited to 10
per user per day, empty rejected, plain-text sanitized. The founder's morning
report surfaces yesterday's reports.
"""
import json
import os
import sys
import uuid

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

from database import Database


def _make_user(temp_db, email='parent@example.com', gid='g-report-1'):
    uid = temp_db.create_user(email, gid, 'Alix')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        is_active=1, display_name='Alix')
    return uid


def _user_reported_rows(temp_db, uid):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT user_id, user_email, kind, detail, severity "
            "FROM digest_quality_events WHERE user_id = ? "
            "AND kind = 'user_reported'", (uid,))
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


# --------------------------------------------------------------- CRUD surface

def test_count_user_reports_today_zero(temp_db):
    uid = _make_user(temp_db)
    assert temp_db.count_user_reports_today(uid) == 0


def test_count_user_reports_today_counts_inserts(temp_db):
    uid = _make_user(temp_db)
    for i in range(3):
        temp_db.log_quality_event(user_id=uid, kind='user_reported',
                                  detail=json.dumps({'text': f'x{i}', 'day': '2026-07-15'}),
                                  severity='warn', user_email='parent@example.com')
    assert temp_db.count_user_reports_today(uid) == 3


# --------------------------------------------------------- route: insert

def test_report_insert_creates_row(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/report-mistake', method='POST',
                                  data={'text': 'The game date looked wrong.',
                                        'day': ''}):
        session['user_id'] = uid
        html = ws.report_mistake()
    rows = _user_reported_rows(temp_db, uid)
    assert len(rows) == 1
    assert rows[0]['severity'] == 'warn'
    assert rows[0]['user_email'] == 'parent@example.com'
    detail = json.loads(rows[0]['detail'])
    assert detail['text'] == 'The game date looked wrong.'
    assert detail['day']   # defaulted to a valid day
    # Thank-you state rendered.
    assert 'Got it.' in html
    assert 'A human reads every one of these.' in html


def test_report_empty_rejected(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/report-mistake', method='POST',
                                  data={'text': '   ', 'day': ''}):
        session['user_id'] = uid
        html = ws.report_mistake()
    assert _user_reported_rows(temp_db, uid) == []   # nothing stored
    # Re-renders the form, not the thank-you.
    assert 'Got it.' not in html
    assert 'What looked wrong?' in html


def test_report_text_capped_2000_chars(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    long_text = 'a' * 5000
    with app.test_request_context('/report-mistake', method='POST',
                                  data={'text': long_text, 'day': ''}):
        session['user_id'] = uid
        ws.report_mistake()
    rows = _user_reported_rows(temp_db, uid)
    detail = json.loads(rows[0]['detail'])
    assert len(detail['text']) == 2000


def test_report_rate_limited_at_10(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    # Pre-seed 10 reports today.
    for i in range(10):
        temp_db.log_quality_event(user_id=uid, kind='user_reported',
                                  detail=json.dumps({'text': f'x{i}', 'day': '2026-07-15'}),
                                  severity='warn', user_email='parent@example.com')
    with app.test_request_context('/report-mistake', method='POST',
                                  data={'text': 'one more report', 'day': ''}):
        session['user_id'] = uid
        html = ws.report_mistake()
    # No 11th row inserted.
    assert len(_user_reported_rows(temp_db, uid)) == 10
    # Friendly rate-limited thank-you.
    assert 'Got it.' in html
    assert 'earlier reports' in html


def test_report_get_renders_form(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/report-mistake'):
        session['user_id'] = uid
        html = ws.report_mistake()
    assert 'What looked wrong?' in html
    assert 'Which day' in html
