"""Radar brief — GENERAL same-source same-day grouping (2026-06-12) with the
founder's correction: "what if it's a school email with 10 different events?"

The new engine mirrors production's `_v2_fold_same_source_day` via the SHARED
one-thing classifier (logistics_grouping.classify_same_source_bucket):

  * ONE-THING cluster (one anchor + restatement/logistics members) -> ONE
    collapsed group row (the transport-group pattern: full member
    sub-blocks, descriptions/facets/See-email kept).
  * DISTINCT-EVENTS pile -> a SOURCE-BANNER group: muted banner line, then
    EVERY member as its own FULL row (pills/description/facets/See-email).
  * MIXED -> matching logistics attach to their anchor as facet sub-lines;
    distinct rows stay full rows under the banner.

Pure + deterministic, presentation-only, nothing dropped.
"""
import copy
from datetime import date

import radar_brief as rb


TODAY = date(2026, 6, 11)            # Thursday


def _item(i, day="2026-06-11", src="msg-1", title=None, **extra):
    return dict({
        "item_id": f"it{i}",
        "kind": "dated",
        "status": "active",
        "title": title or f"Distinct fair station number {i} entirely",
        "date": day,
        "kids": ["Jack"],
        "facets": [],
        "_source_gmail_id": src,
    }, **extra)


_LOGI_TITLES = ["Pack a disposable lunch for the trip",
                "Send in $12 for museum admission",
                "Return the signed permission slip"]


def _one_thing_items(day="2026-06-11", src="msg-1"):
    items = [_item(0, day=day, src=src,
                   title="Field trip to the science museum")]
    items += [_item(i + 1, day=day, src=src, title=t)
              for i, t in enumerate(_LOGI_TITLES)]
    return items


# ---- distinct piles group under a banner, members stay full rows ----------

def test_four_distinct_rows_group_under_banner():
    items = [_item(i) for i in range(4)]
    out = rb.build_brief(items, TODAY)
    html = out["html"]
    assert "From one email: 4 items" in html
    # Every member keeps its FULL row: title, kid pill.
    for i in range(4):
        assert f"Distinct fair station number {i} entirely" in html
    assert html.count(">Jack</span>") == 4
    # Not the collapsed shape.
    assert "updates from one email" not in html


def test_banner_members_keep_descriptions_and_see_email():
    items = [_item(i, description=f"Detail line number {i} here")
             for i in range(4)]
    out = rb.build_brief(items, TODAY, user_id="u1")
    html = out["html"]
    assert "From one email: 4 items" in html
    for i in range(4):
        assert f"Detail line number {i} here" in html
    assert html.count("See email") == 4    # one per member, none on the banner


def test_camp_named_banner_uses_the_camp():
    items = [_item(i, title=f"Camp Ramapo station number {i} entirely")
             for i in range(4)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "From Camp Ramapo: 4 items" in html


# ---- one-thing clusters still collapse to one group row -------------------

def test_one_thing_cluster_collapses_to_one_group_row():
    items = _one_thing_items()
    html = rb.build_brief(items, TODAY)["html"]
    assert "4 updates from one email" in html
    assert "From one email" not in html    # no banner on a collapse
    # Every member's text survives inside the group.
    assert "Field trip to the science museum" in html
    for t in _LOGI_TITLES:
        assert t.split(" for ")[0] in html


def test_two_honorees_force_the_banner_shape():
    items = [_item(i) for i in range(4)] + [
        _item(20, title="Pick up cake for Mia's birthday party"),
        _item(21, title="RSVP for Noah's birthday party"),
    ]
    html = rb.build_brief(items, TODAY)["html"]
    assert "From one email: 6 items" in html
    # The honoree rows stay visible as their own rows.
    assert "Mia" in html and "Noah" in html
    assert "updates from one email" not in html


# ---- mixed: logistics attach to their anchor, distinct rows banner --------

def test_mixed_bucket_attaches_logistics_and_banners_the_rest():
    items = [
        _item(0, title="Spring Concert in the auditorium"),
        _item(1, title="Book fair opens in the library"),
        _item(2, title="Bake sale in the gym lobby"),
        _item(3, title="Arrive early for the Spring Concert"),
        _item(4, title="Wear black for the Spring Concert"),
        _item(5, title="Return the Spring Concert slip"),
    ]
    html = rb.build_brief(items, TODAY)["html"]
    assert "From one email: 3 items" in html
    # The logistics render as facet sub-lines, not their own rows: the
    # facet style is the blue-tinted nested block.
    for t in ["Arrive early for the Spring Concert",
              "Wear black for the Spring Concert",
              "Return the Spring Concert slip"]:
        assert t in html
    # 3 full rows = 3 kid pills (facets carry none).
    assert html.count(">Jack</span>") == 3


# ---- grouping guards (unchanged) -------------------------------------------

def test_three_rows_do_not_group():
    items = [_item(i) for i in range(3)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "one email" not in html


def test_different_sources_never_group():
    items = [_item(i, src=f"msg-{i}") for i in range(5)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "one email" not in html


def test_different_days_never_group():
    # 3 today + 3 tomorrow from one email: neither day reaches 4.
    items = ([_item(i) for i in range(3)]
             + [_item(i + 10, day="2026-06-12") for i in range(3)])
    html = rb.build_brief(items, TODAY)["html"]
    assert "one email" not in html


def test_groups_in_tomorrow_and_rest_of_week_sections():
    items = ([_item(i, day="2026-06-12") for i in range(4)]
             + [_item(i + 10, day="2026-06-13", src="msg-2")
                for i in range(4)])
    html = rb.build_brief(items, TODAY)["html"]
    assert html.count("From one email: 4 items") == 2


def test_coming_up_rows_do_not_group():
    items = [_item(i, day="2026-06-25") for i in range(5)]
    html = rb.build_brief(items, TODAY)["html"]
    assert "one email" not in html


def test_transport_group_takes_precedence():
    # 2 transport rows + 2 plain rows, all one email: transport grouping
    # claims its rows first; the remaining 2 are under the threshold.
    items = [
        _item(0, title="Bus pickup at 79th St for Jack", time="8:00"),
        _item(1, title="Drop-off at the gym door", time="8:30"),
        _item(2), _item(3),
    ]
    html = rb.build_brief(items, TODAY)["html"]
    assert "pickups &amp; drop-offs" in html   # the transport group (escaped)
    assert "one email" not in html


def test_pure_input_not_mutated_and_deterministic():
    items = [_item(i) for i in range(4)]
    snapshot = copy.deepcopy(items)
    out1 = rb.build_brief(items, TODAY)
    out2 = rb.build_brief(items, TODAY)
    assert items == snapshot
    assert out1["html"] == out2["html"]


def test_no_em_dashes_in_group_output():
    items = [_item(i) for i in range(4)]
    items[0]["title"] = "Station zero entirely — with a dash"
    html = rb.build_brief(items, TODAY)["html"]
    assert "—" not in html


def test_text_mirror_carries_banner_and_members():
    items = [_item(i) for i in range(4)]
    text = rb.build_brief(items, TODAY)["text"]
    assert "[From one email: 4 items]" in text
    for i in range(4):
        assert f"Distinct fair station number {i} entirely" in text
