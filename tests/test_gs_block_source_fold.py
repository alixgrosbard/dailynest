"""Defect (jpkafenbaum 8 AM, 2026-06-12): 17 same-day rows from one source
email did not fold — gate unfolded_source MAJOR on a SENT digest.

ROOT CAUSE: the General School partition (`_v2_partition_general_school`,
call site in `_generate_html_v2`) runs AFTER the same-source fold (which
lives inside `_v2_render_sorted_rows`) and pulls school-wide Family-
attributed rows OUT of the regular section lists. The pile then renders as
N compact one-liner lines in the General School block, which never stamped
the `data-dn-fold` marker — so the gate (which keys the pile off
parsed_data) flags a pile the render had actually compacted, and the GS
block itself showed 17 unattributed lines from one email.

CONTRACT under test:
  * a same-day pile from ONE source email that lands in the General School
    block renders GROUPED — one muted "From {Org}: {subject}" line carrying
    the data-dn-fold marker, with every member line beneath it (nothing
    dropped);
  * the safety gate's unfolded_source check passes on that same render;
  * the gate and the fold share ONE source-identity keyer
    (digest_safety_gate.source_identity / source_day) so they can never
    disagree about which rows came from one email — including the
    subject+sender fallback when ids are missing.
"""
import datetime
import re
import uuid

import pytz
import pytest

import digest_safety_gate as gate
from digest_safety_gate import source_identity, source_day
from digest_sender import DigestSender, fold_source_marker

NY = pytz.timezone("America/New_York")
ANCHOR = NY.localize(datetime.datetime(2026, 6, 12, 8, 0))   # Friday 8 AM
PILE_DAY = "2026-06-14"                                      # Sunday — this week

SUBJ = "Maple Street Summer Wrap-Up: Schedule & Activities"
SENDER = "Maple Street School <office@maplestreet.org>"

# 17 school-wide titles (no kid named, schoolwide markers) so the GS
# partition claims them — the observed jp shape.
GS_TITLES = [
    "All School Assembly in the auditorium",
    "School-wide Field Day on the lower field",
    "PTA Coffee morning for all families",
    "Town hall with the principal",
    "All School Shabbat celebration",
    "School-wide book fair opens",
    "PTA bake sale for all families",
    "All School closing assembly",
    "School-wide spirit day, wear blue",
    "Town hall on the new schedule",
    "All School picnic on the green",
    "School-wide talent show",
    "PTA used uniform sale",
    "All School sing-along",
    "School-wide art showcase",
    "PTA welcome table for new families",
    "All School yearbook signing",
]


def _sender(db=None, user_id=None):
    s = DigestSender(None, "https://dailynest.io", db, user_id=user_id)
    s._v2_local_now_cache = ANCHOR
    return s


def _pile_events(n=17, gmail_id="jp-src-1"):
    return [
        {"title": GS_TITLES[i % len(GS_TITLES)], "date": PILE_DAY,
         "child": "Family", "gmail_id": gmail_id,
         "event_id": f"gse{i}", "id": f"gse{i}",
         "source_subject_full": SUBJ, "source_subject": SUBJ,
         "source_sender": SENDER}
        for i in range(n)
    ]


def _parsed(events):
    return {"summary": "", "events": events, "action_items": [],
            "schedule_changes": [], "items_to_bring": [], "coming_up": []}


@pytest.fixture
def gs_db(temp_db):
    uid = temp_db.create_user(f"jp-{uuid.uuid4().hex[:8]}@example.com",
                              uuid.uuid4().hex, "Jordan")
    temp_db.update_user(uid, timezone="America/New_York")
    return temp_db, uid


# ---------------------------------------------------------------------------
# THE INTEGRATION REPRO — the exact escape: 17 school-wide same-day rows from
# one email, full _generate_html_v2 render, gate on the same render.
# ---------------------------------------------------------------------------

def test_gs_pile_carries_fold_marker_and_gate_passes(gs_db):
    db, uid = gs_db
    parsed = _parsed(_pile_events(17))
    s = _sender(db, uid)
    html = s._generate_html_v2(parsed, email_count=3)
    assert fold_source_marker("jp-src-1", PILE_DAY) in html, (
        "the General School block must stamp the data-dn-fold marker for a "
        "same-source same-day pile it renders")
    findings = gate.check_unfolded_source(html, parsed)
    assert findings == [], (
        f"gate must pass on the GS-compacted render: "
        f"{[f.message for f in findings]}")


def test_gs_pile_groups_under_one_source_line(gs_db):
    db, uid = gs_db
    parsed = _parsed(_pile_events(17))
    s = _sender(db, uid)
    html = s._generate_html_v2(parsed, email_count=3)
    # One source line above the pile, org + cleaned subject. (The upstream
    # fuzzy dedup may collapse near-twin titles before the GS partition —
    # that pass is out of scope here; the block-level test below pins the
    # nothing-dropped guarantee.)
    assert html.count("From Maple Street School: Maple Street Summer") == 1


def test_gs_block_renders_every_pile_member(gs_db):
    """Block-level: grouping is presentation only — every member the GS
    block receives renders beneath the single source line."""
    db, uid = gs_db
    s = _sender(db, uid)
    html = s._v2_render_general_school_block(_pile_events(17))
    assert html.count("From Maple Street School: Maple Street Summer") == 1
    assert fold_source_marker("jp-src-1", PILE_DAY) in html
    text = re.sub(r"<[^>]+>", "|", html)
    for t in GS_TITLES:
        assert t in text, f"GS pile member dropped by the grouping: {t!r}"


def test_small_gs_groups_stay_unbannered(gs_db):
    """Below the fold threshold the GS block keeps its plain shape —
    no source line, no marker (the gate doesn't flag small groups). Uses 2
    events: the same-source floor was lowered 4 -> 3 on 2026-06-14, so a
    2-pile is the new 'small group'."""
    db, uid = gs_db
    parsed = _parsed(_pile_events(2))
    s = _sender(db, uid)
    html = s._generate_html_v2(parsed, email_count=3)
    assert "From Maple Street School:" not in html
    assert gate.check_unfolded_source(html, parsed) == []


def test_three_gs_rows_now_banner_at_lowered_threshold(gs_db):
    """At the lowered floor (3), a 3-row same-source GS pile banners under one
    source line and carries the fold marker — the eyesore the 4->3 drop
    targets."""
    db, uid = gs_db
    parsed = _parsed(_pile_events(3))
    s = _sender(db, uid)
    html = s._generate_html_v2(parsed, email_count=3)
    assert "From Maple Street School:" in html
    assert fold_source_marker("jp-src-1", PILE_DAY) in html
    assert gate.check_unfolded_source(html, parsed) == []


def test_gs_pile_never_folds_across_sources(gs_db):
    db, uid = gs_db
    # 2 + 2 from two different emails: each below the floor of 3, so neither
    # bucket banners and no cross-source banner appears. (2-per-source keeps
    # this a pure cross-source-isolation test after the 4 -> 3 floor drop.)
    events = _pile_events(2, gmail_id="src-a")
    other = _pile_events(2, gmail_id="src-b")
    for i, e in enumerate(other):
        e["event_id"] = e["id"] = f"gsb{i}"
    parsed = _parsed(events + other)
    s = _sender(db, uid)
    html = s._generate_html_v2(parsed, email_count=3)
    assert "From Maple Street School:" not in html


# ---------------------------------------------------------------------------
# THE SHARED KEYER — one function, two callers (gate + fold). The gate's
# unfolded_source check and the fold derive identity through the SAME code.
# ---------------------------------------------------------------------------

def test_source_identity_prefers_ids():
    assert source_identity({"gmail_id": "g1"}) == "g1"
    assert source_identity({"source_email_id": "s1"}) == "s1"
    assert source_identity({"gmail_id": "g1", "source_email_id": "s1"}) == "g1"


def test_source_identity_meta_fallback_matches_fold_bucketing():
    row = {"source_subject_full": SUBJ, "source_sender": SENDER}
    ident = source_identity(row)
    assert ident == SUBJ.lower() + "|" + SENDER.lower()
    assert source_identity({}) == ""
    assert source_identity({"source_subject_full": SUBJ}) == ""


def test_source_day_reads_store_shape():
    assert source_day({"date": "2026-06-14 09:00"}, "event") == "2026-06-14"
    assert source_day({"start_time": "2026-06-14 09:00"}, "event") == "2026-06-14"
    assert source_day({"deadline": "2026-06-14"}, "action") == "2026-06-14"
    assert source_day({}, "event") == ""


def test_gate_counts_meta_keyed_piles_like_the_fold():
    """Rows with NO ids but a shared subject+sender are ONE source to the
    fold — the gate must key them the same way (it used to skip them)."""
    actions = [
        {"task": f"Sign the {i} form before the deadline window closes",
         "deadline": PILE_DAY,
         "source_subject_full": SUBJ, "source_sender": SENDER}
        for i in range(6)
    ]
    parsed = {"events": [], "action_items": actions}
    findings = gate.check_unfolded_source("<html></html>", parsed)
    assert [f.check_id for f in findings] == ["unfolded_source"]
    # And the marker the fold would stamp for that bucket exempts it.
    marker = fold_source_marker(source_identity(actions[0]), PILE_DAY)
    html = f'<div data-dn-fold="{marker}"></div>'
    assert gate.check_unfolded_source(html, parsed) == []


def test_gate_counts_events_by_start_time_like_the_fold():
    """Store-shaped events (start_time, no date) bucket by day in the fold;
    the gate must count them identically."""
    events = [
        {"title": f"Distinct station number {i} entirely",
         "start_time": f"{PILE_DAY} 09:00", "gmail_id": "st-1",
         "event_id": f"st{i}"}
        for i in range(6)
    ]
    parsed = {"events": events, "action_items": []}
    findings = gate.check_unfolded_source("<html></html>", parsed)
    assert [f.check_id for f in findings] == ["unfolded_source"]
    marker = fold_source_marker("st-1", PILE_DAY)
    assert gate.check_unfolded_source(
        f'<i data-dn-fold="{marker}"></i>', parsed) == []
