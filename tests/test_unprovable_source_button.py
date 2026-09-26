"""One unprovable See email button must not withhold the whole briefing.

Hold 1429 (ypearse, 2026-09-21): the 8pm letter was built, parked, and then
refused to release every minute for hours because ONE row's See email link
could no longer be proven to point at that family's own mail. The letter was
fine. The button was not. The family got nothing.

Every case here is that shape: the offending control is disabled, the rest of
the letter is byte-identical, and the letter sends.
"""

import pytest

from digest_sender import signed_email_url
from source_email_links import signed_item_email_url
from source_delivery_contract import (
    SourceControlViolation,
    assert_source_controls,
    neutralize_source_controls,
    validate_source_controls,
)


OWNER = "owner-1"
MESSAGE = "1a0b0f4f0ebcdc2e"
BASE = "https://dailynest.io"


@pytest.fixture(autouse=True)
def _source_secret(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "contract-test-secret")


class _DB:
    """The row for `broken_id` no longer names a native Gmail source."""

    def __init__(self, broken_id="event-broken"):
        self.broken_id = broken_id

    def get_user(self, user_id):
        return {"id": user_id, "is_active": 1, "household_id": "h"}

    def fetch_household(self, household_id):
        return {"primary_user_id": OWNER}

    def get_pending_event(self, item_id):
        if item_id == self.broken_id:
            return {"id": item_id, "user_id": OWNER,
                    "source_email_id": "", "source_mailbox_user_id": OWNER}
        return {"id": item_id, "user_id": OWNER,
                "source_email_id": MESSAGE, "source_mailbox_user_id": OWNER}


def _letter(*, broken=True):
    good_item = signed_item_email_url(BASE, OWNER, "event", "event-good",
                                      MESSAGE)
    bad_item = signed_item_email_url(BASE, OWNER, "event", "event-broken",
                                     MESSAGE)
    plain = signed_email_url(BASE, OWNER, MESSAGE)
    rows = [
        '<table class="dn-row"><tr><td>Newman Elementary: CogAT Assessment'
        f'<a href="{good_item}" class="dn-quiet-link">See email</a>'
        '</td></tr></table>',
        '<table class="dn-row"><tr><td>Thunder United: game vs Sting'
        f'<a href="{bad_item if broken else good_item}" '
        'class="dn-quiet-link">See email</a></td></tr></table>',
        '<table class="dn-row"><tr><td>Picture day forms'
        f'<a href="{plain}" class="dn-quiet-link">See email</a>'
        '</td></tr></table>',
        '<table class="dn-row"><tr><td>Book fair'
        '<a href="https://dailynest.io/dashboard">Open dashboard</a>'
        '</td></tr></table>',
    ]
    return "<html><body>" + "".join(rows) + "</body></html>"


def test_the_letter_that_would_not_send_now_sends():
    db, letter = _DB(), _letter()
    with pytest.raises(SourceControlViolation) as caught:
        assert_source_controls(letter, owner_id=OWNER, db=db, base_url=BASE)
    assert "item_row_not_owned" in caught.value.reason

    fixed, codes = neutralize_source_controls(
        letter, owner_id=OWNER, db=db, base_url=BASE)
    assert codes == ["item_row_not_owned"]
    assert assert_source_controls(fixed, owner_id=OWNER, db=db,
                                  base_url=BASE) is True


def test_only_the_broken_button_changes_and_every_other_byte_is_kept():
    db = _DB()
    fixed, _ = neutralize_source_controls(
        _letter(), owner_id=OWNER, db=db, base_url=BASE)
    for row in ("Newman Elementary: CogAT Assessment", "Picture day forms",
                "Book fair", "Thunder United: game vs Sting"):
        assert row in fixed
    # The three controls that were provable keep working links; only the
    # fourth row's button is gone.
    assert fixed.count('class="dn-quiet-link">See email</a>') == 2
    assert fixed.count("See email") == 3
    assert '<a href="https://dailynest.io/dashboard">Open dashboard</a>' in fixed


def test_a_clean_letter_is_returned_untouched():
    db = _DB()
    clean = _letter(broken=False)
    fixed, codes = neutralize_source_controls(
        clean, owner_id=OWNER, db=db, base_url=BASE)
    assert codes == []
    assert fixed == clean


def test_the_disabled_button_is_the_one_the_repair_path_can_upgrade():
    """Neutralizing is the exact inverse of `held_source_refresh.patch`.

    It writes back the same inert span the renderer emits for a row with no
    reachable source, so once the row is provable again the existing repair
    turns it back into a working link instead of leaving it dead forever.
    """
    from held_source_refresh import _INERT

    fixed, _ = neutralize_source_controls(
        _letter(), owner_id=OWNER, db=_DB(), base_url=BASE)
    assert len(_INERT.findall(fixed)) == 1


def test_a_raw_gmail_link_is_disabled_rather_than_shipped():
    letter = ('<div>Field trip'
              '<a href="https://mail.google.com/mail/u/0/#all/x">See email</a>'
              "</div>")
    fixed, codes = neutralize_source_controls(
        letter, owner_id=OWNER, db=_DB(), base_url=BASE)
    assert codes == ["raw_gmail_destination"]
    assert "mail.google.com" not in fixed
    assert "Field trip" in fixed
    # A disabled control reports as a non-blocking diagnostic, never as a
    # reason to withhold the letter.
    diagnostics = []
    assert assert_source_controls(fixed, owner_id=OWNER, db=_DB(),
                                  base_url=BASE,
                                  diagnostics=diagnostics) is True
    assert [d["code"] for d in diagnostics] == ["inert_email_control"]
    assert [v["code"] for v in validate_source_controls(
        fixed, owner_id=OWNER, db=_DB(), base_url=BASE)] == [
        "inert_email_control"]


def test_html_we_cannot_rewrite_safely_is_left_exactly_alone():
    db = _DB()
    # An unterminated anchor has no provable end byte, and a nested one has
    # no separable span. Refuse the rewrite; the caller still fails closed.
    for letter in (
        '<div>Field trip<a href="https://mail.google.com/mail/u/0/#all/x">'
        "See email</div>",
        '<a href="https://dailynest.io/x"><a '
        'href="https://mail.google.com/mail/u/0/#all/x">See email</a></a>',
    ):
        fixed, codes = neutralize_source_controls(
            letter, owner_id=OWNER, db=db, base_url=BASE)
        assert fixed == letter
        assert codes == []


def test_a_row_whose_source_is_a_text_message_loses_only_its_button():
    class TextOrigin(_DB):
        def get_pending_event(self, item_id):
            return {"id": item_id, "user_id": OWNER,
                    "source_email_id": "sms-123",
                    "source_mailbox_user_id": OWNER}

    url = signed_item_email_url(BASE, OWNER, "event", "event-1", MESSAGE)
    letter = f'<div>Swim practice moved<a href="{url}">See email</a></div>'
    fixed, codes = neutralize_source_controls(
        letter, owner_id=OWNER, db=TextOrigin(), base_url=BASE)
    assert codes == ["item_row_not_owned"]
    assert "Swim practice moved" in fixed
    assert assert_source_controls(fixed, owner_id=OWNER, db=TextOrigin(),
                                  base_url=BASE) is True


def test_the_send_path_also_disables_rather_than_refusing(monkeypatch):
    """The defense-in-depth gate follows the same rule as the releaser."""
    import email_service
    import web_server

    calls = []
    monkeypatch.setattr(
        email_service, "send_email",
        lambda **kwargs: calls.append(kwargs) or {"id": "sent-1"})

    class DB(_DB):
        def get_user_recipients(self, user_id):
            return []

    monkeypatch.setattr(web_server, "Database", lambda: DB())
    sent, errors = web_server._send_held_digest_snapshot({
        "id": "hold-1429", "user_id": OWNER,
        "user_email": "owner@example.com",
        "html": _letter(), "subject": "Digest",
    }, ["owner@example.com"], db=DB())
    assert sent == ["owner@example.com"]
    assert errors == []
    assert len(calls) == 1
    body = calls[0]["html_body"]
    assert "Thunder United: game vs Sting" in body
    assert 'aria-disabled="true"' in body


def test_the_send_path_still_refuses_when_it_cannot_check(monkeypatch):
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
    sent, errors = web_server._send_held_digest_snapshot({
        "id": "hold-blip", "user_id": OWNER,
        "user_email": "owner@example.com",
        "html": f'<a href="{signed_email_url(BASE, OWNER, MESSAGE)}">'
                "See email</a>",
        "subject": "Digest",
    }, ["owner@example.com"], db=BrokenDB())
    assert sent == []
    assert "owner_mailbox_lookup_failed" in errors[0]["error"]
    assert calls == []
