"""Whole-digest same-source fold (2026-06-16, leak path a).

Root cause the founder diagnosed: the cross-bin folds ran at SECTION render,
but date-banding + the General-School / schoolwide partitions first split ONE
email's same-day rows across sections/blocks, so the per-section fold only ever
saw a slice and a scattered pile never folded. The fix runs the three folds
(honoree -> camp -> same-source) over the WHOLE population in _v2_bucket_items
BEFORE any banding/partition, so one email is one visual unit no matter how its
rows distribute.

Invariants (the founder's priority-5 list):
  * a same-(source,day) pile folds end-to-end -> the safety gate passes and
    nothing is dropped;
  * a coming-up-only pile folds;
  * a school-newsletter pile pulled toward the schoolwide block still folds;
  * genuinely DISTINCT events from one email stay separate (never over-merged);
  * a GENUINE drop (rows in the data that did not render) still fires the gate
    -- the fix must never mask a silent drop.
"""
import copy
import datetime
import uuid

import pytz
import pytest

import digest_sender as ds
import digest_safety_gate as gate
from digest_sender import DigestSender, fold_source_marker

NY = pytz.timezone("America/New_York")
NOW = NY.localize(datetime.datetime(2026, 6, 16, 7, 0))
TODAY = "2026-06-16"
COMING = "2026-07-05"          # >14d, inside the 30-day horizon


@pytest.fixture
def user(temp_db):
    email = f"wd-{uuid.uuid4().hex[:8]}@example.com"
    uid = temp_db.create_user(email, uuid.uuid4().hex, "Pat")
    temp_db.update_user(uid, timezone="America/New_York")
    return temp_db, uid, email


def _sender(db, uid):
    s = DigestSender(None, "https://dailynest.io", db, user_id=uid)
    s._v2_local_now_cache = NOW
    return s


def _gate_view(events, actions):
    return {"events": events, "action_items": actions, "schedule_changes": []}


# distinct titles so the exact-datetime / fuzzy dedup never collapses them
_FAIR = [
    "Bake sale by the gym entrance", "Dunk tank behind the cafeteria",
    "Face painting in the art room", "Silent auction in the library",
    "Raffle on the main stage", "Used book swap in the courtyard",
]


def _pile(day, src="pile-1", sender="Maple PTA <news@maplepta.org>",
          subject="Spring Fair Schedule", n=6):
    # Times 10:00-15:00 — after the 07:00 "now" so today's pile isn't filtered
    # as already-passed.
    return [{"title": _FAIR[i], "child": "Jack", "date": f"{day} {10 + i}:00",
             "gmail_id": src, "event_id": f"e{i}", "id": f"e{i}",
             "source_sender": sender, "source_subject_full": subject}
            for i in range(n)]


def test_today_pile_plus_undated_actions_folds(user):
    """A dated today pile + the same email's UNDATED logistics actions fold
    into one unit. Per-section the undated actions render in a different call
    and scatter; the whole-digest pass absorbs them (one dated bucket)."""
    db, uid, email = user
    events = _pile(TODAY)
    actions = [{"task": f"Return the fair waiver for shift {i}", "child": "Jack",
                "gmail_id": "pile-1", "_action_id": f"a{i}",
                "source_sender": "Maple PTA <news@maplepta.org>",
                "source_subject_full": "Spring Fair Schedule"}
               for i in range(2)]
    parsed = {"summary": "", "events": events, "action_items": actions,
              "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    s = _sender(db, uid)
    html = s._generate_html_v2(copy.deepcopy(parsed), email_count=8)
    assert gate.check_unfolded_source(html, _gate_view(events, actions)) == []
    assert fold_source_marker("pile-1", TODAY) in html
    for t in _FAIR:                       # nothing dropped
        assert t in html, f"dropped: {t}"


def test_coming_up_only_pile_folds(user):
    """A same-(source,day) pile dated in Coming Up folds end-to-end."""
    db, uid, email = user
    events = _pile(COMING, src="cu-1")
    parsed = {"summary": "", "events": [], "action_items": [],
              "schedule_changes": [], "items_to_bring": [], "coming_up": events}
    s = _sender(db, uid)
    html = s._generate_html_v2(copy.deepcopy(parsed), email_count=6)
    assert gate.check_unfolded_source(html, _gate_view(events, [])) == []
    assert fold_source_marker("cu-1", COMING) in html


def test_schoolwide_split_pile_folds(user, monkeypatch):
    """A school-newsletter pile that the compact-schoolwide partition pulls out
    BEFORE the per-section fold still folds, because the whole-digest pass ran
    first. Exercises the cross-partition scatter the per-section fold can't see."""
    db, uid, email = user
    monkeypatch.setattr(ds, "COMPACT_SCHOOLWIDE_ALLOWLIST", frozenset({email}))
    events = _pile(COMING, src="sw-1", sender="School News <news@maple.org>",
                   subject="Weekly Newsletter")
    parsed = {"summary": "", "events": [], "action_items": [],
              "schedule_changes": [], "items_to_bring": [], "coming_up": events}
    s = _sender(db, uid)
    html = s._generate_html_v2(copy.deepcopy(parsed), email_count=6)
    assert gate.check_unfolded_source(html, _gate_view(events, [])) == []
    for t in _FAIR:
        assert t in html, f"newsletter item dropped: {t}"


def test_distinct_events_one_email_stay_separate(user):
    """Two GENUINELY different events from one email on one day must stay two
    separate rows (grouped under a banner, never collapsed to one)."""
    db, uid, email = user
    events = [
        {"title": "Kindergarten graduation ceremony", "child": "Jack",
         "date": f"{TODAY} 09:00", "gmail_id": "two-1", "event_id": "e0", "id": "e0",
         "source_sender": "School <office@maple.org>",
         "source_subject_full": "Two things today"},
        {"title": "Fifth grade moving up dance", "child": "Jack",
         "date": f"{TODAY} 18:00", "gmail_id": "two-1", "event_id": "e1", "id": "e1",
         "source_sender": "School <office@maple.org>",
         "source_subject_full": "Two things today"},
    ]
    parsed = {"summary": "", "events": events, "action_items": [],
              "schedule_changes": [], "items_to_bring": [], "coming_up": []}
    s = _sender(db, uid)
    html = s._generate_html_v2(copy.deepcopy(parsed), email_count=2)
    # both distinct events remain fully present
    assert "graduation ceremony" in html
    assert "moving up dance" in html
    assert gate.check_unfolded_source(html, _gate_view(events, [])) == []


def test_genuine_drop_still_fires_gate(user):
    """A pile whose members are in the data but did NOT render is a SILENT
    DROP. The fold/net must never mask it: the gate must still fire when the
    titles are absent from the body."""
    db, uid, email = user
    s = _sender(db, uid)
    pile = _pile(COMING, src="drop-1")
    # Body that renders NONE of the pile's titles.
    body = "<html><body><div>Unrelated content only.</div></body></html>"
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    findings = gate.check_unfolded_source(out, _gate_view(pile, []))
    assert [f.check_id for f in findings] == ["unfolded_source"], (
        "a genuine drop must never be masked")
    assert fold_source_marker("drop-1", COMING) not in out


# ---------------------------------------------------------------------------
# Leak path (c): the residual net COLLAPSES a tagged pile under a banner
# (real visual fold), keyed EXACTLY on the per-row data-dn-src tag -- never
# substring-guesswork -- and never masks a genuine drop.
# ---------------------------------------------------------------------------

def test_net_collapses_tagged_pile_under_banner(user):
    db, uid, email = user
    s = _sender(db, uid)
    from digest_sender import row_src_token
    marker = fold_source_marker("net-c", COMING)
    tok = row_src_token("net-c", COMING)
    pile = [{"title": _FAIR[i], "gmail_id": "net-c", "date": COMING,
             "event_id": f"n{i}", "source_sender": "Maple PTA <pta@maplepta.org>",
             "source_subject_full": "Spring Fair Schedule"} for i in range(4)]
    # An untracked render path that DID tag rows but emitted NO fold marker.
    body = ("<table>" + "".join(
        f'<tr data-dn-src="{tok}"><td>{p["title"]}</td></tr>' for p in pile)
        + "</table>")
    assert f'data-dn-fold="{marker}"' not in body
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    # A VISIBLE source banner carrying the fold marker was inserted (real
    # collapse), not a hidden display:none span.
    assert f'data-dn-fold="{marker}"' in out
    assert "display:none" not in out
    assert "From Maple PTA" in out
    # gate passes and every member still renders (presentation only).
    assert gate.check_unfolded_source(out, _gate_view(pile, [])) == []
    for p in pile:
        assert p["title"] in out


def test_net_tagged_genuine_drop_not_collapsed(user):
    """Tagged rows that did NOT render (fewer than the floor present) is a
    genuine drop: no banner, no marker, gate still fires."""
    db, uid, email = user
    s = _sender(db, uid)
    pile = [{"title": _FAIR[i], "gmail_id": "drop-c", "date": COMING,
             "event_id": f"d{i}", "source_sender": "PTA <pta@maple.org>"}
            for i in range(6)]      # gate's unfolded_source threshold is 6
    body = "<table><tr><td>Completely unrelated content.</td></tr></table>"
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    assert fold_source_marker("drop-c", COMING) not in out
    assert [f.check_id for f in
            gate.check_unfolded_source(out, _gate_view(pile, []))] == ["unfolded_source"]


def test_rendered_rows_carry_src_tag(user):
    """Every rendered row carries a data-dn-src tag (the net's exact key)."""
    db, uid, email = user
    s = _sender(db, uid)
    from digest_sender import row_src_token
    events = _pile(COMING, src="tagme")
    parsed = {"summary": "", "events": [], "action_items": [],
              "schedule_changes": [], "items_to_bring": [], "coming_up": events}
    html = s._generate_html_v2(copy.deepcopy(parsed), email_count=6)
    assert html.count(f'data-dn-src="{row_src_token("tagme", COMING)}"') >= 1
    # The tag token is DISTINCT from the fold marker so it can't fool the gate.
    assert row_src_token("tagme", COMING) != fold_source_marker("tagme", COMING)
