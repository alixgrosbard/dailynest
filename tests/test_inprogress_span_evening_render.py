"""PROD-VERIFIED BUG (heather.n.soffer, 2026-07-08 ~21:40 ET evening send):
an unhidden in-progress multi-day camp span (start 2026-07-06, end 2026-07-10)
showed correctly in her MORNING digests as a 'Through Jul 10' row, but VANISHED
entirely from an EVENING render — no camp content at all.

Root cause: an in-progress span (start < today <= end_date) has its `date`
field set to the START date (2026-07-06). The v2 bucketer's in-progress
relocation (digest_sender ~16706) moves it into `today_events` / `v3_today_e`,
which is correct. But in the EVENING (tomorrow_focused state) that today
bucket routes through 'Later tonight', which filters every row through
`_v2_marquee_still_live`. That predicate reads the row's `date` (the PAST start
date, all-day, no time) and, past the 17:00 stale-hour cutoff, returns False —
so the span is judged 'not still live tonight' and dropped into `_lt_earlier`,
which the digest discards. The morning path never runs that filter, so the same
row rendered fine in the AM.

CONTRACT: an unhidden event whose end_date >= today is IN SESSION and must
render in EVERY digest until its end passes — morning AND evening.
"""
import datetime
import uuid

import pytz
import pytest

from digest_sender import DigestSender

NY = pytz.timezone("America/New_York")
# Wednesday Jul 8, 21:40 ET — the exact evening window heather's send hit.
EVENING = NY.localize(datetime.datetime(2026, 7, 8, 21, 40))
MORNING = NY.localize(datetime.datetime(2026, 7, 8, 8, 0))


def _sender(now, db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = now
    return s


def _sldc_week3():
    """heather's exact stored shape: an in-progress camp span, unhidden."""
    return {
        "title": "Spring Lake Day Camp — Week 3 Special Events",
        "date": "2026-07-06",
        "end_date": "2026-07-10",
        "child": "Charles,Luca",
        "gmail_id": "sldc-w3",
        "event_id": "sldc-w3", "id": "sldc-w3",
        "description": "Week 3 special events at Spring Lake Day Camp.",
        "source_subject_full": "Week 3 Special Events",
        "source_sender": "Spring Lake Day Camp <info@springlakedaycamp.com>",
    }


@pytest.fixture
def heather_evening_db(temp_db):
    uid = temp_db.create_user(f"heather-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Heather")
    # 19:00 digest_time puts the state machine in tomorrow_focused, the same
    # band an evening/admin send lands in.
    temp_db.update_user(uid, timezone="America/New_York", digest_time="19:00")
    return temp_db, uid


@pytest.fixture
def heather_morning_db(temp_db):
    uid = temp_db.create_user(f"heather-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Heather")
    temp_db.update_user(uid, timezone="America/New_York", digest_time="07:00")
    return temp_db, uid


def _parsed(events):
    return {"summary": "", "events": events, "action_items": [],
            "schedule_changes": [], "items_to_bring": [], "coming_up": []}


def test_inprogress_span_visible_in_evening_render(heather_evening_db):
    """The regression: an in-progress span must survive an evening send."""
    db, uid = heather_evening_db
    s = _sender(EVENING, db, uid)
    html = s._generate_html_v2(_parsed([_sldc_week3()]), email_count=1)
    assert "Spring Lake Day Camp" in html, (
        "an in-progress camp span (end >= today) vanished from the EVENING "
        "digest — it is in session and must render")
    assert "Through Jul 10" in html, (
        "the in-progress span must render with its THROUGH eyebrow")


def test_inprogress_span_visible_in_morning_render(heather_morning_db):
    """Control: the morning path already worked — keep it working."""
    db, uid = heather_morning_db
    s = _sender(MORNING, db, uid)
    html = s._generate_html_v2(_parsed([_sldc_week3()]), email_count=1)
    assert "Spring Lake Day Camp" in html
    assert "Through Jul 10" in html


def test_inprogress_span_survives_marquee_predicate_evening():
    """Unit-level: the still-live predicate must not evict an in-progress span
    in the evening. A span carries end_date >= today; the predicate keys only
    on the past start date today, which is the whole bug."""
    s = _sender(EVENING)
    s._cached_user_email = "heather@example.com"
    span = _sldc_week3()
    assert s._v2_marquee_still_live(span, True, EVENING) is True, (
        "an in-progress span (end_date >= today) is live tonight regardless "
        "of its past start date")
