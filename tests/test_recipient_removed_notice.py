"""Telling the account holder when a recipient removes THEMSELVES.

Founder decision 2026-07-29: yes, the holder should be told. The risk the
notice creates is that the holder re-adds the person and restarts the exact
loop that produced the original complaint, so re-adding a self-removed address
takes an explicit confirm.

The load-bearing distinction here is unsubscribe_source. Support removing
someone on a phoned-in request must NOT produce an email saying "they removed
themselves" — that would be a false statement about a real person's action.
Both paths flip the same is_active bit, so only the recorded source tells them
apart.

Route auth is exercised via app.test_request_context + a pre-populated session
(the established workaround in this suite, see test_settings_dismissed.py).
"""

import pytest
from flask import session


def _as_text(rv):
    if isinstance(rv, str):
        return rv
    return rv.get_data(as_text=True)


def _holder(db, email='holder@example.com', name='Holder Parent'):
    uid = db.create_user(email, 'g-' + email, name)
    db.update_user(uid, onboarding_complete=1, grandfathered=1)
    return uid


def _capture_notices(monkeypatch):
    """Intercept the Resend wrapper. email_service.send_recipient_removed_notice
    calls send_email in the same module, so patching the attribute catches it
    while still exercising the real subject/body build."""
    import email_service
    sent = []

    def _fake(to, subject, html_body, text_body=None, extra_headers=None,
              from_email=None, from_name=None, idempotency_key=None):
        sent.append({'to': to, 'subject': subject, 'html': html_body,
                     'text': text_body})
        return {'id': f'msg-{len(sent)}'}

    monkeypatch.setattr(email_service, 'send_email', _fake)
    return sent


def _unsub_post(app, rid, tok, confirm=True):
    from web_server import unsubscribe_recipient
    data = {'confirm': '1'} if confirm else None
    with app.test_request_context(
            f'/unsubscribe/recipient?r={rid}&t={tok}', method='POST',
            data=data):
        return unsubscribe_recipient()


def _token(rid):
    from email_service import signed_recipient_unsubscribe_url
    return signed_recipient_unsubscribe_url(rid).split('&t=')[1]


# ------------------------------------------------------------------ schema ---

class TestOptOutProvenanceColumns:

    def test_columns_exist_and_default_null(self, temp_db):
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'co@example.com', 'Co')
        row = temp_db.get_recipient(rid)
        assert 'unsubscribed_at' in row
        assert 'unsubscribe_source' in row
        assert row['unsubscribed_at'] is None
        assert row['unsubscribe_source'] is None

    def test_self_removal_records_source_self(self, temp_db):
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'co@example.com', 'Co')
        assert temp_db.deactivate_recipient(rid, source='self') is True
        row = temp_db.get_recipient(rid)
        assert row['is_active'] == 0
        assert row['unsubscribe_source'] == 'self'
        assert row['unsubscribed_at']

    def test_admin_removal_records_source_admin(self, temp_db):
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'co@example.com', 'Co')
        assert temp_db.deactivate_recipient(rid, source='admin') is True
        row = temp_db.get_recipient(rid)
        assert row['unsubscribe_source'] == 'admin'

    def test_second_deactivate_returns_false_and_keeps_first_stamp(self, temp_db):
        """This False is the one-email-per-removal gate."""
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'co@example.com', 'Co')
        assert temp_db.deactivate_recipient(rid, source='self') is True
        first = temp_db.get_recipient(rid)['unsubscribed_at']
        assert temp_db.deactivate_recipient(rid, source='self') is False
        assert temp_db.get_recipient(rid)['unsubscribed_at'] == first

    def test_unknown_source_is_coerced_to_admin_not_self(self, temp_db):
        # Fail toward NOT claiming a person acted.
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'co@example.com', 'Co')
        temp_db.deactivate_recipient(rid, source='mystery')
        assert temp_db.get_recipient(rid)['unsubscribe_source'] == 'admin'

    def test_get_self_removed_excludes_admin_removals(self, temp_db):
        uid = _holder(temp_db)
        r_self = temp_db.add_recipient(uid, 'self@example.com', 'Selfie')
        r_admin = temp_db.add_recipient(uid, 'admin@example.com', 'Adminee')
        r_live = temp_db.add_recipient(uid, 'live@example.com', 'Live')
        temp_db.deactivate_recipient(r_self, source='self')
        temp_db.deactivate_recipient(r_admin, source='admin')
        emails = [r['email'] for r in temp_db.get_self_removed_recipients(uid)]
        assert emails == ['self@example.com']

    def test_get_self_removed_scoped_to_one_holder(self, temp_db):
        uid_a = _holder(temp_db, 'a@example.com')
        uid_b = _holder(temp_db, 'b@example.com')
        ra = temp_db.add_recipient(uid_a, 'grandma@example.com', 'Grandma')
        rb = temp_db.add_recipient(uid_b, 'grandma@example.com', 'Grandma')
        temp_db.deactivate_recipient(ra, source='self')
        assert len(temp_db.get_self_removed_recipients(uid_a)) == 1
        assert temp_db.get_self_removed_recipients(uid_b) == []


# ------------------------------------------------------------------- copy ---

class TestNoticeCopy:

    def test_subject_and_body_are_factual(self):
        from email_service import build_recipient_removed_notice
        subject, html, text = build_recipient_removed_notice(
            'Holder Parent', 'Ricky Coparent', 'ricky@example.com',
            'July 29, 2026')
        assert subject == 'A recipient removed themselves from your digest'
        expected = ('Ricky Coparent (ricky@example.com) removed themselves '
                    'from your DailyNest digest on July 29, 2026. You can add '
                    'them back any time in Settings.')
        assert expected in text
        assert expected in html

    def test_no_em_dashes_anywhere(self):
        from email_service import build_recipient_removed_notice
        subject, html, text = build_recipient_removed_notice(
            'Holder', 'Ricky', 'ricky@example.com', 'July 29, 2026')
        for blob in (subject, html, text):
            assert '—' not in blob
            assert '&mdash;' not in blob

    def test_carries_no_digest_content_and_no_speculation(self):
        from email_service import build_recipient_removed_notice
        subject, html, text = build_recipient_removed_notice(
            'Holder', 'Ricky', 'ricky@example.com', 'July 29, 2026')
        lowered = (subject + text).lower()
        for word in ('why', 'sorry', 'unfortunately', 'problem', 'error',
                     'wrong', 'complaint', 'apolog'):
            assert word not in lowered

    def test_links_to_recipient_settings(self):
        from email_service import build_recipient_removed_notice
        _, html, text = build_recipient_removed_notice(
            'Holder', 'Ricky', 'ricky@example.com', 'July 29, 2026')
        assert 'https://dailynest.io/settings/recipients' in html
        assert 'https://dailynest.io/settings/recipients' in text

    def test_nameless_recipient_reads_as_the_address_alone(self):
        from email_service import build_recipient_removed_notice
        _, _, text = build_recipient_removed_notice(
            'Holder', '', 'ricky@example.com', 'July 29, 2026')
        assert ('ricky@example.com removed themselves from your DailyNest '
                'digest on July 29, 2026.') in text
        assert '()' not in text

    def test_missing_date_degrades_to_a_clean_sentence(self):
        from email_service import build_recipient_removed_notice
        _, _, text = build_recipient_removed_notice(
            'Holder', 'Ricky', 'ricky@example.com', '')
        assert ('Ricky (ricky@example.com) removed themselves from your '
                'DailyNest digest. You can add them back') in text
        assert ' on .' not in text


# ------------------------------------------------------- notify exactly once ---

class TestNotificationFiring:

    def test_self_removal_notifies_the_holder_exactly_once(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(temp_db.get_user(uid)['id'],
                                    'ricky@example.com', 'Ricky Coparent')
        _unsub_post(app, rid, _token(rid))
        assert len(sent) == 1
        assert sent[0]['to'] == 'holder@example.com'
        assert sent[0]['subject'] == \
            'A recipient removed themselves from your digest'
        assert 'Ricky Coparent (ricky@example.com) removed themselves' in \
            sent[0]['text']

    def test_second_post_notifies_zero_times(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        tok = _token(rid)
        _unsub_post(app, rid, tok)
        _unsub_post(app, rid, tok)
        _unsub_post(app, rid, tok)
        assert len(sent) == 1

    def test_one_click_post_also_notifies_once(self, app, temp_db, monkeypatch):
        # RFC 8058 path (no form field) must behave like the button.
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        tok = _token(rid)
        assert _unsub_post(app, rid, tok, confirm=False) == ('', 200)
        assert _unsub_post(app, rid, tok, confirm=False) == ('', 200)
        assert len(sent) == 1

    def test_get_notifies_zero_times(self, app, temp_db, monkeypatch):
        # A mail scanner prefetching the link must not email the holder either.
        from web_server import unsubscribe_recipient
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        tok = _token(rid)
        with app.test_request_context(
                f'/unsubscribe/recipient?r={rid}&t={tok}', method='GET'):
            unsubscribe_recipient()
        assert sent == []

    def test_bad_token_notifies_zero_times(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        _unsub_post(app, rid, 'bogus')
        assert sent == []

    def test_flag_off_sends_nothing_but_still_unsubscribes(
            self, app, temp_db, monkeypatch):
        """The opt-out is the obligation; the notice is the courtesy. Dark
        flag must never hold up the obligation."""
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '0')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        _unsub_post(app, rid, _token(rid))
        assert sent == []
        row = temp_db.get_recipient(rid)
        assert row['is_active'] == 0
        # Provenance is recorded even while dark, so flipping the flag on later
        # does not lose the history.
        assert row['unsubscribe_source'] == 'self'

    def test_send_failure_never_breaks_the_unsubscribe(
            self, app, temp_db, monkeypatch):
        import email_service
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')

        def _boom(*a, **kw):
            raise RuntimeError('resend is down')

        monkeypatch.setattr(email_service, 'send_email', _boom)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        page = _unsub_post(app, rid, _token(rid))
        assert "You're unsubscribed" in _as_text(page)
        assert temp_db.get_recipient(rid)['is_active'] == 0
        assert [r['email'] for r in temp_db.get_user_recipients(uid)] == []

    def test_holder_lookup_failure_never_breaks_the_unsubscribe(
            self, app, temp_db, monkeypatch):
        import web_server

        def _boom(*a, **kw):
            raise RuntimeError('holder lookup exploded')

        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        monkeypatch.setattr(web_server, '_notify_holder_of_self_removal', _boom)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        page = _unsub_post(app, rid, _token(rid))
        assert temp_db.get_recipient(rid)['is_active'] == 0
        # And the recipient is still told it worked, because it did. A broken
        # courtesy must never be reported as a failed opt-out.
        assert "You're unsubscribed" in _as_text(page)


# ---------------------------------------------- admin removal is NOT self ---

class TestAdminRemovalDoesNotNotify:

    def _run_admin(self, app, temp_db, monkeypatch, holder_email, addr):
        from web_server import admin_recipient_unsubscribe
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
        with app.test_request_context(
                f'/admin/recipient/unsubscribe?key=test-admin-key'
                f'&email={addr}&execute=1'):
            return admin_recipient_unsubscribe()

    def test_admin_removal_notifies_zero_times(self, app, temp_db, monkeypatch):
        """Support removing someone on request must not tell the holder the
        recipient acted. This is the whole reason unsubscribe_source exists."""
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        self._run_admin(app, temp_db, monkeypatch, 'holder@example.com',
                        'ricky@example.com')
        assert sent == []
        row = temp_db.get_recipient(rid)
        assert row['is_active'] == 0
        assert row['unsubscribe_source'] == 'admin'

    def test_admin_removal_is_absent_from_the_self_removed_list(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        self._run_admin(app, temp_db, monkeypatch, 'holder@example.com',
                        'ricky@example.com')
        assert temp_db.get_self_removed_recipients(uid) == []

    def test_admin_preview_without_execute_changes_nothing(
            self, app, temp_db, monkeypatch):
        from web_server import admin_recipient_unsubscribe
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
        sent = _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        with app.test_request_context(
                '/admin/recipient/unsubscribe?key=test-admin-key'
                '&email=ricky@example.com'):
            admin_recipient_unsubscribe()
        assert sent == []
        assert temp_db.get_recipient(rid)['is_active'] == 1


# ------------------------------------------------------- settings surface ---

class TestSettingsSurface:

    def _page(self, app, temp_db, uid):
        from web_server import settings_recipients
        with app.test_request_context('/settings/recipients'):
            session['user_id'] = uid
            session['email'] = temp_db.get_user(uid)['email']
            return _as_text(settings_recipients())

    def test_shows_removed_themselves_with_the_date(self, app, temp_db,
                                                    monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='self')
        html = self._page(app, temp_db, uid)
        assert 'Removed themselves' in html
        assert 'ricky@example.com' in html
        assert 'removed themselves on ' in html

    def test_admin_removed_row_is_not_shown(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='admin')
        html = self._page(app, temp_db, uid)
        assert 'Removed themselves' not in html

    def test_flag_off_page_is_unchanged(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '0')
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='self')
        html = self._page(app, temp_db, uid)
        assert 'Removed themselves' not in html

    def test_active_recipients_still_listed(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        uid = _holder(temp_db)
        temp_db.add_recipient(uid, 'live@example.com', 'Live One')
        html = self._page(app, temp_db, uid)
        assert 'live@example.com' in html
        assert 'Current Recipients' in html


class TestReAddRequiresConfirm:

    def _post_add(self, app, temp_db, uid, email, confirm=None):
        from web_server import settings_recipients
        data = {'email': email, 'name': 'Ricky', 'relationship': 'Co-parent'}
        if confirm:
            data['confirm_readd'] = confirm
        with app.test_request_context('/settings/recipients', method='POST',
                                      data=data):
            session['user_id'] = uid
            session['email'] = temp_db.get_user(uid)['email']
            return settings_recipients()

    def test_first_readd_attempt_asks_for_confirmation_and_adds_nothing(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='self')

        html = _as_text(self._post_add(app, temp_db, uid, 'ricky@example.com'))
        assert 'removed themselves' in html
        assert 'Yes, add them back' in html
        # Nothing was added.
        assert temp_db.get_user_recipients(uid) == []

    def test_confirmed_readd_actually_adds(self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        import email_service
        monkeypatch.setattr(email_service, 'send_partner_invite',
                            lambda *a, **kw: None)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='self')

        self._post_add(app, temp_db, uid, 'ricky@example.com', confirm='1')
        assert [r['email'] for r in temp_db.get_user_recipients(uid)] == \
            ['ricky@example.com']

    def test_a_never_removed_address_adds_with_no_confirm_step(
            self, app, temp_db, monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        import email_service
        monkeypatch.setattr(email_service, 'send_partner_invite',
                            lambda *a, **kw: None)
        uid = _holder(temp_db)
        self._post_add(app, temp_db, uid, 'brandnew@example.com')
        assert [r['email'] for r in temp_db.get_user_recipients(uid)] == \
            ['brandnew@example.com']

    def test_admin_removed_address_does_not_require_confirm(
            self, app, temp_db, monkeypatch):
        # Support took them off; the recipient never objected. No friction.
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        import email_service
        monkeypatch.setattr(email_service, 'send_partner_invite',
                            lambda *a, **kw: None)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='admin')
        self._post_add(app, temp_db, uid, 'ricky@example.com')
        assert [r['email'] for r in temp_db.get_user_recipients(uid)] == \
            ['ricky@example.com']

    def test_flag_off_readd_has_no_confirm_step(self, app, temp_db,
                                                monkeypatch):
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '0')
        import email_service
        monkeypatch.setattr(email_service, 'send_partner_invite',
                            lambda *a, **kw: None)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='self')
        self._post_add(app, temp_db, uid, 'ricky@example.com')
        assert [r['email'] for r in temp_db.get_user_recipients(uid)] == \
            ['ricky@example.com']

    def test_readd_then_they_can_leave_again(self, app, temp_db, monkeypatch):
        """The loop must stay escapable: re-added means a fresh live row with
        its own working unsubscribe."""
        monkeypatch.setenv('RECIPIENT_UNSUBSCRIBE_ENABLED', '1')
        import email_service
        monkeypatch.setattr(email_service, 'send_partner_invite',
                            lambda *a, **kw: None)
        _capture_notices(monkeypatch)
        uid = _holder(temp_db)
        rid = temp_db.add_recipient(uid, 'ricky@example.com', 'Ricky')
        temp_db.deactivate_recipient(rid, source='self')
        self._post_add(app, temp_db, uid, 'ricky@example.com', confirm='1')
        new_rid = temp_db.get_user_recipients(uid)[0]['id']
        assert new_rid != rid
        _unsub_post(app, new_rid, _token(new_rid))
        assert temp_db.get_user_recipients(uid) == []
