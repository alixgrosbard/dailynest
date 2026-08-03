"""Missing-grades collection flow (roadmap item 3, 2026-08-03).

Covers: the signed one-tap token (round-trip, tamper, 30-day expiry,
future-ts forgery), the public /grade/set/<child_id> write path (ownership,
K-12 validation, idempotent double-tap, the ask-mode never-overwrite guard
vs the fix-mode correction surface), the one-shot users.grade_ask_sent_at
migration + atomic claim, the three admin surfaces (preview never sends,
cohort query correctness, send dry-run default + execute-once), and the
GRADE_PROMPT_CARD_ENABLED dashboard card (default OFF, dismissable).

BUILT TO APPROVAL: nothing here sends without /admin/send-grade-ask
&execute=1, and these tests pin that the preview and dry-run paths never
touch the send function.
"""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
os.environ.setdefault('SECRET_KEY', 'test')

import pytest

import grade_ask as ga
import web_server as ws


# ---------------- flag reader (default OFF) ----------------

def test_card_flag_defaults_off(monkeypatch):
    monkeypatch.delenv('GRADE_PROMPT_CARD_ENABLED', raising=False)
    assert ga.grade_prompt_card_enabled() is False


def test_card_flag_on_values(monkeypatch):
    for v in ('1', 'true', 'yes', 'on', 'ON', 'True'):
        monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', v)
        assert ga.grade_prompt_card_enabled() is True


def test_card_flag_off_values(monkeypatch):
    for v in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', v)
        assert ga.grade_prompt_card_enabled() is False


# ---------------- signed token ----------------

def _parts(url):
    """Extract query params from a signed URL."""
    from urllib.parse import urlparse, parse_qs
    q = parse_qs(urlparse(url).query)
    return {k: v[0] for k, v in q.items()}


def test_token_round_trip():
    url = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2')
    p = _parts(url)
    assert '/grade/set/c1' in url
    assert ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                     p['ts'], p['t']) is True


def test_token_fix_mode_round_trip():
    url = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', 'K', mode='fix')
    p = _parts(url)
    assert ga.verify_grade_set_token('u1', 'c1', 'K', 'fix',
                                     p['ts'], p['t']) is True


def test_token_tamper_rejected():
    url = ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2')
    p = _parts(url)
    # Different grade, kid, user, or mode — all must fail.
    assert not ga.verify_grade_set_token('u1', 'c1', '5', 'ask', p['ts'], p['t'])
    assert not ga.verify_grade_set_token('u1', 'c2', '2', 'ask', p['ts'], p['t'])
    assert not ga.verify_grade_set_token('u2', 'c1', '2', 'ask', p['ts'], p['t'])
    # An ask token can never be replayed as a fix token (the overwrite mode).
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'fix', p['ts'], p['t'])
    # Garbage token.
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask', p['ts'], 'x' * 32)


def test_token_expiry_30_days():
    now = int(time.time())
    fresh_ts = now - 29 * 24 * 3600
    stale_ts = now - 31 * 24 * 3600
    fresh = _parts(ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                           ts=fresh_ts))
    stale = _parts(ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                           ts=stale_ts))
    assert ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                     fresh['ts'], fresh['t'], now=now)
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                         stale['ts'], stale['t'], now=now)


def test_token_future_ts_rejected():
    # A ts minted more than the skew window in the future is a forgery
    # attempt to extend expiry — reject even with a valid signature.
    now = int(time.time())
    future_ts = now + 3 * 24 * 3600
    p = _parts(ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                       ts=future_ts))
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask',
                                         p['ts'], p['t'], now=now)


def test_token_malformed_inputs():
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'ask', 'NaN', 'tok')
    assert not ga.verify_grade_set_token('', 'c1', '2', 'ask', '1', 'tok')
    assert not ga.verify_grade_set_token('u1', 'c1', '13', 'ask', '1', 'tok')
    assert not ga.verify_grade_set_token('u1', 'c1', '2', 'nope', '1', 'tok')
    # Mint-side refusal on bad inputs -> dead pill, never a mis-signed one.
    assert ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '13') == ''
    assert ga.signed_grade_set_url('https://x.io', 'u1', 'c1', '2',
                                   mode='nope') == ''
    assert ga.signed_grade_set_url('https://x.io', '', 'c1', '2') == ''


# ---------------- migration ----------------

def test_migration_columns_exist(temp_db):
    with temp_db._connection() as conn:
        cur = conn.cursor()
        cur.execute("SELECT grade_ask_sent_at, grade_prompt_dismissed_at "
                    "FROM users LIMIT 1")


def test_mark_grade_ask_sent_is_one_shot(temp_db):
    uid = temp_db.create_user('p@example.com', 'g-ga-1', 'Pat')
    assert temp_db.mark_grade_ask_sent(uid) is True
    # Second claim must fail — the atomic WHERE IS NULL guard.
    assert temp_db.mark_grade_ask_sent(uid) is False


# ---------------- helpers ----------------

def _make_user(temp_db, email='parent@example.com', gid='g-ga-u1',
               name='Laura'):
    uid = temp_db.create_user(email, gid, name)
    # grandfathered=1 skips onboarding_required's billing gate (same as
    # tests/test_home_v4.py's user factory).
    temp_db.update_user(uid, onboarding_complete=1, is_active=1,
                        grandfathered=1, display_name=name,
                        digest_time='07:00')
    return uid


def _tap(client, user_id, child_id, grade_key, mode='ask', ts=None):
    url = ga.signed_grade_set_url('', user_id, child_id, grade_key,
                                  mode=mode, ts=ts)
    return client.get(url)


def _child(temp_db, uid, child_id):
    return next(c for c in temp_db.get_user_children(uid)
                if c['id'] == child_id)


# ---------------- public write route ----------------

def test_tap_sets_both_grade_fields(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = _tap(client, uid, cid, '2')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Got it' in html and 'Eleanor' in html and '2nd grade' in html
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 2
    assert c['current_grade'] == '2nd grade'


def test_tap_kindergarten(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Sawyer')
    resp = _tap(client, uid, cid, 'K')
    assert resp.status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 0
    assert c['current_grade'] == 'kindergarten'


def test_double_tap_idempotent(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    assert _tap(client, uid, cid, '3').status_code == 200
    resp2 = _tap(client, uid, cid, '3')
    assert resp2.status_code == 200
    assert 'Got it' in resp2.get_data(as_text=True)
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 3


def test_ask_mode_never_overwrites_a_different_grade(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor', grade=4)
    resp = _tap(client, uid, cid, '2')  # stale email link
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'already set' in html
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 4  # untouched


def test_fix_mode_overwrites(app, client, temp_db):
    # The confirmation page IS the explicit correction surface.
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor', grade=4)
    resp = _tap(client, uid, cid, '2', mode='fix')
    assert resp.status_code == 200
    c = _child(temp_db, uid, cid)
    assert c['grade'] == 2
    assert c['current_grade'] == '2nd grade'


def test_confirmation_page_carries_fixup_rows(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    temp_db.add_child(uid, 'Tatum')
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    # Both kids appear on the fixup surface, with fix-mode links.
    assert 'Eleanor' in html and 'Tatum' in html
    assert 'm=fix' in html


def test_tampered_link_friendly_400(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    url = ga.signed_grade_set_url('', uid, cid, '2')
    resp = client.get(url.replace('&g=2&', '&g=5&'))
    assert resp.status_code == 400
    assert 'expired' in resp.get_data(as_text=True)
    assert _child(temp_db, uid, cid)['grade'] is None


def test_expired_link_friendly_400(app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    resp = _tap(client, uid, cid, '2',
                ts=int(time.time()) - 31 * 24 * 3600)
    assert resp.status_code == 400
    assert _child(temp_db, uid, cid)['grade'] is None


def test_foreign_users_child_404(app, client, temp_db):
    uid = _make_user(temp_db)
    other = _make_user(temp_db, email='other@example.com', gid='g-ga-u2',
                       name='Meg')
    other_cid = temp_db.add_child(other, 'Louie')
    # Valid signature for uid, but the kid belongs to `other`.
    resp = _tap(client, uid, other_cid, '2')
    assert resp.status_code == 404
    assert _child(temp_db, other, other_cid)['grade'] is None


# ---------------- display casing (prod has "Scarlett jablow") ----------------

def test_display_first_name_casing():
    assert ga.display_first_name('scarlett jablow') == 'Scarlett'
    assert ga.display_first_name('jack') == 'Jack'
    assert ga.display_first_name('McKenna Smith') == 'McKenna'
    assert ga.display_first_name('  Eleanor  ') == 'Eleanor'
    assert ga.display_first_name('') == ''
    assert ga.display_first_name(None) == ''


def test_lowercase_stored_name_displays_cased_stored_value_untouched(
        app, client, temp_db):
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'scarlett jablow')
    html = _tap(client, uid, cid, '2').get_data(as_text=True)
    assert 'Scarlett is in' in html or 'Scarlett' in html
    # The STORED name is never touched.
    assert _child(temp_db, uid, cid)['name'] == 'scarlett jablow'


# ---------------- email builder ----------------

def test_email_copy_single_kid():
    from email_service import build_grade_ask_email
    subject, html, text = build_grade_ask_email('Laura', [
        {'name': 'Eleanor',
         'links': [('K', 'https://x/1'), ('1st', 'https://x/2')]},
    ])
    assert subject == 'What grade is Eleanor in this school year?'
    assert 'Eleanor is in' in html
    assert 'https://x/1' in html and 'https://x/2' in html
    assert 'Hi Laura' in html
    for banned in ('—', '&mdash;', '$', '/month'):
        assert banned not in html, f'banned string {banned!r} in email copy'
    assert 'reply' in text


def test_email_copy_multi_kid_one_email():
    from email_service import build_grade_ask_email
    subject, html, _ = build_grade_ask_email('Laura', [
        {'name': 'Eleanor', 'links': [('K', 'https://x/1')]},
        {'name': 'Sawyer', 'links': [('K', 'https://x/2')]},
        {'name': 'Tatum', 'links': [('K', 'https://x/3')]},
    ])
    assert subject == 'What grades are your kids in this school year?'
    for kid in ('Eleanor', 'Sawyer', 'Tatum'):
        assert f'{kid} is in' in html
    assert 'Eleanor, Sawyer, or Tatum' in html


# ---------------- admin: preview ----------------

def test_preview_404_without_key(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    assert client.get('/admin/preview-grade-ask?email=x@y.z').status_code == 404
    assert client.get(
        '/admin/preview-grade-ask?key=wrong&email=x@y.z').status_code == 404


def test_preview_404_when_admin_key_unset(app, client, temp_db, monkeypatch):
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    assert client.get(
        '/admin/preview-grade-ask?key=&email=x@y.z').status_code == 404


def test_preview_returns_html_never_sends(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append((a, kw)))
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/preview-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 200
    assert resp.mimetype == 'text/html'
    html = resp.get_data(as_text=True)
    assert 'Eleanor is in' in html
    assert '/grade/set/' in html and 'm=ask' in html
    assert sends == []  # preview NEVER sends


def test_preview_partial_household_asks_only_missing_kids(app, client,
                                                          temp_db,
                                                          monkeypatch):
    # A partial-cohort parent (some kids graded, some not) is asked ONLY
    # about the missing-grade kids, never the whole roster.
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Jack', grade=3)
    temp_db.add_child(uid, 'Lucie')
    resp = client.get(
        '/admin/preview-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Lucie is in' in html
    assert 'Jack is in' not in html
    assert 'for Lucie' in html  # the "missing for X" sentence names only her


def test_preview_errors_when_no_missing_grades(app, client, temp_db,
                                               monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor', grade=2)
    resp = client.get(
        '/admin/preview-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 400


# ---------------- admin: cohort ----------------

def test_cohort_lists_only_missing_grade_parents(app, client, temp_db,
                                                 monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    u1 = _make_user(temp_db, email='missing@example.com', gid='g1')
    temp_db.add_child(u1, 'Eleanor')
    temp_db.add_child(u1, 'Sawyer')
    u2 = _make_user(temp_db, email='complete@example.com', gid='g2')
    temp_db.add_child(u2, 'Jack', grade=3)
    u3 = _make_user(temp_db, email='partial@example.com', gid='g3')
    temp_db.add_child(u3, 'Louie', grade=0)
    temp_db.add_child(u3, 'Charlie')
    resp = client.get('/admin/grade-ask-cohort?key=k-test')
    assert resp.status_code == 200
    data = resp.get_json()
    emails = [r['email'] for r in data['rows']]
    assert 'missing@example.com' in emails
    assert 'partial@example.com' in emails
    assert 'complete@example.com' not in emails
    assert data['parents'] == 2
    assert data['kids_missing_grade'] == 3  # Eleanor, Sawyer, Charlie
    assert data['partial_households'] == 1


def test_cohort_404_without_key(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    assert client.get('/admin/grade-ask-cohort').status_code == 404


# ---------------- admin: send (dry-run default, execute-once) ----------------

def test_send_dry_run_default_sends_nothing(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append((a, kw)))
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com')
    assert resp.status_code == 200
    data = resp.get_json()
    assert data['mode'] == 'dry_run'
    assert data['to'] == 'parent@example.com'
    assert data['kids_missing_grade'] == ['Eleanor']
    assert sends == []
    # Dry run must not stamp the one-shot column.
    assert temp_db.get_user(uid).get('grade_ask_sent_at') is None


def test_send_execute_sends_once_then_409(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    sends = []
    monkeypatch.setattr('email_service.send_email',
                        lambda *a, **kw: sends.append(kw) or {'id': 'r1'})
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp.status_code == 200
    assert resp.get_json()['mode'] == 'sent'
    assert len(sends) == 1
    assert sends[0]['to'] == 'parent@example.com'
    assert temp_db.get_user(uid).get('grade_ask_sent_at') is not None
    # A parent is NEVER asked twice.
    resp2 = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp2.status_code == 409
    assert len(sends) == 1


def test_send_failure_releases_the_claim(app, client, temp_db, monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')

    def _boom(*a, **kw):
        raise RuntimeError('resend down')
    monkeypatch.setattr('email_service.send_email', _boom)
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp.status_code == 500
    # Claim released so the founder can retry after fixing the send.
    assert temp_db.get_user(uid).get('grade_ask_sent_at') is None


def test_send_refuses_when_no_missing_grades(app, client, temp_db,
                                             monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'k-test')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor', grade=1)
    resp = client.get(
        '/admin/send-grade-ask?key=k-test&email=parent@example.com&execute=1')
    assert resp.status_code == 400


# ---------------- dashboard prompt card ----------------

def _render_dashboard(app, uid, query=''):
    from flask import session
    with app.test_request_context('/dashboard' + query):
        session['user_id'] = uid
        return ws.dashboard()


CARD_MARKER = 'One tap: what grade'


def test_dashboard_card_off_by_default(app, temp_db, monkeypatch):
    monkeypatch.delenv('GRADE_PROMPT_CARD_ENABLED', raising=False)
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    assert CARD_MARKER not in html


def test_dashboard_card_on_with_missing_grade(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    html = _render_dashboard(app, uid)
    assert CARD_MARKER in html
    assert 'Eleanor' in html
    assert '/set-grade' in html
    assert 'Not now' in html


def test_dashboard_card_absent_when_all_grades_set(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor', grade=2)
    html = _render_dashboard(app, uid)
    assert CARD_MARKER not in html


def test_dashboard_card_respects_dismiss(app, temp_db, monkeypatch):
    monkeypatch.setenv('GRADE_PROMPT_CARD_ENABLED', '1')
    monkeypatch.setenv('HOME_V4', '1')
    uid = _make_user(temp_db)
    temp_db.add_child(uid, 'Eleanor')
    assert CARD_MARKER in _render_dashboard(app, uid)
    temp_db.mark_grade_prompt_dismissed(uid)
    assert CARD_MARKER not in _render_dashboard(app, uid)


def test_dismiss_route_stamps(app, temp_db):
    # test_request_context + direct view call, mirroring test_grade_advance
    # (this suite's client/session_transaction pairing is documented flaky).
    from flask import session
    uid = _make_user(temp_db)
    with app.test_request_context('/grade-prompt/dismiss', method='POST'):
        session['user_id'] = uid
        resp = ws.grade_prompt_dismiss()
    assert resp.status_code in (301, 302)
    assert temp_db.get_user(uid).get('grade_prompt_dismissed_at') is not None


def test_card_tap_writes_grade_and_returns_to_dashboard(app, temp_db):
    from flask import session
    uid = _make_user(temp_db)
    cid = temp_db.add_child(uid, 'Eleanor')
    with app.test_request_context(
            f'/settings/children/{cid}/set-grade', method='POST',
            data={'grade': '2', 'return_to': 'dashboard'}):
        session['user_id'] = uid
        resp = ws.settings_set_child_grade(cid)
    assert resp.status_code in (301, 302)
    assert '/dashboard' in resp.headers['Location']
    assert _child(temp_db, uid, cid)['grade'] == 2
