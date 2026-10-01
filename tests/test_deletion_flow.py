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

def test_flag_on_by_default(monkeypatch):
    """LIVE by default (2026-07-18): unset means ON now that the coupon is real."""
    monkeypatch.delenv('DELETION_FLOW_ENABLED', raising=False)
    assert deletion_flow.deletion_flow_enabled() is True


def test_flag_house_killswitch_idiom(monkeypatch):
    # ON for unset / anything-but-off; only explicit off values turn it off.
    for v in ('1', 'true', 'YES', 'on', 'anything'):
        monkeypatch.setenv('DELETION_FLOW_ENABLED', v)
        assert deletion_flow.deletion_flow_enabled() is True
    for v in ('0', 'false', 'no', 'off', 'OFF'):
        monkeypatch.setenv('DELETION_FLOW_ENABLED', v)
        assert deletion_flow.deletion_flow_enabled() is False


def test_offer_step_skips_for_kids_dont_need():
    assert deletion_flow.offer_step_applies('kids_dont_need', False, False) is False


def test_offer_step_skips_when_skipped():
    assert deletion_flow.offer_step_applies('', True, False) is False


def test_offer_step_skips_for_partner():
    assert deletion_flow.offer_step_applies('missing_feature', False, True) is False


def test_reason_labels_cover_every_reason():
    assert set(deletion_flow.DELETION_REASON_LABELS) == set(
        deletion_flow.DELETION_REASONS)
    assert deletion_flow.offer_step_applies('missing_feature', False, False) is True


# ---------------------------------------------------- flag OFF = today's behavior

def test_flag_off_flow_route_404s(app, temp_db, monkeypatch):
    """With the flag off the multi-step route aborts 404 — the settings form
    still posts straight to /account/delete exactly as today."""
    import web_server as ws
    from flask import session
    from werkzeug.exceptions import NotFound
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '0')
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
    monkeypatch.setenv('DELETION_FLOW_ENABLED', '0')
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
    # No subscription on file → trial-extension path (no Stripe network).
    with app.test_request_context('/account/delete-flow', method='POST',
                                  data={'step': '2', 'accept': '1'}):
        session['user_id'] = uid
        resp = ws.account_delete_flow()
    # Account is NOT deleted.
    with temp_db._connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is not None
    # Acceptance is logged, and the free year was really granted.
    rows = _accept_rows(temp_db, uid)
    assert len(rows) == 1
    detail = json.loads(rows[0][0])
    assert detail['coupon_applied'] is True
    assert detail['path'] == 'trial_extension'
    # Redirects back to the dashboard (Response with a Location).
    assert resp.status_code in (301, 302)
    assert '/dashboard' in resp.headers['Location']


# --------------------------------------- apply_retention_coupon: the real paths

def test_retention_subholder_modifies_subscription(temp_db, monkeypatch):
    """A user with a subscription gets the coupon applied to it via
    stripe.Subscription.modify — no network, Stripe fully mocked."""
    import billing
    uid = _make_user(temp_db, email='sub@example.com', gid='g-df-sub')
    temp_db.update_user_billing(uid, stripe_subscription_id='sub_ABC')
    calls = {}
    monkeypatch.setattr(billing, '_resolve_current_cadence', lambda _sid: 'annual')
    monkeypatch.setattr(billing, 'ensure_retention_coupon',
                        lambda cadence='annual': 'dailynest-retention-free-year')

    def _fake_modify(sub_id, **kwargs):
        calls['sub_id'] = sub_id
        calls['coupon'] = kwargs.get('coupon')
        return {'id': sub_id}
    monkeypatch.setattr(billing.stripe.Subscription, 'modify', _fake_modify)

    deletion_flow.apply_retention_coupon(uid, db=temp_db)

    assert calls['sub_id'] == 'sub_ABC'
    assert calls['coupon'] == 'dailynest-retention-free-year'
    rows = _accept_rows(temp_db, uid)
    detail = json.loads(rows[0][0])
    assert detail['coupon_applied'] is True
    assert detail['path'] == 'subscription'
    assert detail['sub_id'] == 'sub_ABC'


def test_retention_monthly_sub_gets_repeating_12_coupon(temp_db, monkeypatch):
    """Cadence-aware grant (principal-gate blocker): a MONTHLY subscriber must
    get the repeating 12-month coupon — a 'once' coupon would zero only one
    monthly invoice, granting a free month against a promised free year."""
    import billing
    uid = _make_user(temp_db, email='monthly@example.com', gid='g-df-mo')
    temp_db.update_user_billing(uid, stripe_subscription_id='sub_MO')
    calls = {}
    monkeypatch.setattr(billing, '_resolve_current_cadence', lambda _sid: 'monthly')
    monkeypatch.setattr(billing.stripe.Coupon, 'create',
                        lambda **kwargs: calls.update(create=kwargs))
    monkeypatch.setattr(billing.stripe.Subscription, 'modify',
                        lambda sub_id, **kw: calls.update(sub_id=sub_id,
                                                          coupon=kw.get('coupon')))

    deletion_flow.apply_retention_coupon(uid, db=temp_db)

    # The monthly coupon was created with repeating/12 and applied.
    assert calls['create']['duration'] == 'repeating'
    assert calls['create']['duration_in_months'] == 12
    assert calls['create']['percent_off'] == 100
    assert calls['coupon'] == 'dailynest-retention-free-year-monthly'
    detail = json.loads(_accept_rows(temp_db, uid)[0][0])
    assert detail['coupon_applied'] is True
    assert detail['cadence'] == 'monthly'


def test_retention_stale_sub_falls_through_to_trial_extension(temp_db, monkeypatch):
    """Stale-sub class (principal-gate): a churned household row can keep a dead
    stripe_subscription_id — Subscription.modify raises InvalidRequestError on a
    canceled sub. That's predictable, so the grant falls through to a 365-day
    trial extension instead of paging the founder."""
    from datetime import datetime, timedelta
    import billing
    import notifications
    uid = _make_user(temp_db, email='stale@example.com', gid='g-df-stale')
    temp_db.update_user_billing(uid, stripe_subscription_id='sub_DEAD')

    monkeypatch.setattr(billing, '_resolve_current_cadence', lambda _sid: 'annual')
    monkeypatch.setattr(billing, 'ensure_retention_coupon',
                        lambda cadence='annual': 'dailynest-retention-free-year')

    def _canceled(sub_id, **kwargs):
        raise billing.stripe.error.InvalidRequestError(
            'This subscription has been canceled.', param='coupon')
    monkeypatch.setattr(billing.stripe.Subscription, 'modify', _canceled)

    alerts = {}
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None: alerts.update(
                            subject=subject))

    before = datetime.now()
    deletion_flow.apply_retention_coupon(uid, db=temp_db)

    # No founder page — this path self-heals.
    assert alerts == {}
    # The year was granted as a trial extension.
    user = temp_db.get_user(uid)
    raw_end = user['trial_ends_at']  # str on SQLite, datetime on Postgres
    new_end = raw_end if isinstance(raw_end, datetime) else datetime.fromisoformat(raw_end)
    assert new_end >= before + timedelta(days=364)
    detail = json.loads(_accept_rows(temp_db, uid)[0][0])
    assert detail['coupon_applied'] is True
    assert detail['path'] == 'trial_extension_stale_sub'


def test_retention_trial_user_extends_trial_365d(temp_db, monkeypatch):
    """A trial/expired user with no subscription gets trial_ends_at pushed out a
    full year from max(now, current trial end)."""
    from datetime import datetime, timedelta
    uid = _make_user(temp_db, email='trial@example.com', gid='g-df-trial')
    # Relative-future on purpose: the code extends from max(now, trial end),
    # so a hardcoded base goes stale the day the calendar passes it (the
    # original datetime(2026, 8, 1, ...) failed on 2026-08-02 because `now`
    # started winning the max).
    base = datetime.now().replace(microsecond=0) + timedelta(days=10)
    temp_db.update_user_billing(uid, trial_ends_at=base.isoformat())

    deletion_flow.apply_retention_coupon(uid, db=temp_db)

    user = temp_db.get_user(uid)
    raw_end = user['trial_ends_at']  # str on SQLite, datetime on Postgres
    new_end = raw_end if isinstance(raw_end, datetime) else datetime.fromisoformat(raw_end)
    assert abs((new_end - (base + timedelta(days=365))).total_seconds()) < 2
    detail = json.loads(_accept_rows(temp_db, uid)[0][0])
    assert detail['coupon_applied'] is True
    assert detail['path'] == 'trial_extension'


def test_retention_second_call_does_not_stack_another_year(temp_db):
    """A refresh / double-click must not add a second 365 days."""
    from datetime import datetime, timedelta
    uid = _make_user(temp_db, email='twice@example.com', gid='g-df-twice')
    base = datetime.now().replace(microsecond=0) + timedelta(days=10)
    temp_db.update_user_billing(uid, trial_ends_at=base.isoformat())
    deletion_flow.apply_retention_coupon(uid, db=temp_db)
    first = temp_db.get_user(uid)['trial_ends_at']
    deletion_flow.apply_retention_coupon(uid, db=temp_db)
    assert temp_db.get_user(uid)['trial_ends_at'] == first
    assert len(_accept_rows(temp_db, uid)) == 1
    assert deletion_flow.retention_already_granted(temp_db, uid) is True


def test_retention_already_exists_coupon_falls_through(monkeypatch):
    """ensure_retention_coupon swallows the 'already exists' InvalidRequestError
    and returns the fixed id (idempotent create)."""
    import billing

    def _raise_exists(**kwargs):
        raise billing.stripe.error.InvalidRequestError(
            'Coupon dailynest-retention-free-year already exists.', param='id')
    monkeypatch.setattr(billing.stripe.Coupon, 'create', _raise_exists)
    assert billing.ensure_retention_coupon() == 'dailynest-retention-free-year'
    assert billing.ensure_retention_coupon('monthly') == \
        'dailynest-retention-free-year-monthly'


def test_retention_stripe_failure_keeps_account_and_alerts(temp_db, monkeypatch):
    """On a Stripe error the account is NOT deleted, the founder is alerted, and
    the acceptance is still logged (coupon_applied False + error)."""
    import billing
    import notifications
    uid = _make_user(temp_db, email='boom@example.com', gid='g-df-boom')
    temp_db.update_user_billing(uid, stripe_subscription_id='sub_BOOM')

    monkeypatch.setattr(billing, '_resolve_current_cadence', lambda _sid: 'annual')
    monkeypatch.setattr(billing, 'ensure_retention_coupon',
                        lambda cadence='annual': 'dailynest-retention-free-year')

    def _boom(sub_id, **kwargs):
        raise billing.stripe.error.APIConnectionError('stripe down')
    monkeypatch.setattr(billing.stripe.Subscription, 'modify', _boom)

    alerts = {}
    monkeypatch.setattr(notifications, 'send_alert_email',
                        lambda subject, body, recipient=None: alerts.update(
                            subject=subject, body=body))

    deletion_flow.apply_retention_coupon(uid, db=temp_db)

    # Account untouched.
    with temp_db._connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() is not None
    # Founder alerted.
    assert 'retention coupon failed' in alerts.get('subject', '').lower()
    # Still logged, marked not-applied with the error.
    detail = json.loads(_accept_rows(temp_db, uid)[0][0])
    assert detail['coupon_applied'] is False
    assert 'error' in detail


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
