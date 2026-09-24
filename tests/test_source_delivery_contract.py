import html as html_lib
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import pytest

from digest_sender import signed_email_url, signed_track_url
from source_email_links import signed_item_email_url
from source_delivery_contract import (
    SourceControlViolation,
    validate_source_controls,
)


OWNER = "owner-1"
MESSAGE = "1a0b0f4f0ebcdc2e"
ITEM_ID = "event-1"
BASE = "https://dailynest.io"


@pytest.fixture(autouse=True)
def _source_secret(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "contract-test-secret")


def _codes(html, **kwargs):
    return [v["code"] for v in validate_source_controls(html, **kwargs)]


def test_nested_label_entities_and_case_are_source_controls():
    raw = "<a href='https://mail.google.com/mail/u/0/#all/x'><span>See</span>&nbsp;<b>EMAIL</b></a>"
    assert "raw_gmail_destination" in _codes(raw)


def test_fixed_gmail_search_is_allowed_but_other_gmail_pages_are_rejected():
    search = (
        "https://mail.google.com/mail/u/0/#search/"
        "subject%3A%28School%20picnic%20information%29")
    assert _codes(f'<a href="{search}">See email</a>') == []
    assert "raw_gmail_destination" in _codes(
        '<a href="https://mail.google.com/mail/u/0/#all/x">See email</a>')
    assert "raw_gmail_destination" in _codes(
        '<a href="https://mail.google.com/private">See email</a>')


def test_standalone_gray_email_controls_are_rejected_but_prose_is_not():
    assert "inert_email_control" in _codes(
        '<div><span style="color:#8a8a94"><b>See</b> email</span></div>')
    assert _codes('<div>+2 more details · <span>See email</span></div>') == []
    valid = signed_email_url(BASE, OWNER, MESSAGE)
    assert _codes(f'<a href="{valid}"><span>See email</span></a>') == []


def test_void_email_tags_do_not_swallow_later_inert_controls():
    html = (
        '<div><img src="cid:logo"><br><meta name="x" content="y">'
        '<span><b>See</b> email</span></div>')
    assert _codes(html).count("inert_email_control") == 1


def test_unclosed_formatting_is_unwound_before_following_disabled_control():
    html = (
        '<div><span>quoted text '
        '<br><button aria-disabled="true"><b>See email</b></button></div>')
    assert "inert_email_control" in _codes(html)


@pytest.mark.parametrize("href", ["", "#", "javascript:void(0)", "mailto:x@example.com"])
def test_empty_or_inert_email_anchor_is_rejected(href):
    assert "missing_or_inert_destination" in _codes(
        f'<a href="{href}">See email</a>')


def test_non_dailynest_email_viewer_and_bad_signature_are_rejected():
    assert "non_dailynest_viewer" in _codes(
        '<a href="https://evil.example/email/x?u=owner-1&t=abc">See email</a>')
    valid = signed_email_url(BASE, OWNER, MESSAGE)
    parsed = urlsplit(valid)
    query = parse_qs(parsed.query)
    query["t"] = ["0" * 32]
    bad = urlunsplit(parsed._replace(query=urlencode(query, doseq=True)))
    assert "invalid_message_signature" in _codes(
        f'<a href="{bad}">See email</a>')
    assert "non_dailynest_viewer" in _codes(
        f'<a href="{valid.replace("dailynest.io", "never-hosted.dailynest.io")}">'
        'See email</a>')
    assert "malformed_viewer_url" in _codes(
        f'<a href="{valid.replace("https://dailynest.io", "https://dailynest.io:444")}">'
        'See email</a>')
    assert "malformed_viewer_url" in _codes(
        f'<a href="https://owner:secret@dailynest.io{parsed.path}?{parsed.query}">'
        'See email</a>')


def test_duplicate_href_attributes_fail_closed_instead_of_picking_one():
    good = signed_email_url(BASE, OWNER, MESSAGE)
    assert "duplicate_href_attribute" in _codes(
        f'<a href="https://mail.google.com/private" href="{good}">See email</a>')


def test_valid_direct_item_and_companion_links_pass_shape_and_hmac():
    direct = signed_email_url(BASE, OWNER, MESSAGE)
    item = signed_item_email_url(BASE, OWNER, "event", ITEM_ID, MESSAGE)
    companion = signed_email_url(BASE, "mailbox-1", MESSAGE)
    html = "".join(
        f'<a href="{url}">See <span>email</span></a>'
        for url in (direct, item, companion)
    )
    assert validate_source_controls(html) == []


def test_forwarded_direct_link_requires_current_retained_owner_record():
    from digest_sender import signed_email_url

    source = signed_email_url(BASE, OWNER, "fwd-original")

    class DB:
        def get_submitted_source(self, owner_id, source_id):
            assert (owner_id, source_id) == (OWNER, "fwd-original")
            return {"user_id": OWNER, "source_id": source_id,
                    "source_kind": "forwarded_email"}

    assert validate_source_controls(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=DB()) == []

    class Missing:
        def get_submitted_source(self, owner_id, source_id):
            return None

    assert "forwarded_source_not_owned" in _codes(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=Missing())

    foreign = signed_email_url(BASE, "other-owner", "fwd-original")
    assert "forwarded_source_owner_mismatch" in _codes(
        f'<a href="{foreign}">See email</a>', owner_id=OWNER, db=DB())


def test_forwarded_item_link_requires_current_retained_owner_record():
    source = signed_item_email_url(BASE, OWNER, "event", ITEM_ID,
                                   "fwd-original")

    class DB:
        def get_user(self, user_id):
            return {"id": user_id, "is_active": 1, "household_id": "h"}

        def get_pending_event(self, item_id):
            return {"id": item_id, "user_id": OWNER,
                    "source_email_id": "fwd-original",
                    "source_mailbox_user_id": ""}

        def get_submitted_source(self, owner_id, source_id):
            return {"user_id": OWNER, "source_id": source_id,
                    "source_kind": "forwarded_email"}

    assert validate_source_controls(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=DB()) == []

    class Missing(DB):
        def get_submitted_source(self, owner_id, source_id):
            return None

    assert "item_row_not_owned" in _codes(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=Missing())


def test_item_link_uses_current_source_and_mailbox_authority():
    old_forward = signed_item_email_url(BASE, OWNER, "event", ITEM_ID,
                                         "fwd-old")

    class DB:
        def __init__(self, current, mailbox=OWNER):
            self.current = current
            self.mailbox = mailbox

        def get_user(self, user_id):
            return {"id": user_id, "is_active": 1, "household_id": "h"}

        def get_pending_event(self, item_id):
            return {"id": item_id, "user_id": OWNER,
                    "source_email_id": self.current,
                    "source_mailbox_user_id": self.mailbox}

        def fetch_household(self, household_id):
            return {"primary_user_id": OWNER}

    # A signed item URL may carry an older source after an authorized retro
    # repair, but the current row must still be a live, authorized native
    # mailbox source.
    assert validate_source_controls(
        f'<a href="{old_forward}">See email</a>',
        owner_id=OWNER, db=DB(MESSAGE)) == []

    for current, mailbox in (("", OWNER), ("sms-123", OWNER),
                             ("email123", OWNER), (MESSAGE, "")):
        assert "item_row_not_owned" in _codes(
            f'<a href="{old_forward}">See email</a>',
            owner_id=OWNER, db=DB(current, mailbox))

    class RevokedMailbox(DB):
        def get_user(self, user_id):
            if user_id == "revoked-mailbox":
                return {"id": user_id, "is_active": 0, "household_id": "h"}
            return super().get_user(user_id)

    assert "item_row_not_owned" in _codes(
        f'<a href="{old_forward}">See email</a>', owner_id=OWNER,
        db=RevokedMailbox(MESSAGE, "revoked-mailbox"))

    class MissingForward(DB):
        def get_submitted_source(self, owner_id, source_id):
            return None

    current_forward = signed_item_email_url(BASE, OWNER, "event", ITEM_ID,
                                             "fwd-current")
    assert "item_row_not_owned" in _codes(
        f'<a href="{current_forward}">See email</a>',
        owner_id=OWNER, db=MissingForward("fwd-current", ""))


def test_reconnect_gmail_is_not_an_email_source_control():
    assert validate_source_controls(
        '<a href="https://dailynest.io/reconnect">Reconnect Gmail</a>') == []


def test_valid_item_uses_current_owned_row_without_requiring_old_source_match():
    source = signed_item_email_url(BASE, OWNER, "event", ITEM_ID, MESSAGE)

    class DB:
        def get_user(self, user_id):
            return {"id": user_id, "is_active": 1, "household_id": "h"}

        def get_pending_event(self, item_id):
            return {"id": item_id, "user_id": OWNER,
                    "source_email_id": "a-different-authorized-source",
                    "source_mailbox_user_id": "mailbox-1"}

        def fetch_household(self, household_id):
            return {"primary_user_id": OWNER}

    assert validate_source_controls(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=DB()) == []


def test_track_wrapper_requires_valid_nested_source_link():
    source = signed_email_url(BASE, OWNER, MESSAGE)
    tracked = signed_track_url(BASE, OWNER, "event", ITEM_ID, "see_email", source)
    assert validate_source_controls(f'<a href="{tracked}">See email</a>') == []
    raw_gmail = signed_track_url(
        BASE, OWNER, "event", ITEM_ID, "see_email",
        "https://mail.google.com/mail/u/0/#all/unsafe")
    assert "raw_gmail_destination" in _codes(
        f'<a href="{html_lib.escape(raw_gmail)}">See email</a>')


def test_current_owner_mailbox_is_required_when_context_is_supplied(monkeypatch):
    source = signed_email_url(BASE, "mailbox-1", MESSAGE)

    class DB:
        def get_user(self, user_id):
            return {"id": user_id, "is_active": 1, "household_id": "h"}

        def fetch_household(self, household_id):
            return {"primary_user_id": OWNER}

    assert validate_source_controls(
        f'<a href="{source}">See email</a>',
        owner_id=OWNER, db=DB()) == []
    assert "owner_mailbox_lookup_failed" in _codes(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=None)


def test_delivery_context_rejects_missing_signing_secret(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    source = signed_email_url(BASE, OWNER, MESSAGE)

    class DB:
        def get_user(self, user_id):
            return {"id": user_id, "is_active": 1, "household_id": "h"}

    assert "delivery_secret_unavailable" in _codes(
        f'<a href="{source}">See email</a>', owner_id=OWNER, db=DB(),
        require_context=True)


def test_item_wrong_owner_and_missing_row_are_fail_closed():
    source = signed_item_email_url(BASE, "other", "event", ITEM_ID, MESSAGE)

    class DB:
        def get_user(self, user_id):
            return {"id": user_id, "is_active": 1, "household_id": "h"}

        def get_pending_event(self, item_id):
            return {"id": item_id, "user_id": "other", "source_email_id": MESSAGE}

    codes = _codes(source and f'<a href="{source}">See email</a>',
                   owner_id=OWNER, db=DB())
    assert "item_owner_mismatch" in codes or "item_row_not_owned" in codes


def test_invalid_one_of_many_blocks_without_exposing_url_or_token():
    secret_url = signed_email_url(BASE, OWNER, MESSAGE)
    bad_url = "https://mail.google.com/mail/u/0/#all/sensitive-id"
    violation = SourceControlViolation(
        validate_source_controls(
            f'<a href="{secret_url}">See email</a>'
            f'<a href="{bad_url}">See email</a>'))
    assert violation.violations
    assert "sensitive-id" not in str(violation)
    assert "contract-test-secret" not in str(violation)


def test_held_send_rejects_one_bad_control_before_any_provider_call(monkeypatch):
    import email_service
    import web_server

    calls = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: calls.append(kwargs))

    class DB:
        def get_user_recipients(self, user_id):
            return []

    monkeypatch.setattr(web_server, "Database", lambda: DB())
    good = signed_email_url(BASE, OWNER, MESSAGE)
    sent, errors = web_server._send_held_digest_snapshot({
        "id": "hold-1", "user_id": OWNER, "user_email": "owner@example.com",
        "html": (f'<a href="{good}">See email</a>'
                 '<span aria-disabled="true">See email</span>'
                 '<a href="https://mail.google.com/mail/u/0/#all/private">'
                 'See email</a>'),
        "subject": "Digest",
    }, ["owner@example.com"])
    assert sent == []
    assert errors and "raw_gmail_destination" in errors[0]["error"]
    assert calls == []
    assert "private" not in errors[0]["error"]


def test_gray_legacy_control_is_diagnostic_only_for_held_send(monkeypatch):
    import email_service
    import web_server

    calls = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: calls.append(kwargs) or {"id": "gray-1"})

    class DB:
        def get_user_recipients(self, user_id):
            return []

    monkeypatch.setattr(web_server, "Database", lambda: DB())
    sent, errors = web_server._send_held_digest_snapshot({
        "id": "gray-hold", "user_id": OWNER,
        "user_email": "owner@example.com",
        "html": '<div><span aria-disabled="true">See email</span></div>',
        "subject": "Digest",
    }, ["owner@example.com"])
    assert sent == ["owner@example.com"]
    assert errors == []
    assert len(calls) == 1


def test_held_send_fails_closed_when_owner_lookup_is_unavailable(monkeypatch):
    import email_service
    import web_server

    calls = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: calls.append(kwargs))

    class BrokenDB:
        def get_user(self, user_id):
            raise RuntimeError("database unavailable")

        def get_user_recipients(self, user_id):
            return []

    monkeypatch.setattr(web_server, "Database", lambda: BrokenDB())
    good = signed_email_url(BASE, OWNER, MESSAGE)
    sent, errors = web_server._send_held_digest_snapshot({
        "id": "hold-2", "user_id": OWNER, "user_email": "owner@example.com",
        "html": f'<a href="{good}">See email</a>',
        "subject": "Digest",
    }, ["owner@example.com"])
    assert sent == []
    assert errors == [{"to": "", "error":
                       "source controls invalid: owner_mailbox_lookup_failed(1)"}]
    assert calls == []


def test_normal_source_failure_is_stored_as_reviewable_hold(monkeypatch):
    from digest_sender import DigestSender

    saved = {}

    class DB:
        def get_user(self, user_id):
            return {"id": user_id, "email": "owner@example.com"}

        def replace_held_digest(self, *args, **kwargs):
            saved["args"] = args
            saved["kwargs"] = kwargs
            return "hold-source-1"

    sender = object.__new__(DigestSender)
    sender.db = DB()
    sender.user_id = OWNER
    monkeypatch.setattr(sender, "_thread_unique_subject",
                        lambda subject, force=False: subject)
    monkeypatch.setattr(sender, "_body_true_items_count",
                        lambda parsed: 1)
    assert sender._hold_source_contract_failure(
        ["owner@example.com"], {"events": [{}]}, 1,
        '<a href="https://mail.google.com/private">See email</a>',
        "text", "Digest", "raw_gmail_destination(1)") is False
    assert sender._source_contract_hold_id == "hold-source-1"
    assert saved["args"][2].startswith("first_letter_freeze|")
    assert saved["args"][3].startswith("<a href=")
    assert saved["kwargs"]["recipients"] == '["owner@example.com"]'


def test_generate_cached_second_recipient_failure_creates_reviewable_hold(
        tmp_path, monkeypatch):
    import email_service
    from database import Database
    from digest_sender import DigestSender

    monkeypatch.setenv("DIGEST_SAFETY_GATE_ENABLED", "0")
    monkeypatch.setenv("QUIET_START_EMAIL", "0")
    db = Database(db_path=str(tmp_path / "digest.db"))
    owner_id = db.create_user("owner@example.com", "g-owner", "Owner")
    sender = DigestSender(None, BASE, db, user_id=owner_id)
    sender._maybe_send_quiet_start = lambda _recipients: False
    bad = '<a href="https://mail.google.com/private">See email</a>'

    class Checkpoint:
        def load(self, _stage, inputs):
            if inputs["recipient"] == "second@example.com":
                return {"html": bad, "text": "bad", "subject": "Bad"}
            return None

    sender._briefing_checkpoint_context = Checkpoint()
    sent = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: sent.append(kwargs))
    date = (sender._v2_now_local() + timedelta(days=1)).strftime("%Y-%m-%d")
    parsed = {
        "summary": "Tomorrow",
        "events": [{"title": "Tomorrow event", "date": date,
                    "child": "Jack"}],
        "action_items": [], "schedule_changes": [],
        "items_to_bring": [], "coming_up": [],
    }

    assert sender.generate_and_send(
        ["owner@example.com", "second@example.com"], parsed, 1) is False
    assert sent == []
    hold = db.get_held_digest(sender._source_contract_hold_id)
    assert hold["status"] == "held"
    assert hold["html"] == bad
    assert "raw_gmail_destination(1)" in hold["reasons"]


def test_generate_bad_uncached_personalized_second_recipient_never_replays_first(
        tmp_path, monkeypatch):
    import json
    import email_service
    import web_server
    from database import Database
    from digest_sender import DigestSender

    monkeypatch.setenv("DIGEST_SAFETY_GATE_ENABLED", "0")
    monkeypatch.setenv("QUIET_START_EMAIL", "0")
    db = Database(db_path=str(tmp_path / "digest.db"))
    owner_id = db.create_user("owner@example.com", "g-owner", "Owner")
    db.add_recipient(owner_id, "second@example.com", name="Nanny",
                     relationship="caregiver")
    sender = DigestSender(None, BASE, db, user_id=owner_id)
    sender._maybe_send_quiet_start = lambda _recipients: False
    bad = '<a href="https://mail.google.com/private">See email</a>'
    original_generate_html = sender._generate_html

    def render_for_recipient(parsed, count):
        if getattr(sender, "_recipient_first_name_override", None) == "Nanny":
            return bad
        return original_generate_html(parsed, count)

    monkeypatch.setattr(sender, "_generate_html", render_for_recipient)
    sent = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: sent.append(kwargs) or {"id": "first-1"})
    date = (sender._v2_now_local() + timedelta(days=1)).strftime("%Y-%m-%d")
    parsed = {
        "summary": "Tomorrow",
        "events": [{"title": "Tomorrow event", "date": date,
                    "child": "Jack"}],
        "action_items": [], "schedule_changes": [],
        "items_to_bring": [], "coming_up": [],
    }

    assert sender.generate_and_send(
        ["owner@example.com", "second@example.com"], parsed, 1) is False
    assert sent == []
    assert sender._recipient_send_ok == []
    assert sender._recipient_send_failures == [
        "owner@example.com", "second@example.com"
    ]
    hold = db.get_held_digest(sender._source_contract_hold_id)
    metadata = json.loads(hold["reasons"].split("|", 1)[1])
    assert "source_contract_unsent_only" not in metadata
    assert hold["html"] == bad
    assert "owner@example.com" not in hold["html"]
    assert json.loads(hold["recipients"]) == [
        "owner@example.com", "second@example.com"
    ]
    assert web_server._held_digest_recipients(hold) == [
        "owner@example.com", "second@example.com"
    ]
    assert db.get_user_digest_history(owner_id, 10) == []


def test_generate_preflights_valid_personalized_envelopes_once_each(
        tmp_path, monkeypatch):
    import email_service
    from database import Database
    from digest_sender import DigestSender

    monkeypatch.setenv("DIGEST_SAFETY_GATE_ENABLED", "0")
    monkeypatch.setenv("QUIET_START_EMAIL", "0")
    db = Database(db_path=str(tmp_path / "digest.db"))
    owner_id = db.create_user("owner@example.com", "g-owner", "Owner")
    db.add_recipient(owner_id, "second@example.com", name="Nanny",
                     relationship="caregiver")
    sender = DigestSender(None, BASE, db, user_id=owner_id)
    sender._maybe_send_quiet_start = lambda _recipients: False
    renders = []

    def render_for_recipient(_parsed, _count):
        name = (getattr(sender, "_recipient_first_name_override", None)
                or "Owner")
        renders.append(name)
        return f"<html><body>{name}</body></html>"

    monkeypatch.setattr(sender, "_generate_html", render_for_recipient)
    sent = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: sent.append(kwargs) or {
                            "id": f"sent-{len(sent)}"})
    parsed = {
        "summary": "Tomorrow", "events": [], "action_items": [],
        "schedule_changes": [], "items_to_bring": [], "coming_up": [],
    }

    assert sender.generate_and_send(
        ["owner@example.com", "second@example.com"], parsed, 1) is True
    assert renders == ["Owner", "Nanny"]
    assert [item["to"] for item in sent] == [
        "owner@example.com", "second@example.com"
    ]
    assert [item["html_body"] for item in sent] == [
        "<html><body>Owner</body></html>",
        "<html><body>Nanny</body></html>",
    ]
    assert len(db.get_user_digest_history(owner_id, 10)) == 1


def test_generate_personalized_render_failure_keeps_base_envelope(
        tmp_path, monkeypatch):
    import email_service
    from database import Database
    from digest_sender import DigestSender

    monkeypatch.setenv("DIGEST_SAFETY_GATE_ENABLED", "0")
    monkeypatch.setenv("QUIET_START_EMAIL", "0")
    db = Database(db_path=str(tmp_path / "digest.db"))
    owner_id = db.create_user("owner@example.com", "g-owner", "Owner")
    db.add_recipient(owner_id, "second@example.com", name="Nanny",
                     relationship="caregiver")
    sender = DigestSender(None, BASE, db, user_id=owner_id)
    sender._maybe_send_quiet_start = lambda _recipients: False
    base = "<html><body>base envelope</body></html>"
    renders = []

    def render_for_recipient(_parsed, _count):
        name = (getattr(sender, "_recipient_first_name_override", None)
                or "Owner")
        renders.append(name)
        if name == "Nanny":
            raise RuntimeError("personalization unavailable")
        return base

    monkeypatch.setattr(sender, "_generate_html", render_for_recipient)
    sent = []
    monkeypatch.setattr(email_service, "send_email",
                        lambda **kwargs: sent.append(kwargs) or {
                            "id": f"sent-{len(sent)}"})
    parsed = {
        "summary": "Tomorrow", "events": [], "action_items": [],
        "schedule_changes": [], "items_to_bring": [], "coming_up": [],
    }

    assert sender.generate_and_send(
        ["owner@example.com", "second@example.com"], parsed, 1) is True
    assert renders == ["Owner", "Nanny"]
    assert [item["html_body"] for item in sent] == [base, base]
    assert len(db.get_user_digest_history(owner_id, 10)) == 1


class _ReleaseDB:
    def __init__(self, html):
        self.status = "held"
        self.transitions = []
        self.html = html

    def transition_held_digest_status(self, hold_id, old, new):
        self.transitions.append((old, new))
        if self.status != old:
            return False
        self.status = new
        return True

    def get_held_digest(self, hold_id):
        return {"id": hold_id, "status": self.status,
                "user_id": OWNER, "user_email": "owner@example.com",
                "html": self.html}

    def update_held_digest_delivery_state(self, *args, **kwargs):
        return True


def test_release_returns_uncheckable_hold_to_held_before_provider(monkeypatch):
    # This DB cannot answer who owns the mailbox, so the control is
    # UNDETERMINED, not proven bad. A blip must never strip a working button
    # off a letter and send it that way, so the hold waits and retries.
    import web_server

    db = _ReleaseDB(f'<a href="{signed_email_url(BASE, OWNER, MESSAGE)}">'
                    'See email</a>')
    result = web_server._claim_and_release_held_digest(
        db, db.get_held_digest("hold-release-1"), ["owner@example.com"])
    assert result["claimed"] is True
    assert result["sent"] == []
    assert "owner_mailbox_lookup_failed" in result["errors"][0]["error"]
    assert db.status == "held"
    assert db.transitions == [("held", "releasing"), ("releasing", "held")]


def test_release_disables_a_proven_bad_control_instead_of_holding_the_letter(
        monkeypatch):
    # Hold 1429 (2026-09-21): a family lost a whole briefing over one button.
    # A raw Gmail destination is PROVEN bad with no lookup at all, so the
    # button is disabled and the rest of the letter goes out.
    import web_server

    class Sent(list):
        receipts = {}

    seen = {}

    def _capture(hold, recipients, **kwargs):
        seen["html"] = hold.get("html")
        return Sent(recipients), []

    db = _ReleaseDB('<div>Picture day is Friday'
                    '<a href="https://mail.google.com/private">See email</a>'
                    "</div>")
    monkeypatch.setattr(web_server, "_send_held_digest_snapshot", _capture)
    monkeypatch.setattr(web_server, "_write_history_for_released_hold",
                        lambda *args, **kwargs: True)
    result = web_server._claim_and_release_held_digest(
        db, db.get_held_digest("hold-release-2"), ["owner@example.com"])
    assert result["primary_delivered"] is True
    assert db.status == "released"
    assert "Picture day is Friday" in seen["html"]
    assert "mail.google.com" not in seen["html"]
    assert 'aria-disabled="true"' in seen["html"]


def test_gray_legacy_hold_releases_with_nonblocking_diagnostic(monkeypatch):
    import web_server

    class Sent(list):
        receipts = {}

    class DB:
        def __init__(self):
            self.status = "held"
            self.transitions = []

        def transition_held_digest_status(self, hold_id, old, new):
            self.transitions.append((old, new))
            if self.status != old:
                return False
            self.status = new
            return True

        def get_held_digest(self, hold_id):
            return {"id": hold_id, "status": self.status,
                    "user_id": OWNER, "user_email": "owner@example.com",
                    "html": '<div><span title="Original email unavailable">'
                            'See email</span></div>'}

        def update_held_digest_delivery_state(self, *args, **kwargs):
            return True

    db = DB()
    monkeypatch.setattr(web_server, "_send_held_digest_snapshot",
                        lambda hold, recipients, **kwargs: (Sent(recipients), []))
    monkeypatch.setattr(web_server, "_write_history_for_released_hold",
                        lambda *args, **kwargs: True)
    result = web_server._claim_and_release_held_digest(
        db, db.get_held_digest("gray-release-1"), ["owner@example.com"])
    assert result["primary_delivered"] is True
    assert result["released"] is True
    assert db.status == "released"


def test_held_edit_rejects_invalid_html_before_update(monkeypatch):
    import web_server

    monkeypatch.setenv("ADMIN_KEY", "admin-test-key")
    calls = []

    class DB:
        def get_held_digest(self, hold_id):
            return {"id": hold_id, "status": "held", "user_id": OWNER,
                    "reasons": "first_letter_freeze|{}"}

        def update_held_digest_content(self, *args, **kwargs):
            calls.append((args, kwargs))
            return True

    monkeypatch.setattr(web_server, "Database", lambda: DB())
    client = web_server.app.test_client()
    response = client.post(
        "/admin/freeze/edit?key=admin-test-key",
        data={"id": "hold-edit-1",
              "html": '<a href="https://mail.google.com/private">See email</a>',
              "subject": "Digest"})
    assert response.status_code == 409
    assert response.get_json()["error"] == "source controls invalid"
    assert calls == []
