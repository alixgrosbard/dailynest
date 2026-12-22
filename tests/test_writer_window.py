from copy import deepcopy

import pytest

from writer_window import unique_mail


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.delenv("WRITER_EXACT_REUSE", raising=False)
    return dict(source_mailbox_user_id=7, gmail_id="abcdef1234567890", body="Trip at ten", files=["letter"])


def test_same_build_only(mail, capsys):
    correction = dict(mail, gmail_id="b", body="Now at eleven")
    source = [mail, correction, deepcopy(mail)]
    assert unique_mail(source) == [mail, correction]
    assert len(source) == 3
    assert capsys.readouterr().out == "[writer-window] exact_repeats=1\n"
    assert unique_mail([mail]) == [mail]


@pytest.mark.parametrize("change", [
    dict(source_mailbox_user_id=8), dict(source_mailbox_user_id=None),
    dict(mailbox_user_id=9), dict(source_user_id=8), dict(gmail_id=""),
    dict(id="b"), dict(gmail_id="c"), dict(files=["revised"]),
    dict(body="Cancelled"), dict(date="6:50"), dict(subject="Reminder"),
])
def test_keep_uncertain_or_changed(mail, change):
    messages = [mail, dict(mail, **change)]
    assert unique_mail(messages) is messages


def test_conflicting_version_abandons_reduction(mail):
    messages = [mail, mail, dict(mail, body="Late correction")]
    assert unique_mail(messages) is messages


def test_override(mail, monkeypatch):
    monkeypatch.setenv("WRITER_EXACT_REUSE", "0")
    messages = [mail, mail]
    assert unique_mail(messages) is messages


@pytest.mark.parametrize("mid", ["1", "EMAIL 1", "sms-123", "fwd-123", "1234567890123456"])
def test_synthetic_ids_never_reused(mail, mid):
    mail["gmail_id"] = mid
    messages = [mail, mail]
    assert unique_mail(messages) is messages
