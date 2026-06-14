"""Close EVERY render path that can emit an un-folded same-source same-day
pile (2026-06-13). The same-source fold + General-School block fold stamp the
data-dn-fold marker the safety gate's check_unfolded_source looks for, but
piles were escaping through render paths the fold never sees:

  * the COMPACT SCHOOLWIDE block (_v2_render_schoolwide_block) — pulls a
    school newsletter's pile OUT of the week lists BEFORE the fold runs, then
    rendered each as a flat line with no marker;
  * any residual path that emits >= SAME_SOURCE_FOLD_MIN same-day rows from
    one source as full visible rows without a marker.

Invariant under test: for a marisasrose/jsedlis/samantha-shaped input (>= the
gate threshold of same-day rows from one source), the FINAL rendered HTML
carries the fold marker for that pile and gate.check_unfolded_source == [].
"""
import datetime
import uuid

import pytz
import pytest

import digest_sender as ds
import digest_safety_gate as gate
from digest_sender import DigestSender, fold_source_marker

NY = pytz.timezone("America/New_York")
# >14d out (now=2026-06-11) so the completeness floor does NOT re-add the
# rows into Looking Ahead — that re-add was masking the compact-schoolwide
# escape (the rows rendered twice, and the Looking-Ahead copy folded).
DAY = "2026-07-05"            # far-future -> Looking Ahead / Coming Up


@pytest.fixture
def sw_user(temp_db):
    email = f"sw-{uuid.uuid4().hex[:8]}@example.com"
    uid = temp_db.create_user(email, uuid.uuid4().hex, "Sam")
    temp_db.update_user(uid, timezone="America/New_York")
    return temp_db, uid, email


def _sender(db, uid):
    s = DigestSender(None, "https://dailynest.io", db, user_id=uid)
    s._v2_local_now_cache = NY.localize(datetime.datetime(2026, 6, 11, 7, 0))
    return s


def _render(db, uid, parsed):
    s = _sender(db, uid)
    res = s.generate_and_send(["x@example.com"], parsed,
                              len(parsed.get("coming_up") or []), dry_run=True)
    return res.get("html", "") if isinstance(res, dict) else ""


def _gate_view(pile):
    """Faithful gate input (mirrors account_diagnostics probe): coming_up
    rows keyed under 'events' so the pile is always counted."""
    return {"events": pile, "action_items": [], "schedule_changes": []}


# 8 GENERAL school-newsletter events (no grade, no alert) from ONE bulk
# sender, distinct titles + distinct times so no upstream exact-datetime
# dedup collapses them. This is exactly what seeds a "Schoolwide at X" pile.
_SW_TITLES = [
    "Spring fair planning kickoff", "PTA general meeting agenda",
    "Picture day reminder for families", "Library volunteers needed soon",
    "Yearbook orders now open online", "Spirit week information packet",
    "Cafeteria menu update this month", "Campus tour signups available",
]
_SW_TIMES = ["09:00", "10:00", "11:00", "12:00",
             "13:00", "14:00", "15:00", "16:00"]


def _sw_pile(gid="sw-pile-1", sender="School News <news@maplestreet.org>"):
    return [{"title": _SW_TITLES[i], "child": "Family",
             "start_time": f"{DAY} {_SW_TIMES[i]}",
             "source_email_id": gid, "event_id": f"e{i}", "id": f"e{i}",
             "source_subject_full": "Weekly Newsletter",
             "source_sender": sender}
            for i in range(len(_SW_TITLES))]


def test_compact_schoolwide_pile_folds_and_gate_passes(sw_user, monkeypatch):
    """The compact-schoolwide path must group the same-source same-day pile
    and stamp the fold marker, so the gate stays green even when the block
    consumes the whole pile."""
    db, uid, email = sw_user
    monkeypatch.setattr(ds, "COMPACT_SCHOOLWIDE_ALLOWLIST", frozenset({email}))
    pile = _sw_pile()
    parsed = {"events": [], "coming_up": pile, "action_items": [],
              "items_to_bring": [], "schedule_changes": []}
    html = _render(db, uid, parsed)
    assert "Schoolwide at" in html, "compact-schoolwide block must render"
    assert fold_source_marker("sw-pile-1", DAY) in html, \
        "compact-schoolwide pile must carry the fold marker"
    assert gate.check_unfolded_source(html, _gate_view(pile)) == []


def test_compact_schoolwide_two_sources_each_marked(sw_user):
    """Two distinct same-day piles (two emails) in ONE compact-schoolwide
    block each get their OWN marker — unit-level, exercising the block's
    grouping directly so upstream dedup/partition don't confound the data."""
    db, uid, email = sw_user
    s = _sender(db, uid)
    p1 = _sw_pile(gid="sw-a", sender="School A <a@schoola.org>")
    p2 = _sw_pile(gid="sw-b", sender="School A <a@schoola.org>")  # same school
    for i, e in enumerate(p2):
        e["title"] = "Annex " + e["title"]
        e["event_id"] = e["id"] = f"b{i}"
    html = s._v2_render_schoolwide_block(p1 + p2)
    assert fold_source_marker("sw-a", DAY) in html
    assert fold_source_marker("sw-b", DAY) in html
    # Every member still visible.
    for t in _SW_TITLES:
        assert t in html
    assert gate.check_unfolded_source(html, _gate_view(p1 + p2)) == []


def test_compact_schoolwide_every_member_still_visible(sw_user, monkeypatch):
    """Folding is presentation-only — every newsletter item still appears."""
    db, uid, email = sw_user
    monkeypatch.setattr(ds, "COMPACT_SCHOOLWIDE_ALLOWLIST", frozenset({email}))
    pile = _sw_pile()
    parsed = {"events": [], "coming_up": pile, "action_items": [],
              "items_to_bring": [], "schedule_changes": []}
    html = _render(db, uid, parsed)
    for t in _SW_TITLES:
        assert t in html, f"newsletter item dropped: {t!r}"


# ---------------------------------------------------------------------------
# The FINAL assembly-point NET: closes any path the per-section folds miss.
# ---------------------------------------------------------------------------

def _net_pile(n=6, gid="net-1"):
    return [{"title": f"Net pile distinct station number {i} entirely",
             "child": "Jack", "date": DAY, "event_id": f"n{i}",
             "id": f"n{i}", "source_email_id": gid,
             "source_subject_full": "Newsletter",
             "source_sender": "PTA <pta@maplestreet.org>"}
            for i in range(n)]


def test_net_stamps_pile_that_rendered_unmarked(sw_user):
    """A same-source same-day pile that rendered VISIBLY through some
    un-marked path is stamped by the net, so the gate passes."""
    db, uid, email = sw_user
    s = _sender(db, uid)
    pile = _net_pile()
    # Simulate an un-marked render path: each title is in the body, NO marker.
    body = "".join(f"<div>{p['title']} on Jul 5</div>" for p in pile)
    assert fold_source_marker("net-1", DAY) not in body
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    assert fold_source_marker("net-1", DAY) in out
    assert gate.check_unfolded_source(out, {"events": pile}) == []


def test_net_does_not_stamp_a_genuine_drop(sw_user):
    """If the pile's members did NOT render (a genuine silent drop), the net
    leaves the html un-stamped so the gate STILL fires — never mask a drop."""
    db, uid, email = sw_user
    s = _sender(db, uid)
    pile = _net_pile()
    body = "<div>Completely unrelated content only.</div>"
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    assert fold_source_marker("net-1", DAY) not in out
    findings = gate.check_unfolded_source(out, {"events": pile})
    assert [f.check_id for f in findings] == ["unfolded_source"]


def test_net_leaves_already_marked_pile_untouched(sw_user):
    """A pile a fold already marked is not double-stamped."""
    db, uid, email = sw_user
    s = _sender(db, uid)
    pile = _net_pile()
    marker = fold_source_marker("net-1", DAY)
    body = (f'<div data-dn-fold="{marker}">From PTA: Newsletter</div>'
            + "".join(f"<div>{p['title']}</div>" for p in pile))
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    assert out.count(marker) == 1
    assert gate.check_unfolded_source(out, {"events": pile}) == []


def test_net_ignores_subthreshold_piles(sw_user):
    """Fewer than SAME_SOURCE_FOLD_MIN rows from one source is not a pile.
    Uses n=2 so the assertion tracks the threshold (lowered to 3 on
    2026-06-14): a 2-row source pile is still left to stand on its own."""
    db, uid, email = sw_user
    s = _sender(db, uid)
    assert ds.SAME_SOURCE_FOLD_MIN == 3
    pile = _net_pile(n=ds.SAME_SOURCE_FOLD_MIN - 1)
    body = "".join(f"<div>{p['title']}</div>" for p in pile)
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    assert fold_source_marker("net-1", DAY) not in out


def test_net_stamps_three_row_pile_at_lowered_threshold(sw_user):
    """At the lowered threshold (3), a 3-row same-source same-day pile that
    rendered unmarked IS now caught by the net — the eyesore the 4->3 drop
    targets. Mirrors test_net_stamps_pile_that_rendered_unmarked at n=3."""
    db, uid, email = sw_user
    s = _sender(db, uid)
    pile = _net_pile(n=3)
    body = "".join(f"<div>{p['title']} on Jul 5</div>" for p in pile)
    assert fold_source_marker("net-1", DAY) not in body
    out = s._v2_stamp_residual_fold_markers(body, {"events": pile})
    assert fold_source_marker("net-1", DAY) in out
    assert gate.check_unfolded_source(out, {"events": pile}) == []


def test_coming_up_pile_folds_through_normal_path(sw_user):
    """The ordinary Coming-Up path (no compact-schoolwide) must fold a
    same-source same-day pile via _v2_render_sorted_rows."""
    db, uid, email = sw_user
    pile = _sw_pile()
    parsed = {"events": [], "coming_up": pile, "action_items": [],
              "items_to_bring": [], "schedule_changes": []}
    html = _render(db, uid, parsed)
    assert fold_source_marker("sw-pile-1", DAY) in html
    assert gate.check_unfolded_source(html, _gate_view(pile)) == []
