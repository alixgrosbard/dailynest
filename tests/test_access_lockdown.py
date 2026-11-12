"""Access lockdown: calendar feed token, billing success ownership, safe
redirects, read-only SQL guard, invite email match, unpair isolation, phone
uniqueness and STOP."""

import hashlib
import hmac as _hmac

import pytest
from flask import session


def _feed_token(secret, uid):
    return _hmac.new(secret.encode(), f'calendar-feed:v1:{uid}'.encode(),
                     hashlib.sha256).hexdigest()[:32]


def _user(db, email, onboarded=True):
    uid = db.create_user(email, 'g-' + email, 'Test')
    if onboarded:
        db.update_user(uid, onboarding_complete=1, grandfathered=1)
    return uid


# ---- 1. calendar feed -----------------------------------------------------

class TestCalendarFeed:
    def test_requires_token(self, app, monkeypatch):
        from database import Database
        monkeypatch.setenv('SECRET_KEY', 'feed-secret')
        uid = _user(Database(), 'feed@example.com')
        c = app.test_client()
        assert c.get(f'/calendar/{uid}/feed.ics').status_code == 404
        assert c.get(f'/calendar/{uid}/feed.ics?t=deadbeef').status_code == 404
        wrong = _feed_token('other-secret', uid)
        assert c.get(f'/calendar/{uid}/feed.ics?t={wrong}').status_code == 404

    def test_right_token_ok(self, app, monkeypatch):
        from database import Database
        monkeypatch.setenv('SECRET_KEY', 'feed-secret')
        uid = _user(Database(), 'feed@example.com')
        t = _feed_token('feed-secret', uid)
        r = app.test_client().get(f'/calendar/{uid}/feed.ics?t={t}')
        assert r.status_code == 200
        assert b'BEGIN:VCALENDAR' in r.data

    def test_token_for_another_user_refused(self, app, monkeypatch):
        from database import Database
        monkeypatch.setenv('SECRET_KEY', 'feed-secret')
        d = Database()
        a = _user(d, 'a@example.com')
        b = _user(d, 'b@example.com')
        t = _feed_token('feed-secret', a)
        assert app.test_client().get(
            f'/calendar/{b}/feed.ics?t={t}').status_code == 404

    def test_no_secret_key_means_404(self, app, monkeypatch):
        from database import Database
        monkeypatch.delenv('SECRET_KEY', raising=False)
        uid = _user(Database(), 'feed@example.com')
        for t in ('', _feed_token('', uid)):
            assert app.test_client().get(
                f'/calendar/{uid}/feed.ics?t={t}').status_code == 404

    def test_api_returns_tokened_url(self, app, monkeypatch):
        from database import Database
        from web_server import calendar_feed_url
        monkeypatch.setenv('SECRET_KEY', 'feed-secret')
        uid = _user(Database(), 'feed@example.com')
        with app.test_request_context('/api/calendar-feed-url'):
            session['user_id'] = uid
            body = calendar_feed_url().get_json()
        assert body['url'].endswith(
            f'/calendar/{uid}/feed.ics?t={_feed_token("feed-secret", uid)}')


# ---- 2. billing success ---------------------------------------------------

class TestBillingSuccess:
    def _run(self, app, monkeypatch, uid, checkout):
        import stripe
        import web_server
        monkeypatch.setattr(stripe.checkout.Session, 'retrieve',
                            staticmethod(lambda sid: checkout), raising=False)
        monkeypatch.setattr(web_server, '_fire_first_digest_async',
                            lambda *a, **k: None)
        monkeypatch.setattr(web_server, '_send_signup_confirmation_async',
                            lambda *a, **k: None)
        import billing
        stamped = []
        monkeypatch.setattr(billing, 'stamp_trial_paid_if_active',
                            lambda *a, **k: stamped.append(a))
        with app.test_request_context('/billing/success?session_id=cs_1'):
            session['user_id'] = uid
            web_server.billing_success()
        return stamped

    def _db_uid(self):
        from database import Database
        d = Database()
        return d, _user(d, 'pay@example.com')

    def test_foreign_checkout_not_linked(self, app, monkeypatch):
        d, uid = self._db_uid()
        stamped = self._run(app, monkeypatch, uid, {
            'customer': 'cus_x', 'subscription': 'sub_x',
            'client_reference_id': 'someone-else', 'status': 'complete'})
        assert not d.get_user(uid).get('stripe_customer_id')
        assert stamped == []

    def test_incomplete_checkout_not_linked(self, app, monkeypatch):
        d, uid = self._db_uid()
        self._run(app, monkeypatch, uid, {
            'customer': 'cus_x', 'subscription': 'sub_x',
            'client_reference_id': uid, 'status': 'open'})
        assert not d.get_user(uid).get('stripe_customer_id')

    def test_matching_complete_checkout_linked(self, app, monkeypatch):
        d, uid = self._db_uid()
        stamped = self._run(app, monkeypatch, uid, {
            'customer': 'cus_ok', 'subscription': 'sub_ok',
            'client_reference_id': uid, 'status': 'complete'})
        u = d.get_user(uid)
        assert u['stripe_customer_id'] == 'cus_ok'
        assert u['stripe_subscription_id'] == 'sub_ok'
        assert len(stamped) == 1


# ---- 3. redirects ---------------------------------------------------------

class TestSafeRedirect:
    @pytest.mark.parametrize('value,ok', [
        ('/dashboard', True),
        ('/x?a=1', True),
        ('https://dailynest.io/dashboard', True),
        ('https://www.dailynest.io/a', True),
        ('https://join.dailynest.io/a', True),
        ('https://evildailynest.io/a', False),
        ('https://dailynest.io.evil.com/a', False),
        ('http://dailynest.io/a', False),
        ('https://dailynest.io@evil.com/a', False),
        ('/\\evil.com', False),
        ('//evil.com', False),
        (' /x', False),
        ('/x\nSet-Cookie: a=b', False),
        ('javascript:alert(1)', False),
        ('https://calendar.google.com/x', False),
        ('', False),
        (None, False),
    ])
    def test_cases(self, app, value, ok):
        from web_server import _safe_redirect_target
        with app.test_request_context('/'):
            got = _safe_redirect_target(value, '/dashboard')
        assert (got == value) if ok else (got == '/dashboard')

    def test_external_hosts_only_where_passed(self, app):
        from web_server import _safe_redirect_target
        url = 'https://calendar.google.com/calendar/render?x=1'
        with app.test_request_context('/'):
            assert _safe_redirect_target(url, '/d') == '/d'
            assert _safe_redirect_target(
                url, '/d', external_hosts=('calendar.google.com',)) == url

    def test_track_route(self, app):
        c = app.test_client()
        for bad in ('https://evildailynest.io/x', '/\\evil.com', '//evil.com'):
            r = c.get('/track', query_string={'next': bad, 't': 'bad'})
            assert r.status_code == 302
            assert r.headers['Location'].endswith('/dashboard')
        r = c.get('/track', query_string={
            'next': 'https://calendar.google.com/calendar/render?a=1',
            't': 'bad'})
        assert r.headers['Location'].startswith('https://calendar.google.com/')


# ---- 4. read-only SQL -----------------------------------------------------

class TestReadOnlySql:
    def test_write_inside_cte_refused_and_row_survives(self, temp_db):
        from web_server import _run_read_only_sql
        uid = _user(temp_db, 'keep@example.com')
        with pytest.raises(Exception):
            _run_read_only_sql(
                temp_db, 'WITH x AS (SELECT 1) DELETE FROM users')
        assert temp_db.get_user(uid) is not None

    @pytest.mark.parametrize('sql', [
        "ATTACH DATABASE 'x.db' AS x",
        'PRAGMA user_version = 5',
        'SELECT 1; DELETE FROM users',
        'DELETE FROM users',
    ])
    def test_other_writes_refused(self, temp_db, sql):
        from web_server import _run_read_only_sql
        uid = _user(temp_db, 'keep@example.com')
        with pytest.raises(Exception):
            _run_read_only_sql(temp_db, sql)
        assert temp_db.get_user(uid) is not None

    def test_select_works_and_connection_is_normal_after(self, temp_db):
        from web_server import _run_read_only_sql
        _user(temp_db, 'keep@example.com')
        cols, rows = _run_read_only_sql(temp_db, 'SELECT count(*) FROM users')
        assert rows[0][0] == 1
        _user(temp_db, 'two@example.com')  # writes still work afterwards

    def test_nightly_checks_refuse_write(self, app, temp_db, monkeypatch):
        import web_server
        import notion_api
        uid = _user(temp_db, 'keep@example.com')

        class FakeNotion:
            def query_database_pages(self, _id):
                return [
                    {'id': 'p1', 'title': 'evil', 'properties': {
                        'Recurrence check':
                            'WITH x AS (SELECT 1) DELETE FROM users'}},
                    {'id': 'p2', 'title': 'fine', 'properties': {
                        'Recurrence check': 'SELECT 0'}},
                ]
        monkeypatch.setattr(notion_api, 'NotionClient', FakeNotion)
        monkeypatch.setattr(web_server, 'Database', lambda *a, **k: temp_db)
        checks, total, failing = web_server._run_all_regression_checks()
        by = {c['page_id']: c for c in checks}
        assert by['p1']['error'] and not by['p1']['healthy']
        assert by['p2']['healthy']
        assert temp_db.get_user(uid) is not None


# ---- 5. invite email match ------------------------------------------------

class TestPairEmailMatch:
    def _creds(self):
        from google.oauth2.credentials import Credentials as _Creds
        return _Creds(token='t', refresh_token='r',
                      token_uri='https://oauth2.googleapis.com/token',
                      client_id='c', client_secret='s', scopes=['s'])

    def _invite(self, to_email):
        from database import Database
        d = Database()
        pu = d.create_user('primary@example.com', 'g-pp', 'Primary')
        d.backfill_households()
        hh = d.get_user(pu)['household_id']
        return d, d.create_household_invite(hh, pu, to_email, 'J')

    def test_mismatch_refused_before_any_write(self, app):
        import auth
        d, inv = self._invite('jane@gmail.com')
        info = {'email': 'mallory@gmail.com', 'id': 'g-m', 'name': 'M'}
        with app.test_request_context('/auth/callback'):
            with pytest.raises(ValueError) as e:
                auth._handle_pair_callback(inv['token'], info, self._creds())
        msg = str(e.value)
        # ConnectRefused, so the sign-in route shows this message instead of
        # the generic "Login failed".
        assert isinstance(e.value, auth.ConnectRefused)
        assert 'j***@gmail.com' in msg and 'jane' not in msg
        assert '—' not in msg
        assert d.get_user_by_email('mallory@gmail.com') is None
        assert d.fetch_household_invite_by_token(
            inv['token'])['accepted_at'] is None

    @pytest.mark.parametrize('google_email', [
        'Jane@GMAIL.com', 'j.a.n.e@gmail.com', 'jane+school@gmail.com',
        'jane@googlemail.com'])
    def test_gmail_variants_accepted(self, app, google_email):
        import auth
        d, inv = self._invite('jane@gmail.com')
        info = {'email': google_email, 'id': 'g-j', 'name': 'Jane'}
        with app.test_request_context('/auth/callback'):
            res = auth._handle_pair_callback(inv['token'], info, self._creds())
        assert res['is_partner_pair'] is True

    def test_non_gmail_dots_are_significant(self):
        import auth
        assert auth._normalize_invite_email('a.b@example.com') != \
            auth._normalize_invite_email('ab@example.com')


# ---- 6. unpair ------------------------------------------------------------

class TestUnpair:
    def _pair(self, monkeypatch):
        from database import Database
        import billing
        monkeypatch.setenv('ADMIN_KEY', 'k')
        monkeypatch.setattr(billing, 'revert_to_individual',
                            lambda *a, **k: None)
        d = Database()
        pu = _user(d, 'primary@example.com')
        pa = _user(d, 'partner@example.com')
        d.backfill_households()
        hh = d.get_user(pu)['household_id']
        d.update_user(pa, household_id=hh, role='partner')
        return d, pu, pa, hh

    def test_partner_gets_own_household(self, app, monkeypatch):
        import web_server
        d, pu, pa, hh = self._pair(monkeypatch)
        r = app.test_client().post(
            f'/admin/household/unpair?key=k&household_id={hh}')
        assert r.status_code == 200
        new_hh = r.get_json()['new_household_ids'][pa]
        assert new_hh and new_hh != hh
        p = d.get_user(pa)
        assert p['household_id'] == new_hh
        assert p['role'] == 'primary'
        assert p['is_active'] == 0
        assert d.fetch_household(new_hh)['primary_user_id'] == pa
        assert web_server._resolve_state_owner_uid(d, p) == pa
        assert d.get_user(pu)['household_id'] == hh

    def test_hidden_page_no_longer_shows_primary_items(self, app, monkeypatch):
        import uuid
        import web_server
        d, pu, pa, hh = self._pair(monkeypatch)
        eid = str(uuid.uuid4())
        d.add_pending_event(event_id=eid, title='ZZPrimarySecretEvent',
                            start_time='2099-01-01 09:00', child_name='Kid',
                            user_id=pu)
        d.mark_event_hidden(pu, eid, 'family_noise')

        def page():
            with app.test_request_context('/digest/hidden'):
                session['user_id'] = pa
                rv = web_server.hidden_items_review_route()
                if isinstance(rv, tuple):
                    rv = rv[0]
                return rv if isinstance(rv, str) else rv.get_data(as_text=True)
        assert 'ZZPrimarySecretEvent' in page()  # while paired
        app.test_client().post(
            f'/admin/household/unpair?key=k&household_id={hh}')
        assert 'ZZPrimarySecretEvent' not in page()


# ---- 7. phone numbers and STOP --------------------------------------------

class TestPhones:
    def _post(self, app, uid, phone):
        from web_server import settings_sms
        from flask import get_flashed_messages
        with app.test_request_context(
                '/settings/sms', method='POST',
                data={'phone': phone, 'sms_consent': '1'}):
            session['user_id'] = uid
            settings_sms()
            return get_flashed_messages(with_categories=True)

    def test_duplicate_number_refused(self, app, monkeypatch):
        import sms_service
        from database import Database
        sent = []
        monkeypatch.setattr(sms_service, 'send_sms',
                            lambda *a, **k: sent.append(a))
        d = Database()
        a = _user(d, 'a@example.com')
        b = _user(d, 'b@example.com')
        self._post(app, a, '(205) 390-7434')
        msgs = self._post(app, b, '(205) 390-7434')
        assert any('already on another DailyNest account' in m for _, m in msgs)
        assert not d.get_user(b).get('phone')
        assert d.get_user_by_phone('+12053907434')['id'] == a

    def test_stop_is_kept_and_no_confirmation_text(self, app, monkeypatch):
        import sms_service
        from database import Database
        sent = []
        monkeypatch.setattr(sms_service, 'send_sms',
                            lambda *a, **k: sent.append(a))
        d = Database()
        a = _user(d, 'a@example.com')
        d.add_sms_optout('+12053907434')
        msgs = self._post(app, a, '(205) 390-7434')
        assert d.is_phone_opted_out('+12053907434') is True
        assert sent == []
        u = d.get_user(a)
        assert u['phone'] == '+12053907434' and u['sms_opted_in_at']
        assert any('Text START' in m for _, m in msgs)

    def test_start_still_clears_optout(self, temp_db):
        temp_db.add_sms_optout('+12053907434')
        assert temp_db.remove_sms_optout('+12053907434')
        assert temp_db.is_phone_opted_out('+12053907434') is False

    def test_get_user_by_phone_deterministic(self, temp_db):
        a = _user(temp_db, 'a@example.com')
        b = _user(temp_db, 'b@example.com')
        c = _user(temp_db, 'c@example.com')
        with temp_db._connection() as conn:
            for uid in (a, b, c):
                conn.execute("UPDATE users SET phone='+12053907434' WHERE id=?",
                             (uid,))
            conn.execute("UPDATE users SET sms_opted_in_at='2026-01-01 00:00:00' "
                         "WHERE id=?", (b,))
            conn.execute("UPDATE users SET sms_opted_in_at='2026-02-01 00:00:00' "
                         "WHERE id=?", (c,))
        for _ in range(3):
            assert temp_db.get_user_by_phone('+12053907434')['id'] == c


# ---- Follow-ups from the independent review (2026-11-11) ----

def test_published_calendar_link_needs_no_dns(monkeypatch):
    """A link that is only displayed must not vanish on a DNS hiccup."""
    import school_calendar as sc

    def boom(host):
        raise OSError('dns down')
    monkeypatch.setattr(sc, '_resolve_host', boom)
    url = 'https://www.someschool.org/calendar'
    assert sc.valid_published_source_url(url) == url
    # Literal private addresses are still refused without any lookup.
    assert sc.valid_published_source_url('http://127.1/x') == ''
    assert sc.valid_published_source_url('http://10.0.0.5/x') == ''
    # A real fetch still resolves and refuses.
    assert sc._url_is_fetchable(url) is False


def test_read_only_sql_allows_semicolon_in_string_and_table_info(app):
    import web_server
    from database import Database
    db = Database()
    cols, rows = web_server._run_read_only_sql(
        db, "SELECT count(*) FROM users WHERE email LIKE '%;%'")
    assert rows and rows[0][0] == 0
    cols, rows = web_server._run_read_only_sql(
        db, "SELECT name FROM pragma_table_info('users')", fetch='many')
    assert any(r[0] == 'email' for r in rows)
    with pytest.raises(ValueError):
        web_server._run_read_only_sql(db, "SELECT 1; DELETE FROM users")
    with pytest.raises(Exception):
        web_server._run_read_only_sql(
            db, "WITH x AS (SELECT 1) DELETE FROM users")


def test_inactive_account_does_not_block_a_phone(app):
    from database import Database
    db = Database()
    old = db.create_user(email='old@example.com', google_id='g-old',
                         display_name='Old')
    new = db.create_user(email='new@example.com', google_id='g-new',
                         display_name='New')
    db.update_user(old, phone='+15555550123', is_active=0)
    assert db.phone_in_use_by_other_user('+15555550123', new) is False
    db.update_user(old, is_active=1)
    assert db.phone_in_use_by_other_user('+15555550123', new) is True


def test_letter_frame_keeps_doctype_first():
    import html as _h
    import web_server
    frame = web_server._sandboxed_letter_frame(
        '<!DOCTYPE html><html><head><title>x</title></head>'
        '<body><header>h</header><p>hi</p></body></html>')
    doc = _h.unescape(frame.split('srcdoc="', 1)[1].rsplit('"', 1)[0])
    assert doc.lower().startswith('<!doctype html>')
    assert doc.index('<base target="_blank">') > doc.lower().index('<head>')
    assert '<header><base' not in doc.lower()
    bare = web_server._sandboxed_letter_frame('<!DOCTYPE html><p>no head</p>')
    bare_doc = _h.unescape(bare.split('srcdoc="', 1)[1].rsplit('"', 1)[0])
    assert bare_doc.lower().startswith('<!doctype html><base')

