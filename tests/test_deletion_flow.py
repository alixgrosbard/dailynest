"""Account-deletion retention flow (DELETION_FLOW_ENABLED, dark by default).

Two new screens — reason picker (Step 1) + free-year retention offer (Step 2)
— sit in FRONT of the existing permanent-deletion confirmation (Step 3, the
unchanged /account/delete POST). The one hard requirement pinned here: with the
flag OFF the delete path behaves EXACTLY as it does today (single confirm →
wipe), and the actual wipe code path is byte-identical either way.
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import deletion_flow


def _make_user(temp_db, email='del@example.com', gid='g-df-1', role='primary'):
    uid = temp_db.create_user(email, gid, 'Del')
    temp_db.update_user(uid, onboarding_complete=1, is_active=1,
                        display_name='Del')
    if role != 'primary':
        with temp_db._connection() as conn:
            conn.cursor().execute("UPDATE users SET role = ? WHERE id = ?",
                                  (role, uid))
            conn.commit()
    return uid


def _reason_rows(temp_db, uid):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT detail FROM digest_quality_events "
                    "WHERE user_id = ? AND kind = 'deletion_reason'", (uid,))
        return [json.loads(r[0]) for r in cur.fetchall()]


def _accept_rows(temp_db, uid):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT detail FROM digest_quality_events "
                    "WHERE user_id = ? AND kind = 'retention_offer_accepted'",
                    (uid,))
        return cur.fetchall()


# ---------------------------------------------------------------- flag / helpers

def test_flag_off_by_default(monkeypatch):
    monkeypatch.delenv('DELETION_FLOW_ENABLED', raising=False)
    assert deletion_flow.deletion_flow_enabled() is False


def test_flag_on_variants(monkeypatch):
    for v in ('1', 'true', 'YES', 'on'):
        monkeypatch.setenv('DELETION_FLOW_ENABLED', v)
        assert deletion_flow.deletion_flow_enabled() is True
    for v in ('0', 'false', '', 'no'):
        monkeypatch.setenv('DELETION_FLOW_ENABLED', v)
        assert deletion_flow.deletion_flow_enabled() is False


def test_offer_step_skips_for_kids_dont_need():
    assert deletion_flow.offer_step_applies('kids_dont_need', False, False) is False


def test_offer_step_skips_when_skipped():
    assert deletion_flow.offer_step_applies('', True, False) is False


def test_offer_step_skips_for_partner():
    assert deletion_flow.offer_step_applies('missing_feature', False, True) is False


def test_offer_step_applies_for_normal_reason():
    assert deletion_flow.offer_step_applies('missing_feature', False, False) is True


# ---------------------------------------------------- flag OFF = today's behavior

def test_flag_off_flow_route_404s(app, temp_db, monkeypatch):
    """With the flag off the multi-step route aborts 404 — the settings form
    still posts straight to /account/delete exactly as today."""
    import web_server as ws
    from flask import session
    from werkzeug.exceptions import NotFound
    monkeypatch.delenv('DELETION_FLOW_ENABLED', raising=False)
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow'):
        session['user_id'] = uid
        with pytest.raises(NotFound):
            ws.account_delete_flow()


def test_flag_off_settings_danger_zone_posts_to_account_delete(app, monkeypatch):
    """Regression: flag off renders the original one-click delete FORM pointing
    at /account/delete, not the new flow link. Renders the settings danger-zone
    Jinja branch in isolation (the full page pulls Stripe/household state)."""
    from flask import render_template_string
    monkeypatch.delenv('DELETION_FLOW_ENABLED', raising=False)
    from deletion_flow import deletion_flow_enabled
    snippet = (
        '{% if deletion_flow_enabled %}'
        '<a href="/account/delete-flow">Delete my account</a>'
        '{% else %}'
        '<form action="/account/delete" method="POST">del</form>'
        '{% endif %}'
    )
    with app.app_context():
        html = render_template_string(snippet,
                                      deletion_flow_enabled=deletion_flow_enabled())
    assert 'action="/account/delete"' in html
    assert '/account/delete-flow' not in html


def test_flag_on_settings_danger_zone_links_to_flow(app, monkeypatch):
    from flask import render_template_string
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    from deletion_flow import deletion_flow_enabled
    snippet = (
        '{% if deletion_flow_enabled %}'
        '<a href="/account/delete-flow">Delete my account</a>'
        '{% else %}'
        '<form action="/account/delete" method="POST">del</form>'
        '{% endif %}'
    )
    with app.app_context():
        html = render_template_string(snippet,
                                      deletion_flow_enabled=deletion_flow_enabled())
    assert '/account/delete-flow' in html
    assert 'action="/account/delete"' not in html


def test_settings_template_wires_the_flag():
    """Guard: the account page branches its danger zone on
    deletion_flow_enabled (so the render-snippet tests above are load-bearing).

    The danger zone moved from the retired settings.html hub to
    settings_account.html (2026-07-17)."""
    here = os.path.dirname(__file__)
    path = os.path.join(here, '..', 'templates', 'settings_account.html')
    with open(path, encoding='utf-8') as f:
        tpl = f.read()
    assert '{% if deletion_flow_enabled %}' in tpl
    assert "url_for('account_delete_flow')" in tpl
    assert "url_for('account_delete')" in tpl  # the flag-off form survives


# ------------------------------------------------------ Step 1: reason capture

def test_step1_get_renders_reason_picker(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow'):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    assert 'Mind telling us' in html
    assert 'Too expensive' in html
    assert "My kids don't need this anymore" in html


def test_step1_logs_reason_before_deletion(app, temp_db, monkeypatch):
    """The reason must be logged BEFORE any wipe, so it survives the deletion of
    the user row itself."""
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'reason': 'missing_feature',
                                        'note': 'I wish it did X.'}):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    rows = _reason_rows(temp_db, uid)
    assert len(rows) == 1
    assert rows[0]['reason'] == 'missing_feature'
    assert rows[0]['note'] == 'I wish it did X.'
    # Non-skip, non-partner, normal reason → advances to Step 2 (the offer).
    assert 'free year' in html.lower()


def test_reason_survives_user_deletion(app, temp_db, monkeypatch):
    """The whole point: the reason row outlives the account. Capture it, then
    run the real /account/delete wipe, and the reason is still queryable."""
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db, email='survives@example.com', gid='g-df-surv')
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'reason': 'too_expensive',
                                        'note': ''}):
        session['user_id'] = uid
        ws.account_delete_flow()
    # Now the actual wipe (delete_user removes the users row).
    temp_db.delete_user(uid)
    with temp_db._connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is None
    # digest_quality_events has no user_id FK cascade → the reason persists.
    rows = _reason_rows(temp_db, uid)
    assert len(rows) == 1
    assert rows[0]['reason'] == 'too_expensive'


def test_step1_note_capped_2000_chars(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'reason': 'other',
                                        'note': 'z' * 5000}):
        session['user_id'] = uid
        ws.account_delete_flow()
    rows = _reason_rows(temp_db, uid)
    assert len(rows[0]['note']) == 2000


def test_step1_skip_logs_nothing_and_skips_offer(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'skip': '1'}):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    assert _reason_rows(temp_db, uid) == []
    # Skipped → straight to Step 3, no offer.
    assert 'free year' not in html.lower()
    assert 'delete your account' in html.lower()


def test_kids_dont_need_skips_offer(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'reason': 'kids_dont_need'}):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    # Reason still captured...
    assert _reason_rows(temp_db, uid)[0]['reason'] == 'kids_dont_need'
    # ...but the offer is skipped → Step 3.
    assert 'free year' not in html.lower()
    assert 'delete your account' in html.lower()


def test_partner_skips_offer(app, temp_db, monkeypatch):
    """A household partner captures a reason but never sees the billing offer
    (they don't own the subscription)."""
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db, email='partner@example.com', gid='g-df-part',
                     role='partner')
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'reason': 'missing_feature'}):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    assert _reason_rows(temp_db, uid)[0]['reason'] == 'missing_feature'
    assert 'free year' not in html.lower()
    assert 'delete your account' in html.lower()


# ---------------------------------------------- Step 2: accept vs decline

def test_offer_accept_does_not_delete_and_logs(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db, email='stay@example.com', gid='g-df-stay')
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '2', 'accept': '1'}):
        session['user_id'] = uid
        resp = ws.account_delete_flow()
    # Account is NOT deleted.
    with temp_db._connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is not None
    # Acceptance is logged (stub — coupon_applied False).
    rows = _accept_rows(temp_db, uid)
    assert len(rows) == 1
    detail = json.loads(rows[0][0])
    assert detail['coupon_applied'] is False
    # Redirects back to the dashboard (Response with a Location).
    assert resp.status_code in (301, 302)
    assert '/dashboard' in resp.headers['Location']


def test_offer_decline_proceeds_to_step3(app, temp_db, monkeypatch):
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '2', 'accept': '0'}):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    assert 'delete your account' in html.lower()
    # Nothing deleted yet — Step 3 form must post to /account/delete.
    assert 'action="/account/delete"' in html
    with temp_db._connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is not None


def test_step3_form_targets_unchanged_account_delete(app, temp_db, monkeypatch):
    """Step 3 is the existing final confirmation — its form must post to the
    unchanged /account/delete route, not to any new deletion code path."""
    import web_server as ws
    from flask import session
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '1')
    uid = _make_user(temp_db)
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '1', 'reason': 'kids_dont_need'}):
        session['user_id'] = uid
        html = ws.account_delete_flow()
    assert 'action="/account/delete"' in html


# ------------------------------------------- Step 3 wipe is byte-identical

def test_account_delete_still_wipes_user(app, temp_db, monkeypatch):
    """The actual data-wipe path (/account/delete) is unchanged: it still
    removes the user row and every related table."""
    import web_server as ws
    from flask import session
    uid = _make_user(temp_db, email='wipe@example.com', gid='g-df-wipe')
    temp_db.add_child(uid, 'Jack')
    monkeypatch.setattr(ws, 'get_user_credentials', lambda _uid: None)
    with app.test_request_context('/account/delete', method='POST'):
        session['user_id'] = uid
        ws.account_delete()
    with temp_db._connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is None
        assert conn.execute("SELECT 1 FROM children WHERE user_id = ?", (uid,)).fetchone() is None
