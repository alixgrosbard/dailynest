from datetime import datetime

from bs4 import BeautifulSoup

from digest_sender import DigestSender


def _sender():
    sender = DigestSender(gmail_client=None, base_url="https://dailynest.test",
                          database=None, user_id=None)
    sender._use_v2_layout = True
    sender._oneshot_read_only = True
    sender._render_variant = "new"
    sender._cached_user_email = "synthetic@example.com"
    sender._v2_local_now_cache = datetime(2026, 9, 23, 7, 0)
    sender._briefing_schedule_changes_enabled = lambda: True
    return sender


def _event(**overrides):
    row = {
        "title": "Family dinner",
        "date": "2026-10-04",
        "time": "6:00 PM",
        "child": "Family",
        "description": "Our whole family is invited.",
        "source_email_id": "synthetic-family-mail",
        "source_subject": "Synthetic family schedule",
    }
    row.update(overrides)
    return row


def test_full_family_event_route_renders_provided_same_day_end_time():
    html = _sender()._v2_one_brain_row(
        _event(end_time="2026-10-04T20:00:00"), "event")
    assert "6:00 PM to 8:00 PM" in BeautifulSoup(
        html, "html.parser").get_text(" ", strip=True)


def test_full_family_event_route_does_not_duplicate_existing_start_range():
    html = _sender()._v2_one_brain_row(
        _event(time="6:00 PM to 8:00 PM", end_time="2026-10-04T20:00:00"),
        "event")
    visible = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    assert "6:00 PM to 8:00 PM" in visible
    assert "6:00 PM to 8:00 PM to 8:00 PM" not in visible


def test_full_family_event_route_prefers_explicit_end_over_stale_range_suffix():
    html = _sender()._v2_one_brain_row(
        _event(time="6:00 PM to 7:00 PM", end_time="2026-10-04T20:00:00"),
        "event")
    visible = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    assert "6:00 PM to 8:00 PM" in visible
    assert "6:00 PM to 7:00 PM" not in visible


def test_full_family_event_route_replaces_en_dash_range_with_explicit_end():
    html = _sender()._v2_one_brain_row(
        _event(time="6:00 PM–8:00 PM", end_time="2026-10-04T20:00:00"),
        "event")
    visible = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    assert "6:00 PM to 8:00 PM" in visible
    assert "6:00 PM–8:00 PM to" not in visible


def test_full_family_event_route_replaces_hyphen_range_with_explicit_end():
    html = _sender()._v2_one_brain_row(
        _event(time="6:00 PM - 8:00 PM", end_time="2026-10-04T20:00:00"),
        "event")
    visible = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    assert "6:00 PM to 8:00 PM" in visible
    assert "6:00 PM - 8:00 PM to" not in visible


def test_full_family_event_route_renders_provided_cross_day_end_time():
    html = _sender()._v2_one_brain_row(
        _event(end_time="2026-10-05T20:00:00"), "event")
    assert "6:00 PM to 2026-10-05 8:00 PM" in BeautifulSoup(
        html, "html.parser").get_text(" ", strip=True)


def test_full_family_event_route_does_not_invent_missing_end_time():
    html = _sender()._v2_one_brain_row(_event(), "event")
    visible = BeautifulSoup(html, "html.parser").get_text(" ", strip=True)
    assert "6:00 PM" in visible
    assert " to " not in visible


def test_full_family_event_route_ignores_date_only_end_date():
    html = _sender()._v2_one_brain_row(
        _event(end_date="2026-10-05"), "event")
    assert " to " not in BeautifulSoup(
        html, "html.parser").get_text(" ", strip=True)


def test_full_family_event_route_does_not_show_range_when_flag_is_off():
    sender = _sender()
    sender._briefing_schedule_changes_enabled = lambda: False
    html = sender._v2_one_brain_row(
        _event(end_time="2026-10-04T20:00:00"), "event")
    assert " to " not in BeautifulSoup(
        html, "html.parser").get_text(" ", strip=True)


def test_full_family_event_route_does_not_show_clock_range_for_all_day():
    html = _sender()._v2_one_brain_row(
        _event(all_day=True, end_time="2026-10-04T20:00:00"), "event")
    assert " to " not in BeautifulSoup(
        html, "html.parser").get_text(" ", strip=True)
