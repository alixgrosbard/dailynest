"""Working one-click unsubscribe (marketing/announcement opt-out).

This opt-out governs announcement/marketing blasts only. It deliberately does
NOT touch the paid daily digest, which is the product the customer pays for.
"""


class TestUnsubscribeToken:
    def test_signed_url_round_trips(self):
        from email_service import signed_unsubscribe_url, verify_unsubscribe_token
        url = signed_unsubscribe_url("user-123", base_url="https://dailynest.io")
        assert "/unsubscribe?u=user-123&t=" in url
        token = url.split("&t=")[1]
        assert verify_unsubscribe_token("user-123", token) is True

    def test_wrong_token_rejected(self):
        from email_service import verify_unsubscribe_token
        assert verify_unsubscribe_token("user-123", "deadbeef") is False

    def test_token_not_transferable_to_other_user(self):
        from email_service import signed_unsubscribe_url, verify_unsubscribe_token
        token = signed_unsubscribe_url("user-A").split("&t=")[1]
        assert verify_unsubscribe_token("user-B", token) is False


class TestRecipientUnsubscribeToken:
    """Self-serve unsubscribe for a DIGEST RECIPIENT (co-parent/nanny). Keyed to
    the digest_recipients row id, distinct from the user-keyed marketing opt-out;
    following it deactivates that recipient so the digest actually stops."""

    def test_signed_url_round_trips(self):
        from email_service import (signed_recipient_unsubscribe_url,
                                    verify_recipient_unsubscribe_token)
        url = signed_recipient_unsubscribe_url("rec-123", base_url="https://dailynest.io")
        assert "/unsubscribe/recipient?r=rec-123&t=" in url
        token = url.split("&t=")[1]
        assert verify_recipient_unsubscribe_token("rec-123", token) is True

    def test_wrong_token_rejected(self):
        from email_service import verify_recipient_unsubscribe_token
        assert verify_recipient_unsubscribe_token("rec-123", "deadbeef") is False

    def test_token_not_transferable_to_other_recipient(self):
        from email_service import (signed_recipient_unsubscribe_url,
                                    verify_recipient_unsubscribe_token)
        token = signed_recipient_unsubscribe_url("rec-A").split("&t=")[1]
        assert verify_recipient_unsubscribe_token("rec-B", token) is False

    def test_recipient_token_not_confused_with_user_token(self):
        # A user-keyed marketing token must not validate as a recipient token
        # for the same id string (different HMAC payload prefix).
        from email_service import (signed_unsubscribe_url,
                                   verify_recipient_unsubscribe_token)
        user_token = signed_unsubscribe_url("same-id").split("&t=")[1]
        assert verify_recipient_unsubscribe_token("same-id", user_token) is False

    def test_empty_inputs_rejected(self):
        from email_service import (signed_recipient_unsubscribe_url,
                                   verify_recipient_unsubscribe_token)
        assert signed_recipient_unsubscribe_url("") == ""
        assert verify_recipient_unsubscribe_token("", "x") is False
        assert verify_recipient_unsubscribe_token("rec-1", "") is False


class TestUnsubscribeDB:
    def test_mark_and_check_unsubscribed(self, temp_db):
        uid = temp_db.create_user("u@x.com", "g-u", "U")
        assert temp_db.is_user_unsubscribed(uid) is False
        temp_db.mark_user_unsubscribed(uid)
        assert temp_db.is_user_unsubscribed(uid) is True

    def test_mark_is_idempotent_preserves_first_timestamp(self, temp_db):
        uid = temp_db.create_user("u2@x.com", "g-u2", "U2")
        temp_db.mark_user_unsubscribed(uid)
        first = temp_db.get_user(uid)["email_unsubscribed_at"]
        temp_db.mark_user_unsubscribed(uid)
        second = temp_db.get_user(uid)["email_unsubscribed_at"]
        assert first == second


class TestUnsubscribeRoute:
    def test_valid_token_get_marks_unsubscribed(self, app, temp_db, monkeypatch):
        # The legacy announcement-only route, kept behind the kill switch
        # (HOLDER_UNSUBSCRIBE_FIX=0). With the switch at its default (ON since
        # 2026-10-07) a GET shows the choice page and writes nothing; that
        # path is covered by test_holder_unsubscribe.py.
        monkeypatch.setenv("HOLDER_UNSUBSCRIBE_FIX", "0")
        from web_server import unsubscribe
        from email_service import signed_unsubscribe_url
        uid = temp_db.create_user("ru@x.com", "g-ru", "RU")
        token = signed_unsubscribe_url(uid).split("&t=")[1]
        with app.test_request_context(f"/unsubscribe?u={uid}&t={token}", method="GET"):
            resp = unsubscribe()
        assert temp_db.is_user_unsubscribed(uid) is True

    def test_valid_token_get_is_safe_by_default(self, app, temp_db, monkeypatch):
        monkeypatch.delenv("HOLDER_UNSUBSCRIBE_FIX", raising=False)
        from web_server import unsubscribe
        from email_service import signed_unsubscribe_url
        uid = temp_db.create_user("rg@x.com", "g-rg", "RG")
        token = signed_unsubscribe_url(uid).split("&t=")[1]
        with app.test_request_context(f"/unsubscribe?u={uid}&t={token}", method="GET"):
            page = unsubscribe()
        assert "Pause for a vacation" in page
        assert temp_db.is_user_unsubscribed(uid) is False

    def test_one_click_post_returns_2xx_and_marks(self, app, temp_db):
        # Gmail's List-Unsubscribe-Post sends a POST and expects a 2xx.
        from web_server import unsubscribe
        from email_service import signed_unsubscribe_url
        uid = temp_db.create_user("rp@x.com", "g-rp", "RP")
        token = signed_unsubscribe_url(uid).split("&t=")[1]
        with app.test_request_context(f"/unsubscribe?u={uid}&t={token}", method="POST"):
            resp = unsubscribe()
        status = resp[1] if isinstance(resp, tuple) else getattr(resp, "status_code", 200)
        assert status in (200, 204)
        assert temp_db.is_user_unsubscribed(uid) is True

    def test_invalid_token_does_not_mark(self, app, temp_db):
        from web_server import unsubscribe
        uid = temp_db.create_user("rb@x.com", "g-rb", "RB")
        with app.test_request_context(f"/unsubscribe?u={uid}&t=bogus", method="GET"):
            unsubscribe()
        assert temp_db.is_user_unsubscribed(uid) is False
