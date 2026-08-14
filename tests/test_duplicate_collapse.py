"""DUPLICATE_COLLAPSE_ENABLED — render-time duplicate collapse (2026-08-14).

Founder directive (verbatim): "GET RID OF DUPLICATES". Anchor case (user
francesmfontaine, 2026-08-14 digest): the same Continental Open chess
tournament rendered FOUR times as separate to-do rows — three near-identical
"Register (Enter Now) ..." phrasings split across Carlin and Florie, plus
matching per-kid "Book hotel ..." twins.

RULE 1 (same kid, restatement): near-identical phrasings of the same task for
the same kid + same deadline day render ONCE (most informative variant wins).
RULE 2 (cross-kid, same task): the same task on the same deadline day across
DIFFERENT kids renders as ONE row whose kid pill is the union.

Display-only: DB rows untouched, dismiss/edit affordances preserved, twins
kept as `_dc_twins` metadata. Flag OFF = byte-identical passthrough.
"""
import duplicate_collapse as dc
from digest_sender import DigestSender

# The exact production titles from the 2026-08-14 francesmfontaine digest
# (kid pill prefix removed — 'Carlin | ' / 'Florie | ' is render chrome).
R1 = ("Register (Enter Now) for the Continental Open, tournament starts "
      "August 13 (available starting August 13)")
R2 = ("Register (Enter Now) for the Continental Open chess tournament "
      "before the event starts Aug 13 (available starting August 13)")
R3 = ("Register (Enter Now) for the Continental Open (Woburn, MA) before "
      "the tournament begins Aug 13 (available starting August 13)")

H1 = "Book hotel for the Continental Open before the tournament begins Aug 13"
H2 = "Book hotel for Continental Open (Woburn, MA) chess tournament by Aug 13"

DAY = "2026-08-13"


def _sender():
    return DigestSender(None, "https://dailynest.io", None, user_id=None)


def _actions():
    """The anchor digest's six duplicate rows (3 register + hotel twins),
    with the signed affordance fields a real render row carries."""
    rows = [
        (R1, "Carlin"), (R2, "Carlin"), (R3, "Florie"),
        (H1, "Carlin"), (H2, "Florie"),
    ]
    return [{"task": t, "child": k, "child_name": k, "deadline": DAY,
             "_action_id": f"a{i}", "dismiss_url": f"https://d/{i}?sig=x{i}",
             "edit_url": f"https://e/{i}?sig=y{i}"}
            for i, (t, k) in enumerate(rows)]


def _enable(monkeypatch):
    monkeypatch.setenv("DUPLICATE_COLLAPSE_ENABLED", "1")


# ---- same_task ------------------------------------------------------------

def test_anchor_register_titles_are_same_task():
    assert dc.same_task(R1, R2)
    assert dc.same_task(R1, R3)
    assert dc.same_task(R2, R3)


def test_anchor_hotel_titles_are_same_task():
    assert dc.same_task(H1, H2)


def test_register_vs_hotel_never_same_task():
    for r in (R1, R2, R3):
        for h in (H1, H2):
            assert not dc.same_task(r, h), (r, h)


def test_different_tournaments_never_same_task():
    assert not dc.same_task("Register for Continental Open",
                            "Register for Pacific Coast Open")


def test_distinctive_conflict_vetoes_week_numbers():
    assert not dc.same_task("Camp Week 8", "Camp Week 9")
    assert not dc.same_task("Pack towels for Camp Week 8",
                            "Pack towels for Camp Week 9")


def test_different_honorees_never_same_task():
    assert not dc.same_task("RSVP to Mia's birthday party",
                            "RSVP to Jack's birthday party")


def test_empty_distinctive_tokens_never_same_task():
    assert not dc.same_task("Reminder", "Reminder")
    assert not dc.same_task("", R1)
    assert not dc.same_task(R1, "")


def test_strip_noise_drops_parentheticals():
    assert dc.strip_noise(R3) == ("Register for the Continental Open before "
                                  "the tournament begins Aug 13")
    assert "(Woburn, MA)" not in dc.strip_noise(H2)


def test_stripping_cannot_manufacture_a_merge():
    # These share almost nothing un-stripped; even if stripping made the
    # phrasing test pass, the conservative >=0.5 raw-overlap floor holds.
    a = "Register for the gala (Continental Open shuttle available)"
    b = "Register (gala) for the Pacific Coast Open"
    assert not dc.same_task(a, b)


# ---- most_informative -------------------------------------------------------

def test_most_informative_picks_richest_phrasing():
    titles = ["Register for the Continental Open",
              "Register (Enter Now) for the Continental Open chess "
              "tournament in Woburn, MA",
              "Register now"]
    assert dc.most_informative(titles) == 1


def test_most_informative_tie_breaks_to_longest_string():
    assert dc.most_informative(["Book hotel now", "Book the hotel now"]) == 1


# ---- collapse_groups ---------------------------------------------------------

def _shaped(rows):
    return [{"title": t, "date": d, "kid": k, "id": i}
            for i, (t, d, k) in enumerate(rows)]


def test_anchor_case_collapses_to_two_groups():
    items = _shaped([(R1, DAY, "Carlin"), (R2, DAY, "Carlin"),
                     (R3, DAY, "Florie"),
                     (H1, DAY, "Carlin"), (H2, DAY, "Florie")])
    groups = dc.collapse_groups(items)
    assert len(groups) == 2
    assert sorted(len(g) for g in groups) == [2, 3]
    reg = next(g for g in groups if len(g) == 3)
    assert {m["title"] for m in reg} == {R1, R2, R3}


def test_different_deadline_days_never_collapse():
    items = _shaped([(R1, "2026-08-13", "Carlin"),
                     (R2, "2026-08-14", "Carlin")])
    groups = dc.collapse_groups(items)
    assert all(len(g) == 1 for g in groups)


def test_dated_vs_undated_never_collapse():
    items = _shaped([(R1, DAY, "Carlin"), (R2, "", "Carlin")])
    groups = dc.collapse_groups(items)
    assert all(len(g) == 1 for g in groups)


def test_collapse_groups_never_drops_items():
    items = _shaped([(R1, DAY, "Carlin"), (R2, DAY, "Carlin"),
                     (R3, DAY, "Florie"), (H1, DAY, "Carlin"),
                     ("Pay soccer registration fee", DAY, "Carlin"),
                     ("Sign the permission slip", "", "Florie")])
    groups = dc.collapse_groups(items)
    flat = [m["id"] for g in groups for m in g]
    assert sorted(flat) == list(range(len(items)))


# ---- _v2_collapse_duplicates (render wiring) --------------------------------

def test_flag_off_is_identity_passthrough():
    """OFF = byte-identical: the very same list object comes back."""
    s = _sender()
    actions = _actions()
    out = s._v2_collapse_duplicates(actions)
    assert out is actions


def test_anchor_collapses_to_one_register_and_one_hotel_row(monkeypatch):
    _enable(monkeypatch)
    out = _sender()._v2_collapse_duplicates(_actions())
    assert len(out) == 2
    reg = [a for a in out if (a["task"].lower().startswith("register"))]
    hot = [a for a in out if (a["task"].lower().startswith("book hotel"))]
    assert len(reg) == 1 and len(hot) == 1


def test_kid_pill_is_the_union(monkeypatch):
    _enable(monkeypatch)
    out = _sender()._v2_collapse_duplicates(_actions())
    for a in out:
        assert a["child"] == "Carlin,Florie"
        assert a["child_name"] == "Carlin,Florie"


def test_survivor_is_the_most_informative_variant(monkeypatch):
    _enable(monkeypatch)
    out = _sender()._v2_collapse_duplicates(_actions())
    reg = next(a for a in out if a["task"].lower().startswith("register"))
    assert reg["task"] == [R1, R2, R3][dc.most_informative([R1, R2, R3])]


def test_visible_row_keeps_signed_affordances(monkeypatch):
    _enable(monkeypatch)
    actions = _actions()
    out = _sender()._v2_collapse_duplicates(actions)
    reg = next(a for a in out if a["task"].lower().startswith("register"))
    src = next(a for a in actions if a["task"] == reg["task"])
    assert reg["dismiss_url"] == src["dismiss_url"]
    assert reg["edit_url"] == src["edit_url"]
    assert reg["_action_id"] == src["_action_id"]


def test_twins_ride_along_as_dc_twins_metadata(monkeypatch):
    _enable(monkeypatch)
    out = _sender()._v2_collapse_duplicates(_actions())
    reg = next(a for a in out if a["task"].lower().startswith("register"))
    twins = reg["_dc_twins"]
    assert len(twins) == 2
    for tw in twins:
        assert set(tw) == {"task", "child", "_action_id"}
        assert tw["task"] in (R1, R2, R3)
    hot = next(a for a in out if a["task"].lower().startswith("book hotel"))
    assert len(hot["_dc_twins"]) == 1


def test_original_dicts_are_not_mutated(monkeypatch):
    """Display-only: the stored/DB-shaped input dicts stay untouched."""
    _enable(monkeypatch)
    actions = _actions()
    import copy
    before = copy.deepcopy(actions)
    _sender()._v2_collapse_duplicates(actions)
    assert actions == before


def test_fold_parents_are_exempt(monkeypatch):
    _enable(monkeypatch)
    actions = _actions()
    # A fold parent with a same-task title must neither absorb nor be
    # absorbed.
    parent = {"task": R1, "child": "Carlin", "deadline": DAY,
              "_action_id": "fold-parent",
              "_sublines": [{"text": "sub", "action": {}}]}
    out = _sender()._v2_collapse_duplicates(actions + [parent])
    assert parent in out                        # untouched, still a row
    assert len(out) == 3                        # 1 register + 1 hotel + parent
    assert all("_dc_twins" not in a or a is not parent for a in out)


def test_different_tasks_pass_through_unchanged(monkeypatch):
    _enable(monkeypatch)
    actions = [{"task": "Pay soccer registration fee", "child": "Carlin",
                "deadline": DAY, "_action_id": "x1"},
               {"task": "Sign the permission slip", "child": "Florie",
                "deadline": DAY, "_action_id": "x2"}]
    out = _sender()._v2_collapse_duplicates(actions)
    assert out is actions                       # no groups formed -> unchanged


def test_fail_open_on_bad_input(monkeypatch, capsys):
    _enable(monkeypatch)
    bad = [{"task": R1, "child": "Carlin", "deadline": DAY}, "not-a-dict"]
    out = _sender()._v2_collapse_duplicates(bad)
    assert out is bad
    assert "[dup-collapse] skipped (non-fatal)" in capsys.readouterr().out


def test_wired_into_bucketing(monkeypatch):
    """The live path: parsed_data -> _v2_bucket_items applies the collapse
    (future-dated so the past-deadline render filters stay out of the way)."""
    _enable(monkeypatch)
    day = "2027-08-13"
    rows = [(R1, "Carlin"), (R2, "Carlin"), (R3, "Florie"),
            (H1, "Carlin"), (H2, "Florie")]
    parsed = {"action_items": [
        {"task": t, "child": k, "deadline": day, "_action_id": f"b{i}"}
        for i, (t, k) in enumerate(rows)],
        "events": [], "schedule_changes": [], "items_to_bring": []}
    _sc, actions, _tw, _cu = _sender()._v2_bucket_items(parsed)
    reg = [a for a in actions if a["task"].lower().startswith("register")]
    hot = [a for a in actions if a["task"].lower().startswith("book hotel")]
    assert len(reg) == 1 and len(hot) == 1
    assert reg[0]["child"] == "Carlin,Florie"


def test_bucketing_flag_off_shows_cross_kid_rows(monkeypatch):
    """OFF, the cross-kid twins survive _v2_dedup_actions (its loop skips
    prev_kid != kid) — the defect this flag exists to fix stays reproducible."""
    monkeypatch.delenv("DUPLICATE_COLLAPSE_ENABLED", raising=False)
    day = "2027-08-13"
    rows = [(R1, "Carlin"), (R2, "Carlin"), (R3, "Florie")]
    parsed = {"action_items": [
        {"task": t, "child": k, "deadline": day, "_action_id": f"c{i}"}
        for i, (t, k) in enumerate(rows)],
        "events": [], "schedule_changes": [], "items_to_bring": []}
    _sc, actions, _tw, _cu = _sender()._v2_bucket_items(parsed)
    reg = [a for a in actions if a["task"].lower().startswith("register")]
    assert len(reg) == 2                        # one per kid — the duplicate
