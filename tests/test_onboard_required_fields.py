"""PART 1 — required onboarding fields (ONBOARD_REQUIRED_FIELDS, default OFF).

With the flag ON, the new-signup kid form requires grade + school per kid
(enforced server-side too) and shows a summer camp nudge. With the flag OFF the
form and route behave byte-identically to today (both optional). Existing users
are never touched — this is the onboarding POST path only.
"""
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


# ---------------- flag reader ----------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('ONBOARD_REQUIRED_FIELDS', raising=False)
    assert ws._onboard_required_fields_enabled() is False


def test_flag_on(monkeypatch):
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', 'on')
    assert ws._onboard_required_fields_enabled() is True


# ---------------- summer months ----------------

def test_summer_months_true_may_through_aug():
    for m in (5, 6, 7, 8):
        assert ws._in_summer_months(datetime(2026, m, 15)) is True


def test_summer_months_false_off_season():
    for m in (1, 2, 3, 4, 9, 10, 11, 12):
        assert ws._in_summer_months(datetime(2026, m, 15)) is False


# ---------------- route: flag OFF is unchanged ----------------

def _post_children(app, uid, data):
    from flask import session
    with app.test_request_context('/onboard/children', method='POST', data=data):
        session['user_id'] = uid
        return ws.onboard_children()


def test_flag_off_adds_child_without_school_or_grade(app, temp_db, mock_user, monkeypatch):
    monkeypatch.delenv('ONBOARD_REQUIRED_FIELDS', raising=False)
    uid = temp_db.create_user(mock_user['email'], mock_user['google_id'], 'P')
    resp = _post_children(app, uid, {'name': 'Jack'})
    assert resp.status_code == 302
    assert len(temp_db.get_user_children(uid)) == 1


# ---------------- route: flag ON enforces both fields ----------------

def test_flag_on_rejects_missing_school(app, temp_db, mock_user, monkeypatch):
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
    uid = temp_db.create_user('s1@x.com', 'g1', 'P')
    # Re-renders the form (a string) rather than redirecting — see
    # test_kids_screen_redesign.py for the value-preservation assertions.
    html = _post_children(app, uid, {'name': 'Jack', 'grade': '2'})
    assert isinstance(html, str)
    assert temp_db.get_user_children(uid) == []  # not added


def test_flag_on_rejects_missing_grade(app, temp_db, mock_user, monkeypatch):
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
    uid = temp_db.create_user('s2@x.com', 'g2', 'P')
    html = _post_children(app, uid, {'name': 'Jack', 'school': 'PS 234'})
    assert isinstance(html, str)
    assert temp_db.get_user_children(uid) == []


def test_flag_on_adds_when_both_present(app, temp_db, mock_user, monkeypatch):
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
    uid = temp_db.create_user('s3@x.com', 'g3', 'P')
    resp = _post_children(app, uid, {'name': 'Jack', 'school': 'PS 234', 'grade': '2'})
    assert resp.status_code == 302
    kids = temp_db.get_user_children(uid)
    assert len(kids) == 1
    assert kids[0]['grade'] == 2


def _get_children_page(app, uid):
    from flask import session
    with app.test_request_context('/onboard/children', method='GET'):
        session['user_id'] = uid
        return ws.onboard_children()


def test_form_renders_required_markers_when_flag_on(app, temp_db, monkeypatch):
    # Copy updated 2026-07-31 with the redesigned screen (children_v2.html).
    # School's "why we ask" line was cut the same day (founder: the screen
    # already reads as busy, and School's own placeholder makes the ask
    # self-evident) -- grade keeps its helper since "other grades' noise"
    # is not obvious without it. Camp is unconditional and season-neutral
    # since 2026-08-03 (was summer-gated), one optional line.
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
    monkeypatch.setattr(ws, '_in_summer_months', lambda now=None: True)
    uid = temp_db.create_user('r1@x.com', 'gr1', 'P')
    html = _get_children_page(app, uid)
    assert 'Tells us which senders matter.' not in html
    assert "Lets us drop other grades' noise." in html
    assert 'Camp or program' in html
    assert 'required' in html


def test_camp_field_renders_regardless_of_month(app, temp_db, monkeypatch):
    """Founder 2026-08-03: camp/program registration runs outside May-Aug too
    (year-round programs, fall registration), and missing it caused real
    digest gaps. The field must render both in and out of season, and it
    must stay optional -- 'It can be optional. School / grade can't be.'"""
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
    uid = temp_db.create_user('r5@x.com', 'gr5', 'P')

    for in_summer in (True, False):
        monkeypatch.setattr(ws, '_in_summer_months', lambda now=None, v=in_summer: v)
        html = _get_children_page(app, uid)
        assert 'Camp or program' in html, f'in_summer={in_summer}'
        assert 'this summer' not in html, f'in_summer={in_summer}'
        # Optional: no `required` attribute on the camp input itself.
        import re as _re
        m = _re.search(r'<input[^>]*id="program_name_0"[^>]*>', html)
        assert m, f'in_summer={in_summer}'
        assert 'required' not in m.group(0), f'in_summer={in_summer}'
        assert 'opt-chip' in html, f'in_summer={in_summer}'


def test_form_unchanged_when_flag_off(app, temp_db, monkeypatch):
    monkeypatch.delenv('ONBOARD_REQUIRED_FIELDS', raising=False)
    uid = temp_db.create_user('r2@x.com', 'gr2', 'P')
    html = _get_children_page(app, uid)
    assert 'School tells us which senders matter.' not in html
    assert "Add camps now and we'll catch their emails from day one." not in html
    # Legacy grade helper copy still present.
    assert 'Helps DailyNest filter out events meant for other grades.' in html


def test_flag_on_grade_negative_sentinel_counts_as_present(app, temp_db, monkeypatch):
    # A registered pre-K/nursery kid (grade -1/-2/-3) is a real answer, not
    # "missing" — the required check only rejects an unselected grade (None).
    monkeypatch.setenv('ONBOARD_REQUIRED_FIELDS', '1')
    uid = temp_db.create_user('s4@x.com', 'g4', 'P')
    resp = _post_children(app, uid, {'name': 'Lila', 'school': 'Tiny Tots', 'grade': '-2'})
    assert resp.status_code == 302
    assert len(temp_db.get_user_children(uid)) == 1
