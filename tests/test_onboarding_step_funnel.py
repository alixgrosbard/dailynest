"""Onboarding step funnel (onboarding_step_events).

Founder ask 2026-08-03: two signups dropped during onboarding and we had no
way to say where. The existing five-stage funnel (_admin_health_metrics)
only knows onboarding_complete y/n. This adds a row per onboarding screen
reached, so a future drop-off is diagnosable by step.

The live chain is three screens: /onboard/children -> /onboard/schedule ->
/onboard/plan (priorities/recipients are legacy routes, no longer linked
from onboarding -- see tests/test_onboard_step_indicators.py). Logging
happens on GET (a screen actually viewed), not POST.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


# ---------------- database layer ----------------

def test_log_onboarding_step_inserts_a_row(temp_db):
    temp_db.log_onboarding_step('u1', 'children')
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT user_id, step FROM onboarding_step_events WHERE user_id = ?",
            ('u1',),
        )
        rows = cur.fetchall()
    assert rows == [('u1', 'children')]


def test_log_onboarding_step_rejects_unknown_step(temp_db):
    temp_db.log_onboarding_step('u1', 'not_a_real_step')
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM onboarding_step_events WHERE user_id = 'u1'")
        count = cur.fetchone()[0]
    assert count == 0


def test_log_onboarding_step_allows_repeat_visits(temp_db):
    temp_db.log_onboarding_step('u1', 'children')
    temp_db.log_onboarding_step('u1', 'children')
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM onboarding_step_events WHERE user_id = 'u1'")
        count = cur.fetchone()[0]
    assert count == 2


def test_funnel_by_step_counts_distinct_users(temp_db):
    temp_db.log_onboarding_step('u1', 'children')
    temp_db.log_onboarding_step('u1', 'children')  # repeat visit, same user
    temp_db.log_onboarding_step('u2', 'children')
    temp_db.log_onboarding_step('u1', 'schedule')
    temp_db.log_onboarding_step('u1', 'plan')
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel['children'] == 2
    assert funnel['schedule'] == 1
    assert funnel['plan'] == 1


def test_funnel_by_step_excludes_rows_outside_window(temp_db):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO onboarding_step_events (user_id, step, created_at) "
            "VALUES (?, ?, datetime('now', '-30 days'))",
            ('old_user', 'children'),
        )
        conn.commit()
    temp_db.log_onboarding_step('new_user', 'children')
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel['children'] == 1


def test_funnel_by_step_returns_zero_not_none_for_empty_step(temp_db):
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel == {'children': 0, 'schedule': 0, 'plan': 0}


# ---------------- route wiring ----------------

def _make_user(temp_db, email='parent@example.com', gid='g-funnel-1'):
    uid = temp_db.create_user(email, gid, 'Parent')
    return uid


def test_get_children_logs_step(app, temp_db):
    uid = _make_user(temp_db)
    with app.test_request_context('/onboard/children', method='GET'):
        from flask import session
        session['user_id'] = uid
        ws.onboard_children()
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel['children'] == 1


def test_post_children_does_not_log_a_step(app, temp_db):
    """POST means the screen was already reached (and logged on the GET
    that served it) -- logging again on every save would just count saves,
    not visits."""
    uid = _make_user(temp_db, email='p2@example.com', gid='g-funnel-2')
    with app.test_request_context('/onboard/children', method='POST',
                                   data={'name': 'Jack'}):
        from flask import session
        session['user_id'] = uid
        ws.onboard_children()
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel['children'] == 0


def test_get_schedule_logs_step(app, temp_db):
    uid = _make_user(temp_db, email='p3@example.com', gid='g-funnel-3')
    with app.test_request_context('/onboard/schedule', method='GET'):
        from flask import session
        session['user_id'] = uid
        ws.onboard_schedule()
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel['schedule'] == 1


def test_get_plan_logs_step(app, temp_db):
    uid = _make_user(temp_db, email='p4@example.com', gid='g-funnel-4')
    with app.test_request_context('/onboard/plan', method='GET'):
        from flask import session
        session['user_id'] = uid
        ws.onboard_plan()
    funnel = temp_db.get_onboarding_funnel_by_step(days=14)
    assert funnel['plan'] == 1
