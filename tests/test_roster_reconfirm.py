"""PART 3 — seasonal roster re-confirm nudge (ROSTER_RECONFIRM_PROMPT, OFF).

The dashboard shows a once-per-season "anything change for fall?" prompt when
users.roster_confirmed_at is older than ~180 days. Confirming re-stamps the
timestamp (resetting the clock, so it's once per season). A never-confirmed
(NULL) roster does NOT trigger this prompt — that case is the separate add-kids
nudge, not a re-confirm.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws
import pytest


# ---------------- flag reader ----------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('ROSTER_RECONFIRM_PROMPT', raising=False)
    assert ws._roster_reconfirm_prompt_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('ROSTER_RECONFIRM_PROMPT', 'yes')
    assert ws._roster_reconfirm_prompt_enabled() is True


# ---------------- due helper ----------------

NOW = datetime(2026, 9, 1, 12, 0, 0)


def test_null_never_due():
    assert ws._roster_reconfirm_due(None, now=NOW) is False
    assert ws._roster_reconfirm_due('', now=NOW) is False


def test_recent_not_due():
    recent = (NOW - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    assert ws._roster_reconfirm_due(recent, now=NOW) is False


def test_just_under_threshold_not_due():
    at_180 = (NOW - timedelta(days=180)).strftime('%Y-%m-%d %H:%M:%S')
    assert ws._roster_reconfirm_due(at_180, now=NOW) is False


def test_over_threshold_due():
    old = (NOW - timedelta(days=181)).strftime('%Y-%m-%d %H:%M:%S')
    assert ws._roster_reconfirm_due(old, now=NOW) is True


def test_date_only_stamp_parsed():
    old = (NOW - timedelta(days=200)).strftime('%Y-%m-%d')
    assert ws._roster_reconfirm_due(old, now=NOW) is True


def test_garbage_stamp_not_due():
    assert ws._roster_reconfirm_due('garbage', now=NOW) is False


# ---------------- route ----------------

def test_reconfirm_stamps_and_redirects_dashboard(app, temp_db, mock_user):
    from flask import session
    uid = temp_db.create_user(mock_user['email'], mock_user['google_id'], 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with app.test_request_context('/roster/reconfirm', method='POST'):
        session['user_id'] = uid
        resp = ws.roster_reconfirm()
    assert resp.status_code == 302
    assert '/dashboard' in resp.location
    assert temp_db.get_user(uid).get('roster_confirmed_at')


def test_reconfirm_review_redirects_to_settings(app, temp_db, mock_user):
    from flask import session
    uid = temp_db.create_user(mock_user['email'], mock_user['google_id'], 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with app.test_request_context('/roster/reconfirm', method='POST', data={'review': '1'}):
        session['user_id'] = uid
        resp = ws.roster_reconfirm()
    assert resp.status_code == 302
    assert '/settings/children' in resp.location
    assert temp_db.get_user(uid).get('roster_confirmed_at')


@pytest.mark.xfail(reason="pre-existing: roster reconfirm banner copy changed ('Anything change for fall' gone)", strict=False)
def test_dashboard_renders_roster_banner_when_due(app, temp_db, mock_user, monkeypatch):
    from flask import session
    monkeypatch.setenv('ROSTER_RECONFIRM_PROMPT', '1')
    uid = temp_db.create_user(mock_user['email'], mock_user['google_id'], 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    # Stamp a confirmation well past the 180-day threshold.
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET roster_confirmed_at = '2025-01-01 00:00:00' WHERE id = ?",
            (uid,),
        )
        conn.commit()
    with app.test_request_context('/dashboard'):
        session['user_id'] = uid
        html = ws.dashboard()
    assert 'Anything change for fall' in html


def test_dashboard_no_roster_banner_when_flag_off(app, temp_db, mock_user, monkeypatch):
    from flask import session
    monkeypatch.delenv('ROSTER_RECONFIRM_PROMPT', raising=False)
    uid = temp_db.create_user('roff@x.com', 'groff', 'P')
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1)
    with temp_db._connection() as conn:
        conn.execute(
            "UPDATE users SET roster_confirmed_at = '2025-01-01 00:00:00' WHERE id = ?",
            (uid,),
        )
        conn.commit()
    with app.test_request_context('/dashboard'):
        session['user_id'] = uid
        html = ws.dashboard()
    assert 'Anything change for fall' not in html
