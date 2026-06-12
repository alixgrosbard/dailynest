"""Defect (founder digest, twice — 2026-06-12): a "Wed, Jun 10" row rendered
under TODAY on Jun 12.

The in-progress-range change (2843030) correctly buckets a multi-day range
(start < today <= end_date) into Today — "NYC Elite June Awards Week"
(Jun 10-14) IS happening on Jun 12. But the OLD engine's row renderer kept
showing the eyebrow for the START date ("WED, JUN 10") and the start-day
clock time, which reads as a stale past row sitting in Today.

CONTRACT (matches the NEW engine's radar_brief THROUGH treatment):
  * an in-progress multi-day event row renders a "Through {Mon D}" eyebrow
    (the row div uppercases it), never the past start date;
  * the stale start-day clock time is suppressed (the time belongs to a day
    that already passed);
  * rows that are NOT in-progress ranges are untouched (future multi-day
    ranges keep their start-date eyebrow; today rows keep Today behavior).

Also pinned here: the preheader leads with the SAME rsvp-promoted party
phrase the row renders ("Daniel's 4th Birthday Party"), not the raw
imperative nag ("RSVP for Daniel's 4th Birthday Party if you haven't done
so yet").
"""
import datetime
import re
import uuid

import pytz
import pytest

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")
ANCHOR = NY.localize(datetime.datetime(2026, 6, 12, 8, 0))   # Friday Jun 12


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = ANCHOR
    return s


def _awards_week(date="2026-06-10 09:00", end="2026-06-14"):
    return {
        "title": "NYC Elite June Awards Week",
        "date": date,
        "end_date": end,
        "child": "Lucie",
        "gmail_id": "nyce-1",
        "event_id": "aw1", "id": "aw1",
        "description": "June Awards Week for NYC Elite gymnastics.",
        "source_subject_full": "June Awards Week",
        "source_sender": "NYC Elite <info@nycelite.com>",
    }


def _eyebrow_of(row_html):
    m = re.search(r'text-transform:uppercase;margin:0 0 6px 0;">(.*?)</div>',
                  row_html)
    return re.sub(r"<[^>]+>", "", m.group(1)) if m else ""


# ---------------------------------------------------------------------------
# Row-level: the THROUGH eyebrow.
# ---------------------------------------------------------------------------

def test_inprogress_range_renders_through_eyebrow():
    s = _sender()
    html = s._v2_render_event_row(_awards_week())
    eyebrow = _eyebrow_of(html)
    assert eyebrow == "Through Jun 14", (
        f"in-progress range must show the THROUGH eyebrow, got {eyebrow!r}")
    assert "Jun 10" not in html, "stale past start date must not render"


def test_inprogress_range_suppresses_stale_start_time():
    s = _sender()
    html = s._v2_render_event_row(_awards_week(date="2026-06-10 09:00"))
    assert "9 am" not in html and "9:00" not in html, (
        "the start-day clock time belongs to a day that already passed")


def test_inprogress_range_last_day_today():
    s = _sender()
    html = s._v2_render_event_row(_awards_week(end="2026-06-12"))
    assert _eyebrow_of(html) == "Through Jun 12"


def test_future_multiday_range_keeps_start_eyebrow():
    s = _sender()
    html = s._v2_render_event_row(
        _awards_week(date="2026-06-15", end="2026-06-19"))
    assert _eyebrow_of(html) == "Mon, Jun 15"


def test_today_single_day_row_unaffected():
    s = _sender()
    ev = _awards_week(date="2026-06-12 14:00")
    ev.pop("end_date")
    html = s._v2_render_event_row(ev)
    assert _eyebrow_of(html) == "Today"


def test_fully_past_range_not_promoted_to_through():
    """A range that already ENDED keeps the plain (past) date label — the
    upstream past-row filters own dropping it; the renderer must not dress
    it up as current."""
    s = _sender()
    html = s._v2_render_event_row(
        _awards_week(date="2026-06-08", end="2026-06-10"))
    assert "Through" not in html


# ---------------------------------------------------------------------------
# Full pipeline: the founder's exact shape lands in Today with THROUGH.
# ---------------------------------------------------------------------------

@pytest.fixture
def founder_db(temp_db):
    uid = temp_db.create_user(f"alix-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Alix")
    temp_db.update_user(uid, timezone="America/New_York")
    return temp_db, uid


def test_full_render_inprogress_range_in_today_with_through(founder_db):
    db, uid = founder_db
    s = _sender(db, uid)
    parsed = {"summary": "", "events": [_awards_week()], "action_items": [],
              "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    html = s._generate_html_v2(parsed, email_count=2)
    assert "NYC Elite June Awards Week" in html
    assert "Through Jun 14" in html
    assert "Jun 10" not in html, (
        "the stale start date must not appear anywhere in the digest")


# ---------------------------------------------------------------------------
# Preheader rsvp-promotion parity.
# ---------------------------------------------------------------------------

def _preheader_of(html):
    m = re.search(
        r'<div style="display:none;[^"]*">(.*?)</div>', html)
    return re.sub(r"&nbsp;|<[^>]+>", "", m.group(1)).strip() if m else ""


def test_preheader_leads_with_promoted_party_phrase(founder_db):
    db, uid = founder_db
    s = _sender(db, uid)
    nag = "RSVP for Daniel's 4th Birthday Party if you haven't done so yet"
    parsed = {"summary": "", "events": [], "schedule_changes": [],
              "items_to_bring": [], "coming_up": [],
              "action_items": [{
                  "task": nag, "deadline": "2026-06-12", "child": "Lucie",
                  "urgency": "high", "gmail_id": "rsvp-1",
                  "_action_id": "ra1",
                  "source_subject_full": "Daniel's 4th Birthday Party",
                  "source_sender": "Paperless Post <invite@paperlesspost.com>",
              }]}
    html = s._generate_html_v2(parsed, email_count=1)
    ph = _preheader_of(html)
    assert "Daniel" in ph and "Birthday Party" in ph
    assert "RSVP for Daniel" not in ph, (
        f"preheader must lead with the promoted party phrase, got {ph!r}")


def test_preheader_non_rsvp_task_unchanged(founder_db):
    db, uid = founder_db
    s = _sender(db, uid)
    parsed = {"summary": "", "events": [], "schedule_changes": [],
              "items_to_bring": [], "coming_up": [],
              "action_items": [{
                  "task": "Return the signed permission slip",
                  "deadline": "2026-06-12", "child": "Lucie",
                  "urgency": "high", "gmail_id": "ps-1",
                  "_action_id": "ps1"}]}
    html = s._generate_html_v2(parsed, email_count=1)
    assert "Return the signed permission slip" in _preheader_of(html)
