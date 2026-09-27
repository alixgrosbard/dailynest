"""A parked letter that will not send must wake somebody, not just a log.

Hold 1429 (ypearse, 2026-09-21) retried once a minute for over three hours
and nobody was told: the watchdog reads digest jobs, the STILL HELD alarm
skips a snapshot parked for a future slot, and the agent pager only ever
watched letters that failed to be WRITTEN, never one that failed to go out.
"""

from datetime import datetime, timedelta, timezone

import pytest

import web_server
from letter_outage_pager import error_category


NOW = datetime(2026, 9, 22, 3, 30, tzinfo=timezone.utc)
STUCK_ERROR = [{"to": "", "error":
                "source controls invalid: item_row_not_owned(1)"}]


def _hold(minutes_late=200):
    due = NOW - timedelta(minutes=minutes_late)
    return {"id": 1429, "user_email": "parent@example.com",
            "household_id": "hh-1", "release_at": due.isoformat()}


@pytest.fixture
def paged(monkeypatch):
    seen = {"pages": [], "emails": []}
    monkeypatch.setattr(
        web_server, "_alert_held_delivery_failure",
        lambda hold, detail, **kwargs: seen["emails"].append(detail) or True)

    def _note(subject, body, now=None, household_id=None):
        seen["pages"].append({"subject": subject, "body": body,
                              "household_id": household_id})
        return {"email": True, "families": 1, "paged": False,
                "status": "claimed"}

    monkeypatch.setattr("letter_outage_pager.note_failclosed", _note)
    return seen


def test_a_letter_stuck_for_hours_pages_and_emails(paged):
    assert web_server._note_stuck_hold(_hold(), STUCK_ERROR, now=NOW) is True
    assert len(paged["pages"]) == 1
    assert paged["pages"][0]["household_id"] == "hh-1"
    assert "item_row_not_owned" in paged["pages"][0]["body"]
    assert paged["emails"] == [
        "source controls invalid: item_row_not_owned(1)"]


def test_a_failure_that_may_still_clear_itself_wakes_nobody(paged):
    # One bad minute is not an incident. Only a genuinely late letter is.
    assert web_server._note_stuck_hold(
        _hold(minutes_late=2), STUCK_ERROR, now=NOW) is False
    assert paged["pages"] == []
    assert paged["emails"] == []


def test_the_stuck_letter_is_classified_as_a_source_control_incident():
    # Not the anonymous overnight bucket: this class has a name, so a second
    # household hitting it the same day clusters and starts an agent.
    assert error_category(
        "Hold 1429 still will not release: source controls invalid: "
        "item_row_not_owned(1)") == "source_bind"


def test_the_pager_decides_whether_the_founder_is_emailed(monkeypatch):
    emails = []
    monkeypatch.setattr(
        web_server, "_alert_held_delivery_failure",
        lambda hold, detail, **kwargs: emails.append(detail) or True)
    monkeypatch.setattr(
        "letter_outage_pager.note_failclosed",
        lambda *a, **k: {"email": False, "families": 1, "paged": True,
                         "status": "running"})
    assert web_server._note_stuck_hold(_hold(), STUCK_ERROR, now=NOW) is True
    # An agent is already on it, so she is not woken a second time.
    assert emails == []


def test_a_hold_with_no_usable_time_is_left_alone(paged):
    assert web_server._note_stuck_hold(
        {"id": 1, "user_email": "p@example.com"}, STUCK_ERROR, now=NOW) is False
    assert paged["pages"] == []


def test_the_releaser_never_crashes_on_a_paging_failure(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("pager down")

    monkeypatch.setattr("letter_outage_pager.note_failclosed", _boom)
    assert web_server._note_stuck_hold(_hold(), STUCK_ERROR, now=NOW) is False
