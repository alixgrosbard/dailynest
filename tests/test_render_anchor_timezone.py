"""Defect 1 (2026-06-11 10 PM founder test send): the email disagreed with
itself about what day it was.

At 22:04 ET on Thursday June 11 (= 02:04 UTC Friday June 12 on the Render
host) ONE rendered digest carried:
  * a header/date computed from server-UTC "now" -> "Friday, June 12, 2026";
  * a narrative anchored to Thursday ("Big day today ... Benny's party",
    a 10:30 AM party that had ended 11+ hours earlier);
  * a row under the TOMORROW section whose eyebrow said "TODAY"
    (_v2_format_date compared against server-UTC today = Jun 12, so a
    Jun-12 row inside the user-tz Tomorrow section read as "Today").

Contract under test: the v2 render computes ONE user-tz "today" anchor
(_v2_now_local, computed once at render start and cached) and every
date-label / bucketing / narrative surface reads it. No render-path
date label may consult bare datetime.now() (server UTC) mid-render.

Repro time used throughout: 2026-06-11 22:04 America/New_York, with the
process clock simulated at 2026-06-12 02:04 UTC (the Render reality).
"""
import datetime as _real_datetime_mod
from datetime import datetime, timezone

import pytz
import pytest

import digest_sender
from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")
# 22:04 ET Thursday Jun 11 == 02:04 UTC Friday Jun 12.
NOW_ET = NY.localize(datetime(2026, 6, 11, 22, 4))
NOW_UTC_NAIVE = datetime(2026, 6, 12, 2, 4)


class _ServerClock(datetime):
    """Simulates the Render host: naive .now() returns UTC wall time."""

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls(2026, 6, 12, 2, 4)
        base = datetime(2026, 6, 12, 2, 4, tzinfo=timezone.utc)
        out = base.astimezone(tz)
        return cls(out.year, out.month, out.day, out.hour, out.minute,
                   out.second, out.microsecond, out.tzinfo)

    @classmethod
    def utcnow(cls):
        return cls(2026, 6, 12, 2, 4)


@pytest.fixture
def server_clock(monkeypatch):
    """Patch digest_sender's datetime so bare datetime.now() returns the
    server-UTC instant (Jun 12, 02:04) while tz-aware calls still work."""
    monkeypatch.setattr(digest_sender, "datetime", _ServerClock)
    return _ServerClock


class _StubDB:
    def __init__(self, tz="America/New_York"):
        self._tz = tz

    def get_user(self, user_id):
        return {"id": user_id, "email": "alixgrosbard@gmail.com",
                "timezone": self._tz, "display_name": "Alix"}


def _sender(tz="America/New_York", prime_cache=True):
    s = DigestSender(None, "https://dailynest.io", _StubDB(tz), user_id="u1")
    s._cached_user_email = "alixgrosbard@gmail.com"
    if prime_cache:
        s._v2_local_now_cache = NOW_ET
    return s


# ---- the one anchor ----

def test_now_local_is_user_tz_thursday_not_server_friday(server_clock):
    s = _sender(prime_cache=False)
    now = s._v2_now_local()
    assert now.strftime("%Y-%m-%d") == "2026-06-11"
    assert now.strftime("%A") == "Thursday"


def test_now_local_falls_back_to_eastern_never_server_utc(server_clock):
    """The prod failure class: a stored timezone pytz can't parse used to
    drop the anchor all the way to bare datetime.now() (server UTC) — the
    header then disagreed with the narrative. Fallback must be
    America/New_York, never the server clock."""
    s = _sender(tz="Bogus/Not_A_Zone", prime_cache=False)
    now = s._v2_now_local()
    assert now.strftime("%Y-%m-%d") == "2026-06-11", (
        "invalid user tz must fall back to Eastern, not server UTC")


def test_now_local_db_error_falls_back_to_eastern(server_clock):
    class _BoomDB:
        def get_user(self, user_id):
            raise RuntimeError("db down")
    s = DigestSender(None, "https://dailynest.io", _BoomDB(), user_id="u1")
    now = s._v2_now_local()
    assert now.strftime("%Y-%m-%d") == "2026-06-11"


# ---- header date (text part carried 'Friday, June 12, 2026') ----

def test_text_header_anchors_user_day(server_clock):
    s = _sender()
    text = s._generate_text({"summary": "x", "events": [],
                             "action_items": [], "schedule_changes": [],
                             "items_to_bring": []}, 3)
    assert "Thursday, June 11, 2026" in text
    assert "June 12" not in text


def test_v1_subject_date_anchors_user_day(server_clock):
    s = _sender()
    subject = s._generate_subject({"schedule_changes": [], "action_items": [],
                                   "events": []})
    assert "Jun 11" in subject
    assert "Jun 12" not in subject


# ---- row eyebrows (_v2_format_date) ----

def test_format_date_today_is_user_tz_today(server_clock):
    s = _sender()
    assert s._v2_format_date("2026-06-11") == "Today"


def test_format_date_tomorrow_is_user_tz_tomorrow(server_clock):
    s = _sender()
    assert s._v2_format_date("2026-06-12") == "Tomorrow"


def test_no_today_eyebrow_inside_tomorrow_section(server_clock):
    """The founder screenshot: a Jun-12 row under the TOMORROW section
    carried a 'TODAY' eyebrow (server-UTC said Jun 12 was today). With the
    user-tz anchor the row reads 'Tomorrow', which the active-section
    suppression then blanks."""
    s = _sender()
    s._v2_active_section_label = "tomorrow"
    try:
        assert s._v2_format_date("2026-06-12") == ""
        assert s._v2_format_date("2026-06-12 09:00") == "Morning"
    finally:
        s._v2_active_section_label = None


def test_format_date_never_labels_user_today_as_generic_date(server_clock):
    s = _sender()
    s._v2_active_section_label = "today"
    try:
        assert s._v2_format_date("2026-06-11") == ""
    finally:
        s._v2_active_section_label = None


# ---- narrative: elapsed-today veto must use the same anchor ----

_PARTY_EVENT = {"child": "Jack", "title": "Benny's 7th Birthday Party",
                "date": "2026-06-11 10:30"}
_STALE_SUMMARY = ("Big day today, make sure the Knicks gear is ready for "
                  "Benny's party.")


def test_evening_narrative_vetoes_stale_today_summary(server_clock):
    s = _sender()
    html = s._v2_narrative_html({"summary": _STALE_SUMMARY}, [], [],
                                [dict(_PARTY_EVENT)], [])
    assert "Big day today" not in html


def test_evening_narrative_veto_survives_bogus_user_timezone(server_clock):
    """The prod failure: with the anchor fallen to server UTC (Jun 12), the
    Jun-11 party wasn't 'today' any more, the elapsed veto saw zero today
    items, and the stale 'Big day today' summary shipped at 22:04. The
    hardened fallback keeps the anchor on the user's day."""
    s = _sender(tz="Bogus/Not_A_Zone", prime_cache=False)
    html = s._v2_narrative_html({"summary": _STALE_SUMMARY}, [], [],
                                [dict(_PARTY_EVENT)], [])
    assert "Big day today" not in html


def test_morning_narrative_keeps_live_today_summary(server_clock):
    """Counter-case: at 7 AM user-tz the party is ahead — the summary ships."""
    s = _sender()
    s._v2_local_now_cache = NY.localize(datetime(2026, 6, 11, 7, 0))
    html = s._v2_narrative_html({"summary": _STALE_SUMMARY}, [], [],
                                [dict(_PARTY_EVENT)], [])
    assert "Big day today" in html


# ---- bucketing: a Jun-12 event is tomorrow, not today ----

def test_bucket_items_anchor_user_day(server_clock):
    s = _sender()
    parsed = {
        "events": [
            {"child": "Jack", "title": "Field day", "date": "2026-06-12"},
            {"child": "Jack", "title": "Assembly", "date": "2026-06-11"},
        ],
        "action_items": [], "schedule_changes": [], "items_to_bring": [],
    }
    _sc, _actions, this_week, _coming = s._v2_bucket_items(parsed)
    dates = {(e.get("date") or "")[:10] for e in this_week}
    assert "2026-06-11" in dates and "2026-06-12" in dates
    # the today-string the bucketer derived must be the user's day
    assert s._v2_now_local().strftime("%Y-%m-%d") == "2026-06-11"


# ---- header eyebrow derivation (the v3 header date label) ----

def test_header_date_label_says_thursday_june_11(server_clock):
    s = _sender()
    today = s._v2_now_local()
    label = today.strftime("%A %B %-d").upper().replace(" ", " &middot; ", 1)
    assert label == "THURSDAY &middot; JUNE 11"
