"""HOME_V4 — the settings-first home that replaces the v3 dashboard render.

Covers: the default-OFF flag reader, the /dashboard route gate (flag off ->
dashboard_v3 unchanged; flag on OR ?home_v4=1 -> home_v4.html), the kid-card
content (name, grade, school, camp; missing-camp call to action), the digest +
"DailyNest & you" rows, and the household/role gating on Add-another-inbox and
Billing (same gates as dashboard_v3).

Route tests mirror tests/test_grade_advance.py: build a temp DB user, set the
session, call ws.dashboard() inside a test_request_context, assert on the HTML.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import web_server as ws


# ---------------- flag reader (default OFF) ----------------

def test_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    assert ws._home_v4_enabled() is False


def test_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('HOME_V4', v)
        assert ws._home_v4_enabled() is True


def test_flag_off_values(monkeypatch):
    for v in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv('HOME_V4', v)
        assert ws._home_v4_enabled() is False


# ---------------- route gate ----------------

def _make_user(temp_db, email='parent@example.com', gid='g-home-1',
               name='Alix', digest_time='07:00'):
    uid = temp_db.create_user(email, gid, name)
    temp_db.update_user(uid, onboarding_complete=1, grandfathered=1,
                        is_active=1, digest_time=digest_time,
                        display_name=name)
    return uid


def _render_dashboard(app, uid, query=''):
    from flask import session
    with app.test_request_context('/dashboard' + query):
        session['user_id'] = uid
        return ws.dashboard()


def test_flag_off_renders_dashboard_v3(app, temp_db, monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    html = _render_dashboard(app, uid)
    # v3 hero possessive + action pill row are unique to dashboard_v3.
    assert "Jack's week." in html
    assert 'Upload schedule PDF' in html
    # home_v4's greeting + closing line must NOT appear.
    assert 'where it belongs' not in html


def test_query_param_forces_home_v4(app, temp_db, monkeypatch):
    monkeypatch.delenv('HOME_V4', raising=False)
    uid = _make_user(temp_db, name='Alix')
    temp_db.add_child(uid, 'Jack', grade=3, school='Riverside School',
                      camp='Ramapo')
    html = _render_dashboard(app, uid, query='?home_v4=1')
    # Greeting with the first name.
    assert 'Alix' in html
    # Kid card shows name, grade, school, camp.
    assert 'Jack' in html
    assert '3rd grade' in html
    assert 'Riverside School' in html
    assert 'Camp: Ramapo' in html
    assert 'Update school or camp' in html
    # Upload card link + timeline link + closing line.
    assert '/upload' in html
    assert 'Your family timeline' in html
    assert 'where it belongs' in html


def test_env_flag_on_renders_home_v4(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    html = _render_dashboard(app, uid)
    assert 'where it belongs' in html


# ---------------- kid-card content ----------------

def test_missing_camp_shows_add_it_line(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Mia', grade=1, school='Oak School')  # no camp
    html = _render_dashboard(app, uid)
    assert 'No camp yet, add it when you know' in html


def test_camp_present_hides_add_it_line(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Mia', grade=1, school='Oak School', camp='Walden')
    html = _render_dashboard(app, uid)
    assert 'No camp yet' not in html
    assert 'Camp: Walden' in html


def test_add_a_kid_row_present(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert '+ Add a kid' in html


# ---------------- household / role gating ----------------

def test_solo_primary_shows_add_another_inbox(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Add another inbox' in html


def test_partner_hides_billing(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, email='partner@example.com', gid='g-partner')
    temp_db.update_user(uid, role='partner')
    html = _render_dashboard(app, uid)
    # Billing row hidden for partners; the billing_portal POST form must be gone.
    assert '>Billing<' not in html
    assert '/billing/portal' not in html


def test_primary_shows_billing(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    html = _render_dashboard(app, uid)
    assert 'Billing' in html
    assert '/billing/portal' in html


def test_paired_household_hides_add_another_inbox(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    # Primary + partner in the same household -> count == 2 -> pill hidden.
    primary = _make_user(temp_db, email='p1@example.com', gid='g-p1')
    partner = _make_user(temp_db, email='p2@example.com', gid='g-p2',
                         name='Ben')
    primary_user = temp_db.get_user(primary)
    hh_id = primary_user['household_id']
    temp_db.update_user(partner, household_id=hh_id, role='partner')
    html = _render_dashboard(app, primary)
    assert 'Add another inbox' not in html


# ---------------- digest summary rows ----------------

def test_digest_time_rendered(app, temp_db, monkeypatch):
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db, digest_time='07:00')
    html = _render_dashboard(app, uid)
    assert '7:00 AM' in html
    assert 'Your digest arrives at' in html
